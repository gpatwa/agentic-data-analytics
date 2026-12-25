"""Verify and certify a standard answer (stage S3 of `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`, built on the owner's "Yes, build S3", 2026-12-07).

A standard answer is a model-written query, labelled not certified. A person with the certifier role can turn one into a certified definition:

1. **Translate.** The answer's SQL is read (never run as a definition) into a contract draft: one metric (aggregation, measure, the filters that define
   it), the groupings, and any field the contract does not have yet. Contracts hold no SQL (ADR-ADS-001), and neither does the draft: only a digest of
   the SQL is kept, as provenance. What the draft cannot express (joins, subqueries, rounding, `>=` on a non-time column, more than one measure, a
   restricted column) is refused with the reason, and the answer stays a standard answer.
2. **Verify.** Three checks, all must pass: the same SQL gives the same rows again; the deterministic compiler, compiling the draft, returns
   **exactly** the verified rows; and for an additive measure over groups, the groups add up to the ungrouped total the compiler computes.
3. **Certify.** Only a human in the certifier group, never an agent, and never the person who asked unless the workspace has one person. The
   certifier names the metric and approves the very draft they were shown (its fingerprint). The draft becomes a new certified contract version
   with their id, the date and the answer it came from; the previous version stays as it was. From then on the certified path can answer it.

What this is not: the release threshold, the security review of model-written SQL, or a way to certify anything an answer did not verify.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from app.compiler.restricted_keys import suppress_small_groups
from app.execution.gateway import ExecutionError, ExecutionLimits
from app.security import caller_kind
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.security import AnalyticsIdentity
from packages.platform_contracts.semantic import SemanticRegistryDocument

CERTIFIER_GROUP = "analytics-certifiers"
GRANULARITIES = {"day", "week", "month", "quarter", "year"}
AGGREGATIONS = {exp.Sum: "sum", exp.Avg: "average", exp.Min: "min", exp.Max: "max"}
OPERATORS = {exp.EQ: "equals", exp.NEQ: "not_equals", exp.GT: "greater_than", exp.LT: "less_than"}
TIME_BOUNDS = (exp.GTE, exp.GT, exp.LT, exp.LTE)
METRIC_ID = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
MAX_ROWS = 1_000


class CertifyError(Exception):
    """A refusal with a stable code; `status` is the HTTP status the API answers with."""

    def __init__(self, status: int, code: str, detail: str = "") -> None:
        self.status, self.code, self.detail = status, code, detail
        super().__init__(code)


# ------------------------------------------------------------------------------------------------------------------------- reading the SQL

@dataclass
class Translation:
    """What an answer's SQL says, in contract terms. `problems` non-empty: it cannot become a certified definition as it stands."""

    problems: list[str] = field(default_factory=list)
    aggregation: str | None = None
    measure: str | None = None  # column name; None for COUNT(*)
    filters: list[tuple[str, str, Any]] = field(default_factory=list)  # (column, operator, value or list)
    time_column: str | None = None
    time_start: datetime | None = None
    time_end: datetime | None = None
    inclusive_end: bool = False
    groups: list[tuple[str, str | None]] = field(default_factory=list)  # (column, granularity)
    select: list[tuple[str, int]] = field(default_factory=list)  # output column order: ("dimension", i) or ("metric", 0)
    sort: list[tuple[str, int, str]] = field(default_factory=list)  # (kind, index, direction)
    limit: int | None = None


def _literal(node: exp.Expression) -> tuple[bool, Any]:
    """(True, value) for a literal the contract can hold; (False, None) otherwise."""
    if isinstance(node, exp.Paren):
        return _literal(node.this)
    if isinstance(node, exp.Boolean):
        return True, bool(node.this)
    if isinstance(node, exp.Neg):
        ok, value = _literal(node.this)
        return (ok and isinstance(value, (int, Decimal)) and not isinstance(value, bool)), (-value if ok and not isinstance(value, bool) else None)
    if isinstance(node, exp.Literal):
        if node.is_string:
            return True, node.this
        try:
            return True, int(node.this)
        except ValueError:
            try:
                return True, Decimal(node.this)
            except InvalidOperation:
                return False, None
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal) and node.this.is_string and node.to.is_type(*exp.DataType.TEMPORAL_TYPES):
        try:
            return True, datetime.fromisoformat(node.this.this)
        except ValueError:
            return False, None
    return False, None


