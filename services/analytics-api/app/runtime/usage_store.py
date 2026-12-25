"""The durable `UsageStore` (`app.runtime.usage_limits`): counts in the control database, shared by every process and kept over a restart.

Each charge is one conditional upsert, so the check and the add cannot be separated by another writer; all charges of a request run in one
transaction, and the first that does not fit rolls the others back. Callers pass their charges in a fixed order (person then tenant, calls
then tokens), so two requests lock rows in the same order.

A database error is raised, never swallowed: without a count, the question does not run.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import BigInteger, Column, Engine, Integer, MetaData, String, Table, text

from app.runtime.usage_limits import Charge

USAGE_COUNTS = Table(  # mirrors migration 0016; a test keeps them equal
    "usage_counts", MetaData(),
    Column("usage_key", String(300), primary_key=True), Column("window_seconds", Integer, primary_key=True),
    Column("window_index", BigInteger, nullable=False), Column("used", BigInteger, nullable=False),
)

# An index above ours means another process's clock is slightly ahead. Its window is kept and added to, so clock skew never hands back
# allowance that is already used.
_ADD = text("""
INSERT INTO usage_counts (usage_key, window_seconds, window_index, used) VALUES (:key, :window, :index, :amount)
ON CONFLICT (usage_key, window_seconds) DO UPDATE SET
    used = CASE WHEN usage_counts.window_index >= excluded.window_index THEN usage_counts.used + excluded.used ELSE excluded.used END,
    window_index = CASE WHEN usage_counts.window_index >= excluded.window_index THEN usage_counts.window_index ELSE excluded.window_index END
WHERE CASE WHEN usage_counts.window_index >= excluded.window_index THEN usage_counts.used + excluded.used ELSE excluded.used END <= :limit
RETURNING used
""")
_USED = text("SELECT used FROM usage_counts WHERE usage_key = :key AND window_seconds = :window AND window_index >= :index")


class SqlUsageStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def try_consume(self, charges: Sequence[Charge], now: float) -> Charge | None:
        with self._engine.connect() as conn, conn.begin() as transaction:
            for charge in charges:
                # The upsert's condition covers only an existing row, so a charge over the limit by itself is refused here.
                if charge.amount > charge.limit or conn.execute(_ADD, {
                    "key": charge.key, "window": charge.window_seconds, "index": int(now // charge.window_seconds),
                    "amount": charge.amount, "limit": charge.limit,
                }).first() is None:
                    transaction.rollback()
                    return charge
        return None

    def used(self, key: str, window_seconds: int, now: float) -> int:
        with self._engine.connect() as conn:
            found = conn.execute(_USED, {"key": key, "window": window_seconds, "index": int(now // window_seconds)}).scalar()
        return int(found or 0)


__all__ = ["USAGE_COUNTS", "SqlUsageStore"]
