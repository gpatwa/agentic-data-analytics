"""A deterministic check that the interpreted request uses everything the question says (K1 of `docs/design/INTENT_COVERAGE_CHECK_PLAN.md`).

The intent-echo check asks whether the chosen metric is named in the question. It never asks the other direction: once a certified
synonym such as "how many orders" exists, a question that adds a constraint ("...were refunded", "...last year") or names a second
metric passes, and the answer silently drops what the person asked. This check accounts for every content word of the question:

- a word is **accounted** when the intent explains it: the matched phrase of a chosen metric, a grouped dimension or a filter's field,
  a filter's values, time words (only when the intent has a time range or a time grouping), sort and "top N" words (only when the intent
  has a sort or a limit it changed);
- a word is **neutral** when it is a generic function word from a small, reviewed, versioned list (never a domain word: those belong in a
  contract's certified synonyms);
- anything else is **unaccounted**, and the run is refused.

It can only make the pipeline stricter. It reports positions, never words: evidence and logs get a count and a hash, and the requester's
own response is rebuilt from their own question and those positions. Lexical, English only, conservative: it will refuse some good questions.
"""

from __future__ import annotations

import hashlib
import re

from app.runtime.intent_echo import _terms
from packages.platform_contracts.analytics_intent import AnalyticalIntent
from packages.platform_contracts.ontology import OntologySnapshot
from packages.platform_contracts.semantic_terms import GROUPING_WORDS, TIME_WORDS, normalize_term, stem, tokens

# neutral-v2 (owner, 2026-12-22): the phrase "bring in" is neutral, not a synonym of any metric; "bring" alone is not neutral.
NEUTRAL_VERSION = "neutral-v2"
DEFAULT_LIMIT = 100
NEUTRAL_WORDS = frozenset(
    """a an the is are was were be been being am there here what which who whom how many much show me give tell us please can could would
    should will you i we our my your do does did done have has had having of in on at for to and or that this these those it its any all
    every some get got see list display find provide need want like also just only overall s t re ve ll d m""".split()
)
NEUTRAL_PHRASES = ("in total", "bring in")
TIME_MODIFIERS = frozenset(
    """last this next previous past current ago since until from between during within before after yesterday today tomorrow
    january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec
    monday tuesday wednesday thursday friday saturday sunday q1 q2 q3 q4 ytd mtd""".split()
)
FILTER_WORDS = frozenset("with without where whose equal equals not no greater less than above below over under more fewer at least most".split())
SORT_WORDS = frozenset("top bottom highest lowest largest smallest biggest most least best worst first rank ranked sorted sort order".split())
_NEUTRAL_STEMS = frozenset(stem(w) for w in NEUTRAL_WORDS)
_TIME_STEMS = frozenset(stem(w) for w in TIME_WORDS)
_TIME_MOD_STEMS = frozenset(stem(w) for w in TIME_MODIFIERS)
_SORT_STEMS = frozenset(stem(w) for w in SORT_WORDS)
_GROUP_STEMS = frozenset(stem(w) for w in GROUPING_WORDS)
_FILTER_STEMS = frozenset(stem(w) for w in FILTER_WORDS)

