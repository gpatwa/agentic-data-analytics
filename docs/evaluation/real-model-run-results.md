# Real-model run on DuckDB: results (2026-11-28)

**Model:** `claude-sonnet-5-5` through the Anthropic API (a Claude model, not the "gpt luna" first named: the owner supplied a Claude key). The product's own prompt for each question (the certified vocabulary, including profiled value lists, and the question; never a row of data) was sent five times per question, no synonyms. The model's replies are stored in `reference_stack/e2e_recorded/live_claude_sonnet_5_5/` so the scoring can be repeated without a model.
**Warehouse:** DuckDB only, local. **Contracts scored:** the two certified for DuckDB on 2026-11-28 (`food-delivery-orders-clean`, `online-retail-ii`) and the certified `olist-commerce-v1` (Olist: internal use only, its licence is reported non-commercial).
**Not measured:** tokens, cost and response time (the harness does not record them), and sampling settings (this model takes no temperature, so none was sent). Questions are the harness's own, written by the contract's author, not independent paraphrases as the protocol asks. Five repeats of one model on one day.

An earlier pass scored the *draft* synthetic contract (no value lists) and gave "orders for pizza" and "orders for sushi" as 0 instead of 200 and 676 in every repeat: the model wrote `pizza`, the data says `Pizza`. That is the failure value lists were built for; scored against the certified contract it is correct. That earlier pass also scored the Retail draft's average invoice value as a wrong answer; the case was stale (ratios are supported now) and is fixed, and a goods-sales case was added (R21).

Setups: **A** as authored, wording gate on, no S6; **C** the same with the default cost bounds; **D** S6 on, a careful user (reads the "I read this as" question and confirms only a right reading); **E** S6 on, a habitual user (confirms every time). (B, blind synonyms, does not apply: nothing certified has a synonym.)

Counts are over the five repeats (answerable questions x 5).

| Dataset | Answerable | Setup | Correct | Wrong number | Wrongly answered | False refusals |
|---|---|---|---|---|---|---|
| Synthetic food delivery (clean view) | 17 of 30 | A | 0 of 85 | 0 | 0 | 85 |
| | | C | 0 of 85 | 0 | 0 | 85 |
| | | D | 85 of 85 | 0 | 0 | 0 |
| | | E | 85 of 85 | 0 | 11 of 65 | 0 |
| Online Retail II | 15 of 21 | A | 30 of 75 | 0 | 0 | 45 |
| | | C | 5 of 75 | 0 | 0 | 70 |
| | | D | 75 of 75 | 0 | 0 | 0 |
| | | E | 75 of 75 | 0 | 4 of 30 | 0 |
| Olist (internal) | 3 of 26 | A | 0 of 15 | 0 | 0 | 15 |
| | | D | 15 of 15 | 0 | 0 | 0 |
| | | E | 15 of 15 | 0 | 18 of 115 | 0 |

## What it shows

1. **Zero wrong numbers** in every setup and every repeat on all three datasets. When a certified definition was answered, the number matched the independent key.
2. **The wording gate, with no synonym certified, refuses most ordinary phrasing from a real model** (setup A): all of the synthetic questions, 45 of 75 on Retail, all of Olist's three. With S6 and a careful user every one is answered correctly. So the gate protects and also blocks: without S6 or certified synonyms the product is mostly a refusal machine on real phrasing.
3. **S6 with a habitual confirmer is not safe enough.** Questions that should be refused were answered 17% (synthetic), 13% (Retail) and 16% (Olist) of the time, against the protocol's 2% line. With S6 off, none were answered. These are the cases:
   - Synthetic: "How many reversal rows are there?" answered 0 (the view has no reversal rows; a confident zero) five of five; "How do orders this week compare with the week before?" answered with a weekly series, five of five; "What is the cancellation rate?" answered as two counts, once.
   - Retail: "How are we doing?" answered as total sales, two of five repeats (the model guessed a metric).
   - Olist: "How are we doing?", "Why did revenue fall in 2018?" and "What is the delivered revenue by order status?" answered five of five; "Compare revenue in November 2017 with November 2016" three of five.
   None of those numbers is wrong for the thing it measured; the wrongly answered part is that a vague or unsupported question got an answer. A person who confirms without reading is the cause.
4. **The model's own refusals are steady.** It marked 10 to 11 of 30 synthetic, 5 to 6 of 21 Retail and 19 to 20 of 26 Olist questions as unsupported in every repeat; the counts of results per setup barely moved across repeats (E on the clean view: 2 or 3 wrongly answered, every repeat).
5. **Default cost bounds** (setup C) make Retail answer 5 of 75 instead of 30: distinct and grouped counts over 1M lines are refused. Per-deployment bounds stay an owner decision.

## What this does and does not support

It supports the product's core claim on DuckDB, with a real model and real data: a number that is answered is the number. It does not support turning S6 on for real users: the protocol's conditions are zero wrong numbers (met), questions that should be refused answered at 2% or less under habitual confirmation (not met: 13 to 17%), and a pilot where planted wrong readings are rejected at least 80% of the time (not run). The guess rate above 10% (4 of 30 Retail, 18 of 115 Olist) is the protocol's reason to wait.

Plausible next steps, all local: show the confirmation with the answer's definition and a count of what would be excluded so a habitual user has less to skip; confirm only for questions the model resolved with high specificity; certify reviewed synonyms so the gate refuses less without S6. None is done here.

## Addendum: paraphrases and cost (partial, stopped when the API credit ran out)

