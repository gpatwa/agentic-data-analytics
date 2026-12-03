# Proposal: units and currency for the Online Retail II metrics (DRAFT, NOT CERTIFIED)

Status: **proposal for owner review.** Nothing here is certified. The certified contract
(`semantic_registry_online_retail/contracts/online-retail-ii-v1.json`, version 2026-11-28) is unchanged. Adding units
means a **new contract version** and a **new semantic-certification decision by the owner**; I have not recorded one.

## Why

Answers show `17,712,301.64` and "about 17.7M" with no unit. A reader cannot tell pounds from dollars from units sold.

## What the source says

The UCI page for Online Retail II describes the company as "UK-based and registered" and its additional variable
information says `UnitPrice` is "Product price per unit in sterling (£)" (checked 2026-12-02). The variable table itself has no
units column, and the earlier note in `online_retail_contract.py` ("currency is not stated by the source") overlooked that sentence.
So GBP is documented by the source, but it is the source's statement, not something the data proves.

## Proposed change

Add an optional `unit` to each metric (the schema field `SemanticMetric.unit` is added by this change; absent means "not
stated" and answers keep showing a bare number, so every existing contract hashes as before).

| Metric | Unit | Basis |
|---|---|---|
| `sales_amount` | currency GBP | quantity × unit price; source says sterling |
| `cancellation_amount` | currency GBP | same |
| `goods_sales` | currency GBP | same |
| `average_invoice_value` | currency GBP | ratio of two GBP sums over a count of invoices |
| `units_sold` | count, label "units" | sum of quantity |
| `invoice_lines` | count, label "invoice lines" | |
| `distinct_invoices` | count, label "invoices" | |
| `sales_invoices` | count, label "invoices" | |
| `customers` | count, label "customers" | |

## Decisions for the owner

1. ~~Accept GBP as the stated currency~~ **Accepted by the owner on 2026-12-02** (recorded as `retail_currency_gbp` in the program file).
2. **Still open:** approve a new contract version carrying these units (a semantic-certification gate; record it in
   `docs/execution/enterprise-analytics/agentic-data-stack-program.yaml`).
3. After approval I would show the unit in the answer: "£17,712,301.64" for GBP, "431,262 units" for counts.

## Not in this change

No certified contract was edited, nothing was certified, and answers do not show units yet.