# An analysis operator's own words (WP-E6), accounted only when the intent has that operator, as sort words are only with a sort. Generic words for
# the calculation, never domain words: a state's name comes from the contract's certified state rule, passed in by the caller.
# operator-words-v2 (WP-E7, from the WP-F1 probes): only tighter than v1. Calendar names and range words ("between", "during", "within", "until")
# are no longer an operator's words: a time range or compare_snapshots' own periods must account them. "within", "for each", "in each" and "per"
# before a grouped dimension are accounted for a partitioning operator only when that dimension is its partition. "total" counts for a running total
# or a share only when the question also says running/cumulative or share/percent; "over" for a change only in "month over month" or "over the previous".
# "new", "added", "removed" and "gone" are no longer compare_snapshots' words: "which cities are new" selects rows, and the operator returns them all.
# operator-words-v3 (owner, 2026-12-21, from the 2026-12-19 live run): a few two-word phrases, each accounted only with its operator, never alone:
# "make up" and "comes from" for a share (only when share/percent/proportion is also said), "against" for a change vs the previous period, and
# "hold" and "when ranked" for a rank. A number written as a word ("two") counts exactly where its digit would: the intent's limit or the operator's n.
# operator-words-v4 (owner, 2026-12-21): "best-selling" and "top-selling" count with a rank or top-N of the highest, "worst-selling" with one of the
# lowest; never with the other direction, never without the operator, and "selling" alone never.
OPERATOR_WORDS_VERSION = "operator-words-v4"
_CALENDAR = frozenset(
    """january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec
    monday tuesday wednesday thursday friday saturday sunday q1 q2 q3 q4 ytd mtd""".split()
)
_RELATIVE_TIME = frozenset("previous prior since from before after".split())
OPERATOR_WORDS = {
    "having": FILTER_WORDS | frozenset("only exceed exceeds exceeding".split()),
    "top_n_within": SORT_WORDS,
    "share_of_total": frozenset("share shares percent percentage proportion fraction portion total".split()),
    "running_total": frozenset("running cumulative cumulatively total totals so far to date".split()),
    "rank": SORT_WORDS | frozenset("rank ranks ranked ranking position place".split()),
    "change_vs_previous": _RELATIVE_TIME | frozenset("change changes changed growth grew grow increase increased decrease decreased difference vs versus compared "
                                                     "period".split()),
    "compare_snapshots": frozenset("compare compared comparison versus vs between against changed from".split()),
    "consecutive_periods": frozenset("consecutive row straight streak streaks run runs successive least minimum".split()),
    "cohort_retention": _RELATIVE_TIME | frozenset("cohort cohorts retention retained retain retaining still active came back return returned returning "
                                                   "first share percent each".split()),
    "state_transition": frozenset("moved move moving transition transitions state states became become from each".split()),
}
_OPERATOR_STEMS = {operator: frozenset(stem(w) for w in words) for operator, words in OPERATOR_WORDS.items()}
# A word that names the operator itself. Without one, the operator's ambiguous words below are not accounted: a bare "total" is a plain total.
_SIGNALS = {
    "running_total": (frozenset(stem(w) for w in "running cumulative cumulatively".split()), (("so", "far"), ("to", "date"))),
    "share_of_total": (frozenset(stem(w) for w in "share shares percent percentage proportion fraction portion".split()), ()),
}
_NEEDS_SIGNAL = frozenset(stem(w) for w in "total totals so far to date".split())
_OPERATOR_PHRASES = {
    "share_of_total": (("make", "up"), ("come", "from")),
    "change_vs_previous": (("against",),),
    "rank": (("hold",), ("when", "ranked")),
}
# "<lead>-selling" (tokenised as two words), for the operators that order groups by a metric. The lead must agree with the direction asked.
_ORDERING = frozenset({"rank", "top_n_within"})
_SELLING_LEADS = {"desc": ("best", "top"), "asc": ("worst",)}
_NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen "
                 "twenty").split()
_PARTITIONING = frozenset({"rank", "share_of_total", "top_n_within"})
_PARTITION_LEADS = (("within",), ("inside",), ("in", "each"), ("in", "every"), ("for", "each"), ("for", "every"), ("per",))
_PARTITION_FILLERS = frozenset({"each", "every", "the"})
_MONTHS = ("january february march april may june july august september october november december".split(),
           "jan feb mar apr may jun jul aug sep oct nov dec".split())


