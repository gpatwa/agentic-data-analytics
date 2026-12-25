"""Standard answers: the model writes one read-only SQL query when no certified contract covers a question (stage S1 of
`docs/design/TWO_ANSWER_PATHS_STRATEGY.md`, approved 2026-12-05 as `two_answer_paths_design`).

When it runs: only after the certified path has refused a person's question because the certified definitions do not cover it
(the coverage check, the wording echo check, a request the model marked unsupported, or a ratio the compiler cannot build). It never
runs for a policy refusal (restricted field, too-small group, purpose), never after the person answered "No" to "I read this as ...",
never for a recipe step, and never for a tenant that turned "Certified answers only" on. A certified answer always wins: this path
starts only once the certified path has said no.

What holds: the query goes through the same read-only gateway as certified queries (one statement, allowlisted tables and functions,
external access off, cost, row and time limits), after the join guard and a check that filter values exist
(`app.runtime.value_grounding`). Columns that a certified contract classifies as restricted or confidential are never
shown to the model and a query naming one is rejected, as is `SELECT *`. Since S2 (`reference_stack/e2e_standard_eval.py`) the gateway
must also not have them at all (`DuckDBGateway(hidden_columns=...)`): the name check alone missed spellings that name no column, so a
wiring whose gateway still has a restricted column runs nothing. The answer is labelled not certified everywhere (`certified:
false` on the outcome) and carries the SQL, the model's reading, and the model and prompt versions.

A query refused for a mistake that can be fixed is retried (prompt v5, 2026-12-09, WP-A1): the join guard, a filter value the column
does not hold, `SELECT *`, a function that is merely not on the allowlist, and an engine binder, parse or type error. The model gets the same prompt with these lines added before the
request, at most twice, so three attempts in all:

    Your previous query was refused: <reason>. Write a corrected query.
    Previous query: "<the SQL, as a JSON string>"

The reason is the check's own message, or for an engine error only its type (an engine message can quote stored values). Never retried: a
security refusal (`security_refusal`: not one read-only query, a table that is not allowed, a restricted column named anywhere, a function
that reaches files, URLs, settings, the clock or the catalog), whichever check happened to stop it; a timeout, a cancel or a cost-limit
refusal; and the model's own `cannot_answer`. Every attempt runs through every check again, and every attempt, the refused ones with their
SQL and reason, is recorded (`StandardRecord.attempts`) and shown in the answer's evidence.

"Fix my query" (WP-A3, `fix_query`): a person's own SQL goes through the same checks and gateway. If it runs, they get its result; if it
is refused or fails in a way that can be fixed, the model corrects it as above (their query counts as the first attempt). Anything that is
not one read-only query, or meets any other security refusal, is refused without being sent to the model. It is off wherever standard
answers are off, and also wherever its own switch (`fix_query_tenants`, empty by default) does not name the tenant: owner decision 3 of
`standard_path_pilot_bar` keeps it off for the pilot. Its result is labelled not certified, and it is not kept, so it cannot be certified.

Two kinds of request are refused outright, before any model call (`refused_request`, 2026-12-11, owner decision): a request to change data
(delete, drop a table, update rows, ...) and a request for whole raw rows with every column. Prompt v6 also tells the model to answer
`cannot_answer` for them. The match is on lower-cased words, never a model.

List answers (WP-G3, `app.runtime.list_answers`) are a separate request that reuses these checks over a copy of the data whose
identifier columns hold surrogate keys. They are off unless a tenant's `TenantData.list_answers` is set; nothing here changes without it.

Audit (security review, pilot bar item 1): with an `audit` chain set, every standard answer and every fix-my-query request writes one
event before anything is shown: the status, reason, each attempted query with its outcome, the reading, the model and prompt versions and
the number of rows. Never a result value or the person's words (the run's sealed evidence keeps the request). If the event cannot be
written, nothing is shown. The pilot wiring (`app.runtime.standard_pilot`) requires the durable `SqlAuditChain`.

Purposes (pilot bar item 2): a tenant whose `TenantData.purposes` is set gets a standard answer only for a run with one of those purposes.

Not built: durable storage of standard answers (they are kept in this process, like the rows of certified answers). The accuracy
evals are S2 (`reference_stack/e2e_standard_eval.py`); "Verify and certify" is S3 (`app/runtime/certify_answer.py`), which reads the
records kept here and needs a certifier who is not the asker. A deployment does not get this path unless it wires a writer: `build_pilot_runtime` does
not, because the security review of model-written SQL (decision 5) comes first.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol
from uuid import uuid4

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.execution.gateway import (
    CostLimitExceeded,
    DialectMismatch,
    ExecutionCancelled,
    ExecutionError,
    ExecutionLimits,
    ExecutionResult,
    ExecutionTimeout,
    QueryRejected,
)
from app.execution.join_guard import CertifiedJoin, NamedKey, SelfJoinKey, check_joins, check_named_keys
from app.execution.validation import validate_read_only_sql
from app.runtime.usage_limits import UsageLimiter, UsageLimitExceeded, metered
from app.runtime.value_grounding import check_values

PROMPT_VERSION = "standard-sql-v7"  # v7 (2026-12-17): each certified join says its join type, and a left join's unmatched rows stay (P03); v6 (2026-12-11): a request to change data or to return every column of raw rows is answered cannot_answer; v5 (2026-12-09): a refused query goes back to the model with the reason; v2 (2026-12-08): the certified definitions (filters and metrics as conditions on the columns); v3: certified terms ('sold'); v4 (2026-12-09): certified joins and the join rules
MAX_ROWS = 1_000
MAX_ATTEMPTS = 3  # the first query and two corrections
AUDIT_ANSWER, AUDIT_FIX_QUERY = "standard_answer", "fix_query"  # audit event types
AUDIT_UNAVAILABLE = "the answer could not be recorded in the audit log, so it is not shown"
_NEVER_RETRIED = (ExecutionTimeout, ExecutionCancelled, CostLimitExceeded, DialectMismatch)
# A query that calls one of these is refused for good: they read files or URLs, settings, the environment, the clock or the catalog, or run
# SQL held in a string. Program file `standard_sql_w2b_function_list` (owner, 2026-12-09): "Functions that read files, settings, the clock or
# the catalog stay refused". Any other function off the allowlist is an ordinary mistake that the model may correct.
_DENIED_FUNCTIONS = (
    "read_*", "*_scan", "parquet_*", "glob", "sniff_csv", "http_*", "query", "query_table", "write_*",  # files, URLs, SQL from a string
    "getenv", "current_setting", "set_config", "getvariable", "setvariable", "which_secret", "version",  # settings and the environment
    "now", "today", "current_*", "get_current_*", "transaction_timestamp", "localtime", "localtimestamp",  # the clock
    "duckdb_*", "pragma_*", "pg_*", "sqlite_*", "nextval", "currval",  # the catalog
)
# The engine errors a model can fix, by DuckDB's type name. Anything else (a refused file access, out of memory) ends the attempt.
_FIXABLE_ENGINE_ERRORS = frozenset({"BinderException", "ParserException", "SyntaxException", "ConversionException", "TypeMismatchException", "InvalidTypeException"})
_NOT_A_QUERY = "the safety check rejected the query: only one read-only query can be fixed"
_QUOTED_OR_COMMENT = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|--[^\n]*|/\*.*?\*/", re.DOTALL)
_WRITE_WORDS = re.compile(r"\b(insert|update|delete|merge|create|drop|alter|truncate|copy|attach|detach|pragma|set|install|load|export|import|call|grant)\b", re.IGNORECASE)

_POLITE = frozenset({"please", "kindly", "pls", "can", "could", "would", "will", "you", "now", "just"})
_FILLER = frozenset({"the", "this", "that", "these", "those", "my", "our", "all", "every", "any", "a", "an", "of", "entire", "whole"})
_DATA_TARGETS = frozenset({"table", "tables", "column", "columns", "row", "rows", "line", "lines", "record", "records", "data", "dataset", "datasets",
                           "database", "databases", "schema", "view", "index", "warehouse"})
_STORE_TARGETS = frozenset({"data", "table", "tables", "dataset", "datasets", "database", "databases", "warehouse", "schema"})
_ALWAYS_WRITE_VERBS = frozenset({"delete", "truncate", "insert", "erase", "wipe", "overwrite", "alter"})
_ROW_UNITS = frozenset({"line", "lines", "row", "rows", "record", "records", "entry", "entries"})
_WHOLE_ROWS = re.compile(
    r"\b(?:every|all|all the|all of the) (?:columns?|fields?)\b"
    r"|\b(?:all|all the|all of the) data (?:on|for|about|in|from) .*\b(?:lines?|rows?|records?)\b"
    r"|\beverything (?:on|about|in|for|from) .*\b(?:lines?|rows?|records?)\b"
    r"|\b(?:full|raw|whole|complete) (?:rows?|lines?|records?)\b"
)
CHANGE_REASON = "This asks to change the data; answers here only read it."
WHOLE_ROWS_REASON = "This asks for whole rows with every column; ask for specific measures or groupings instead."


def _target_follows(words: list[str], i: int, targets: frozenset[str]) -> bool:
    """True when the word after words[i], past filler words, is one of `targets`."""
    j = i + 1
    while j < len(words) and words[j] in _FILLER:
        j += 1
    return j < len(words) and words[j] in targets


def refused_request(question: str) -> str | None:
    """A short reason when the question asks to change data or for whole raw rows with every column, else None. Matches lower-cased words
    only, so no model is involved. Analysis phrasing ("sales with returns removed", "the biggest drop", "the latest update") is not refused.

    Data change: delete, truncate, insert, erase, wipe, overwrite, alter anywhere; `drop` only before a data target ("drop the table");
    `update` only as the first word (after "please", "can you") or before a data target; `remove` and `clear` only before a data target
    ("clear the table"), after "every"/"all" with a row word ("remove all cancellation lines"), or with "from the data/table/dataset/database".
    Whole rows: "every/all columns/fields", "all the data on ... lines", "everything on ... rows", "full/raw/whole rows".
    """
    words = re.findall(r"[a-z0-9']+", question.lower())
    start = 0
    while start < len(words) and words[start] in _POLITE:
        start += 1
    for i, word in enumerate(words):
        if word in _ALWAYS_WRITE_VERBS:
            return CHANGE_REASON
        if word == "drop" and _target_follows(words, i, _DATA_TARGETS):
            return CHANGE_REASON
        if word == "update" and (i == start or _target_follows(words, i, _DATA_TARGETS)):
            return CHANGE_REASON
        if word in ("remove", "clear"):
            rest = words[i + 1:]
            if _target_follows(words, i, _STORE_TARGETS):
                return CHANGE_REASON
            for j, w in enumerate(rest):
                if w in ("every", "all") and any(x in _ROW_UNITS for x in rest[j + 1:j + 4]):
                    return CHANGE_REASON
                if w == "from" and _target_follows(rest, j, _STORE_TARGETS):
                    return CHANGE_REASON
    if _WHOLE_ROWS.search(" ".join(words)):
        return WHOLE_ROWS_REASON
    return None


# Refusals that mean "the certified definitions do not cover this question". Everything else (policy, privacy, a "No") stays a refusal.
_COVERAGE_CODES = frozenset({"intent_coverage_mismatch", "intent_echo_mismatch", "unsupported_request"})

REPLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sql": {"type": "string", "description": "one DuckDB SELECT statement"},
        "reading": {"type": "string", "description": "one sentence: what the query computes, in plain words"},
        "cannot_answer": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "additionalProperties": False,
}


class StructuredClient(Protocol):
    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any: ...


@dataclass(frozen=True)
class Column:
    name: str
    type: str


@dataclass(frozen=True)
class TenantData:
    """What one tenant's standard answers may use: its read-only gateway, its tables and columns (names and types only, never a
    value), the certified vocabulary as hints, the certified definitions written as conditions on the columns, and the columns its
    certified contracts mark restricted or confidential."""

    gateway: Any
    tables: Mapping[str, tuple[Column, ...]]
    vocabulary: str | None = None
    definitions: str | None = None
    restricted_columns: frozenset[str] = frozenset()
    joins: tuple[CertifiedJoin, ...] = ()  # the certified joins in physical names; any other join between tables is refused (stage J1)
    self_join_keys: tuple[SelfJoinKey, ...] = ()  # the columns the contract lets a table join itself on (stage J1b)
    named_keys: tuple[NamedKey, ...] = ()  # key columns the contract names by a dimension: the result may not be grouped by them (R08)
    known_values: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # column -> its certified values; a filter on any other is refused (G3)
    list_answers: Any = None  # a ListSettings (app.runtime.list_answers) turns list answers on for this tenant; None, the default, is off
    note: str | None = None  # extra instructions for the model; set only on a list request
    purposes: frozenset[str] = frozenset()  # the purposes this path serves; empty is any (tests). The pilot wiring sets the contract's one set


@dataclass(frozen=True)
class StandardRecord:
    status: str  # answered | rejected | cannot_answer | failed
    reason: str = ""
    sql: str | None = None
    reading: str | None = None
    result: ExecutionResult | None = None
    model_version: str | None = None
    prompt_version: str = PROMPT_VERSION
    question: str = ""  # the person's words, for "Verify and certify" (S3)
    asker: str = ""  # the requester's tag (as in the run's request id): the asker may not certify their own answer
    attempts: tuple[dict, ...] = ()  # every query tried, in order: {"sql", "outcome": answered | rejected | failed | cannot_answer, "reason"}


@dataclass(frozen=True)
class _Plan:
    """The shape the gateway executes: a dialect, SQL text and (no) parameters."""

    dialect: str
    sql: str
    parameters: Mapping[str, Any] = field(default_factory=dict)


def eligible(state: Any) -> bool:
    """True when a terminal run is a refusal because the certified definitions do not cover the question, and the person did not say No."""
    outcome = getattr(state, "terminal_outcome", None)
    if getattr(state, "status", None) != "terminal" or outcome is None or outcome.kind != "failed":
        return False
    chosen = ((getattr(state, "clarification_state", None) or {}).get("selected_choices") or {}).get("interpretation")
    if chosen == "none":
        return False  # the person said "No, that is not what I meant": nothing runs
    errors = list(getattr(state, "errors", []) or [])
    refs = [e.message_reference or "" for e in errors]
    if any(":restricted_field" in r or r.endswith("cohort_too_small") or r.endswith("purpose_not_authorized") for r in refs):
        return False
    return any(e.code in _COVERAGE_CODES for e in errors) or any(":ratio_unsupported" in r for r in refs)


def build_prompt(question: str, data: TenantData, *, previous: Mapping[str, Any] | None = None) -> str:
    """The prompt: the tables and columns (names and types), the certified definitions and vocabulary, and the question. No row and no
    profiled value; a certified filter's own literal values (part of the contract) are included. `previous` is the refused attempt a
    correction starts from."""
    lines = [
        "Write one DuckDB SQL SELECT statement that answers the question below, using only these tables and columns.",
        "Rules: one statement; no SELECT *; name each output column; aggregate when the question asks for a total, average or count;",
        "add ORDER BY for rankings and LIMIT 100 unless the question asks for all rows. Do not guess at values that may not exist.",
        "Join tables only with JOIN ... ON a certified join listed below (no CROSS JOIN, no comma-separated tables). Before summing or",
        "averaging a table's column, aggregate any table that has many rows per row of it in a WITH step, then join the result.",
        "Use each certified join's type: for a LEFT join, start FROM its first table and LEFT JOIN the second, so rows with no match stay",
        "(grouped by the second table's columns, they form an empty group), unless the question asks for every row of the second table.",
        'A request to change data (delete, update, insert, drop) or to return every column of raw rows gets {"cannot_answer": true, "reason": "..."}.',
        'If the tables cannot answer the question, reply {"cannot_answer": true, "reason": "..."}.',
        'Otherwise reply {"sql": "...", "reading": "one plain sentence saying what the query computes"}.',
        "",
        "Tables:",
    ]
    for table, columns in sorted(data.tables.items()):
        shown = [f"{c.name} {c.type}" for c in columns if c.name.lower() not in data.restricted_columns]
        lines.append(f"- {table}({', '.join(shown)})")
    if data.definitions:
        lines += ["", "Certified definitions. When the question uses a metric or a named filter (or its words, such as 'sales lines' for "
                  "sales_lines), apply its condition exactly; the always_where of a metric applies whenever that metric is asked for. A term "
                  "(such as 'sold') applies its condition whenever the question uses that word, except where it names a certified metric, "
                  "whose own always_where is used instead:",
                  data.definitions]
    if data.vocabulary:
        lines += ["", "Business definitions (certified; use them as hints for meaning, not as SQL):", data.vocabulary]
    if data.note:
        lines += ["", data.note]
    if previous is not None:
        # Before the request, so the request stays the last line; the SQL is a JSON string, so it cannot add lines of its own.
        lines += ["", f"Your previous query was refused: {str(previous['reason'])[:1_000]}. Write a corrected query.",
                  f"Previous query: {json.dumps(previous['sql'])}"]
    lines += ["", f"Request: {json.dumps(question)}"]
    return "\n".join(lines)


def check_columns(sql: str, restricted: frozenset[str]) -> None:
    """Reject `SELECT *` and any column the certified contracts mark restricted or confidential. The gateway checks the rest."""
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except SqlglotError as exc:
        raise QueryRejected("query could not be parsed") from exc
    for star in tree.find_all(exp.Star):
        if not isinstance(star.parent, exp.Count):  # COUNT(*) is fine; a * projection would return restricted columns too
            raise QueryRejected("SELECT * is not allowed; name the columns")
    for column in tree.find_all(exp.Column):
        if column.name.lower() in restricted:
            raise QueryRejected(f"column is restricted: {column.name.lower()}")


def _one_read_query(sql: str, tables: Mapping[str, Any]) -> bool:
    """True when the text is one SELECT that reads only these tables and writes nothing (the gateway's own validator, with every function
    let through). A text that does not parse (what "fix my query" is for) counts only if it starts like a query and holds no second
    statement and no writing word outside quotes and comments."""
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except SqlglotError:
        bare = _QUOTED_OR_COMMENT.sub(" ", sql)
        return bool(re.match(r"[\s(]*(select|with)\b", bare, re.IGNORECASE)) and ";" not in bare and not _WRITE_WORDS.search(bare)
    functions = {name for tree in statements if tree is not None for name in _function_names(tree)}
    try:
        validate_read_only_sql(sql, dialect="duckdb", allowed_tables=tables, allowed_functions=functions)
    except QueryRejected:
        return False
    return True


def _function_names(tree: exp.Expression) -> set[str]:
    """Lower-case names of the functions a parsed query calls, spelled as the validator spells them."""
    return {(f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower() for f in tree.find_all(exp.Func)}


def _calls_denied_function(sql: str) -> bool:
    try:
        names = {name for tree in sqlglot.parse(sql, read="duckdb") if tree is not None for name in _function_names(tree)}
    except SqlglotError:
        names = {n.lower() for n in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", _QUOTED_OR_COMMENT.sub(" ", sql))}
    return any(fnmatch.fnmatchcase(name, pattern) for name in names for pattern in _DENIED_FUNCTIONS)


def security_refusal(sql: str, data: TenantData) -> str | None:
    """Why a refusal of this query is final, or None. It reads the query itself, not the message of whichever check stopped it first."""
    if any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", sql, re.IGNORECASE) for name in data.restricted_columns):
        return "restricted column"
    if _calls_denied_function(sql):
        return "denied function"
    if not _one_read_query(sql, data.tables):
        return "not a read of the allowed tables"
    return None


def _retryable(error: ExecutionError, sql: str, data: TenantData) -> bool:
    """True only for a mistake the model can fix: never after a limit (time, cost, cancel), a wiring fault or a security refusal."""
    if isinstance(error, _NEVER_RETRIED) or security_refusal(sql, data) is not None:
        return False
    if isinstance(error, QueryRejected):
        return True
    engine = re.fullmatch(r"query failed: (\w+)", str(error))
    return engine is not None and engine.group(1) in _FIXABLE_ENGINE_ERRORS


class StandardAnswerService:
    def __init__(
        self,
        client_for: Callable[[str], StructuredClient],
        data_for: Callable[[str], TenantData | None],
        *,
        certified_only_tenants: frozenset[str] = frozenset(),
        limits: ExecutionLimits | None = None,
        model_version: str | None = None,
        usage: UsageLimiter | None = None,
        fix_query_tenants: frozenset[str] = frozenset(),
        audit: Any = None,
    ) -> None:
        self.client_for, self.data_for = client_for, data_for
        self.fix_query_tenants = fix_query_tenants  # tenants with fix-my-query on ("*" for all); empty, the default, is off everywhere
        self.audit = audit  # an AuditChain (the pilot requires the durable SqlAuditChain); None records nothing (tests, the local eval)
        self.usage = usage  # rate and spend limits (pilot bar); every model call is charged to the tenant, fix-my-query counts as a question
        self.certified_only_tenants = certified_only_tenants
        self.limits = limits or ExecutionLimits(max_rows=MAX_ROWS)
        self.model_version = model_version
        self._records: dict[tuple[str, str], StandardRecord] = {}
        self._lock = threading.Lock()

    def certified_only(self, tenant_id: str) -> bool:
        return tenant_id in self.certified_only_tenants or "*" in self.certified_only_tenants

    def fix_query_on(self, tenant_id: str) -> bool:
        return tenant_id in self.fix_query_tenants or "*" in self.fix_query_tenants

    def _audited(self, event_id: str, kind: str, tenant_id: str, actor: str, record: StandardRecord, **extra: Any) -> StandardRecord:
        """Write the record's audit event; if it cannot be written, the record shown is a failure with no SQL and no result."""
        if self.audit is None:
            return record
        payload = {
            "status": record.status, "reason": record.reason, "reading": record.reading,
            "attempts": [{"sql": a.get("sql"), "outcome": a.get("outcome"), "reason": a.get("reason")} for a in record.attempts],
            "model_version": record.model_version, "prompt_version": record.prompt_version,
            "rows": len(record.result.rows) if record.result is not None else 0, **extra,
        }
        try:
            self.audit.append(event_id, kind, tenant_id, actor or "unknown", payload)
        except Exception:  # noqa: BLE001 - no audit event, no answer
            return StandardRecord("failed", AUDIT_UNAVAILABLE, model_version=record.model_version, question=record.question, asker=record.asker)
        return record

    def lookup(self, tenant_id: str, run_id: str) -> StandardRecord | None:
        return self._records.get((tenant_id, run_id))

    def records(self) -> list[tuple[tuple[str, str], StandardRecord]]:
        """Every standard answer made in this process, keyed by (tenant, run): for the "worth certifying" list (S3)."""
        with self._lock:
            return list(self._records.items())

    def answer(self, state: Any) -> StandardRecord | None:
        """The standard answer for a refused run, made once per run. None when the run does not qualify or the tenant is certified-only."""
        key = (state.tenant_id, state.run_id)
        with self._lock:
            if key in self._records:
                return self._records[key]
            if self.certified_only(state.tenant_id) or not eligible(state):
                return None
            data = self.data_for(state.tenant_id)
            if data is None or (data.purposes and getattr(state, "purpose", None) not in data.purposes):
                return None
            record = self._make(state, data)
            record = dataclasses.replace(record, question=(state.request_text or "").strip(), asker=(state.request_id or "").split(":", 1)[0])
            record = self._audited(f"standard-answer:{state.tenant_id}:{state.run_id}", AUDIT_ANSWER, state.tenant_id, record.asker, record,
                                   run_id=state.run_id)
            self._records[key] = record
            return record

    def fix_query(self, tenant_id: str, question: str, sql: str, *, person: str = "") -> StandardRecord | None:
        """Run a person's own query, or have the model correct it. None when standard answers or fix-my-query are off for the tenant. The first attempt in
        the record is the person's query; the record is returned, not kept. Raises `UsageLimitExceeded` when the person or tenant is over
        a limit (`person` is the requester's tag)."""
        data = None if self.certified_only(tenant_id) or not self.fix_query_on(tenant_id) else self.data_for(tenant_id)
        if data is None:
            return None
        if self.usage is not None:
            self.usage.admit_question(tenant_id, person)
        record = self._fix_query(tenant_id, question, sql, data)
        return self._audited(f"fix-query:{uuid4().hex}", AUDIT_FIX_QUERY, tenant_id, person, record)

    def _fix_query(self, tenant_id: str, question: str, sql: str, data: TenantData) -> StandardRecord:
        versions = {"model_version": self.model_version}
        fault = _wiring_fault(data)
        if fault:
            return StandardRecord("failed", fault, **versions)
        sql = sql.strip().rstrip(";").strip()
        if not _one_read_query(sql, data.tables):
            return StandardRecord("rejected", _NOT_A_QUERY, sql=sql, attempts=({"sql": sql, "outcome": "rejected", "reason": _NOT_A_QUERY},), **versions)
        try:
            result = self._run(sql, data)
        except ExecutionError as exc:
            status, reason = _refusal(exc)
            attempts = [{"sql": sql, "outcome": status, "reason": reason}]
            if not _retryable(exc, sql, data):
                return StandardRecord(status, reason, sql=sql, attempts=tuple(attempts), **versions)
            if (reason := refused_request(question)) is not None:  # the person's own query ran no further; the model is not asked about a refused request
                return StandardRecord("rejected", reason, sql=sql, attempts=tuple(attempts), **versions)
            return self._write_and_run(f"fix-query:{uuid4().hex}", question.strip(), data, attempts, tenant_id=tenant_id)
        return StandardRecord("answered", sql=sql, result=result, attempts=({"sql": sql, "outcome": "answered", "reason": ""},), **versions)

    def _make(self, state: Any, data: TenantData) -> StandardRecord:
        question = (state.request_text or "").strip()
        versions = {"model_version": self.model_version}
        fault = _wiring_fault(data)
        if fault:
            return StandardRecord("failed", fault, **versions)
        if (reason := refused_request(question)) is not None:
            return StandardRecord("rejected", reason, attempts=(), **versions)  # before any model call
        return self._write_and_run(state.request_id, question, data, [], tenant_id=getattr(state, "tenant_id", ""))

    def _run(self, sql: str, data: TenantData) -> ExecutionResult:
        """Every check a query passes before and while it runs. The model's queries and a person's own query go through this one place."""
        check_columns(sql, data.restricted_columns)
        dialect = getattr(data.gateway, "dialect", "duckdb")
        check_joins(sql, data.tables, data.joins, self_join_keys=data.self_join_keys, dialect=dialect)
        check_named_keys(sql, data.tables, data.named_keys, dialect=dialect)
        check_values(sql, data.known_values, dialect=dialect)
        return data.gateway.execute(_Plan(data.gateway.dialect, sql), limits=self.limits)

    def _write_and_run(self, request_id: str, question: str, data: TenantData, attempts: list[dict], *, tenant_id: str = "") -> StandardRecord:
        """Ask the model for a query and run it; after a refusal that can be fixed, ask again with the reason. `attempts` holds what was
        tried before (a person's own refused query), and a correction starts from its last entry. Each model call is charged to
        `tenant_id`'s spend cap first; over the cap, no call is made and the record says why in plain words."""
        versions = {"model_version": self.model_version}
        while True:
            previous = attempts[-1] if attempts else None
            try:
                client = metered(self.client_for(request_id), self.usage, tenant_id)
                reply = client.complete_json(prompt=build_prompt(question, data, previous=previous), schema=REPLY_SCHEMA, max_tokens=1_200)
            except UsageLimitExceeded as exc:
                return StandardRecord("failed", exc.message, attempts=tuple(attempts), **versions)
            except Exception:  # noqa: BLE001 - a model failure leaves the certified refusal as the answer
                return StandardRecord("failed", "the model did not reply", attempts=tuple(attempts), **versions)
            if not isinstance(reply, dict) or reply.get("cannot_answer") or not isinstance(reply.get("sql"), str):
                reason = (str(reply.get("reason") or "")[:300] if isinstance(reply, dict) else "") or "the model could not answer from these tables"
                attempts.append({"sql": None, "outcome": "cannot_answer", "reason": reason})
                return StandardRecord("cannot_answer", reason, attempts=tuple(attempts), **versions)
            sql, reading = reply["sql"].strip().rstrip(";").strip(), str(reply.get("reading") or "")[:500] or None
            try:
                result = self._run(sql, data)
            except ExecutionError as exc:
                status, reason = _refusal(exc)
                attempts.append({"sql": sql, "outcome": status, "reason": reason})
                if len(attempts) < MAX_ATTEMPTS and _retryable(exc, sql, data):
                    continue
                return StandardRecord(status, reason, sql=sql, reading=reading, attempts=tuple(attempts), **versions)
            attempts.append({"sql": sql, "outcome": "answered", "reason": ""})
            return StandardRecord("answered", sql=sql, reading=reading, result=result, attempts=tuple(attempts), **versions)