def _column(node: exp.Expression) -> str | None:
    while isinstance(node, exp.Paren):
        node = node.this
    return node.name.lower() if isinstance(node, exp.Column) else None


def _conjuncts(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def translate(sql: str, *, table: str, columns: Mapping[str, str], restricted: frozenset[str] = frozenset()) -> Translation:
    """Read one standard answer's SQL into contract terms. `columns`: the table's column names (lower case) and DuckDB types."""
    t = Translation()
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except SqlglotError:
        return Translation(problems=["the query could not be read"])
    if not isinstance(tree, exp.Select):
        return Translation(problems=["only a single SELECT can become a definition"])
    for key, why in (("joins", "a join"), ("with", "a WITH clause"), ("having", "HAVING"), ("distinct", "SELECT DISTINCT"), ("qualify", "QUALIFY")):
        if tree.args.get(key):
            t.problems.append(f"{why} cannot become a certified definition yet")
    if any(isinstance(n, (exp.Subquery, exp.Window)) for n in tree.walk()) or len(list(tree.find_all(exp.Select))) > 1:
        t.problems.append("a subquery or window cannot become a certified definition yet")
    source = tree.args.get("from_") or tree.args.get("from")
    if source is None or not isinstance(source.this, exp.Table) or source.this.name.lower() != table.lower():
        t.problems.append(f"the query must read the table {table} only")
    used = {c.name.lower() for c in tree.find_all(exp.Column)}
    bad = sorted(used & restricted)
    if bad:
        t.problems.append(f"a restricted column cannot be part of a certified definition: {', '.join(bad)}")

    aliases: dict[str, tuple[str, int]] = {}
    items: list[exp.Expression] = []
    for item in tree.expressions:
        inner = item.this if isinstance(item, exp.Alias) else item
        items.append(inner)
        if isinstance(inner, exp.Round):
            t.problems.append("the answer is rounded; a certified number carries full precision, so the rows would not match (ask without rounding)")
            continue
        aggregate = next((name for kind, name in AGGREGATIONS.items() if isinstance(inner, kind)), None)
        if isinstance(inner, exp.Count):
            arg = inner.this
            if isinstance(arg, exp.Star):
                aggregate = "count"
            elif isinstance(arg, exp.Distinct) and len(arg.expressions) == 1 and _column(arg.expressions[0]):
                aggregate, t.measure = "count_distinct", _column(arg.expressions[0])
            else:
                t.problems.append("COUNT of a column counts non-empty values; only COUNT(*) and COUNT(DISTINCT column) have a certified meaning")
                continue
        if aggregate:
            if t.aggregation:
                t.problems.append("one measure per certified definition: the query computes more than one")
                continue
            if aggregate not in ("count", "count_distinct"):
                t.measure = _column(inner.this)
                if t.measure is None:
                    t.problems.append(f"{aggregate} must be of a plain column")
                    continue
            t.aggregation = aggregate
            ref = ("metric", 0)
        elif isinstance(inner, (exp.TimestampTrunc, exp.DateTrunc)) and _column(inner.this):
            unit = (inner.args.get("unit").name if inner.args.get("unit") is not None else "").strip("'").lower()
            if unit not in GRANULARITIES:
                t.problems.append(f"time grain {unit or '?'} has no certified meaning")
                continue
            t.groups.append((_column(inner.this) or "", unit))
            ref = ("dimension", len(t.groups) - 1)
        elif _column(inner):
            t.groups.append((_column(inner) or "", None))
            ref = ("dimension", len(t.groups) - 1)
        else:
            t.problems.append(f"the output {inner.sql(dialect='duckdb')[:60]} is neither a column, a time grain nor one aggregate")
            continue
        t.select.append(ref)
        if isinstance(item, exp.Alias):
            aliases[item.alias.lower()] = ref
        if isinstance(inner, exp.Column):
            aliases.setdefault(inner.name.lower(), ref)
    if not t.aggregation and not t.problems:
        t.problems.append("the query has no measure (an aggregate) to certify")

    def ref_of(node: exp.Expression) -> tuple[str, int] | None:
        if isinstance(node, exp.Literal) and not node.is_string and node.this.isdigit() and 1 <= int(node.this) <= len(t.select):
            return t.select[int(node.this) - 1] if len(t.select) == len(items) else None
        if isinstance(node, exp.Column) and node.name.lower() in aliases:
            return aliases[node.name.lower()]
        text = node.sql(dialect="duckdb")
        for index, inner in enumerate(items):
            if inner.sql(dialect="duckdb") == text and index < len(t.select):
                return t.select[index]
        return None

    group = tree.args.get("group")
    grouped = {ref_of(g) for g in (group.expressions if group else [])}
    if None in grouped or grouped != {("dimension", i) for i in range(len(t.groups))}:
        t.problems.append("every output column except the measure must be grouped, and nothing else")

    for predicate in _conjuncts((tree.args.get("where") or exp.Where()).this):
        negated = isinstance(predicate, exp.Not)
        core = predicate.this if negated else predicate
        while isinstance(core, exp.Paren):
            core = core.this
        if _column(core) and columns.get(_column(core) or "", "").upper() == "BOOLEAN":
            t.filters.append((_column(core) or "", "equals", not negated))
            continue
        if isinstance(core, exp.In) and _column(core.this) and not core.args.get("query"):
            values = [_literal(v) for v in core.expressions]
            if all(ok for ok, _ in values):
                t.filters.append((_column(core.this) or "", "not_in" if negated else "in", [v for _, v in values]))
                continue
        if not negated and isinstance(core, (exp.EQ, exp.NEQ, exp.GT, exp.LT, exp.GTE, exp.LTE)):
            column, (ok, value) = _column(core.this), _literal(core.expression)
            flipped = {exp.GT: exp.LT, exp.LT: exp.GT, exp.GTE: exp.LTE, exp.LTE: exp.GTE}
            kind = type(core)
            if not (column and ok):
                column, (ok, value), kind = _column(core.expression), _literal(core.this), flipped.get(type(core), type(core))
            if column and ok:
                temporal = columns.get(column, "").upper().startswith(("TIMESTAMP", "DATE"))
                if temporal and kind in TIME_BOUNDS:
                    if t.time_column not in (None, column):
                        t.problems.append("a period on two time columns cannot become one definition")
                    t.time_column = column
                    if kind is exp.GTE:
                        t.time_start = value if t.time_start is None else max(t.time_start, value)
                    elif kind in (exp.LT, exp.LTE):
                        t.time_end, t.inclusive_end = value, kind is exp.LTE
                    else:
                        t.problems.append("a period must start with >= (on or after a moment)")
                    continue
                if kind in OPERATORS:
                    t.filters.append((column, OPERATORS[kind], value))
                    continue
                t.problems.append(f"{'>=' if kind is exp.GTE else '<='} on {column} cannot be a certified filter (certified filters have =, <>, >, <, IN and NOT IN)")
                continue
        t.problems.append(f"the condition {predicate.sql(dialect='duckdb')[:80]} cannot be a certified filter")

    for ordered in (tree.args.get("order").expressions if tree.args.get("order") else []):
        ref = ref_of(ordered.this)
        if ref is None:
            t.problems.append("ORDER BY must name an output column")
            continue
        t.sort.append((ref[0], ref[1], "desc" if ordered.args.get("desc") else "asc"))
    limit = tree.args.get("limit")
    if limit is not None:
        ok, value = _literal(limit.expression)
        if not ok or not isinstance(value, int) or not 1 <= value <= MAX_ROWS:
            t.problems.append(f"LIMIT must be a number from 1 to {MAX_ROWS}")
        else:
            t.limit = value
    return t


# ------------------------------------------------------------------------------------------------------------------------- the draft

DATA_TYPES = (("BOOLEAN", "boolean"), ("TIMESTAMP", "timestamp"), ("DATE", "date"), ("DECIMAL", "decimal"), ("DOUBLE", "decimal"), ("FLOAT", "decimal"),
              ("REAL", "decimal"), ("HUGEINT", "integer"), ("BIGINT", "integer"), ("INTEGER", "integer"), ("SMALLINT", "integer"), ("TINYINT", "integer"))


def _data_type(duck: str) -> str:
    upper = duck.upper()
    return next((kind for prefix, kind in DATA_TYPES if upper.startswith(prefix)), "string")


def _plain(value: Any) -> Any:
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


@dataclass(frozen=True)
class Names:
    metric_id: str
    display_name: str
    description: str = ""
    unit: dict[str, Any] | None = None
    synonyms: tuple[str, ...] = ()  # certified words people use for it; the contract's validator refuses one that overlaps another name


@dataclass
class Draft:
    document: dict[str, Any]  # the new contract version, lifecycle "draft"
    intent: AnalyticalIntent
    total_intent: AnalyticalIntent | None  # the same metric with no grouping, for the totals check
    added: dict[str, list[str]]  # what is new: fields, filters, dimensions, metric


def build_draft(base: SemanticRegistryDocument, t: Translation, table: str, columns: Mapping[str, str], names: Names, *, version: str, run_id: str) -> Draft:
    """The current certified contract plus what the answer defines, as a new version in lifecycle `draft`."""
    raw = base.model_dump(mode="json")
    c = raw["contract"]
    dataset = next((d for d in c["datasets"] if d["physical_name"].lower() == table.lower()), None)
    if dataset is None:
        raise CertifyError(409, "no_dataset", "the contract has no dataset for this table")
    if not METRIC_ID.match(names.metric_id):
        raise CertifyError(422, "bad_metric_id", "a metric id is lower case letters, digits and underscores, starting with a letter")
    taken = {x["id"] for kind in ("datasets", "fields", "entities", "dimensions", "metrics", "filters", "policies") for x in c[kind]}
    if names.metric_id in taken:
        raise CertifyError(409, "metric_id_taken", f"{names.metric_id} is already used in the contract")
    owners = [c["owners"][0]["id"]]
    added: dict[str, list[str]] = {"fields": [], "filters": [], "dimensions": [], "metric": [names.metric_id]}

    def field_id(column: str) -> str:
        for f in c["fields"]:
            if f["dataset_id"] == dataset["id"] and f["physical_name"].lower() == column:
                return f["id"]
        new_id = f"{dataset['id']}.{column}"
        c["fields"].append({"id": new_id, "dataset_id": dataset["id"], "physical_name": column, "data_type": _data_type(columns.get(column, "VARCHAR")), "classification": "internal"})
        added["fields"].append(new_id)
        return new_id

    def dimension_id(column: str, temporal: bool) -> str:
        fid = field_id(column)
        for d in c["dimensions"]:
            if d["field_id"] == fid and (d["dimension_type"] == "temporal") == temporal:
                return d["id"]
        new_id = column if column not in taken else f"{column}_{names.metric_id}"
        kind = "temporal" if temporal else ("numeric" if _data_type(columns.get(column, "")) in ("integer", "decimal") else "categorical")
        entity = next((e["id"] for e in c["entities"] if e["dataset_id"] == dataset["id"]), None)
        c["dimensions"].append({"id": new_id, "display_name": column.replace("_", " ").capitalize(), "dataset_id": dataset["id"], "field_id": fid, "entity_id": entity,
                                "dimension_type": kind, "owner_ids": owners})
        taken.add(new_id)
        added["dimensions"].append(new_id)
        return new_id

    filter_ids = []
    for column, operator, value in t.filters:
        fid, literal = field_id(column), _plain(value)
        same = next((f["id"] for f in c["filters"] if f["field_id"] == fid and f["operator"] == operator and f["value_source"] == "literal"
                     and (sorted(map(str, f["literal_value"])) == sorted(map(str, literal)) if isinstance(literal, list) else f["literal_value"] == literal)), None)
        if same is None:
            same = f"{names.metric_id}_where_{len(added['filters']) + 1}"
            c["filters"].append({"id": same, "dataset_id": dataset["id"], "field_id": fid, "operator": operator, "value_source": "literal", "literal_value": literal})
            taken.add(same)
            added["filters"].append(same)
        filter_ids.append(same)
    grain = next((m["grain"] for m in c["metrics"] if m["dataset_id"] == dataset["id"]), None) or {"kind": "row", "key_field_ids": [c["fields"][0]["id"]]}
    metric: dict[str, Any] = {"id": names.metric_id, "display_name": names.display_name, "dataset_id": dataset["id"], "aggregation": t.aggregation,
                              "measure_field_id": field_id(t.measure) if t.measure else None, "grain": grain, "required_filter_ids": sorted(set(filter_ids)),
                              "certification": "certified", "owner_ids": owners}
    if names.unit:
        metric["unit"] = names.unit
    if names.synonyms:
        metric["synonyms"] = list(names.synonyms)
    c["metrics"].append(metric)
    purposes = sorted({p for pol in c["policies"] for p in pol["allowed_purposes"]}) or ["analytics"]
    c["policies"].append({"id": f"policy_{names.metric_id}", "target_ids": [names.metric_id], "classification": "internal", "allowed_purposes": purposes,
                          "required_filter_ids": metric["required_filter_ids"], "owner_ids": owners})
    groups = [{"dimension_id": dimension_id(col, grain_ is not None), **({"time_granularity": grain_} if grain_ else {})} for col, grain_ in t.groups]
    time_range = None
    if t.time_column:
        time_range = {"dimension_id": dimension_id(t.time_column, True), "start": t.time_start, "end": t.time_end, "inclusive_end": t.inclusive_end}
    c["version"] = version
    c["metadata"] = {**c.get("metadata", {}), "draft_from_answer": {"run_id": run_id, "metric_id": names.metric_id}}
    raw["lifecycle"] = "draft"
    document = SemanticRegistryDocument.model_validate(raw).model_dump(mode="json")  # the contract's own validator checks every reference
    sort = [{"target_kind": kind, "target_id": names.metric_id if kind == "metric" else groups[i]["dimension_id"], "direction": d} for kind, i, d in t.sort]
    shape = {"query_id": f"certify-{run_id}"[:255], "tenant_id": c["tenant_id"], "dataset_id": dataset["id"],
             "semantic_contract": {"contract_id": c["id"], "contract_version": version}, "metrics": [{"metric_id": names.metric_id}]}
    intent = AnalyticalIntent.model_validate({**shape, "group_by": groups, "time_range": time_range, "sort": sort, "limit": t.limit or MAX_ROWS})
    total = AnalyticalIntent.model_validate({**shape, "time_range": time_range, "limit": 1}) if groups else None
    return Draft(document, intent, total, added)


# ------------------------------------------------------------------------------------------------------------------------- comparing rows

def _canon(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).normalize()
    if isinstance(value, datetime):
        return value.date().isoformat() if (value.hour, value.minute, value.second, value.microsecond) == (0, 0, 0, 0) else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def same_rows(a: tuple, b: tuple, *, ordered: bool) -> bool:
    left = [tuple(_canon(v) for v in row) for row in a]
    right = [tuple(_canon(v) for v in row) for row in b]
    return left == right if ordered else sorted(left, key=repr) == sorted(right, key=repr)


@dataclass(frozen=True)
class _Plan:
    dialect: str
    sql: str
    parameters: Mapping[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------------------------------- the service

class CertifyService:
    """`worth_certifying`, `preview` and `certify` over one runtime's standard answers. `install` makes a certified document live (it writes the registry
    file and swaps the runtime's contracts, context and vocabulary); `certified_gateway` runs compiled queries; `adapter` is the deterministic compiler."""

    def __init__(self, standard: Any, *, current: Callable[[str], SemanticRegistryDocument], certified_gateway: Callable[[str], Any], adapter: Any,
                 install: Callable[[SemanticRegistryDocument], None], single_person_tenants: frozenset[str] = frozenset(),
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.standard, self.current, self.certified_gateway, self.adapter, self.install = standard, current, certified_gateway, adapter, install
        self.single_person_tenants, self.clock = single_person_tenants, clock
        self._lock = threading.Lock()

    # who may do this
    def _certifier(self, identity: AnalyticsIdentity) -> None:
        if caller_kind(identity) != "human":
            raise CertifyError(403, "human_required", "agents and delegated callers cannot certify")
        if CERTIFIER_GROUP not in identity.groups:
            raise CertifyError(403, "certifier_role_required", f"certifying needs membership of {CERTIFIER_GROUP}")

    def _record(self, identity: AnalyticsIdentity, run_id: str) -> Any:
        record = self.standard.lookup(identity.tenant_id, run_id)
        if record is None or record.status != "answered" or record.result is None:
            raise CertifyError(404, "no_standard_answer", "this run has no standard answer to certify")
        return record

    def _not_own(self, identity: AnalyticsIdentity, record: Any) -> None:
        from app.runtime.analyze_service import _tag

        if record.asker == _tag(identity) and identity.tenant_id not in self.single_person_tenants:
            raise CertifyError(403, "own_answer", "the person who asked cannot certify their own answer (unless the workspace has one person)")

    def worth_certifying(self, identity: AnalyticsIdentity) -> list[dict[str, Any]]:
        """Standard answers in this tenant, grouped by query, most asked first: the candidates a certifier might look at. Reads only."""
        self._certifier(identity)
        groups: dict[str, dict[str, Any]] = {}
        for (tenant, run_id), record in self.standard.records():
            if tenant != identity.tenant_id or record.status != "answered" or not record.sql:
                continue
            try:
                key = sqlglot.parse_one(record.sql, read="duckdb").sql(dialect="duckdb", normalize=True)
            except SqlglotError:
                key = record.sql
            g = groups.setdefault(key, {"sql": record.sql, "question": record.question, "reading": record.reading, "answers": 0, "askers": set(), "run_ids": []})
            g["answers"] += 1
            g["askers"].add(record.asker)
            g["run_ids"].append(run_id)
        data = self.standard.data_for(identity.tenant_id)
        out = []
        for g in sorted(groups.values(), key=lambda g: (-len(g["askers"]), -g["answers"], g["question"] or "")):
            problems = self._translate(data, g["sql"]).problems if data is not None else ["no tables"]
            out.append({"question": g["question"], "reading": g["reading"], "answers": g["answers"], "people": len(g["askers"]), "latest_run_id": g["run_ids"][-1],
                        "can_become_definition": not problems, "why_not": problems})
        return out

    def _translate(self, data: Any, sql: str) -> Translation:
        (table, cols), = data.tables.items() if len(data.tables) == 1 else ((None, ()),)
        if table is None:
            return Translation(problems=["certifying from an answer supports one table per workspace for now"])
        return translate(sql, table=table, columns={c.name.lower(): c.type for c in cols}, restricted=data.restricted_columns)

    def _next_version(self, base: SemanticRegistryDocument) -> str:
        """Today's date and a counter, after the current version: 2026-12-02 becomes 2026-12-07.1, and 2026-12-07.1 becomes 2026-12-07.2."""
        day, n = self.clock().date().isoformat(), 1
        while (day, n) <= _version_key(base.contract.version):
            n += 1
        return f"{day}.{n}"

    def preview(self, identity: AnalyticsIdentity, run_id: str, names: Names | None = None) -> dict[str, Any]:
        """What certifying would do: the draft, the three checks and a fingerprint of the draft. Writes nothing."""
        self._certifier(identity)
        record = self._record(identity, run_id)
        self._not_own(identity, record)
        result = self._evaluate(identity, run_id, record, names)
        result.pop("_draft", None)
        return result

    def _evaluate(self, identity: AnalyticsIdentity, run_id: str, record: Any, names: Names | None) -> dict[str, Any]:
        data = self.standard.data_for(identity.tenant_id)
        t = self._translate(data, record.sql)
        base = self.current(identity.tenant_id)
        names = names or Names(metric_id=_suggest_id(t, base), display_name=_suggest_name(t))
        shown = {"run_id": run_id, "question": record.question, "reading": record.reading, "sql": record.sql, "columns": list(record.result.columns),
                 "rows": [list(r) for r in record.result.rows[:50]], "row_count": record.result.row_count, "base_version": base.contract.version,
                 "metric_id": names.metric_id, "display_name": names.display_name}
        if t.problems:
            return {**shown, "certifiable": False, "why_not": t.problems, "checks": [], "draft": None, "fingerprint": None}
        (table, cols), = data.tables.items()
        try:
            draft = build_draft(base, t, table, {c.name.lower(): c.type for c in cols}, names, version=self._next_version(base), run_id=run_id)
        except CertifyError:
            raise
        except ValueError as exc:
            return {**shown, "certifiable": False, "why_not": [f"the draft is not a valid contract: {_validation_reason(exc)}"], "checks": [], "draft": None, "fingerprint": None}
        checks = self._checks(identity.tenant_id, record, t, draft)
        fingerprint = hashlib.sha256(json.dumps({"draft": draft.document, "sql": record.sql, "names": dataclasses.asdict(names)}, sort_keys=True, default=str).encode()).hexdigest()
        ok = all(c["passed"] for c in checks)
        return {**shown, "certifiable": ok, "why_not": [c["detail"] for c in checks if not c["passed"]], "checks": checks, "fingerprint": fingerprint,
                "draft": {"version": draft.document["contract"]["version"], "added": draft.added, "metric": next(m for m in draft.document["contract"]["metrics"] if m["id"] == names.metric_id),
                          "filters": [f for f in draft.document["contract"]["filters"] if f["id"] in draft.added["filters"]],
                          "fields": [f for f in draft.document["contract"]["fields"] if f["id"] in draft.added["fields"]],
                          "dimensions": [d for d in draft.document["contract"]["dimensions"] if d["id"] in draft.added["dimensions"]],
                          "intent": draft.intent.model_dump(mode="json")},
                "_draft": draft}

    def _checks(self, tenant: str, record: Any, t: Translation, draft: Draft) -> list[dict[str, Any]]:
        limits = ExecutionLimits(max_rows=MAX_ROWS + 1, max_cost_units=1e12)
        verified = record.result.rows
        ordered = bool(t.sort)
        checks = []
        try:
            again = self.standard.data_for(tenant).gateway.execute(_Plan("duckdb", record.sql), limits=limits).rows
            same = same_rows(again, verified, ordered=ordered)
            checks.append({"check": "same_sql_same_rows", "passed": same, "detail": "the same query gives the same rows" if same else "running the same query again gave different rows"})
        except ExecutionError as exc:
            checks.append({"check": "same_sql_same_rows", "passed": False, "detail": f"the query did not run again: {type(exc).__name__}"})
        gateway = self.certified_gateway(tenant)
        try:
            compiled = self.adapter.compile(draft.intent, SemanticRegistryDocument.model_validate(draft.document).contract)
            # Shown to the certifier in the check's detail, so small groups and the hidden count are dropped as for any answer (WP-G2).
            rows = suppress_small_groups(gateway.execute(_Plan(gateway.dialect, compiled.sql, compiled.parameters), limits=limits)).rows
            dims = len(t.groups)
            reordered = tuple(tuple(row[i] if kind == "dimension" else row[dims] for kind, i in t.select) for row in rows)
            same = same_rows(reordered, verified, ordered=ordered) and len(verified) < MAX_ROWS
            checks.append({"check": "compiler_reproduces_rows", "passed": same, "compiled_sql": compiled.sql,
                           "detail": f"the compiled definition returns exactly the {len(verified)} verified rows" if same else
                           ("the answer was cut at the row limit, so it cannot be compared whole" if len(verified) >= MAX_ROWS else
                            f"the compiled definition returns different rows ({len(reordered)} rows; first {[str(v) for v in (reordered[0] if reordered else ())]})")})
        except Exception as exc:  # noqa: BLE001 - any failure to compile or run means it cannot be certified as it stands
            checks.append({"check": "compiler_reproduces_rows", "passed": False, "detail": f"the compiler could not reproduce it: {str(exc)[:160]}"})
        if draft.total_intent is not None and t.aggregation in ("sum", "count") and (t.limit is None or len(verified) < t.limit):
            try:
                compiled = self.adapter.compile(draft.total_intent, SemanticRegistryDocument.model_validate(draft.document).contract)
                (total,), = gateway.execute(_Plan(gateway.dialect, compiled.sql, compiled.parameters), limits=limits).rows
                position = next(i for i, (kind, _) in enumerate(t.select) if kind == "metric")
                summed = sum((Decimal(str(r[position])) for r in verified if r[position] is not None), Decimal(0))
                ok = total is not None and Decimal(str(total)) == summed
                checks.append({"check": "groups_add_up", "passed": ok, "detail": f"the groups add up to the total {total}" if ok else f"the groups add up to {summed}, the total is {total}"})
            except Exception as exc:  # noqa: BLE001
                checks.append({"check": "groups_add_up", "passed": False, "detail": f"the total could not be computed: {str(exc)[:160]}"})
        else:
            checks.append({"check": "groups_add_up", "passed": True, "detail": "not applicable: no grouping, a measure that does not add, or rows cut by a LIMIT"})
        return checks

    def certify(self, identity: AnalyticsIdentity, run_id: str, names: Names, fingerprint: str) -> dict[str, Any]:
        """Certify the draft the certifier was shown: the same fingerprint, all checks passing, then a new certified version made live."""
        self._certifier(identity)
        with self._lock:
            record = self._record(identity, run_id)
            self._not_own(identity, record)
            result = self._evaluate(identity, run_id, record, names)
            if result["fingerprint"] is None or result["fingerprint"] != fingerprint:
                raise CertifyError(409, "draft_changed", "the draft is not the one previewed (names, answer or contract changed): preview again")
            if not result["certifiable"]:
                raise CertifyError(409, "checks_failed", "; ".join(result["why_not"]))
            draft: Draft = result["_draft"]
            raw = dict(draft.document)
            c = raw["contract"] = dict(raw["contract"])
            metadata = dict(c.get("metadata", {}))
            metadata.pop("draft_from_answer", None)
            provenance = {"metric_id": names.metric_id, "certified_by": identity.user_id, "certified_at": self.clock().isoformat(), "from_run_id": run_id,
                          "question": record.question, "reading": record.reading, "sql_sha256": hashlib.sha256(record.sql.encode()).hexdigest(),
                          "model_version": record.model_version, "prompt_version": record.prompt_version, "previous_version": result["base_version"],
                          "checks": [{k: v for k, v in ch.items() if k in ("check", "passed", "detail")} for ch in result["checks"]], "added": draft.added}
            metadata["certified_from_answers"] = [*metadata.get("certified_from_answers", []), provenance]
            if names.description:
                metadata["metric_notes"] = {**metadata.get("metric_notes", {}), names.metric_id: names.description}
            c["metadata"] = metadata
            raw["lifecycle"] = "certified"
            document = SemanticRegistryDocument.model_validate(raw)
            self.install(document)
        return {"contract_id": document.contract.id, "version": document.contract.version, "metric_id": names.metric_id, "certified_by": identity.user_id,
                "previous_version": result["base_version"], "added": draft.added}


def _version_key(version: str) -> tuple[str, int]:
    day, _, n = version.partition(".")
    return (day, int(n) if n.isdigit() else 0)


def _suggest_id(t: Translation, base: SemanticRegistryDocument) -> str:
    stem = re.sub(r"[^a-z0-9_]", "_", f"{t.aggregation or 'metric'}_{t.measure or 'lines'}")[:50]
    taken = {m.id for m in base.contract.metrics} | {f.id for f in base.contract.filters} | {d.id for d in base.contract.dimensions}
    candidate, n = stem, 2
    while candidate in taken:
        candidate, n = f"{stem}_{n}", n + 1
    return candidate


def _suggest_name(t: Translation) -> str:
    words = {"sum": "Total", "average": "Average", "min": "Lowest", "max": "Highest", "count": "Number of lines", "count_distinct": "Distinct"}
    return f"{words.get(t.aggregation or '', 'Metric')} {(t.measure or '').replace('_', ' ')}".strip()


def _validation_reason(exc: ValueError) -> str:
    """The contract validator's own message, without the pydantic header line."""
    text = str(exc)
    if "synonym_overlaps_another_term" in text:
        return "the name overlaps a name already in the contract (a question could then mean either); choose another name"
    if "synonym_is_another_id" in text:
        return "the name is the id of something else in the contract; choose another name"
    code = re.search(r"\b(synonym_[a-z_]+)", text)
    if code:
        return f"the contract does not accept that name or synonym ({code.group(1).replace('_', ' ')})"
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[1:3])[:200] if len(lines) > 1 else (lines[0][:200] if lines else "invalid")
