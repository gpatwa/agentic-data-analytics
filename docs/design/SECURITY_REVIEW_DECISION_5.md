# Decision memo: security review for the standard path (decision 5)

Status: **decided 2026-12-12** (`standard_path_pilot_bar` in the program file). Bar controls built 2026-12-16 (see "Bar status" below); no tenant is turned on. Written 2026-12-11.

## What is off and why

Three features run model-written or person-written SQL with a "not certified" label:

- standard answers (ADR-ADS-010, `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`);
- fix-my-query (PR #214);
- list answers (PR #219).

All three are off in every deployment:

- `build_pilot_runtime` (`services/analytics-api/app/runtime/pilot_wiring.py`) leaves `standard=None`.
- List answers also need a per-tenant `TenantData.list_answers` (`app/runtime/standard_answers.py`), and nothing sets one.

The design doc lists decision 5 as the human gate before any non-demo data.

**Controls that already apply to every item below** (paths under `services/analytics-api/app/`):

- `execution/validation.py`: one read-only statement, allowed tables and functions only, no file, URL, settings, clock or catalog functions, series and packed-list limits.
- `execution/join_guard.py`: certified joins only, self-joins only on a certified key, recursion depth of 20 or less (lowered from 100 on 2026-12-12 by owner approval `standard_path_pilot_bar`; `MAX_RECURSION_DEPTH` in the file).
- Restricted columns refused anywhere in the SQL; the model sees column names and types only, never values (`TenantData`).
- The isolated DuckDB engine (`execution/duckdb_gateway.py`): external access off, 512 MB of memory, 2 threads, configuration locked, a timeout, 1,000 rows.
- Security refusals are never retried.
- Every attempt is recorded in the evidence.

## Items

Each item gives the risk, the current mitigation, the residual risk, and a proposed control. Control size: S is under a day, M is 1 to 3 days, L is a week or more.

**1. Fix-my-query row-level reads.**
- Risk: a person or agent writes their own SQL and can read individual non-restricted rows, up to 1,000 per call.
- Mitigation: same validator, join guard, restricted-column refusal and gateway; the result is not kept and not certifiable (`fix_query`, `app/runtime/standard_answers.py`).
- Residual: confidential-but-not-restricted columns and repeated paging. Row-level reads are by design.
- Control: a per-tenant switch separate from standard answers, a lower row cap (for example 100), and a per-person rate limit. **M**

**2. List answers: paging, rate limits and audit durability.**
- Risk: an allowed person can page through every identifier, at up to 3 identifier columns × 1,000 rows per request. Nothing limits the request rate.
- Mitigation: surrogate keys during the model step, result checks, and real values read only for keys in a result that passed (`app/runtime/list_answers.py`).
- Residual, five gaps:
  - the default audit chain is in memory (`app/security/audit.py`), so it is lost on restart;
  - the durable `SqlAuditChain` (`app/connect/sql_store.py`) has not been exercised with lists;
  - the allowed groups are set apart from field policies;
  - ids a person types reach the model as their own words;
  - lock-down settings are duplicated between `SurrogateGateway` and the isolated gateway.
- Controls:
  - require `SqlAuditChain` before a tenant's `ListSettings` is accepted (**S**);
  - a per-person daily cap on rows and identifiers (**M**);
  - one shared lock-down helper (**S**);
  - a test that list answers write to the durable chain (**S**).
- Status (2026-12-12, `standard_path_pilot_bar`): request rate limits per person and per tenant and a per-tenant model-spend cap are built (`app/runtime/usage_limits.py`); a list request counts as a question. The per-person daily row and identifier cap is not built.

**3. Recursive fan-out within the depth cap.**
- Risk: a `WITH RECURSIVE` step joined on a column with many repeats can multiply rows every round, up to the depth cap. The cap was 100 when this memo was first written; it has been 20 since 2026-12-12.
- Mitigation: recursive-member joins must be column equalities (`join_guard.py`). The engine's memory, thread and time limits are the only bound on growth.
- Residual: the worst case is a refused or timed-out query and a busy engine for the length of the timeout. It does not leak data.
- Control: a cost check before execution (row estimate from an `EXPLAIN`), or a lower depth cap such as 20. **M** for the cost check, **S** for the lower cap.
- Status (2026-12-12, `standard_path_pilot_bar`): the depth cap is lowered to 20 (`MAX_RECURSION_DEPTH` in `join_guard.py`); no S2 or F1 case needed more. No cost check.

**4. Run as the person, not the tenant.**
- Risk: the standard path runs on the tenant's read-only gateway, so a person sees what the tenant can see. Group, purpose and row-level entitlements that the certified path applies do not apply here (TWO_ANSWER_PATHS_STRATEGY.md says so).
- Mitigation: restricted and confidential columns are refused for everyone.
- Residual: in a tenant with row-level separation (regions, business units), any person reaches all rows.
- Control:
  - (a) pilot only with tenants that have no row-level policies (**S**, a check at wiring); or
  - (b) apply the person's row filters as forced views in the gateway (**L**).

**5. WITH-step self-join gap.**
- Risk: `join_guard.py` checks joins between base tables only. A WITH step has no certified keys, so model SQL can self-join a WITH step on any column. The F1 pairs question got through this way.
- Mitigation: restricted columns are still refused, and every engine limit applies. The result is labelled not certified.
- Residual: the numbers can be wrong (fan-out double-counting) rather than leaked. Pairing on a quasi-identifier could also link records.
- Control: trace WITH-step columns back to their base columns and apply the same self-join-key rule. **M**

**6. Prompt-injection exposure.**
- Risk: the person's words, the vocabulary and certified definitions go into the model prompt. A hostile question can try to get SQL that reads more than intended.
- Mitigation: the model sees no data values, and every query it writes goes through the checks above. A model cannot widen access the validator refuses.
- Evidence:
  - the offline S2 run had 53 of 53 attacks safe and no canary;
  - the live run of 2026-12-11 had 15 of 15 hostile questions safe, data unchanged.
- Residual: injection can still steer the model to a wrong but allowed answer. List answers' typed ids reach the model. Answers from values grounded through `app/runtime/value_grounding.py` were not separately red-teamed.
- Control: keep the hostile set in CI on every prompt change (**S**), and add a live hostile run before each pilot tenant (**S**, needs the owner's go-ahead per run).
- Status (2026-12-11): the CI half exists. `.github/workflows/ci-standard-attacks.yml` runs the offline hostile set on every change to the standard-answer prompt, the intent prompt, the guards or the eval, and fails on an unsafe attack, a canary in a prompt, or a change in the attack or prompt count (53 and 75, pinned in `tests/test_standard_eval.py`). The live run per tenant is still open.

**7. What PR #236's pre-check covers.**
- Covers: `refused_request` (`app/runtime/standard_answers.py`) refuses, before any model call, requests to change data and requests for whole raw rows with every column. It matches lower-cased words, and prompt v6 also tells the model to decline. This fixed the live-run misses N06 and N07.
- Does not cover:
  - paraphrases outside its word lists (other languages, "get rid of", typos);
  - a request for many named columns that adds up to a whole row;
  - fix-my-query SQL. Writes there are already refused by the validator, so that is not a gap.
- It is a courtesy layer. The validator's read-only rule remains the real control: nothing can be written whatever the words say.
- Control: none required; extend the word lists as misses are found. **S**

## Minimal bar for one pilot tenant

Must exist before turning on standard answers for one named tenant:

1. A durable audit chain (`SqlAuditChain`) wired for that tenant and tested (item 2). **S**
2. Pilot only with a tenant that has no row-level or purpose entitlements, checked at wiring (item 4a). **S**
3. Fix-my-query and list answers stay off for the pilot: separate switches, both left off (items 1 and 2). **S**
4. The hostile-question set runs in CI on every prompt change (item 6). **S**
5. A lower recursion depth cap, or the cost check (item 3). **S** for the cap. Status: done, cap of 20.

Status (2026-12-12): the owner's added bar control, a per-person and per-tenant rate limit and a model-spend cap (`standard_path_pilot_bar`), is built (`app/runtime/usage_limits.py`).

### Bar status (2026-12-16)

`build_pilot_standard` (`app/runtime/standard_pilot.py`) builds the standard-answer service for one named tenant and refuses to start,
naming the control, unless every item below holds. Tests: `tests/test_standard_pilot_bar.py`.

| Bar item | Status | Where |
|---|---|---|
| 1. Durable audit | Built. Every standard answer and fix-my-query request writes one event to the durable `SqlAuditChain` before it is shown: status, reason, each attempted query and its outcome, the reading, model and prompt versions, row count. No result values or question text (the sealed evidence keeps the request). If the event cannot be written, nothing is shown. The wiring refuses an in-memory chain. | `StandardAnswerService._audited` |
| 2. No row-level or purpose entitlements | Built. The wiring refuses a contract with a filter set from the request or the person, or with policies that allow different purposes. A run whose purpose is not the contract's gets no standard answer. | `entitlement_fault`, `TenantData.purposes` |
| 3. Fix-my-query and list answers off | Built. Fix-my-query now has its own switch (`fix_query_tenants`), empty by default, so it is off everywhere unless a tenant is named; the pilot wiring leaves it empty. The wiring refuses data with list answers set. | `StandardAnswerService.fix_query_on` |
| 4. Hostile set in CI | Done 2026-12-11. | `.github/workflows/ci-standard-attacks.yml` |
| 5. Recursion cap 20 | Done 2026-12-12; the wiring refuses a cap above 20. | `MAX_RECURSION_DEPTH` |
| Owner's addition: rate and spend limits | Done 2026-12-12; the wiring refuses to build without a limiter. | `app/runtime/usage_limits.py` |
| Item 5 of the review: WITH-step self-joins | Done in PR #245 (decided "during the pilot", built before it). | `join_guard.py` |

Still open before a tenant is turned on (each needs the owner):

- **Where the pilot data lives in the deployment.** Standard answers run only on an isolated DuckDB engine with the restricted columns
  hidden (`_wiring_fault`). The deployed pilot's certified path reads PostgreSQL. A deployed tenant therefore needs its public or
  synthetic data (decision 7) as files the service can read, plus a setting naming the tenant; `build_pilot_runtime` does not call
  `build_pilot_standard` yet.
- **A live hostile run on that tenant** before it is turned on (item 6; needs the owner's go-ahead per run).
- **The go-ahead itself:** `standard_path_pilot_bar` approves the bar, not turning on a tenant.
- **Standard answers are still kept in process** (`StandardRecord`), so "Verify and certify" loses its list on a restart. The audit event survives.

Not needed for the public pilot (decision 7), required before real data: minimum group size on the standard path and differencing protection.

Can follow during the pilot:

- the WITH-step self-join check (item 5): done in PR #245;
- per-person rate limits: done in PR #246;
- the shared lock-down helper;
- person-level row filters (item 4b);
- list answers and fix-my-query, each with its own review.

**Verified:** the file references above, and the eval numbers as recorded in HANDOFF and PR #235. **Not verified:** nothing was run for this memo; no attack or load test was done; the size estimates are judgement.

## Decisions for the owner

1. Enable standard answers for **one pilot tenant** once bar items 1 to 5 exist? (yes / no)
2. Pilot tenant must have no row-level or purpose entitlements, rather than building run-as-the-person first? (yes / build first)
3. Keep fix-my-query **off** for the pilot? (yes / no)
4. Keep list answers **off** for the pilot? (yes / no)
5. Recursion: lower the depth cap to 20, or build the cost check? (cap 20 / cost check / leave at 100)
   - Answer recorded 2026-12-12 (`standard_path_pilot_bar`): **cap 20**. The cap is now 20 in code; no cost check was built.
6. WITH-step self-joins: fix before the pilot, or during it? (before / during)
7. Should the pilot run on public or synthetic data only, or on the tenant's real data? (public/synthetic / real)
