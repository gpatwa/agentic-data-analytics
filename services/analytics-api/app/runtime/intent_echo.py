"""A deterministic check that the question and the interpreted intent say the same thing (M7-H2).

A model can return a well-formed, certified intent for the wrong question (for example total revenue for "total profit"). Nothing else in
the pipeline compares the question with the intent, so this does, using only the certified ontology's own words (ids, labels, aliases):

1. every metric in the intent must be named in the question by one of its certified terms;
2. every dimension grouped by must be named (a time grouping needs a time word; a filter value in the question also names its field);
3. a grouping phrase in the question ("by X", "per X", "for each X", "across X") must name a certified dimension or a time unit, and the
   intent must group by it.

It abstains and never guesses: a mismatch ends the run as an unsupported request. It is lexical and conservative, so an unusual
phrasing of a valid question can be refused (measured as false abstention in ADS-073); it does not understand meaning.
"""

from __future__ import annotations

import re

from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.ontology import OntologySnapshot
from packages.platform_contracts.semantic_terms import TIME_WORDS
from packages.platform_contracts.semantic_terms import stem as _stem
from packages.platform_contracts.semantic_terms import tokens as _tokens

SKIP = frozenset("a an the each every all any order orders".split())
LEAD = frozenset("a an the each every all any".split())
# Up to four words after a grouping word: "by city at order time". The first two are read as before; the longer reading (WP-E7) only ever
# accepts a phrase that is, word for word, a certified name of a dimension the intent groups by (or of the operator's ranking metric).
GROUPING = re.compile(r"(?=\b(?:by|per|across|for each|each)\s+([a-z0-9]+(?:\s+[a-z0-9]+){0,3}))")

DESCENDING_WORDS = frozenset("top highest most largest".split())
ASCENDING_WORDS = frozenset("bottom lowest least smallest".split())
TOP_WORDS = DESCENDING_WORDS | ASCENDING_WORDS | frozenset({"sort", "sorted", "rank", "ranked"})
DEFAULT_LIMIT = 100  # the intent's default `limit`; a different one counts as the person asking for a top N


def _terms(ontology: OntologySnapshot) -> dict[str, set[str]]:
    """node id -> normalised phrases that name it (its id, label, and aliases)."""
    out: dict[str, set[str]] = {}
    for node in ontology.nodes:
        if node.lifecycle != "certified":
            continue
        raw = [node.node_id.replace(".", " ").replace("_", " "), node.label]
        for key in ("aliases", "synonyms"):
            value = node.attributes.get(key)
            raw += [item for item in value if isinstance(item, str)] if isinstance(value, (list, tuple)) else []
        out.setdefault(node.node_id, set()).update(" ".join(_stem(t) for t in _tokens(r)) for r in raw if _tokens(r))
    return out


def _mentions(question_tokens: list[str], phrase: str) -> bool:
    stemmed = " ".join(_stem(t) for t in question_tokens)
    return f" {phrase} " in f" {stemmed} "