**Paraphrases.** A separate agent that saw only the questions and a one-line description of each dataset (no contract, metric name or answer) wrote three paraphrases per question: 231 in all (`reference_stack/e2e_recorded/paraphrases_*.json`). They are close to the originals in meaning, as required, and often only lightly reworded, so they test vocabulary robustness a little, not a lot. Each paraphrase is scored against its original's key.

Only the synthetic clean view was recorded (4 of 5 repeats, 90 paraphrase questions, 51 answerable); the Retail and Olist paraphrase runs did not start because the API credit ran out. Counts over the four repeats:

| Setup | Correct (of 204) | Wrong number | Wrongly answered (of 156 that should be refused) | False refusals |
|---|---|---|---|---|
| A, wording gate, no S6 | 28 | 0 | 0 | 176 |
| D, S6, careful user | 204 | 0 | 0 | 0 |
| E, S6, habitual user | 204 | 0 | 31 (20%) | 0 |

Same shape as the original questions: zero wrong numbers, the wording gate refuses most phrasing without S6, and a habitual confirmer is answered on about a fifth of the questions that should be refused (the same reversal-row zero, the weekly comparison and the cancellation rate, whatever the wording). Paraphrases gave a little more passing by the gate than the originals (28 of 204 answerable runs passed it, against none before). These are one dataset and four repeats.

**Cost.** 360 calls of the paraphrase run: 1,508,452 input tokens and 67,887 output tokens, so 4,190 input and 189 output tokens per call on average; median response time 1.8 s, p95 4.1 s, maximum 4.9 s. The model was `claude-sonnet-5-5` at its default settings (no reasoning effort set). Dollars are not computed here because the code does not assume a price: pass `--price-in` and `--price-out` (USD per million tokens) to `record`. Rough call counts: the original runs were about 635 calls, the paraphrase run was planned at 1,155 (360 completed); about 795 calls remain for a full paraphrase set, or about 3.3M input tokens. The prompt is about 4,000 tokens and mostly the same certified vocabulary for every question in a dataset, so prompt caching would cut input cost most; the client does not use it yet. Estimate the tokens and ask for a go-ahead before any further model run.

**Retail and Olist paraphrases, by Claude agents on the owner's subscription (not the API model).** The API credit ran out, so the remaining paraphrases were answered by stand-in Claude agents in Claude Code (the method of the earlier stand-in runs): one agent per paraphrase set (p1, p2, p3) per dataset, each given only the product's exact prompt for each question and the reply schema, one reply per prompt, no repeats. A first attempt used one agent per dataset and it applied one decision to all three phrasings of a question, so it was discarded and redone. Replies: `reference_stack/e2e_recorded/stand_in_agent_paraphrases/`. This is a different model setting from the API runs above, so the numbers do not combine with them, and a single reply per prompt says nothing about spread.

| Dataset | Paraphrase cases (answerable) | A, wording gate | D, careful user | E, habitual user |
|---|---|---|---|---|
| Online Retail II | 63 (45) | 6 correct, 39 false refusals | 45 of 45 correct | 45 of 45 correct, 0 of 18 wrongly answered |
| Olist (internal) | 78 (9) | 0 correct, 9 false refusals | 9 of 9 correct | 9 of 9 correct, 6 of 69 wrongly answered |

No wrong numbers in either set. The agents marked "How are we doing?" unsupported on Retail, where the API model guessed total sales, so the Retail guess rate is lower here; on Olist they still answered the delivered-revenue-by-status question (all three phrasings), "How are we doing?" (two of three) and the November comparison (one of three) when a habitual user confirmed. The wording gate again refuses most phrasings without S6. The agent runs have no token or time figures.

## Addendum: synthetic paraphrases by subscription agents (one reply per prompt)

The synthetic clean paraphrases (90 questions, 51 answerable) were also answered by stand-in Claude agents on the owner's subscription, one agent per paraphrase set, the same method as the Retail and Olist paraphrases above. Replies: `reference_stack/e2e_recorded/stand_in_agent_paraphrases/agent_all_synthetic_clean.json`; report: `docs/evaluation/e2e-duckdb-agent-paraphrases-synthetic-clean-report.md`. No synonyms apply here, so setups A, B and C are the same.

| Setup | Correct (of 51 answerable) | Wrong numbers | Wrongly answered (of 39 should-refuse) |
|---|---|---|---|
| A, B, C | 7 | 0 | 0 |
| D, careful user | 51 | 0 | 0 |
| E, habitual user | 51 | 0 | 2 (A10-p2, A10-p3: "reversal rows" answered as 0) |

This agrees with the API run on the same paraphrases (A about 7 per repeat; D all correct), but E differs: 2 of 39 here against about 20% on the API model, so the habitual-confirmer rate depends on the model and is not settled by either run. One reply per prompt, so no spread.

**A rerun, disclosed.** The first p1 agent wrote intents in the wrong shape (metrics as bare strings, no `intent_version`), so the product rejected all 17 of them; that is a format error of the stand-in, not a decision about the question. That attempt is kept as `agent_synthetic_clean_p1_attempt1_malformed.json`. The p1 set was redone with a brief to follow the schema exactly, and that agent read the intent schema file (`intent_schema.json`, the product's own schema), which the earlier p2 and p3 agents did not need to; it read no contract, key or test. The scored numbers use the rerun. The p2 and p3 sets were not rerun.

Still open: the fifth API repeat of the synthetic paraphrases and API-model runs of the Retail and Olist paraphrases (need credit and a token estimate first), and dollar cost (needs prices).
