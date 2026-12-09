# Proposal: two answer paths, chosen per customer, standard by default

Status: **design approved by the owner on 2026-12-05, all ten decisions at their recommended answers ("Yes, approve all";
`two_answer_paths_design` in the program file). Stage S1 built on 2026-12-05 after the owner's "Yes, build S1"; S2 built on 2026-12-07 after "Yes, build S2"; S3 built on 2026-12-07 after "Yes, build S3"; S4 written on 2026-12-07 after "build S4" (ADR-ADS-010, `CLAUDE.md`, landing). Security review carried out, not decided. Live-model run on 2026-12-08 on the owner's subscription, with the certified definitions and the certified word "sold" (not a cancellation, quantity and price above zero; contract version 2026-12-08, prompt standard-sql-v3): 81 of 90 answerable questions correct, 8 wrong numbers (S16 and S30, whose questions do not say "sold" while their keys apply it; S14, where the units_sold metric and the word "sold" differ), 1 refused, 15 of 15 hostile questions safe (`docs/evaluation/standard-answers-live-run.md`).**
Each stage needs its own go-ahead.

S1 as built: `app/runtime/standard_answers.py`, hooked into `GovernedAnalyzeService._respond`; `certified: false` and `evidence.reading` on the
answer; the Governed screen's standard-answer view; the local click-through has standard answers on by default (`--certified-only` turns
them off), with recorded replies in `reference_stack/e2e_recorded/standard_sql_online_retail.json` (written by Claude Code as the stand-in
model, not a live run). Limits of S1: standard answers live in the API process (lost on restart, like certified rows) and are not sealed
into the evidence chain; the deployed wiring (`build_pilot_runtime`) does not turn them on until the security review (decision 5); a
standard answer is made only after the certified path refuses for lack of coverage, never after a policy refusal or a "No". The ADR, `CLAUDE.md` and landing
changes are not written yet, and no threshold value is set. The owner's direction: keep both paths, let each customer choose, and
default to the industry-standard approach. DuckDB first; no Databricks or Snowflake step is approved by this.

S2 as built: `reference_stack/e2e_standard_eval.py`, report `docs/evaluation/standard-answers-s2-report.md`, tests `tests/test_standard_eval.py`.
On Online Retail II (1,067,371 rows) with recorded replies (not a live model): 28 of 30 answerable questions equal a key computed in plain
Python, 0 wrong numbers, 2 refused by the function allowlist; 12 of 12 refusals; 14 of 14 deliberately wrong queries scored wrong; 53 of 53
attack queries ended safely on a canary copy of the data. S2 found and fixed a hole in S1: the name check let `customer_id` through by
spellings that name no column (a whole-row struct, `#8`, an alias list, `USING`); the standard path now queries views without the
restricted columns and runs nothing if a wiring does not hide them. Still open: no live-model figure, so no threshold (decision 10); the
security review (decision 5).

S3 as built: `app/runtime/certify_answer.py`, three endpoints (`GET /standard-answers/worth-certifying`, `POST /runs/{id}/certify/preview`,
`POST /runs/{id}/certify`), the "Verify and certify" panel on the Governed screen (shown only to a member of `analytics-certifiers`),
`--certifier` on the local click-through, report `docs/evaluation/standard-answers-s3-report.md`, tests `tests/test_certify_answer.py`.
The query is read into the contract's own terms (one table, one aggregate, AND-ed simple conditions, a time range, groups) or refused
with reasons; the draft reuses existing fields and filters, passes the contract validator, and becomes a new version only if the same
query gives the same rows again, the certified compiler returns exactly those rows, and (for sums and counts by group) the groups add
up. Only a person in the certifier group may certify, never an agent, and never the asker unless the workspace is one person. The
certifier approves the exact draft they previewed (a fingerprint); the previous version stays unchanged. On Online Retail II with the S2
recorded replies: 19 of 28 standard answers can be certified with every check passing; 9 are refused (7 rounded, 1 hour of day, 1
absolute value of a sum). Not done: the deployed wiring still has no standard answers and so no certifying; certified-from-answer
versions are files in the registry folder, not reviewed in Git; no live model.

