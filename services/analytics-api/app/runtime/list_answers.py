"""List answers (WP-G3, policy P2): a list of people or accounts, with their identifiers, for a person whose role may see them.

Owner approval `list_answers_policy` (2026-12-09): off by default per tenant, only for an allowed role, audited, row-limited, and never
shown to the model. It does not approve enabling this for any tenant or deployment, and nothing in this repository does.

How it works, per request:

1. **Who may ask.** Standard answers are on for the tenant, the tenant has a `ListSettings` (the default is none: off), the caller is a
   person (never an agent or a delegated token, whose reader is a model), one of their groups is in `allowed_groups`, and the purpose
   is both theirs and in `allowed_purposes`.
2. **A copy of the data with surrogate keys.** The tenant's identifier columns are replaced by `lk_` plus 128 bits of
   SHA-256(salt, value), with a new random 256-bit salt for every request. Every other restricted or confidential column stays absent.
   The model writes SQL against this copy, which goes through every standard-path check (and the same retry rules).
3. **Checks on the result.** It must list at least one identifier, in at most `MAX_IDENTIFIER_COLUMNS` columns, each cell a whole key
   (a key glued to other text is refused), and at most `MAX_LIST_ROWS` rows come back.
4. **Then the real values.** Only for the keys in a result that passed, read from the source files by a separate connection that the
   model's SQL never touches. A key that cannot be mapped back refuses the whole answer.
5. **Audit.** Every request that reaches a tenant with list answers on writes one event to its audit chain (answered, refused or denied):
   who, when, the question, the SQL and the row count, never a listed value. If it cannot be written, nothing is returned.

Why a salted hash replacing the column, and not an extra `<col>__key` column: the plan's other option leaves the restricted column visible
under a second name, so it would need a new rule at the SQL layer that the real column may never be read, spelled any way (S2 showed
that name checks miss DuckDB spellings). Replacing the values when the copy is made needs no rule: the real values are not in the engine
that runs the model's query, so no spelling can reach them. The salt is not kept in that engine either; it appears only in the statement
that builds the copy.

A list is sorted, if at all, by the keys, so its order means nothing for an identifier column.

What this does not stop: an identifier the person types into their question goes to the model as their words; and an allowed person can
page through a long list with repeated requests (each one audited). There is no rate limit here.

The answer is labelled "list, not certified, audited". It is not stored, so it cannot be certified or read again.
"""

from __future__ import annotations

import dataclasses
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import duckdb
from pydantic import BaseModel, ConfigDict

from app.execution.duckdb_gateway import _READERS, DuckDBGateway
from app.execution.gateway import ExecutionError
from app.runtime.analyze_service import ServiceError, _canonical, requester_tag
from app.runtime.standard_answers import Column, StandardAnswerService, StandardRecord, TenantData, _wiring_fault
from app.runtime.usage_limits import UsageLimitExceeded
from app.security import AuditChain, caller_kind
from packages.platform_contracts.security import AnalyticsIdentity

LABEL = "list, not certified, audited"
LIST_PROMPT_VERSION = "standard-list-v1"
AUDIT_EVENT = "list_answer"
MAX_LIST_ROWS = 1_000  # program file `list_answers_policy`: row-limited
MAX_IDENTIFIER_COLUMNS = 3  # so one row cannot be pivoted into many identifiers and get round the row limit
_KEY = re.compile(r"lk_[0-9a-f]{32}")


@dataclass(frozen=True)
class ListSettings:
    """One tenant's list-answer setting (`TenantData.list_answers`). Without one, list answers are off, which is the default.

    `identifier_columns`: the restricted columns that may be listed. `allowed_groups` and `allowed_purposes`: who may ask; empty means
    nobody. `audit`: the audit chain every request is written to (`app.security.audit.AuditChain`, or the durable `SqlAuditChain`)."""

    identifier_columns: frozenset[str]
    allowed_groups: frozenset[str]
    allowed_purposes: frozenset[str]
    audit: AuditChain
    _lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, identity: AnalyticsIdentity, payload: dict) -> str:
        event_id = uuid4().hex
        with self._lock:
            self.audit.append(event_id, AUDIT_EVENT, identity.tenant_id, identity.user_id, payload)
        return event_id


