# Owner decisions still open for DuckDB

Nothing here is decided and nothing is recorded as approved. Each item says what the evidence shows, the options, and what would change. Approvals go in `docs/execution/enterprise-analytics/agentic-data-stack-program.yaml` once you give them.

## 1. Business vocabulary: "revenue", "invoices", "units"

**Evidence.** The wording gate refuses most ordinary phrasings (real model, option A: synthetic 0 of 85 correct, Retail 30 of 75, Olist 0 of 15), and the words people use ("revenue", "invoices") were not the words a blind synonym proposal produced. Neither certified contract defines "revenue". Retail has `merchandise_sales` (goods only), a sales-lines measure and `average_invoice_value`; Olist has `delivered_revenue` (payments on delivered orders).
**Options.** (a) Define "revenue" per contract as a named synonym of one existing certified metric, chosen by you (for Retail: goods sales or all sales; they differ by the 26 non-goods codes). (b) Leave it undefined: "revenue" questions stay refused or ask for confirmation. (c) Add a new certified metric. Each is a new certified definition and a semantic-certification decision.
**Effect of (a).** Fewer wording refusals for those phrasings with no new wrong numbers expected, since only the vocabulary changes; this would need a re-run of the synonym check to confirm, and it is not run.

## 2. Cost bounds per connection

**Evidence.** With the product's defaults (run budget 10,000 units, statement limit 1,000,000) Retail answers 5 of 75 instead of 30: distinct and grouped counts over about 1M lines are refused. Both bounds are deployment settings today (`ANALYTICS_RUN_MAX_COST_UNITS`, `ANALYTICS_EXECUTION_MAX_COST_UNITS`).
**Options.** (a) Keep the defaults everywhere and raise the settings for a deployment that serves million-row tables (no code change; you pick the number). (b) Per-connection bounds: needs a column on the connection record, a schema change. (c) Leave refusals as they are.
**Missing from this brief:** what number is safe. That needs the warehouse's real cost behaviour, which DuckDB does not give; it can wait for the second warehouse.

## 3. Review of the two contracts certified for DuckDB

Agent domain-expert advice now exists: `contract-review-synthetic.md` (0 wrong, 3 needing your decision: `delivered_orders` excludes refunded orders that reached the customer; `gross_value_usd` includes tax and tip, counts refunded orders at full value and USD only; `courier_id` classification) and `contract-review-retail.md` (0 wrong, 2 needing your decision: `customers` counts customers who appear only on cancellation lines and its policy is lower than its restricted source field; `product` is built on free-text description, not stock code). It is advice, not a review by you.

`food-delivery-orders-clean` and `online-retail-ii` are certified for DuckDB only, on your instruction and the domain expert's advice, not on a per-definition reading, and either can be reversed. What a per-definition reading would cover: each metric's definition and required filters, the 26 non-goods stock codes (already approved), the restricted fields, and the one known weakness (a confident zero for a habitual confirmer, flagged by the empty-match note). I have not read them as a certifier and have not marked them reviewed.

## 4. Smaller decisions found along the way

- A filter on a confidential field (Retail R17, customer id) was answered before the compiler change; restricted fields are now refused in the compiler. Confirm whether that is the policy you want for "confidential" as well as "restricted".
- Olist "delivered revenue by order status" (degenerate question the draft says to refuse) was answered with one row for a habitual confirmer. Decide whether it should be refused.
- Enabling S6 for the sandbox tenant: not supported by the evidence yet (habitual-confirmer wrong-answer rate 5 to 20% against the 2% line, and the pilot below has not run).

## Pilot (needs people)

`docs/evaluation/pilot-kit/` has a sheet of 44 reading checks, a hidden key and a scorer. Two or more reviewers who did not write the contracts fill it in; the scorer reports the share of wrong readings rejected against the 80% line.

## Ideas from Meta's published work (advice, none started)

`docs/reviews/meta-ai-native-analytics-review.md` ranks seven ideas by business value: analysis recipes ("why did it move"), source selection when several tables resolve to one metric, an owner feedback loop into the evaluations, custom validation rules, per-user or per-connection budgets, a reuse check before new metrics, and a daily regression evaluation. Several would change certified semantics and need your explicit approval before any work; the budgets item is the same decision as section 2. The review adds no approval of its own.
