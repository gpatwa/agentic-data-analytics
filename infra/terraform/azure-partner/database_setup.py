"""Creates the two database roles and grants the sample tables. Runs inside the partner's network, as the setup job.

Safe to run again: it resets both passwords, and it makes the reader's grants exactly WAREHOUSE_TABLES. A listed table that does
not exist yet is reported and the job fails, so run it again after loading the sample. Prints names only, never a password or row.
"""

import os
import sys

import psycopg2
from psycopg2 import sql

CONTROL, READER = "analytics_control", "analytics_readonly"  # the control role and its database share a name


def main() -> int:
    admin = os.environ["ADMIN_DB_URL"]  # points at analytics_warehouse
    tables = [t for t in os.environ.get("WAREHOUSE_TABLES", "").split(",") if t]

    with psycopg2.connect(admin) as db, db.cursor() as cur:
        for role, password in ((CONTROL, os.environ["CONTROL_PASSWORD"]), (READER, os.environ["READONLY_PASSWORD"])):
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
            verb = "ALTER" if cur.fetchone() else "CREATE"
            cur.execute(sql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
        cur.execute("ALTER ROLE analytics_readonly SET default_transaction_read_only = on")

        # By default every role may connect to every database: leave each role only its own.
        cur.execute("REVOKE ALL ON DATABASE analytics_control, analytics_warehouse FROM PUBLIC")
        cur.execute("GRANT CONNECT ON DATABASE analytics_control TO analytics_control")
        cur.execute("GRANT CONNECT ON DATABASE analytics_warehouse TO analytics_readonly")

        cur.execute("GRANT USAGE ON SCHEMA public TO analytics_readonly")
        cur.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM analytics_readonly")
        missing = []
        for table in tables:
            cur.execute("SELECT to_regclass(%s)", (f"public.{table}",))
            if cur.fetchone()[0] is None:
                missing.append(table)
                continue
            cur.execute(sql.SQL("GRANT SELECT ON {} TO analytics_readonly").format(sql.Identifier("public", table)))

    with psycopg2.connect(admin, dbname="analytics_control") as db, db.cursor() as cur:
        cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO analytics_control")

    print(f"roles ready; readable tables: {sorted(set(tables) - set(missing))}; not loaded yet: {missing}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
