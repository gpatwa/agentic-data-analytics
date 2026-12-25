"""Context and ontology built in-process from a certified semantic contract (pilot; no OpenSearch cluster).

For a pilot with one or a few certified contracts the whole catalogue fits in memory, so the context snapshot and the ontology are
derived from the certified contract at start-up, and retrieval is a small lexical search over that snapshot. Nothing uncertified is
ever included. An OpenSearch-backed `ContextSearchProvider` (ADS-017) can replace `SnapshotSearch` without other changes.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

from app.execution.join_guard import CertifiedJoin, NamedKey, SelfJoinKey
from packages.platform_contracts.context_snapshot import ContextPackItem, ContextSnapshot
from packages.platform_contracts.metadata import MetadataAsset, MetadataColumn
from packages.platform_contracts.ontology import OntologyEdge, OntologyNode, OntologyProvenance, OntologySnapshot
from packages.platform_contracts.semantic import SemanticRegistryDocument

_STOP = frozenset("a an the of by for and per to in on is are what how do we our me show give i can you".split())


def _words(item, *, display: bool = True) -> dict:
    """The certified business words of an object, only when it has any, so a contract without them yields the same vocabulary as before."""
    out: dict = {}
    if display and getattr(item, "display_name", None):
        out["display_name"] = item.display_name
    if item.synonyms:
        out["synonyms"] = list(item.synonyms)
    return out


def certified_vocabulary(document: SemanticRegistryDocument) -> str:
    """The exact certified identifiers a model may use in an intent (ids and kinds only; no policy, owners, or data)."""
    if document.lifecycle != "certified":
        raise ValueError("vocabulary is only built from a certified contract")
    contract = document.contract
    fields = {f.id: f for f in contract.fields}
    # Only when the contract has any, so a contract without them yields the same vocabulary as before.
    transitions = [{"transition_id": t.id, "states": sorted({x.to_state for x in t.transitions})} for t in contract.state_transitions]
    return json.dumps(
        {
            "semantic_contract": {"contract_id": contract.id, "contract_version": contract.version},
            **({"state_transitions": transitions} if transitions else {}),
            "datasets": [{"dataset_id": d.id, "description": d.description, **_words(d, display=False)} for d in contract.datasets],
            "metrics": [
                {
                    "metric_id": m.id,
                    "dataset_id": m.dataset_id,
                    "aggregation": m.aggregation,
                    "measure": m.measure_field_id,
                    **_words(m),
                }
                for m in contract.metrics
                if m.certification == "certified"
            ],
            "dimensions": [
                {"dimension_id": d.id, "dataset_id": d.dataset_id, "type": d.dimension_type, **_words(d),
                 # Policy P1 (WP-G2): a restricted id only as an operator's hidden entity. Only when the contract has one, so others are unchanged.
                 **({"entity_only": True} if fields.get(d.field_id) is not None and fields[d.field_id].classification == "restricted" else {})}
                for d in contract.dimensions
            ],
            "filterable_fields": [
                {"field_id": f.id, "data_type": f.data_type, **_words(f, display=False), **({"known_values": list(f.known_values)} if f.known_values else {})}
                for f in fields.values()
                if f.classification != "restricted"
            ],
        },
        separators=(",", ":"),
    )


_CONDITION = {"equals": "=", "not_equals": "<>", "in": "IN", "not_in": "NOT IN", "greater_than": ">", "less_than": "<"}


def _sql_literal(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def certified_definitions(document: SemanticRegistryDocument) -> str:
    """The certified meaning of the business words, for a model that writes SQL (the standard path): each fixed filter as a condition on
    the physical columns, each certified metric as its aggregation, column and the filters it always carries, and each certified term
    (a business word such as "sold", recorded in the contract's certification metadata) as the conditions of the filters it names.

    Only literal filters on columns that are not restricted or confidential are written out; a filter set from the person's identity or
    request is not a fixed definition and is left out (applying those on the standard path is open finding N2). No row and no profiled
    value is included: a filter's literal values are part of the certified contract itself."""
    if document.lifecycle != "certified":
        raise ValueError("definitions are only built from a certified contract")
    contract = document.contract
    fields = {f.id: f for f in contract.fields}
    hidden = {f.id for f in contract.fields if f.classification in ("restricted", "confidential")}
    tables = {d.id: d.physical_name for d in contract.datasets}
    filters = {}
    for f in contract.filters:
        if f.value_source != "literal" or f.field_id in hidden or f.field_id not in fields:
            continue
        values = f.literal_value if isinstance(f.literal_value, list) else [f.literal_value]
        shown = "(" + ", ".join(_sql_literal(v) for v in values) + ")" if f.operator in ("in", "not_in") else _sql_literal(values[0])
        filters[f.id] = f"{fields[f.field_id].physical_name} {_CONDITION[f.operator]} {shown}"
    metrics = []
    for m in contract.metrics:
        if m.certification != "certified":
            continue
        entry: dict = {"metric": m.id, **_words(m), "table": tables.get(m.dataset_id), "aggregation": m.aggregation}
        if m.measure_field_id in fields and m.measure_field_id not in hidden:
            entry["column"] = fields[m.measure_field_id].physical_name
        elif m.measure_field_id:
            continue  # a metric over a hidden column cannot be answered on the standard path; leave it out
        if m.numerator_metric_id:
            entry["ratio"] = f"{m.numerator_metric_id} / {m.denominator_metric_id}"
        carried = [filters[i] for i in m.required_filter_ids if i in filters]
        if len(carried) != len(m.required_filter_ids):
            continue  # a required filter that cannot be written out: the definition would be incomplete, so it is not offered
        if carried:
            entry["always_where"] = " AND ".join(carried)
        metrics.append(entry)
    out: dict = {"named_filters": filters, "metrics": metrics}
    terms = {}
    for word, term in (contract.metadata.get("certification", {}).get("terms") or {}).items():
        ids = term.get("filter_ids") or []
        if ids and all(i in filters for i in ids):  # a term with a filter that cannot be written out is not offered
            terms[word] = " AND ".join(filters[i] for i in ids)
    if terms:
        out["terms"] = terms
    joins = certified_joins(document)
    if joins:
        out["joins"] = [j.describe() for j in joins]
    self_joins = certified_self_join_keys(document)
    if self_joins:
        out["self_joins"] = [k.describe() for k in self_joins]
    return json.dumps(out, separators=(",", ":"))


def certified_self_join_keys(document: SemanticRegistryDocument) -> tuple[SelfJoinKey, ...]:
    """The columns each table may be joined to itself on, from the certification record (`self_join_keys`: `[{"dataset_id", "field_ids"}]`),
    in physical names. A key with an unknown, restricted or confidential field, or a field of another table, is left out."""
    if document.lifecycle != "certified":
        raise ValueError("self-join keys are only built from a certified contract")
    contract = document.contract
    fields = {f.id: f for f in contract.fields if f.classification not in ("restricted", "confidential")}
    tables = {d.id: d.physical_name for d in contract.datasets}
    out = []
    for key in contract.metadata.get("certification", {}).get("self_join_keys") or []:
        dataset, ids = key.get("dataset_id"), key.get("field_ids") or []
        if dataset in tables and ids and all(i in fields and fields[i].dataset_id == dataset for i in ids):
            out.append(SelfJoinKey(tables[dataset], tuple(fields[i].physical_name for i in ids)))
    return tuple(out)


def certified_named_keys(document: SemanticRegistryDocument) -> tuple[NamedKey, ...]:
    """Key columns whose rows the contract names by a categorical dimension, for the standard path's grouping check (`check_named_keys`).

    For every join in the contract, approved or not (a refused route still must not be used by its id), the "one" side of a many-to-one or one-to-many
    join is named when: its key is one column and is its whole grain, nothing is measured on it (no metric reads that dataset, so it is a lookup,
    not a fact), and it has a categorical dimension. Both ends of the join's key are then listed with those dimensions, unless the column is itself
    a dimension (an identifier dimension certifies grouping by the id), a date, or restricted (refused anyway). Many-to-many and one-to-one joins
    are left out."""
    if document.lifecycle != "certified":
        raise ValueError("named keys are only built from a certified contract")
    contract = document.contract
    fields = {f.id: f for f in contract.fields}
    tables = {d.id: d.physical_name.lower() for d in contract.datasets}
    dimension_fields = {d.field_id for d in contract.dimensions}
    measured = {m.dataset_id for m in contract.metrics}
    grains = {e.dataset_id: tuple(e.grain.key_field_ids) for e in contract.entities}
    names: dict[str, list[str]] = {}
    for d in contract.dimensions:
        if d.dimension_type == "categorical" and d.field_id in fields and d.dataset_id in tables:
            names.setdefault(d.dataset_id, []).append(f"{tables[d.dataset_id]}.{fields[d.field_id].physical_name.lower()}")
    out: dict[tuple[str, str], NamedKey] = {}
    for j in contract.joins:
        if j.cardinality == "many_to_one":
            one, one_keys, other_keys = j.to_dataset_id, j.to_field_ids, j.from_field_ids
        elif j.cardinality == "one_to_many":
            one, one_keys, other_keys = j.from_dataset_id, j.from_field_ids, j.to_field_ids
        else:
            continue
        if len(one_keys) != 1 or grains.get(one) != tuple(one_keys) or one in measured or not names.get(one):
            continue
        for field_id in (*one_keys, *other_keys):
            f = fields.get(field_id)
            if f is None or f.dataset_id not in tables or field_id in dimension_fields or f.data_type in ("date", "timestamp"):
                continue
            if f.classification in ("restricted", "confidential"):
                continue
            key = (tables[f.dataset_id], f.physical_name.lower())
            out.setdefault(key, NamedKey(key[0], key[1], tuple(names[one])))
    return tuple(out[k] for k in sorted(out))


def certified_joins(document: SemanticRegistryDocument) -> tuple[CertifiedJoin, ...]:
    """The contract's approved joins in physical names, for the standard path's join guard and prompt. A join whose key is a restricted or
    confidential column is left out: the standard path cannot name that column, so the join cannot be written. So is a history join: it is only
    right with its date range, which the join guard does not check, and without it every version of a row would match."""
    if document.lifecycle != "certified":
        raise ValueError("joins are only built from a certified contract")
    contract = document.contract
    fields = {f.id: f for f in contract.fields}
    hidden = {f.id for f in contract.fields if f.classification in ("restricted", "confidential")}
    tables = {d.id: d.physical_name for d in contract.datasets}
    out = []
    for j in contract.joins:
        keys = [*j.from_field_ids, *j.to_field_ids]
        if not j.approved or j.history or any(k in hidden or k not in fields for k in keys) or j.from_dataset_id not in tables or j.to_dataset_id not in tables:
            continue
        out.append(CertifiedJoin(tables[j.from_dataset_id].lower(), tuple(fields[k].physical_name.lower() for k in j.from_field_ids),
                                 tables[j.to_dataset_id].lower(), tuple(fields[k].physical_name.lower() for k in j.to_field_ids), j.cardinality, j.join_type,
                                 (j.evidence.orphan_rows + j.evidence.null_key_rows) if j.evidence else 0))
    return tuple(out)


def context_from_contract(
    document: SemanticRegistryDocument, *, now: datetime | None = None
) -> tuple[ContextSnapshot, OntologySnapshot]:
    if document.lifecycle != "certified":
        raise ValueError("context is only built from a certified contract")
    contract = document.contract
    observed = now or datetime.now(timezone.utc)
    digest = hashlib.sha256(document.model_dump_json().encode()).hexdigest()
    snapshot_id = f"{contract.id}@{contract.version}:{digest[:12]}"
    provenance = OntologyProvenance(
        source_system="semantic-registry",
        source_id=contract.id,
        source_version=contract.version,
        observed_at=observed,
        fingerprint=digest,
    )
    kinds = (
        (contract.datasets, "dataset"),
        (contract.metrics, "metric"),
        (contract.dimensions, "dimension"),
        (contract.fields, "field"),
    )
    nodes = tuple(
        OntologyNode(
            node_id=asset.id,
            tenant_id=contract.tenant_id,
            node_type=kind,
            label=getattr(asset, "display_name", None) or asset.id,
            attributes={"synonyms": list(asset.synonyms)} if asset.synonyms else {},
            lifecycle="certified",
            valid_from=observed - timedelta(days=1),
            provenance=(provenance.model_copy(update={"source_id": asset.id}),),
        )
        for assets, kind in kinds
        for asset in assets
    )
    edges = tuple(
        OntologyEdge(
            edge_id=f"{dataset.id}-contains-{asset.id}",
            tenant_id=contract.tenant_id,
            edge_type="contains",
            from_node_id=dataset.id,
            to_node_id=asset.id,
            valid_from=observed - timedelta(days=1),
            provenance=(provenance.model_copy(update={"source_id": f"{dataset.id}-{asset.id}"}),),
        )
        for dataset in contract.datasets
        for asset in (*contract.metrics, *contract.dimensions)
        if asset.dataset_id == dataset.id
    )
    ontology = OntologySnapshot(
        snapshot_id=snapshot_id, tenant_id=contract.tenant_id, captured_at=observed, nodes=nodes, edges=edges
    )
    datasets = tuple(
        MetadataAsset(
            id=dataset.id,
            display_name=dataset.display_name,
            physical_name=dataset.physical_name,
            provider="semantic-registry",
            description=dataset.description,
            owner_ids=dataset.owner_ids,
            certified=True,
            source_version=f"{contract.id}@{contract.version}",
            observed_at=observed,
            columns=[
                MetadataColumn(name=f.physical_name, data_type=f.data_type, classification=f.classification)
                for f in contract.fields
                if f.dataset_id == dataset.id
            ],
        )
        for dataset in contract.datasets
    )
    context = ContextSnapshot.build(
        snapshot_id=snapshot_id,
        tenant_id=contract.tenant_id,
        source_fingerprints=(digest,),
        metadata_assets=datasets,
        ontology=ontology,
        semantic_contract_ids=(f"{contract.id}@{contract.version}",),
        created_at=observed,
    )
    return context, ontology


class FixedSnapshots:
    """Serves one context snapshot and its ontology by exact ID and tenant."""

    def __init__(self, context: ContextSnapshot, ontology: OntologySnapshot) -> None:
        self.context, self.ontology = context, ontology

    def get(self, snapshot_id: str, tenant_id: str) -> ContextSnapshot:
        if (snapshot_id, tenant_id) != (self.context.snapshot_id, self.context.tenant_id):
            raise LookupError("context snapshot scope mismatch")
        return self.context

    def current_snapshot(self) -> ContextSnapshot:
        return self.context


class FixedOntology:
    def __init__(self, ontology: OntologySnapshot) -> None:
        self.ontology = ontology

    def get(self, snapshot_id: str, tenant_id: str) -> OntologySnapshot:
        if (snapshot_id, tenant_id) != (self.ontology.snapshot_id, self.ontology.tenant_id):
            raise LookupError("ontology snapshot scope mismatch")
        return self.ontology


class SnapshotSearch:
    """Lexical search over the certified datasets of one snapshot; returns at least the best dataset so the pack is never empty."""

    def __init__(self, context: ContextSnapshot) -> None:
        self.context = context

    def search(self, query: str, *, tenant_id: str, snapshot_id: str, certified_only: bool = True, limit: int = 10):
        if (tenant_id, snapshot_id) != (self.context.tenant_id, self.context.snapshot_id):
            return ()
        terms = {t for t in re.findall(r"[a-z0-9]+", query.lower()) if t not in _STOP}
        scored = []
        for asset in self.context.metadata_assets:
            if certified_only and not asset.certified:
                continue
            text = " ".join(
                # A restricted column's physical name is never put in a prompt (WP-G2); it is no word a person would search for either.
                [asset.display_name, asset.physical_name, asset.description or "", *(c.name for c in asset.columns if c.classification != "restricted")]
            )
            score = len(terms & set(re.findall(r"[a-z0-9]+", text.lower())))
            scored.append((score, asset, text))
        scored.sort(key=lambda item: (-item[0], item[1].id))
        return tuple(
            ContextPackItem(
                asset_id=asset.id,
                score=float(score),
                text=text[:2_000],
                citation=f"context:{snapshot_id}:{asset.id}",
                certified=asset.certified,
            )
            for score, asset, text in scored[:limit]
        )


class CertifiedContracts:
    """`get_certified` for exactly the contracts loaded at start-up."""

    def __init__(self, documents: list[SemanticRegistryDocument]) -> None:
        self._documents = {(d.contract.id, d.contract.version): d for d in documents if d.lifecycle == "certified"}

    def documents(self) -> list[SemanticRegistryDocument]:
        """The certified documents, in a stable order (read-only; used to choose warm-up statements)."""
        return [self._documents[k] for k in sorted(self._documents)]

    def add(self, document: SemanticRegistryDocument) -> None:
        """A version certified while running (S3, certify from an answer). An existing version is never replaced."""
        key = (document.contract.id, document.contract.version)
        if document.lifecycle != "certified" or key in self._documents:
            raise ValueError("only a new certified version can be added")
        self._documents[key] = document

    def get_certified(self, contract_id: str, version: str) -> SemanticRegistryDocument:
        try:
            return self._documents[(contract_id, version)]
        except KeyError as exc:
            raise LookupError("exact certified contract not found") from exc