def echo_problems(question: str | None, intent: AnalyticalIntent, ontology: OntologySnapshot) -> list[str]:
    """Problem codes (empty when the question and the intent agree). Codes name concepts, not rows."""
    if not question:
        return ["no_question"]
    tokens = _tokens(question)
    terms = _terms(ontology)
    problems: list[str] = []
    for metric in intent.metrics:
        if not any(_mentions(tokens, phrase) for phrase in terms.get(metric.metric_id, {metric.metric_id})):
            problems.append(f"metric_not_in_question:{metric.metric_id}")
    filter_values = {_stem(t) for item in intent.filters for value in item.values for t in _tokens(str(value))}
    question_stems = {_stem(t) for t in tokens}
    grouped_ids = {g.dimension_id for g in intent.group_by}
    for group in intent.group_by:
        named = any(_mentions(tokens, phrase) for phrase in terms.get(group.dimension_id, {group.dimension_id}))
        if group.time_granularity:
            named = named or bool(question_stems & {_stem(w) for w in TIME_WORDS})
        named = named or bool(filter_values and filter_values & question_stems)
        if not named:
            problems.append(f"grouping_not_in_question:{group.dimension_id}")
    dimension_terms = {node_id: phrases for node_id, phrases in terms.items() if _is_dimension(node_id, ontology)}
    all_dimension_phrases = {p for phrases in dimension_terms.values() for p in phrases}
    # "top products by sales": with a rank or top-N operator, "by" followed by the operator's own metric is the ordering, not a grouping (WP-E6).
    ranked_by: set[str] = set()
    if intent.analysis is not None and intent.analysis.operator in ("rank", "top_n_within"):
        ranked_by = terms.get(intent.analysis.metric_id, {intent.analysis.metric_id})
    if intent.analysis is not None and intent.analysis.operator == "state_transition":
        ranked_by = {"state"}  # "from each state to each state": the states are what the operator returns
    grouped_phrases = {p for dimension in grouped_ids for p in dimension_terms.get(dimension, set())}
    ordering_phrases = _plain_sort_phrases(tokens, intent, terms, all_dimension_phrases)
    for match in GROUPING.finditer(" ".join(tokens)):
        raw = match.group(1).split()
        if _names_exactly(raw, grouped_phrases | ranked_by):
            continue
        if _names_exactly(raw, ordering_phrases):
            continue
        words = [w for w in raw[:2] if w not in SKIP]
        if not words:
            continue
        if any(f" {' '.join(_stem(w) for w in words)} ".startswith(f" {phrase} ") for phrase in ranked_by):
            continue
        head = _stem(words[0])
        if head in {_stem(w) for w in TIME_WORDS}:
            if not any(g.time_granularity for g in intent.group_by):
                problems.append("question_groups_by_time_but_intent_does_not")
            continue
        phrase = next(
            (
                " ".join(_stem(w) for w in words[:n])
                for n in (2, 1)
                if " ".join(_stem(w) for w in words[:n]) in all_dimension_phrases
            ),
            None,
        )
        if phrase is None:
            problems.append(f"unrecognized_grouping:{_safe(words[0])}")
            continue
        if not any(phrase in dimension_terms.get(dimension, set()) for dimension in grouped_ids):
            problems.append(f"question_groups_by:{_safe(words[0])}_but_intent_does_not")
    return list(dict.fromkeys(problems))


def _plain_sort_phrases(tokens: list[str], intent: AnalyticalIntent, terms: dict[str, set[str]], dimension_phrases: set[str]) -> set[str]:
    """Phrases after "by" that are the ordering of a plain sorted reading ("top 5 restaurants by order value"), else empty (owner, 2026-12-22).

    Narrow: the intent has exactly one sort, on a metric M that the intent returns; the question's direction word matches the sort; the question has a
    top or sort word (or the limit is not the default); and the phrase is one of M's certified names and no dimension's name."""
    if len(intent.sort) != 1:
        return set()
    (sort,) = intent.sort
    if sort.target_kind != "metric" or sort.target_id not in {m.metric_id for m in intent.metrics}:
        return set()
    words = set(tokens)
    wants_desc, wants_asc = bool(words & DESCENDING_WORDS), bool(words & ASCENDING_WORDS)
    if wants_desc == wants_asc and (wants_desc or wants_asc):
        return set()  # both kinds of word: ambiguous
    if (wants_desc and sort.direction != "desc") or (wants_asc and sort.direction != "asc"):
        return set()
    if not (wants_desc or wants_asc or words & TOP_WORDS or intent.limit != DEFAULT_LIMIT):
        return set()
    return terms.get(sort.target_id, set()) - dimension_phrases


def _names_exactly(raw: list[str], phrases: set[str]) -> bool:
    """The words after a grouping word, leading articles and "each/every" aside, begin with one of these certified phrases. Never skips "order"."""
    while raw and raw[0] in LEAD:
        raw = raw[1:]
    stems = [_stem(w) for w in raw]
    return any(" ".join(stems[:n]) in phrases for n in range(len(stems), 0, -1))


def _is_dimension(node_id: str, ontology: OntologySnapshot) -> bool:
    return any(n.node_id == node_id and n.node_type == "dimension" for n in ontology.nodes)


def _safe(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "", word)[:40]


def explain(problems: list[str]) -> str:
    """A one-sentence, content-free reason for the caller (concept names only)."""
    return (
        "The question and the interpreted request do not match: "
        + "; ".join(p.replace("_", " ") for p in problems[:3])
        + "."
    )