class ListAnswerResult(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    answer_kind: str = "list"
    label: str = LABEL
    certified: bool = False
    status: str  # answered | rejected | cannot_answer | failed
    reason: str = ""
    columns: list[str] = []
    rows: list[list[Any]] = []
    row_count: int = 0
    truncated: bool = False
    sql: str | None = None
    reading: str | None = None
    attempts: list[dict] = []
    audit_event_id: str
    model_version: str | None = None
    prompt_version: str = LIST_PROMPT_VERSION


class SurrogateGateway(DuckDBGateway):
    """A tenant's isolated DuckDB gateway in which the identifier columns hold surrogate keys. Make one per request: each has its own salt."""

    def __init__(self, base: DuckDBGateway, identifiers: frozenset[str]) -> None:  # deliberately not calling super: same files, same limits
        self.identifiers = frozenset(name.lower() for name in identifiers)
        self.hidden_columns = base.hidden_columns - self.identifiers
        self.isolated = True
        self._sources, self._memory_limit, self._threads = base._sources, base._memory_limit, base._threads
        self._salt = secrets.token_hex(32)

    def _key(self, column: str) -> str:
        return f"'lk_' || substr(sha256('{self._salt}' || CAST({_quoted(column)} AS VARCHAR)), 1, 32)"

    def _read(self, connection: duckdb.DuckDBPyConnection, table: str) -> tuple[str, list[str]]:
        """The reader expression for a table's file, and its column names."""
        path = self._sources[table]
        literal = str(path).replace("'", "''")
        source = f"{_READERS[path.suffix.lower()]}('{literal}')"
        return source, [row[0] for row in connection.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()]

    def _connect(self) -> duckdb.DuckDBPyConnection:
        """As the isolated gateway's: copy the permitted columns into memory, then allow no file at all and lock the configuration."""
        connection = duckdb.connect(":memory:")
        try:
            for table in self._sources:
                source, names = self._read(connection, table)
                hidden = [_quoted(n) for n in names if n.lower() in self.hidden_columns]
                keyed = [f"{self._key(n)} AS {_quoted(n)}" for n in names if n.lower() in self.identifiers]
                projection = "*" + (f" EXCLUDE ({', '.join(hidden)})" if hidden else "") + (f" REPLACE ({', '.join(keyed)})" if keyed else "")
                connection.execute(f"CREATE TABLE {_quoted(table)} AS SELECT {projection} FROM {source}")
            connection.execute("SET allowed_paths=[]")
            connection.execute("SET enable_external_access=false")
            connection.execute("SET TimeZone='UTC'")
            connection.execute(f"SET memory_limit='{self._memory_limit}'")
            connection.execute(f"SET threads={int(self._threads)}")
            connection.execute("SET lock_configuration=true")
        except Exception as exc:
            connection.close()
            raise ExecutionError(f"query failed: {type(exc).__name__}") from None  # the message could quote the salt or a value
        return connection

    def reveal(self, keys: set[str]) -> dict[str, Any]:
        """The real value behind each of these keys, read from the source files on a connection of its own."""
        found: dict[str, Any] = {}
        if not keys:
            return found
        try:
            with duckdb.connect(":memory:") as connection:
                connection.execute("SET TimeZone='UTC'")
                for table in self._sources:
                    source, names = self._read(connection, table)
                    for name in (n for n in names if n.lower() in self.identifiers):
                        pairs = f"SELECT {self._key(name)} AS k, {_quoted(name)} AS v FROM {source}"
                        query = f"SELECT DISTINCT k, v FROM ({pairs}) WHERE k IN (SELECT unnest($keys))"
                        found.update(connection.execute(query, {"keys": sorted(keys)}).fetchall())
        except duckdb.Error as exc:
            raise ExecutionError(f"query failed: {type(exc).__name__}") from None
        return found


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _note(identifiers: frozenset[str]) -> str:
    names = ", ".join(sorted(identifiers))
    return (f"This request asks for a list of people or accounts. These columns hold opaque keys, not real values: {names}. Return one row "
            "per person or account and include at least one of these columns, unchanged, in the result; the real values are filled in "
            "afterwards. You may join, group and count on them. Never compare them with a value you write, and never change, cut or join "
            f"them with other text. The result may use at most {MAX_IDENTIFIER_COLUMNS} such columns.")


def _list_data(data: TenantData, identifiers: frozenset[str]) -> TenantData:
    """The tenant's data as a list request sees it: identifier columns are visible text keys; everything else restricted stays so."""
    tables = {t: tuple(Column(c.name, "VARCHAR") if c.name.lower() in identifiers else c for c in cols) for t, cols in data.tables.items()}
    return dataclasses.replace(
        data,
        gateway=SurrogateGateway(data.gateway, identifiers),
        tables=tables,
        restricted_columns=data.restricted_columns - identifiers,
        known_values={name: values for name, values in data.known_values.items() if name not in identifiers},
        note=_note(identifiers),
    )


def _fault(data: TenantData, identifiers: frozenset[str]) -> str | None:
    """Why this tenant's wiring must run nothing, or None. The ordinary standard path's rules must already hold."""
    if not isinstance(data.gateway, DuckDBGateway):
        return "list answers are built for the DuckDB gateway only"
    if not identifiers or not identifiers <= data.restricted_columns:
        return "the identifier columns must be restricted columns of this tenant"
    return _wiring_fault(data)


def _reveal(record: StandardRecord, gateway: SurrogateGateway) -> tuple[list[list[Any]], str]:
    """(rows with real values, "") when the result passes every list check; ([], reason) otherwise."""
    rows = [list(row) for row in record.result.rows[:MAX_LIST_ROWS]]
    keys: set[str] = set()
    columns: set[int] = set()
    for row in rows:
        for index, cell in enumerate(row):
            if isinstance(cell, str) and _KEY.fullmatch(cell):
                keys.add(cell)
                columns.add(index)
            elif isinstance(cell, (dict, list, tuple)):
                return [], "a result column holds more than one value; a list holds single values only"
            elif isinstance(cell, str) and _KEY.search(cell):
                return [], "a key was joined with other text; return identifier columns unchanged"
    if rows and not keys:
        return [], "the result lists no identifier; ask for totals as an ordinary question"
    if len(columns) > MAX_IDENTIFIER_COLUMNS:
        return [], f"the result has more than {MAX_IDENTIFIER_COLUMNS} identifier columns"
    try:
        real = gateway.reveal(keys)
    except ExecutionError:
        return [], "the identifiers could not be filled in"
    if keys - real.keys():
        return [], "the identifiers could not be filled in"
    return [[_canonical(real.get(c, c) if isinstance(c, str) else c) for c in row] for row in rows], ""


def answer_list(standard: StandardAnswerService | None, identity: AnalyticsIdentity, *, purpose: str, question: str) -> ListAnswerResult:
    """One list request. Raises `ServiceError` (403) when the caller or the tenant may not have one."""
    if purpose not in identity.purposes:
        raise ServiceError(403, "purpose_not_authorized")
    data = None if standard is None or standard.certified_only(identity.tenant_id) else standard.data_for(identity.tenant_id)
    if data is None:
        raise ServiceError(403, "standard_answers_off")
    settings: ListSettings | None = data.list_answers
    if settings is None:
        raise ServiceError(403, "list_answers_off")
    question = question.strip()

    def audit(status: str, reason: str, sql: str | None = None, rows: int = 0, queried: int | None = None) -> str:
        payload = {"at": datetime.now(timezone.utc).isoformat(), "purpose": purpose, "question": question, "sql": sql,
                   "row_count": rows, "query_row_count": queried, "status": status, "reason": reason}
        try:
            return settings.record(identity, payload)
        except Exception as exc:  # noqa: BLE001 - no audit record, no answer
            raise ServiceError(503, "audit_unavailable") from exc

    denied = (
        "human_required" if caller_kind(identity) != "human"
        else "list_role_required" if not settings.allowed_groups.intersection(identity.groups)
        else "purpose_not_authorized" if purpose not in settings.allowed_purposes
        else None
    )
    if denied:
        audit("denied", denied)
        raise ServiceError(403, denied)

    if standard.usage is not None:  # a list request counts as a question against the person's and tenant's limits (pilot bar)
        try:
            standard.usage.admit_question(identity.tenant_id, requester_tag(identity))
        except UsageLimitExceeded as exc:
            audit("denied", exc.code)
            raise ServiceError(429, exc.code, detail=exc.message, retry_after_seconds=exc.retry_after_seconds) from exc

    identifiers = frozenset(name.lower() for name in settings.identifier_columns)
    versions = {"model_version": standard.model_version}
    fault = _fault(data, identifiers)
    if fault:
        return ListAnswerResult(status="failed", reason=fault, audit_event_id=audit("failed", fault), **versions)
    keyed = _list_data(data, identifiers)
    limits = dataclasses.replace(standard.limits, max_rows=min(standard.limits.max_rows, MAX_LIST_ROWS))
    runner = StandardAnswerService(standard.client_for, lambda _tenant: keyed, limits=limits, model_version=standard.model_version, usage=standard.usage)
    try:
        record = runner._write_and_run(f"list:{uuid4().hex}", question, keyed, [], tenant_id=identity.tenant_id)
        queried = len(record.result.rows) if record.result is not None else None
        status, reason, rows = record.status, record.reason, []
        if status == "answered":
            rows, reason = _reveal(record, keyed.gateway)
            status = "rejected" if reason else "answered"
    except Exception:
        audit("failed", "the request ended with an internal error")
        raise
    event_id = audit(status, reason, record.sql, len(rows), queried)
    answered = status == "answered"
    return ListAnswerResult(
        status=status,
        reason=reason,
        columns=list(record.result.columns) if answered else [],
        rows=rows,
        row_count=len(rows),
        truncated=answered and record.result.truncated,
        sql=record.sql,
        reading=record.reading,
        attempts=list(record.attempts),
        audit_event_id=event_id,
        **versions,
    )