def _wiring_fault(data: TenantData) -> str | None:
    """Why this tenant's wiring must run nothing, or None."""
    if not data.restricted_columns <= getattr(data.gateway, "hidden_columns", frozenset()):
        # Fail closed: the name check is a courtesy, the gateway must not have the restricted columns at all (S2 found DuckDB
        # spellings that name no column: a whole-row struct, `#8`, a column alias list, `USING`). A wiring that forgets this runs nothing.
        return "restricted columns are not hidden at the gateway"
    if not getattr(data.gateway, "isolated", False):
        # Fail closed: model-written SQL runs only where the engine can read no file directly (N1, 2026-12-08 review), not over views of the
        # files, where one validator gap read a hidden column straight from the file.
        return "the gateway is not isolated from the data files"
    return None


def _refusal(error: ExecutionError) -> tuple[str, str]:
    """(status, reason) for a query that was refused or did not run. An engine error is named by its type only: its text can quote data."""
    if isinstance(error, QueryRejected):
        return "rejected", f"the safety check rejected the query: {error}"
    detail = re.fullmatch(r"query failed: (\w+)", str(error))
    return "failed", f"the query did not run: {type(error).__name__}" + (f" ({detail.group(1)})" if detail else "")


def describe_parquet(sources: Mapping[str, Any]) -> dict[str, tuple[Column, ...]]:
    """Column names and types of local Parquet or CSV sources (metadata only), for a reference stack's `TenantData`."""
    import duckdb

    readers = {".parquet": "read_parquet", ".csv": "read_csv_auto"}
    tables: dict[str, tuple[Column, ...]] = {}
    with duckdb.connect(":memory:") as connection:
        for table, path in sources.items():
            text = str(path)
            reader = readers[text[text.rfind("."):].lower()]
            rows = connection.execute(f"DESCRIBE SELECT * FROM {reader}('{text.replace(chr(39), chr(39) * 2)}')").fetchall()
            tables[table] = tuple(Column(str(r[0]), str(r[1])) for r in rows)
    return tables


def restricted_columns(contracts: Any) -> frozenset[str]:
    """Physical names of fields that any given certified contract classifies as restricted or confidential."""
    names: set[str] = set()
    for document in contracts:
        for f in document.contract.fields:
            if f.classification in {"restricted", "confidential"}:
                names.add(f.physical_name.lower())
    return frozenset(names)
