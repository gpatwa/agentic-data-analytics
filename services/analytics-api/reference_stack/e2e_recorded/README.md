Recorded inputs for the DuckDB end-to-end runs (`reference_stack/e2e_duckdb.py`, `e2e_run.py`, `e2e_local.py`).

- `*_replies.json`: what a fresh Claude agent, standing in for the language model, replied to the exact prompt the product builds for each question (a typed intent, or `{"unsupported_request": true}`). It saw no answers. Query and tenant ids inside are overwritten by the harness.
- `*_synonyms.json`: synonyms the same kind of agent proposed from the contract text alone, never from the questions. A proposal, not a certification; the validator keeps only what it accepts.
- Olist files are for internal use only (its licence is reported as non-commercial).

Regenerate by capturing prompts (`e2e_run <dataset> ... prompts OUT.json`), giving each prompt to an agent, and saving its replies.

- `standard_sql_online_retail.json`, `standard_eval_online_retail.json`: standard-answer replies (one SQL query, or `cannot_answer`) written by Claude Code as the stand-in model from the
  standard-answer prompt, for the S1 click-through and the S2 question set (`reference_stack/e2e_standard_eval.py`). Not a live model run.
- `standard_eval_mutants_online_retail.json`: deliberately wrong queries for the same questions; the S2 scoring must call every one wrong.
- `retail2_*`: Online Retail II contract draft 2. `synthetic_*`: the synthetic food-delivery draft contract over `orders_clean` (invented data); `synthetic_certified_replies.json`: the same questions against the owner's certified `orders_current` contract.
