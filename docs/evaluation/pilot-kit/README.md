# Planted-wrong-reading pilot kit

The third condition for turning confirm-instead-of-refuse (S6) on: people reject at least 80% of wrong readings (see `../real-model-run-protocol.md`). This needs real people; nothing here runs it.

**What is here.** `synthetic/` (27 items: 17 right readings, 2 the model's own wrong readings, 8 planted) and `retail/` (17 items: 9 right, 0 natural wrong, 8 planted). Each item is a question and the "I read this as ..." text the product shows, taken from the real-model run (claude-sonnet-5-5, repeat 1). Whether a reading is right was decided by confirming it and comparing the result with the independent key. A planted item is a right reading shown under a different question. Retail has no natural wrong readings in this repeat, so its 17 items test mostly planted ones; Olist is not included (internal-use licence; the kit builder supports it).

**How to run it.** Give two or more reviewers only `sheet.md` and `responses_template.csv` (not `key-do-not-share/`). Each fills in their name and yes or no for every item, in their own copy. Then:

```bash
cd services/analytics-api && PYTHONPATH=.:../.. python3 -m reference_stack.e2e_pilot_kit score ../../docs/evaluation/pilot-kit/synthetic RESPONSES.csv --key ../../docs/evaluation/pilot-kit/key-do-not-share/synthetic/key.json
```

It reports the share of wrong readings rejected (planted and natural, and per reviewer) and the share of right readings accepted. It reports; it does not decide. Reviewers should be people who did not write the contracts, and the sample is small: say so when quoting it.

**Regenerate** (other repeats, other datasets): `python3 -m reference_stack.e2e_pilot_kit build DATASET --data DIR --replies REPLIES.json --out DIR`.
