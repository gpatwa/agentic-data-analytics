# Standard answers, stage S3: "Verify and certify" (DuckDB, Online Retail II)

Design: `docs/design/TWO_ANSWER_PATHS_STRATEGY.md` (approved 2026-12-05; S3 go-ahead `standard_answers_s3_build`, 2026-12-07).
Code: `services/analytics-api/app/runtime/certify_answer.py`; tests `tests/test_certify_answer.py`; web `apps/analytics-web/src/governed/certify.ts`.

**What the model was.** The S2 recorded replies (written by Claude Code as a stand-in), not a live model. Nothing here measures a real
model. What this shows is which standard answers the certify step can turn into a certified definition, and that the certified compiler
then gives the same rows.

## What it does

1. **Worth certifying** (`GET /standard-answers/worth-certifying`, certifiers only, read-only): standard answers grouped by query, most
   asked first, each marked whether it could become a definition.
2. **Preview** (`POST /runs/{id}/certify/preview`, writes nothing): the query is read into the contract's own terms (one table, one
   aggregate, simple conditions joined by AND, a time range, groups), or refused with reasons. The draft reuses existing fields, filters
   and dimensions, adds what is missing, and must pass the contract validator. Then three checks:
   - the same query gives the same rows again;
   - the certified compiler, from the draft, returns exactly the answer's rows;
   - for sums and counts by group with no row limit: the groups add up to the total.
   The preview returns a fingerprint of the exact draft, query and names.
3. **Certify** (`POST /runs/{id}/certify`): only a person (never an agent or delegated caller) in `analytics-certifiers`, and not the
   person who asked unless the workspace has one person. The fingerprint must match the preview and the checks must pass again. The
   result is a new contract version (date plus counter) with provenance: who certified, when, the question, the reading, a hash of the
   query, model and prompt versions, the previous version and the check results. The previous version is unchanged.

The Governed screen shows a "Verify and certify" panel on a standard answer only when the signed-in person is a certifier. The local
click-through takes `--certifier` (the dev sign-in joins the certifier group in a one-person workspace; files are written only under the
work folder).

## Results on Online Retail II (1,067,371 rows)

Of the 30 answerable S2 questions, 28 had a standard answer (S09 and S12 were refused by the function allowlist in S2).

| Result | Count | Questions |
|---|---|---|
| Can be certified, every check passed | **19 of 28** | S02 to S05, S07, S11, S14 to S17, S19, S21 to S26, S28, S29 |
| Refused: the answer is rounded (a certified number keeps full precision) | 7 | S01, S06, S08, S10, S20, S27, S30 |
| Refused: an hour-of-day output is not a column or a time grain the contract has | 1 | S13 |
| Refused: the absolute value of a sum is not one aggregate | 1 | S18 |

End to end, certify and then ask again:
- S28 ("Sales of stock code 85123A") with the confirm-the-reading step off: the same question got a **certified** answer with the same rows.
- S14 needed the confirm-the-reading step on: its words ("units", "sold") do not match a contract name as whole phrases, so the coverage
  check refuses before the new metric is used. After confirming, the certified answer had the same rows.

Lesson: with the confirm step off, a certified definition from an answer is only reached when the question's words match its name.
The certifier picks the name; synonyms can be added, but the contract validator refuses ones that overlap other names or contain a
grouping word ("by").

## Not done

- No live model; no threshold (decision 10); the security review of model-written SQL (decision 5) is still open.
- The deployed wiring (`build_pilot_runtime`) has no standard answers and so no certifying (503 `certify_not_configured`).
- A certified-from-answer version is a file in the registry folder the compiler reads; it is not reviewed in Git, and standard-answer
  records live in the API process (lost on restart).
- Rounded answers could be certified by dropping the rounding before comparing; not built.
