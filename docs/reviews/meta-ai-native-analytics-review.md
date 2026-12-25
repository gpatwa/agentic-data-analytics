# Review: Meta's published work on AI analytics agents

Date: 2026-11-29. Status: advice only. It approves nothing, certifies nothing, and starts no work. Every item below that touches
certified semantics needs the owner's explicit approval before any change (see `CLAUDE.md`, human gates).

## What was read

Three primary Meta sources, read in full:

1. *Scaling AI-Native Analytics Patterns at Meta*, Analytics at Meta, Oct 20, 2026
   (https://medium.com/@AnalyticsAtMeta/scaling-ai-native-analytics-patterns-at-meta-b29162cb46bf).
2. *Inside Meta's Home Grown AI Analytics Agent*, Analytics at Meta, Mar 30, 2026
   (https://medium.com/@AnalyticsAtMeta/inside-metas-home-grown-ai-analytics-agent-4ea6779acfb3).
3. *Creating AI agent solutions for warehouse data access and security*, Engineering at Meta, Aug 13, 2025
   (https://engineering.fb.com/2025/08/13/data-infrastructure/agentic-solution-for-warehouse-data-access/).

Not used: third-party summaries of Meta conference talks ("Data Maid", DEmate), which could not be checked against Meta's own text.
Limits: these are company write-ups with adoption numbers and no published accuracy or wrong-number rate. They support a design;
they do not prove it. Nothing here was run or re-measured by us.

## What Meta describes

- **Typed patterns plus a deterministic query generator (source 1).** A small set of measurement patterns (metrics, retention,
  funnels, growth accounting and so on) is declared as typed parameters. A library generates the SQL and pipelines. The agent fills
  in parameters and calls a command-line generator; it does not write SQL. The generator also picks the best source when several
  tables resolve to the same metric (for example a cube table versus a fact table). Reported scale: over 3,250 pipelines on the
  metric library and over 9,000 across all libraries. The authors say standardization does not suit exploratory or one-off work and
  needs a stable team to maintain it.
- **Analysis recipes (source 1).** Encoded analyst procedures for "what is driving the drop", run on top of the deterministic
  generator, gave more reliable results than free-form questions.
- **A free-form analytics agent (source 2).** It runs SQL, reasons in a loop and shows the SQL behind every number. It is seeded
  with each user's query history and generated table descriptions, because 88% of a data scientist's queries use tables they
  queried in the previous 90 days. Adoption: 77% of data scientists and engineers weekly after six months, with about five times as
  many users from non-data roles.
- **Knowledge layers (source 2).** Cookbooks bundle a team's recipes and context. Recipes say how to analyze and can carry
  validation rules checked by a separate AI before an answer is shown. Ingredients say what the data means (semantic models,
  wiki pages, notes, corrections learned from feedback).
- **Access control for agents (source 3).** A per-person daily data-access budget, controls based on query shape, a rule-based
  guardrail over the model's decision, humans kept in the loop for permission requests, stored decision logs, owner review that
  feeds the evaluation set, and an evaluation on real historical requests run daily to catch regressions.

## How it compares with this product

| Topic | Meta | This product |
|---|---|---|
| Who writes the SQL | The generator, in the typed approach; the model, in the free-form agent | The deterministic compiler, from a typed, validated intent |
| Meaning of the data | Semantic models and Ingredients | Git-backed semantic contracts with a human certification gate |
| Trust | Show the SQL; model-checked validation rules | Independent key, the "I read this as ..." wording gate, policy checks, human review |
| Measured accuracy | Not published | DuckDB end-to-end runs, wrong-answer counts, planted-wrong-reading pilot (still open) |
| Several tables for one metric | Handled by source selection | Not explicit in our compiler |
| "Why did it move?" | Analysis recipes | Not offered |

The design bet is the same. Meta runs a free-form agent for speed and typed libraries for high-trust recurring numbers; our
product is the second kind. The comparison does not show that either is more accurate.

## Ideas, ranked by business value

Value here means what a buyer or user would notice, pay for, or be blocked by. It is judgment, not evidence.

| # | Idea | Why | Effort | Gate |
|---|---|---|---|---|
| 1 | Analysis recipes ("why did metric X change versus last period") | The question users ask most, and what drove Meta's adoption story; the main differentiator over plain question-to-SQL | High | New owner gate and evaluation. Start with a small certified set, not open-ended analysis |
| 2 | Source selection when several tables resolve to one metric | Real warehouses have duplicates; a wrong pick gives a wrong number in a customer pilot | Medium | Contract and compiler change; certifier review |
| 3 | Owner feedback loop that feeds the evaluation set | Adoption compounds; turns pilot and certifier review into a growing test set | Medium | Fits the existing review gate |
| 4 | Custom validation rules (expected ranges, mandatory filters) on certified definitions | Concrete, signable-off governance for risk buyers | Medium | Certifier approves each rule |
| 5 | Per-user or per-connection cost and data budgets | Procurement and security checklist item; caps spend | Low to medium | Owner decision already open (cost bounds) |
| 6 | Reuse check before defining a new metric | Better definitions; mostly invisible to customers | Low to medium | Part of certification flow |
| 7 | Daily regression evaluation | No direct customer value; protects the claim of no wrong number | Low | None: local, recorded or fake replies |

## Suggested order of work

By value alone the order above holds. By what to do first, item 7 comes first because it is cheap and the other changes alter
behaviour you will want a regression check around. Then item 2 (it must land before Databricks and Snowflake parity work, see
`docs/evaluation/warehouse-parity-plan.md`), then a small set of certified recipes (item 1), then items 3 to 6.

## Not covered and caveats

- Nothing in this review was implemented, run or measured by us.
- Items 1, 2, 4 and 6 change or extend certified semantics; none may be started on the strength of this document.
- Meta's scale (millions of tables, tens of thousands of users) differs from ours; adoption figures do not transfer.
- Per `docs/evaluation/owner-decisions.md`, owner decisions are recorded there; this review adds none.