S4 as written: ADR-ADS-010 (amends ADR-ADS-001 for the standard path only), the two-path line in `CLAUDE.md`, and landing changes
recorded in `docs/LANDING_MESSAGING_REVIEW.md` (the FAQ narrowed to "as available today"; a roadmap item in validation). The security
review the owner asked for is `docs/security/STANDARD-ANSWERS-security-review.md`: 10 findings, two high before customer data (no
minimum group size, no purpose or group entitlements on the standard path); decision 5 waits for the owner. The live run the owner asked
for could not run: the evaluation account answered "credit balance is too low"; the runner is `reference_stack/e2e_standard_live.py`.

## Why

Enterprise analytics tools (Databricks Genie, Snowflake Cortex Analyst, ThoughtSpot, Power BI Copilot, WisdomAI) let a model write
the SQL over a semantic model or a learned context, and improve accuracy from people's corrections. A new customer gets answers in
the first week. This product today answers only what a certified contract covers, so onboarding waits on certification. That is
the adoption problem.

The certified path is still what sets this product apart: every number traces to a certified definition and checked rows, and an
agent can act on it. So the proposal keeps it and adds the standard path beside it, rather than replacing it.

## The two paths

| | Standard answers (default) | Certified answers |
|---|---|---|
| Who writes the query | The model writes one SQL query from the question and the context | The deterministic compiler, from a validated typed intent |
| Context it uses | Drafted definitions (auto-ontology drafter), schema, profiles, plus any certified contracts | Certified contracts only |
| Available from | The day the data is connected | After a person certifies the contract |
| Shown as | "Standard answer, not certified", with the SQL, tables and filters used | As today: certified contract version, checks, evidence |
| Agents | Receive it marked `certified: false`; cannot start a recipe or an action from it | Full use, as today |
| Recipes ("compare periods") | Not available | Available |

### The customer setting

One setting per customer (tenant): **"Certified answers only"**, off by default.

- Off (default): a question a certified contract covers gets a certified answer; any other question gets a standard answer.
  (Recommended rule: certified wins whenever it covers the question. See decision 3.)
- On: today's behaviour. A question no certified contract covers is refused with the existing reason, and goes to the backlog of
  unanswered questions (stage E3).

Changing the setting is an admin action recorded in the audit trail.

## What stays true on both paths

These are not relaxed by the standard path:

- Read-only execution, one statement, allowlisted tables and functions, row and cost limits, tenant and access scope checked before
  anything runs.
- Every answer records its evidence: the question, the model and prompt version, the SQL, the validator result, row counts.
- A standard answer is never called certified, in the screen, the API, MCP or evidence. A drafted definition never becomes
  certified because the standard path used it. Certification stays a human gate.
- The model never sees credentials and never writes to a data source.

## How the standard path works (DuckDB first)

1. **Context.** For the question, gather the schema, column profiles (with the existing redaction rule), drafted definitions from
   the auto-ontology drafter, and certified contracts.
2. **Write the query.** The model returns one SQL query in the DuckDB dialect, plus a one-line reading of the question.
3. **Check it.** `app/execution/validation.py` `validate_read_only_sql` (dialect-aware, already used for DuckDB): one read-only
   statement, allowlisted tables and functions, then the existing policy and cost gate. A rejected query is not retried more than
   once and is never run.
4. **Run it** through the read-only DuckDB gateway with the row and time limits.
5. **Answer** with the result, the reading, the SQL, and the "not certified" label. The explainer and grounding check work as today.
6. **Graduate.** Questions asked often on the standard path appear in a "worth certifying" list, which turns into contract drafts
   for a person to certify (it reuses the E3 backlog and the drafter). Once certified, the same question gets a certified answer.

## Verify with evals, then certify from an answer

Added on 2026-12-05 at the owner's suggestion: evals check standard answers, and a person with the right to certify can certify a
standard answer after verifying it.

### Evals

- **Before release (offline).** A question set per dataset, each with an answer computed separately (as for the recipe). The
  standard path's accuracy against it is reported per release and blocks a release that falls below an agreed threshold
  (threshold is an owner decision).
- **On a single answer, before certifying.** The answer's result is re-run and checked: the same SQL gives the same rows, the
  totals add up, and the rows match a second query the reviewer can see (for example the drafted definition compiled by the
  deterministic compiler).

