# Online Retail II, draft "sold-goods": for the owner's review. Not certified.

**Superseded.** The owner adopted this change on 2026-12-12 (program file `sold_term_option_a_v4`); it is certified as version 2026-12-12
(`semantic_registry_online_retail/contracts/online-retail-ii-v4.json`). This draft is kept as the record of what was reviewed.

Lifecycle `draft`, version `draft-sold-goods`: the registry serves only certified documents, so nothing reads this file.
No tenant, fixture, eval key or recorded reply points at it.

It is the certified version 2026-12-08 (`semantic_registry_online_retail/contracts/online-retail-ii-v3.json`) with one change:
the term `sold` also requires the already-certified `merchandise_lines` filter (the 26 non-goods stock codes that `goods_sales`
leaves out). Its meaning text and certification status say so. No metric, filter or dimension changes.

Measurements, options and the decisions you'd need to make are in `docs/design/SOLD_TERM_ADJUSTMENTS.md`.
If you certify it, it becomes a new dated version (`online-retail-ii-v4.json`, built by `reference_stack/online_retail_contract.py`
like 2026-12-02 and 2026-12-08), and the S2 keys and recorded replies for S01, S03 and S20 change with it.
