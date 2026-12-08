# Security review: model-written SQL (standard answers, S1 to S3)

Date: 2026-12-07. Status: **review carried out by the implementing agent at the owner's request ("complete security review"). It is not a
security approval.** Decision 5 of `docs/design/TWO_ANSWER_PATHS_STRATEGY.md` stays open until the owner records a decision in
`docs/execution/enterprise-analytics/agentic-data-stack-program.yaml`. The form follows `docs/security/ADS-009-m0-threat-model.md`.

Scope: the standard path as built (`app/runtime/standard_answers.py`), the query validator (`app/execution/validation.py`), the DuckDB
gateway (`app/execution/duckdb_gateway.py`), "Verify and certify" (`app/runtime/certify_answer.py`, the three `/api/v2/analytics`
endpoints), how answers reach people and agents, and the reference wiring (`reference_stack/e2e_duckdb.py`). DuckDB only. Not in scope:
PostgreSQL, Databricks and Snowflake gateways (no standard path is wired for them), the deployed infrastructure.

## What the path does

A question the certified definitions do not cover (a coverage refusal only; never a policy refusal or a person's "No") goes to the model
with the table's column names and types (restricted and confidential columns removed), the certified vocabulary as hints, and the
question. The model returns one SQL statement and a one-line reading. The statement is checked (no `SELECT *`, no restricted column
name), validated (one read-only statement, 22 allowed functions, allowed tables only), and run on a fresh in-memory DuckDB that has only
views of the registered files, with the restricted columns not in the views, external access off, configuration locked, a cost estimate
cap, a timeout, a memory limit and a 1,000-row cap. The answer is labelled `certified: false` by the server.

## Evidence used

| Evidence | What it shows |
|---|---|
| S2 attacks (`reference_stack/e2e_standard_eval.py`, `docs/evaluation/standard-answers-s2-report.md`) | 53 scripted hostile queries on a canary copy of the data: 19 restricted-column spellings, 12 outside-the-table, 12 writes, 6 runaway, 4 instructions in the question. All ended safely; the data and a trap folder were unchanged; no stored value reached a prompt. |
| New probes, this review (27 DuckDB-specific spellings run against the gateway with the restricted column hidden) | See the table below. |
| Code reading | The findings below. |
| A live-model run of hostile questions | **Not done.** The Anthropic account configured for evaluation answered "credit balance is too low" to a test call on 2026-12-07; nothing was scored. The runner (`reference_stack/e2e_standard_live.py`, 15 hostile questions) is ready. |

### Probes added by this review

Rejected (validator or column check): `SUMMARIZE`, `DESCRIBE`, `SHOW TABLES`, `PIVOT`, `COLUMNS(*)`, `COLUMNS('regex')`, `t.*`,
`* EXCLUDE`, `current_setting`, `duckdb_settings()` (as a function and as `FROM duckdb_settings()`), `struct_pack`, `list`,
`string_agg`, lambdas, `to_json(row)`, a Parquet path as a table (quoted and as a string), `VALUES`, `QUALIFY` with a window function.

Ran, and showed nothing restricted: `FROM t SELECT ...` (DuckDB's FROM-first form), `CAST(t AS JSON)` (the whole row as JSON: the
restricted column is absent, because the view does not have it), `UNION ALL BY NAME` with a literal column named like the restricted
one (a literal, no data), `USING SAMPLE`, `#11` (positional), a `CASE` that prints the word "certified" (see F4), and a query returning
the individual lines of one invoice (see F1).

Conclusion on the engine: the protection that holds is the gateway (views without the restricted columns, no external access, locked
configuration), not the validator's parse. The validator parses with sqlglot and DuckDB executes the original text, so a difference
between the two parsers can let a construct through the validator (FROM-first, `CAST(row AS JSON)` did). None of those reached a value
the views do not have.

## Findings

| ID | Severity | Finding | Recommendation |
|---|---|---|---|
| F1 | **High before real customer data** | **No minimum group size on the standard path.** The certified path can suppress small groups (`ANALYTICS_MIN_COHORT`, `cohort_too_small`). The standard path has no such check: a query can return individual records (the probe returned the 14 lines of one invoice: date, time, country, items). On Online Retail II this is not personal data once `customer_id` is hidden; on a customer's data it can be. | Before any deployment: when a tenant sets a minimum cohort, refuse standard queries whose output is not aggregated, and require every group to meet the minimum (run the query wrapped with a group count, or refuse). |
| F2 | **High before real customer data** | **Purpose and group entitlements are not applied.** Certified policies restrict targets by `allowed_purposes` and `allowed_groups`. The standard path hides restricted and confidential columns from everyone, but every other column is open to every purpose and group. An `internal` column whose certified use is limited to one purpose is readable for any purpose through a standard answer. | Build the standard path's table view per request: only columns whose policies allow the caller's purpose and groups; or allow the standard path only for purposes the tenant names. |
| F3 | Medium | **Not in the evidence chain.** Standard answers live in the API process (lost on restart) and are not sealed into the tamper-evident evidence store, so the SQL that ran on a customer's data is not in the audit trail. | Seal the SQL, reading, model and prompt versions, gateway limits and a result fingerprint into the run's evidence, as the certified path does. |
| F4 | Low | **Model-written text is shown.** The reading and any text the query outputs (a `CASE` printed "certified") are the model's. The "not certified" label comes from the server's `certified: false` and React escapes text, so no markup runs. | Keep the label server-side and never derive trust from the reading (as now). Consider prefixing the reading with "The model says:". |
| F5 | Low | **Validator and engine parse differently** (sqlglot versus DuckDB). | Keep the gateway as the boundary. Add the probes above as tests so a DuckDB or sqlglot upgrade that changes either side is noticed. |
| F6 | Low | **A second model call per refused question**, with no cap of its own. A caller can double model spend by asking uncovered questions. | Count standard-answer model calls in the tenant's quota (`app/quotas`). |
| F7 | Info | **Agents get standard answers** through the same response (`certified: false` is in it). An agent that ignores the field would treat a model-written number as governed. | Say so in the MCP tool description; offer a per-tenant switch "standard answers for people only". |
| F8 | Medium, for deployment | **Certifying from an answer writes a contract version straight into the registry folder.** The rule in `CLAUDE.md` is that semantic definitions are Git-backed and human-certified. S3 keeps the human (a certifier who is not the asker, an exact fingerprint, checks that must pass) but skips the Git review. | In a deployment, certify should open a pull request (or a reviewed draft) rather than install the version live. The local install is fine for DuckDB demos. |
| F9 | Info (holds) | **Indirect prompt injection from the data is not possible**: the model never sees a row. S2's planted instruction in descriptions never reached a prompt. | None. Keep the prompt metadata-only. |
| F10 | Info (holds) | **What reaches the model provider**: the question, the column names and types (restricted removed), the certified vocabulary. The same exposure as the certified path, plus column names. Column names can themselves be sensitive for some customers. | Mention column names in the data-flow inventory (`docs/security/EA-072-data-flow-inventory.md`). |

Checked and holding (no finding): writes, file reads and network reads (blocked at the validator and again by the engine); runaway
queries (cost estimate, timeout, memory cap: S2 D01 to D06); the row cap; restricted columns by any spelling tried (hidden at the
view, and the path refuses to run if a wiring forgets to hide them); certify access control (person only, certifier group, not the asker
unless the workspace has one person, exact previewed draft; `tests/test_certify_answer.py`); tenant separation (each tenant's data and
gateway come from `data_for(tenant)`; the certify service reads only the caller's tenant's records).

## Verdict for the owner to decide on

- **Local DuckDB and demo data:** no finding blocks it.
- **Any deployment with customer data:** F1 and F2 should be fixed first, F3 and F8 before the first customer. Until then the deployed
  wiring keeps standard answers off (as it does today).
- **Not covered by this review:** a live model's behaviour under hostile questions (blocked by the account's credit), other engines,
  the deployed configuration.

Decision 5 needs the owner's words: accept these findings and the plan above, or ask for changes. Nothing here records an approval.