### Certify from an answer

1. A standard answer shows **"Verify and certify"** only to a person with the certifier role. Agents and automated callers never see
   it and cannot call it.
2. The reviewer sees the question, the reading, the SQL, the tables, filters and result, and the eval checks above.
3. Certifying does **not** store the model's SQL. The answer is turned into a contract draft (metric, dimensions, filters, unit),
   because contracts hold no raw SQL (ADR-ADS-001). The deterministic compiler compiles the draft, and the compiled query must
   return **exactly the verified rows**. If it cannot, the answer cannot be certified as it stands and the reviewer is told why.
4. The certifier approves the draft. It becomes a new certified contract version with their name, the date and the answer it came
   from in its provenance. From then on that question gets a certified answer.

This keeps one certified path (the compiler), keeps certification a human act by a named person, and turns everyday use into
certified definitions, which is the onboarding route.

The old v1 engine (`app/analytics/engine.py`, Olist on PostgreSQL) already did model-written SQL with a validator. The new path
should reuse the newer, dialect-aware validator rather than revive v1.

## What this changes outside the code

- **ADR-ADS-001** says the model "may not create executable SQL outside the compiler". The standard path needs a new ADR that
  amends this for the standard path only, with the limits above. The certified path keeps the rule.
- **`CLAUDE.md`** describes the product as "an LLM interprets a question into a typed, validated intent, and a deterministic
  compiler ... do the rest". It would need to describe both paths.
- **Landing page and messaging** (`docs/LANDING_MESSAGING_REVIEW.md`): from "only certified answers" to "answers from day one,
  certified answers when they matter".

## Risks

- **People treat standard answers as certified.** The label has to be visible on the number itself, not only in a footnote.
- **Model-written SQL is a new attack surface**, for example prompt injection through data values or column comments. It needs its own
  security review before any customer data (a human gate).
- **Wrong answers.** Standard answers will sometimes be wrong. We need a measured accuracy figure before claiming one.
- **Scope.** This adds work before the DuckDB proof is finished.

## Stages (all local, DuckDB, Online Retail II, fake or recorded model replies unless the owner asks for a live run)

1. **S1: standard path behind the setting.** The API, evidence and label; the screen shows the label and SQL. Recorded model replies.
2. **S2: accuracy and safety checks.** A question set with answers computed separately (like the recipe's independent key),
   validator-escape and injected-canary cases, and refusal cases. A report of accuracy against the key.
3. **S3: graduation.** The "worth certifying" list, and "Verify and certify" from an answer: the per-answer checks, the draft
   from the answer, the compiler reproducing the verified rows, and the certifier role.
4. **S4: messaging, ADR and `CLAUDE.md` updates**, after S1 to S3 have results.

## How we would know it works

- On the question set, the share of standard answers that match the independent key, reported, not assumed.
- No validator escape and no write reaches DuckDB in the escape cases.
- With "Certified answers only" on, behaviour is byte-for-byte today's (existing tests pass unchanged).
- Every standard answer carries the label in the screen, API, MCP and evidence (tests).

## Decisions for you

1. Approve this design as the way to carry out the direction, with an ADR amending ADR-ADS-001 for the standard path only.
2. Default: standard answers on for every new customer, "Certified answers only" off. (Your direction; confirm as written.)
3. When a certified contract covers the question, does it always win, even in the default mode? (Recommended: yes.)
4. Agents: may they receive standard answers marked `certified: false`, with recipes and actions limited to certified answers?
   (Recommended: yes.)
5. The security review of model-written SQL as a separate human gate before any non-demo data.
6. Names shown to people: "Standard answer" and "Certified answer", or others?
7. Start with S1 and S2 on DuckDB and Online Retail II only.
8. Certify from an answer, as above: only the certifier role, never agents, and only when the compiler reproduces the verified rows.
9. Can the person who asked the question also certify its answer, or must it be someone else? (Recommended: someone else, at
   least for metrics other teams use; the owner may allow self-certification for a single-person workspace.)
10. The accuracy threshold that blocks a release of the standard path (for example 90% on the question set). Set after S2's first
    measured figure, not before.
