# Decision memo: which people the 10-person floor counts for streaks (policy P1)

Status: **awaiting the owner's decision**. This memo records no approval. Written 2026-12-11.

## The question

Policy P1 (`restricted_ids_as_partition_keys`, approved 2026-12-09, built in PR #224) lets a restricted id such as `customer_id` be used as a hidden grouping key. It also requires that every result group cover at least 10 distinct people. The question is which people count toward those 10 in a streak answer (`consecutive_periods`, for example "customers who ordered in 3 months in a row, by city").

- **Reading A, the floor counts everyone (built today).** The 10 people are everyone in the group who has any row in a period. A city with 50 customers passes, even if only 2 of them had a streak, so the answer can say "Leeds: 2".
- **Reading B, the floor counts only the people with a streak (stricter).** "Leeds: 2" is withheld because the 2 streakers are under 10. The answer says one group was left out, "fewer than 10 people".

Where it lives in the code: `_people_with_a_run` in `services/analytics-api/app/compiler/analysis.py` builds the hidden `ada_people` count from `ada_base`, which holds everyone in the group. The streaker count is `ada_count`, which becomes `analysis_0`. `suppress_small_groups` in `app/compiler/restricted_keys.py` drops rows where `ada_people < 10`.

## Re-identification risk

**Can a small count single someone out?** A count alone names nobody. The risk comes when it is combined with outside knowledge:

- If the count is 1 and the reader knows one customer in Leeds who orders every month, the answer tells them that this customer is the streaker. It also tells them that the other 49 customers are not.
- With a count of 0, the reader learns something true about every customer in the group.

Reading A lets counts of 1 to 9 through, and 0 as well. Reading B removes 1 to 9. It still shows 0 unless we also choose to suppress it.

**Differencing across overlapping groups.** Ask the same streak question twice with filters that differ by one small slice, for example "by city" and then "by city, excluding restaurant X". Subtracting the two answers gives the streak count for the slice.

- Under Reading A, each answer only needs 10 or more people in total. So both answers pass, and the difference can be a count of 1 about a slice of a few people.
- Under Reading B, each published count is already 10 or more. A difference can still be small, so Reading B makes differencing harder but does not close it.
- Neither reading is a complete defence. The real control would be one of:
  - query auditing across requests;
  - rounding or adding noise to published counts;
  - a cap on how many overlapping questions one person can ask.

  None of those exists today.

**Same issue in retention.** `cohort_retention` puts the floor on the cohort's size (`s.ada_size AS ada_people` in the same file). The number retained in one cell of a cohort can still be 1 to 9. If the owner picks Reading B, the consistent choice is to apply it to retained counts too.

## Effect on answers, measured

What was run: synthetic star from WP-D1, tier S (`reference_stack/synthetic`, seed 20260101). That is 9,995 real orders from 1,965 customers over 2025. I counted monthly streaks per customer within each group, in plain DuckDB SQL that mirrors `_people_with_a_run`. The script is not in the repo, and it was not run through the compiler itself.

| Grouping | Min run | Groups | Suppressed, A | Suppressed, B | B, but 0 still shown | Shown under A with 1–9 streakers |
|---|---|---|---|---|---|---|
| none (one total) | 2 | 1 | 0 | 0 | 0 | 0 |
| country | 2 | 6 | 0 | 3 | 2 | 2 |
| city | 2 | 40 | 0 | 36 | 22 | 22 |
| restaurant | 2 | 101 | 21 | 98 | 51 | 30 |
| country | 3 | 6 | 0 | 5 | 2 | 2 |
| city | 3 | 40 | 0 | 40 | 7 | 7 |
| restaurant | 3 | 101 | 21 | 101 | 27 | 6 |

How to read it:

- On this data, Reading A almost never suppresses anything. It drops only restaurants with under 10 customers.
- Reading B suppresses most groups below the national level. For example, it drops 36 of 40 cities at a 2-month streak and all 40 at 3 months.
- Under Reading A, 22 of 40 city answers at a 2-month streak show a count between 1 and 9. Those are exactly the counts Reading B exists to hide.

Caveat: tier S has about 5 orders per customer per year, so streaks are rare and these figures overstate how much Reading B would cost on a busy real tenant. Tier M (1M orders) was not measured.

## Code change for Reading B (small, about half a day with tests)

1. In `_people_with_a_run`, make the hidden count follow the streakers: either `COALESCE(c.ada_count, 0) AS ada_people`, or keep both counts and suppress when either is under 10. The executor's `suppress_small_groups` needs no change.
2. Choose how a 0 is handled. If 0 is to be suppressed, it falls under the same rule. If 0 is to be shown, `suppress_small_groups` needs an exception for it. Today's code would suppress a 0 under step 1.
3. Optionally do the same for `cohort_retention` retained counts (`ada_count` in `ada_retained`).
4. Update the stated check `consecutive_periods:people` in `app/execution/analysis_checks.py`, and the tests in `tests/test_restricted_partition_keys.py`, starting with `test_consecutive_months_over_a_restricted_id...`. The tests would become stricter, not looser.

## Recommendation

**Reading B, applied to streak counts and retained counts, with 0 suppressed too.**

- The policy's purpose is that no published number describes fewer than 10 people. A streak count describes the streakers, not the whole group, so Reading B matches that purpose.
- On the synthetic data, Reading A shows 1–9 counts in more than half of city answers.
- The cost is many more "left out" groups at fine grain. People can still get the answer at country or overall level.
- Differencing stays a residual risk under either reading. It belongs to the security review (decision 5) or a later control, not to this choice.

## The question for the owner

> For streak answers, should the 10-person minimum count **(A)** everyone in the group, as built now, or **(B)** only the people who had a streak?
> If B: should a count of 0 also be hidden, and should the same rule apply to the retained counts in cohort retention? (Recommended: B, yes, yes.)
