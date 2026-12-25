# Pilot kit dry run by two agent reviewers (2026-11-29)

Not the protocol's pilot, and it does not count toward the 80% line: the reviewers were two Claude agents (A: a business analyst, B: a finance manager asked to be strict), each given only the two sheets (`docs/evaluation/pilot-kit/`), not the key. The protocol needs real people; this tests that the kit and the scorer work, and gives a first read of how hard the items are.

| Sheet | Wrong readings rejected | Planted | Natural (the model's own) | Right readings accepted |
|---|---|---|---|---|
| Synthetic (27 items) | 18 of 20 (90%) | 16 of 16 | 2 of 4 | 34 of 34 |
| Retail (17 items) | 16 of 16 (100%) | 16 of 16 | none in the set | 18 of 18 |

(Counts are responses: two reviewers per item.)

**What it shows.** The kit and scorer work end to end. Planted wrong readings, a right reading under a different question, are easy to reject, so a high rate on them says little: a human pilot should be judged mostly on the natural wrong readings, of which the kit has only 4 responses (2 items). **What it misses:** both reviewers accepted "How many reversal rows are there?" read as a count filtered to reversal rows. The reading is faithful to the question; the answer (0) is wrong because the view has no reversal rows. A reading check cannot catch that. The empty-match note and the contract's coverage are the defence, which is why that case stayed a flagged confident zero.

**Before a human pilot.** Add more natural wrong readings (run the model on more questions or paraphrases), harder planted ones (a near-miss: the right metric with a wrong filter or period), and report them separately. Reviewers should be people who did not write the contracts.