def unaccounted_positions(question: str | None, intent: AnalyticalIntent, ontology: OntologySnapshot, *, operator_terms: tuple[str, ...] = (),
                          field_dimensions: dict[str, tuple[str, ...]] | None = None) -> list[int]:
    """Positions (in `tokens(question)`) of content words the intent does not account for. Empty means the question is fully covered.

    `operator_terms`: certified phrases the intent's analysis operator stands for (a state rule's state names); used only with an operator.
    `field_dimensions`: field id -> the certified dimensions that read that field (from the contract); a filter on the field is also accounted by
    those dimensions' certified names ("platform" for a filter on `orders.platform`), never by any other dimension's."""
    toks = tokens(question or "")
    stems = [stem(t) for t in toks]
    terms = _terms(ontology)
    covered: set[int] = set()

    def cover(phrase: str) -> None:
        words = phrase.split()
        for i in range(len(stems) - len(words) + 1):
            if words and stems[i : i + len(words)] == words:
                covered.update(range(i, i + len(words)))

    def cover_stems(wanted: frozenset[str]) -> None:
        covered.update(i for i, s in enumerate(stems) if s in wanted)

    for metric in intent.metrics:
        for phrase in terms.get(metric.metric_id, {normalize_term(metric.metric_id)}):
            cover(phrase)
    for group in intent.group_by:
        for phrase in terms.get(group.dimension_id, {normalize_term(group.dimension_id)}):
            cover(phrase)
        if group.time_granularity:
            cover_stems(_TIME_STEMS)
    for item in intent.filters:
        for phrase in terms.get(item.field_id, {normalize_term(item.field_id)}):
            cover(phrase)
        for dimension in (field_dimensions or {}).get(item.field_id, ()):
            for phrase in terms.get(dimension, ()):
                cover(phrase)
        for value in item.values:
            cover(" ".join(stem(t) for t in tokens(str(value))))
    if intent.group_by:
        cover_stems(_GROUP_STEMS)
        covered.update(_grouping_phrases(stems))
    if intent.filters:
        cover_stems(_FILTER_STEMS)
    if intent.time_range:
        cover_stems(_TIME_STEMS | _TIME_MOD_STEMS)
        covered.update(i for i, t in enumerate(toks) if re.fullmatch(r"(19|20)\d{2}", t))
    if intent.sort:
        cover_stems(_SORT_STEMS)
    if intent.limit != DEFAULT_LIMIT:
        cover_stems(frozenset({"top", "first", "bottom", str(intent.limit)}) | _number_word(intent.limit))
    refused: set[int] = set()
    if intent.analysis is not None:
        _cover_analysis(intent, cover, cover_stems, toks, covered, operator_terms)
        refused = _partition_phrases(intent, stems, terms, covered)
    for phrase in NEUTRAL_PHRASES:
        cover(phrase)
    return [i for i, s in enumerate(stems) if i in refused or (i not in covered and s not in _NEUTRAL_STEMS)]


# grouping-phrases-v1 (owner, 2026-12-22, P01-2 and P08-2): two fixed shapes that only ask for the grouping the intent already has, accounted only when it groups by something.
# "break/broken <up to five words> down by|into|per|across" and "breakdown"; and a closing complement, "... and how many were not" or "... or not",
# where "not" is the last word and names no filter. "not" anywhere else is still a filter word, accounted only with a filter.
GROUPING_PHRASES_VERSION = "grouping-phrases-v1"
_BREAK_STEMS = frozenset({"break", "breaking", "broken"})
_AFTER_DOWN = frozenset({"by", "into", "per", "across"})
_COMPLEMENT_VERBS = frozenset({"were", "was", "are", "is", "did", "do", "does", "have", "has", "had"})


def _grouping_phrases(stems: list[str]) -> set[int]:
    found: set[int] = {i for i, s in enumerate(stems) if s == "breakdown"}
    for i, s in enumerate(stems):
        if s in _BREAK_STEMS:
            for j in range(i + 1, min(i + 7, len(stems) - 1)):
                if stems[j] == "down" and stems[j + 1] in _AFTER_DOWN:
                    found.update({i, j})
                    break
    if stems[-2:] == ["or", "not"] or (len(stems) >= 4 and stems[-1] == "not" and stems[-2] in _COMPLEMENT_VERBS
                                        and stems[-4] == "how" and stems[-3] in {"many", "much"}):
        found.add(len(stems) - 1)
    return found


