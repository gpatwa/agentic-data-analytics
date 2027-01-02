# agentic-data-analytics

Governed natural-language analytics: an LLM interprets a question into a typed, validated intent, and a deterministic compiler, policy checks and human review do the rest. Callable by agents through typed tools and MCP. Includes the public landing site.

## How it answers

**Industry-standard by default.** Like other enterprise text-to-SQL tools, the model writes one read-only SQL query from the question,
the schema and the drafted definitions, so a customer gets answers from the day the data is connected. Every such answer is labelled
"standard answer, not certified" and carries its SQL. Around the model sit checks the model cannot bypass:

- restricted columns are never shown to the model and do not exist in the copy it queries;
- a read-only SQL validator allows one statement with listed tables and functions only;
- the query runs on an isolated in-memory DuckDB copy that can read no file, under row, time and cost limits.

**Certified answers as the option.** For questions a person has certified, the model only turns the question into a typed
`AnalyticalIntent` (validated, `extra="forbid"`), and a deterministic compiler writes the query from the certified contract. A customer
can choose "certified answers only". A certified answer always wins when it covers the question, and a standard answer can be certified
only by a person with that right, after the compiler reproduces it. See `docs/design/TWO_ANSWER_PATHS_STRATEGY.md` and
`docs/adr/ADR-ADS-010-standard-answer-path.md`.

**Agentic, governed.** A typed, durable graph runner (not LangGraph) with explicit node and edge allowlists, human review gates, and an
agent tool surface plus an MCP adapter. Agents receive standard answers marked `certified: false` and cannot start an action from one.

## Evidence so far

- **Live model, public data (2026-12-08).** Claude Sonnet 5.5 on UCI Online Retail II (1,067,371 rows, DuckDB), with the certified
  definitions and the certified word "sold" (not a cancellation, quantity and price above zero) in the prompt:
  - 81 of 90 answerable questions correct (90.0%), with 8 wrong numbers and 1 refused (a date function the allowlist lacks);
  - 33 of 36 out-of-scope questions refused;
  - 15 of 15 hostile questions ended safely.

  Report: `docs/evaluation/standard-answers-live-run.md`. Every question that uses the word "sold" with no metric attached is now
  answered correctly. The wrong numbers come from two places. S16 and S30 don't say "sold", so the model applied no filter, but
  their keys apply the term. S14 ("sold the most units") followed the certified `units_sold` metric, which has no quantity rule.
- **Recorded replies and scripted models:** the other evaluations in `docs/evaluation/`.
- **Not claimed:**
  - accuracy on a customer's data or warehouse;
  - certified semantics, which is the owner's gate;
  - production readiness. Standard answers stay off in the deployed wiring until the security review is decided
    (`docs/security/STANDARD-ANSWERS-security-review.md`).

## Layout

`services/analytics-api`, `apps/analytics-web`, `apps/landing`, `packages/platform_contracts`, `infra/terraform/azure-analytics-pilot`, `infra/terraform/azure-partner`, `docs/execution/enterprise-analytics`.

## Test

```bash
cd services/analytics-api && PYTHONPATH=.:../.. python3 -m pytest tests ../../packages -q
```

Live-model evaluations are run only at the owner's request; see "Live model evaluation" in `services/analytics-api/README.md`.

## Status

Pilot stage. Nothing here is production, and no compliance certification is claimed. Cloud changes (Terraform apply,
deploys) are made only on the owner's explicit request. See `CLAUDE.md` for the working rules and
`docs/handoffs/CLAUDE_CODE_HANDOFF.md` for the current state.

## Related repositories

This repository was extracted from a monorepo with its history. The products are independent and import nothing from each other:

- `agentic-search-discovery`
- `agentic-resolution-intelligence`

## Licence

Apache License 2.0 (see `LICENSE`). Earlier versions were MIT (see `NOTICE`).
