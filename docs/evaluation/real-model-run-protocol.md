# Real-model run on DuckDB: the protocol (2026-11-28)

Status: **run on 2026-11-28 with claude-sonnet-5-5; results in real-model-run-results.md.** It needs a model provider configured in your environment (Azure OpenAI, or an OpenAI-compatible endpoint; `reference_stack/live_model.py`). The option is built and tested with a fake client only. Local only: what is sent is the product's prompt for each question (the certified vocabulary, including any profiled value lists, and the question), never a row of data.

Set it up: a key with a spending cap, temperature 0, a sandbox endpoint, and only the synthetic and Online Retail II data. Write 3 to 5 paraphrases per question, by someone other than the contract's author, and add them as cases.

```bash
cd services/analytics-api
# 1. ask the live model every question five times
PYTHONPATH=.:../.. python3 -m reference_stack.e2e_run synthetic --data <tier S dir> --work <dir> record /tmp/live.json --repeats 5
# 2. score each repeat on the five setups
for i in 1 2 3 4 5; do PYTHONPATH=.:../.. python3 -m reference_stack.e2e_run synthetic --data <tier S dir> --work <dir> matrix /tmp/live-$i.json reference_stack/e2e_recorded/synthetic_synonyms.json --report /tmp/live-report-$i.md; done
# 3. or click through with it
PYTHONPATH=.:../.. python3 -m reference_stack.e2e_local synthetic --data <tier S dir> --work <dir> --live-model --web
```

Measure (from the domain-expert review): wrong numbers (target 0); whether the right intent is picked and the spread across the five repeats; how often the model resolves a question the contract does not cover (its guess rate); how often a habitual confirmer gets an answer to a question that should be refused; tokens, cost and response time.

What would justify turning confirm-instead-of-refuse (S6) on for real users: zero wrong numbers; questions that should be refused answered at 2% or less under habitual confirmation; and an internal pilot where wrong readings are planted on purpose and people reject at least 80% of them. A guess rate above about 10% is a reason to wait, because S6 only sees readings the model resolved.