def _cover_analysis(intent: AnalyticalIntent, cover, cover_stems, toks: list[str], covered: set[int], operator_terms: tuple[str, ...]) -> None:
    """The operator's own words and the numbers and dates it was given."""
    a = intent.analysis
    stems = [stem(t) for t in toks]
    words = _OPERATOR_STEMS[a.operator]
    named = True
    if a.operator in _SIGNALS:
        single, phrases = _SIGNALS[a.operator]
        named = any(s in single for s in stems) or any(tuple(stems[i : i + len(p)]) == p for p in phrases for i in range(len(stems)))
        if not named:
            words = words - _NEEDS_SIGNAL
    cover_stems(words)
    if a.operator in _OPERATOR_PHRASES and (a.operator not in _SIGNALS or named):
        for phrase in _OPERATOR_PHRASES[a.operator]:
            cover(" ".join(stem(w) for w in phrase))
    if a.operator in _ORDERING:
        for lead in _SELLING_LEADS[a.direction or "desc"]:
            cover(f"{stem(lead)} {stem('selling')}")
    if a.operator == "change_vs_previous":  # "month over month", "over the previous month": never "over 100"
        covered.update(i for i in range(len(stems) - 1) if stems[i] == "over" and (stems[i + 1] in _TIME_STEMS or stems[i + 1] in {"previous", "prior"}
                                                                                   or stems[i + 1:i + 3] == ["the", "previous"]))
    numbers = [a.value, a.n, a.min_run]
    for number in (x for x in numbers if x is not None):
        text = str(int(number)) if float(number).is_integer() else str(number)
        for form in {text, f"{int(number):,}" if float(number).is_integer() else text}:
            cover(" ".join(stem(t) for t in tokens(form)))
        if float(number).is_integer():
            cover_stems(_number_word(int(number)))
    for moment in (a.first_period, a.second_period):
        if moment is not None:
            cover(" ".join(tokens(moment.date().isoformat())))
            covered.update(i for i, t in enumerate(toks) if t == str(moment.year))
            names = {_MONTHS[0][moment.month - 1], _MONTHS[1][moment.month - 1], f"q{(moment.month - 1) // 3 + 1}"}
            covered.update(i for i, t in enumerate(toks) if t in names or (t == "sept" and moment.month == 9))
    for phrase in operator_terms:
        cover(" ".join(stem(t) for t in tokens(phrase)))


def _number_word(number: int) -> frozenset[str]:
    """"two" for 2: the word counts only where the digit would."""
    return frozenset({stem(_NUMBER_WORDS[number])}) if 0 <= number < len(_NUMBER_WORDS) else frozenset()


def _partition_phrases(intent: AnalyticalIntent, stems: list[str], terms: dict, covered: set[int]) -> set[int]:
    """"within / for each / in each / per <grouped dimension>" asks for that dimension as the partition. For a partitioning operator with two or more
    groupings, the phrase is accounted when the dimension is the operator's partition, and refused (even its neutral words) when it is not."""
    a = intent.analysis
    if a.operator not in _PARTITIONING or len(intent.group_by) < 2:
        return set()
    refused: set[int] = set()
    for group in intent.group_by:
        for phrase in terms.get(group.dimension_id, {normalize_term(group.dimension_id)}):
            words = phrase.split()
            for j in range(len(stems) - len(words) + 1):
                if not words or stems[j : j + len(words)] != words:
                    continue
                starts = {j, j - 1} if j > 0 and stems[j - 1] in _PARTITION_FILLERS else {j}
                for start, lead in ((s, lead) for s in starts for lead in _PARTITION_LEADS):
                    if start >= len(lead) and tuple(stems[start - len(lead) : start]) == lead:
                        span = set(range(start - len(lead), j + len(words)))
                        (covered if group.dimension_id == a.partition_dimension_id else refused).update(span)
    return refused


def coverage_reference(question: str | None, positions: list[int]) -> str:
    """What evidence keeps: how many words, where, and a hash of them. Never the words."""
    toks = tokens(question or "")
    digest = hashlib.sha256(" ".join(toks[i] for i in positions).encode()).hexdigest()[:12]
    return f"unaccounted_words:{len(positions)}@{','.join(str(i) for i in positions)}#{digest}"[:250]


def words_from_reference(question: str | None, reference: str) -> list[str]:
    """The requester's own words behind a reference, rebuilt from their own question. Anything malformed yields nothing."""
    match = re.match(r"^unaccounted_words:\d+@([0-9,]*)#[0-9a-f]{12}$", reference or "")
    toks = tokens(question or "")
    if not match:
        return []
    return [toks[int(i)] for i in match.group(1).split(",") if i and int(i) < len(toks)]


def explain_coverage(words: list[str]) -> str:
    shown = ", ".join(f'"{w}"' for w in words[:6]) or "some words"
    return f"The question includes words the interpreted request does not use: {shown}."


__all__ = ["NEUTRAL_VERSION", "NEUTRAL_WORDS", "coverage_reference", "explain_coverage", "unaccounted_positions", "words_from_reference"]
