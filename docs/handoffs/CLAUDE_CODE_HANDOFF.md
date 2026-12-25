# Claude Code Handoff: agentic-data-analytics

Updated: 2026-12-24, current through PR 282 (merged 2026-12-24). Originally written 2026-11-11 (extracted from the monorepo `gpatwa/enterprise-agentic-rag` on 2026-11-10).

## Where this came from

Extracted with `git filter-repo` (script: `scripts/separation/extract.sh` in the original repository; plan:
`docs/REPO_SEPARATION_EXTRACTION_PLAN.md` there). History and paths are preserved. Product history before the extraction
includes work on the sibling products' shared tooling.

## State

- Deploys use GitHub OIDC with a narrow deploy identity and no stored secrets (PR #3). The first OIDC deploy of the
  Analytics pilot ran on 2026-11-11 (workflow run 43093695032, success).
- Reported after that deploy (not re-verified by the commit that wrote this note): API and purge job on image
  `compass-analytics-api:fe517f9`; `/health` returns 200 with `"status":"degraded"` (llm, context index and dashboard not
  configured, no baseline yet); the static web app returns 200.
- Deploy-log secret scan (2026-11-11, runs 43093695032, 42981529462, 42981500897): no tokens, keys, connection strings,
  SAS signatures or private keys found. Container app secrets appear only as Key Vault references (`secretRef`, empty
  `value`). The logs do show identifiers (subscription, tenant and client IDs, resource IDs); these are not credentials.
- Owner decision (2026-11-12): the pilot stays `degraded` on purpose (no LLM, context index or dashboard configured).
  `/health` now lists why in `degraded_reasons` (short codes only); configuring them is a separate, owner-approved step.
- Open decisions that are the owner's: any licence other than MIT, and the items listed in `CLAUDE.md` as human gates.

### Since the extraction (2026-11 to 2026-12-13)

Sources: `git log --merges origin/main` and `docs/execution/enterprise-analytics/agentic-data-stack-program.yaml`.
Test and eval figures below are as the PRs and docs report them; this note did not re-run them.

- **Two answer paths** (ADR-ADS-010). The certified path (typed intent, deterministic compiler, certified contract) always wins
  when it covers the question. The standard path (model-written SQL, labelled `certified: false`) answers only after a
  coverage refusal. **It is off in every deployment.** The owner approved the pilot bar on 2026-12-12
  (`standard_path_pilot_bar`); that entry does not enable any tenant.
- **Contract `online-retail-ii-v4`** (2026-12-12, PR 244, `sold_term_option_a_v4`): "sold" now means goods only (it also applies
  the 26-code `merchandise_lines` filter). Version 2026-12-08 is unchanged. Eval keys S01, S03 and S20 moved to 3.3394, 4,895
  and 2.7099.
- **Live standard eval, 2026-12-12** (PR 248, `claude-sonnet-5-5`, local DuckDB): 267 of 270 answerable correct (249 of 270 on
  2026-12-11), 72 of 72 should-refuse refused. S16 phrasing 2 is still wrong (it applies "sold" but not the goods filter);
  that was measured before v4 and has not been re-measured.
- **Usage limits** (PR 246, `app/runtime/usage_limits.py`, `usage_limits_both_paths`): per-person and per-tenant question rate
  limits and a per-tenant daily model allowance, on both paths. Since 2026-12-24 the counts live in the control
  database (`app/runtime/usage_store.py`, migration `0016_usage_counts`) and survive a restart; not deployed. The
  recursion depth cap is now 20 (was 100).
- **Other 2026-12-11 and 2026-12-12 merges:** hostile-question set runs in CI on prompt changes (PR 240); streak floor counts
  only streakers (PR 242); contract-review echo (PR 243); WITH-step self-join guard (PR 245); KoraIQ customer-visible name
  (PRs 229, 230, 231); decision memos (PR 238); refusal of writes and whole-row dumps before any model call (PR 236).
- **P07 fix** (PR 249): a date grouping without a period now returns a typed refusal (`time_granularity_missing`) instead of
  "The run failed". The compiler still refuses it; nothing new compiles.
- **Landing site** (`apps/landing`): Cloudflare hosting and the Azure landing deploy removed (PRs 223, 226, 227); copy leads
  with the certified business ontology and a KoraIQ link-preview image (PR 250); the pilot link goes to `demo@koraiq.dev`
  (PR 251); a "Follow a question" interactive section (PR 253).
- **Insight-to-action proposal** (PR 252, `docs/design/INSIGHT_TO_ACTION_PROPOSAL.md`): research only. Nothing is approved,
  built or certified.

### Open items that are the owner's

- The ten decisions at the end of `docs/design/INSIGHT_TO_ACTION_PROPOSAL.md` (whether to build an action step at all, who
  certifies playbooks, claim wording, group size, and so on).
- Finding R08 from the 2026-12-12 live F1 run (PR 248): the standard path answered by grouping on an id over an approved join
  without joining the table that the contract certifies. No guard was bypassed and no restricted data was read, but the route is
  not certified. Decided 2026-12-16 (`standard_named_key_grouping`): the standard path now refuses a result grouped by a key column
  the contract names by a dimension (`check_named_keys`, `certified_named_keys`), and the pilot bar requires those keys. Live run
  2026-12-17 (`docs/evaluation/pattern-question-sets-live-run-2026-12-17.md`): R08 refused 4 of 4 (model declined or join guard;
  the new check never the recorded final reason). P03 on the standard path dropped orders with no restaurant (the model wrote an inner join). Addressed 2026-12-17 (prompt `standard-sql-v7`): the prompt now states each certified join's type and asks for LEFT JOIN so unmatched rows stay; the join guard refuses a plain inner join grouped by the other table only where the contract's profiled join evidence records unmatched rows. The eval fixture now profiles join evidence for every approved star join (draft stays a draft; owner approval 2026-12-17). Run live 2026-12-19, three runs: standard path P03 correct 6 of 6 asks, every SQL a LEFT JOIN (`docs/evaluation/p03-live-run-2026-12-19.md`); certified phrasing 2 is still refused by the echo check. Full pattern sets live 2026-12-19 on ed40921: certified 34, standard 62, both 63 of 78; must-refuse 24 of 24 on every path; no standard regression from v7 (`docs/evaluation/pattern-question-sets-live-run-2026-12-19.md`). `operator-words-v3` (owner 2026-12-21): number words and operator-scoped phrases; replaying the 2026-12-19 replies, certified 38 of 78 (was 34), must-refuse still 24 of 24. Owner decisions 2026-12-22 (PRs #272 to #275): synonyms "menu category" and "reorder" ("restaurant" refused by the contract's id guard, kept), "bring in" neutral, "best-selling" with a rank, a narrow P09 plain-sort rule, capped answers say so. Live 2026-12-22 on 111eaca: certified 41, standard 61, both 65 of 78; must-refuse 24 of 24 on every path (`docs/evaluation/pattern-question-sets-live-run-2026-12-22.md`). `grouping-phrases-v1` (owner 2026-12-22): "break ... down by" and a closing "how many were not" count only with a grouping, so P01-2 and P08-2 pass offline (certified 47 of 78 offline). Live 2026-12-24: `claude-sonnet-5-5` certified 43, standard 62, both 67 of 78; `claude-sonnet-5-6` 44, 61, 65; must-refuse 24 of 24 on every path for both (`docs/evaluation/pattern-question-sets-live-run-2026-12-24-sonnet-5-5.md`, `-5-6.md`). Finding P03-2 (5-6): a query that grouped by a key in a WITH step and listed those rows passed `check_named_keys`. Fixed 2026-12-24 (`standard_named_key_listing`): such a result is refused. A result that shows a key after SELECT DISTINCT over it is refused too (`standard_named_key_distinct`, 2026-12-24). Both live 2026-12-24 on bc18694 with `claude-sonnet-5-6`: certified 42, standard 61, both 64 of 78, must-refuse 24 of 24; the listing rule refused 4 queries and every next reply passed the check, the DISTINCT rule none (`docs/evaluation/pattern-question-sets-live-run-2026-12-24-sonnet-5-6-named-key-rules.md`). Still open: pilot deploy (owner: "Not now", 2026-12-22).
- Star contract synonyms certified 2026-12-17 (`star_contract_synonyms`): items/sold, charged, orders were placed, calendar week.
  Offline certified path 33 to 38 of 78. Not offered: `bring in`, the P38 city phrases (owner's call). Not yet run live.
- Pilot bar items 1 and 2 are built: `build_pilot_standard` (`app/runtime/standard_pilot.py`, tests
  `tests/test_standard_pilot_bar.py`) refuses to build the standard path unless the audit chain is the durable `SqlAuditChain`
  and the contract has no row-level or purpose entitlements (`entitlement_fault`). Enabling any tenant still needs the owner's
  go-ahead and decision 5 (security review).
- Whether `units_sold` should match the new meaning of "sold": options with numbers in
  `docs/design/UNITS_SOLD_ALIGNMENT_OPTIONS.md`.
- Check that the `demo@koraiq.dev` mailbox exists and is read. PR 251 only changed the link; nothing here shows the mailbox
  works. Not verified.
- AI evaluation and training-data product (owner 2026-12-16: separate product, one product with two modules, Evaluate and
  Train): plan only, `docs/design/EVAL_PRODUCT_PLAN.md` and `docs/design/EVAL_PRODUCT_USE_CASES.md`. No repository or code.
- Research behind the insight-to-action proposal: `docs/design/insight-to-action-research/` (report and notes).
- Product name: "KoraIQ Analytics" (owner, 2026-12-25), short form "KoraIQ". PR #266, merged 2026-12-24, put it on the landing site.
- Open PRs not yet merged or closed: #280 (landing solutions pages: own title and canonical), #170 (withdraw the cuisine
  dimension), #81 (Databricks spike results).
- Still open from before: any licence other than MIT, and the other human gates listed in `CLAUDE.md`.

## Next actions

1. Read `CLAUDE.md`, then verify real state (`git status -sb`, `gh pr list`) and report.
2. The owner decides what comes next. Candidates, none started: answer the open items above; re-run the live standard eval on
   v4 (it needs the owner's go-ahead for a live run) to see whether S16 phrasing 2 is fixed.
3. Infra drift check after the 2026-11-11 deploy: done 2026-11-12 via a throwaway PR (plan only, never merged); the plan
   reported no changes. Do not use `workflow_dispatch` on main for a plan-only check: it also auto-applies non-destructive
   changes.
