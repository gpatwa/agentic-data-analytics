# ADR-ADS-010: A labelled standard-answer path beside the certified path

Status: Accepted as design by the owner on 2026-12-05 (`two_answer_paths_design`); built locally as S1 to S3. **Not enabled in any
deployment**: the security review (`docs/security/STANDARD-ANSWERS-security-review.md`) has open findings and decision 5 is not decided.
Date: 2026-12-07
Amends: ADR-ADS-001 ("It may not create executable SQL outside the compiler"), for the standard path only.

## Context

ADR-ADS-001 keeps the model out of SQL: it extracts a typed intent and a deterministic compiler writes the query from certified
definitions. That is safe, but a new customer has few certified definitions, so most questions are refused at first. The owner's
direction (2026-12-05): keep both paths, let each customer choose, and default to the industry-standard approach, in which a model writes
the query. Design: `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`.

## Decision

1. **The certified path is unchanged and always wins.** When a certified definition covers the question, the compiler answers; the
   model writes no SQL. Everything ADR-ADS-001 says still holds for it.
2. **A standard path may run model-written SQL, only after the certified path refuses for lack of coverage.** Never after a policy or
   privacy refusal, never after a person's "No, that is not what I meant", and never for a tenant with "Certified answers only" on.
3. **A standard answer is never presented as certified.** The server sets `certified: false` on the outcome; the screen labels the
   number, shows the model's reading and the SQL; agents get the same field. Recipes and actions use certified answers only.
4. **The model-written query is bounded by the engine, not by trust in the model**: one read-only statement, a function and table
   allowlist, the permitted columns copied into memory with the restricted and confidential ones removed and no file readable by the
   engine (the path refuses to run if a wiring does not do both; N1 of the security review read a hidden column from the file before),
   external access off, configuration locked, cost, time, memory and row caps. The model sees column names and types, the certified
   vocabulary and the question; never a row.
5. **Graduation to certified needs a person.** "Verify and certify" turns a standard answer into a new contract version only for a
   member of the certifier group, never an agent, not the asker (unless the workspace has one person), for the exact draft previewed,
   and only if the certified compiler reproduces the verified rows.
6. **Off in deployments until the security gate.** `build_pilot_runtime` wires no standard path, and so no certifying, until the owner
   records decision 5 and a release threshold (decision 10).

## Consequences

- The product description changes from "the model never writes SQL" to "the model never writes SQL for a certified answer". Landing copy
  says model-written SQL is not run in the product as available today, and lists standard answers on the roadmap as in validation.
- New attack surface, reviewed in `docs/security/STANDARD-ANSWERS-security-review.md`. Before customer data: a minimum group size and
  purpose and group entitlements on the standard path (F1, F2); standard answers sealed into evidence (F3); certifying through a Git
  review rather than a live install (F8).
- Accuracy is measured, not assumed. With recorded stand-in replies: 28 of 30 correct, 0 wrong numbers
  (`docs/evaluation/standard-answers-s2-report.md`). No live-model figure yet.

## Alternatives considered

- **Certified only (today).** Safest; refuses most questions for new customers. Kept as the per-customer setting.
- **Model-written SQL everywhere.** The industry default; loses the guarantee for numbers that matter. Rejected: certified wins when it
  covers the question.
