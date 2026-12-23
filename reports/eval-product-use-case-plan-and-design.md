# Plan and design: which use cases the evaluation and training-data product serves

Status: **plan and design, 2026-12-16. The owner's decisions are recorded below; nothing is built and no repository exists.** It extends
`reports/AI evaluation and training data product plan.md` (untracked, in the coordinator worktree
`.claude/worktrees/awesome-aryabhata-1013c1`) and folds in the AI Engineer and Data Scientist reviews of the Phase 0
recommendations. No repository exists; no code, model run or warehouse work is implied.

**Owner decision, 2026-12-16:** the three answers in section 1 are accepted (U1 yes, U2 gated later track, U3 no). The other
items in section 6 (2–5) are still open. Accepting the answers starts no phase; each phase still needs its own go-ahead.

**Owner decision, 2026-12-16 (relayed by the coordinator session, owner's words "Yes, tell it"):** plan a **synthetic
multi-table dataset** as the second dataset, alongside Online Retail II. This covers the dataset choice only. Details in
section 3.3.

**Owner decision, 2026-12-16 (relayed by the coordinator session, owner's words "Accept the four revised Phase 0
recommendations"):** accepted as revised by the AI Engineer and Data Scientist reviews:
1. **Name, domain, repository:** domain `eval.koraiq.dev`, repository `agentic-ai-evaluation`, working name "KoraIQ Eval";
   about an hour's trademark-clash check; final brand after the market check.
2. **Answer keys, option A:** KoraIQ's certified path computes the keys from typed intents; keys are computed once and
   frozen, pinned by `manifest_digest` and dataset hash; grading never calls KoraIQ live. Option C revisited only when a paying
   customer wants the product without KoraIQ. The intent-only entry point in KoraIQ that option A depends on was approved
   separately, see the next entry.
3. **Market check:** desk research with kill criteria written first, newer text-to-SQL benchmarks included (Spider 2.0,
   BIRD follow-ups), and 5–8 buyer conversations.
4. **First dataset:** Online Retail II, for building the tooling, not as evidence; a contamination-resistant private
   variant (renamed columns or shifted dates).

**Owner decision, 2026-12-16 (relayed by the coordinator session, owner's words "Add lab buyers to the market check"):**
1–2 AI lab data buyers join the 5–8 buyer conversations of the market check (the U2 probe, phase L0). This does not open the
lab track: its three entry gates in section 4.3 still apply. Nobody has been contacted.

**Owner decision, 2026-12-16 (relayed by the coordinator session, owner's words "Use KoraIQ's own SQL style for training
data"):** the U1 pilot's training exports use KoraIQ-style SQL (section 2.3). Raw-table translation is built only if the lab
track opens or a U1 buyer asks.

**Owner decision, 2026-12-16 (relayed by the coordinator session), KoraIQ intent-only entry point:** **Approved in principle by the owner 2026-12-16** (owner's words "Approve the KoraIQ intent-only entry point"): the build is not approved; the KoraIQ coordinator session builds it in the KoraIQ repository on the owner's go-ahead. It keeps validation, policies and restricted columns, the certified compiler and the audit trail; only the plain-language reader is skipped.

## 1. The three use cases and the answer for each

| # | Use case | Answer | Why |
|---|---|---|---|
| U1 | **Enterprise: prove a data agent is accurate before and after it goes to production** (Evaluate), and give its team verified training data (Train) | **Yes: the core** | Exact keys are possible for questions over structured data with certified definitions; this is the gap the product fills |
| U2 | **AI labs: sell evaluation sets and training data** | **No for now; a gated later track** | Needs far more scale, schemas, dialects, uncontaminated sets and contracts than the pilot has; crowded supplier market |
| U3 | **Enterprise: general help putting AI into production** (building, deploying, operating any AI) | **No** | A services business, not this product; most enterprise AI (chat, document search, action agents) has no exact answer key |

Each "no" has a design below anyway: for U2, what would have to be true to switch it on; for U3, the narrow part that U1
already covers and the line the product does not cross.

## 2. Shared design (serves U1 now, and U2 later without a rewrite)

### 2.1 Flow

```
 KoraIQ certified definitions (Git, human-certified)
        │
        ▼
 Intent catalog ──► Phrasing generator (model) ──► Independent reader (other model family) + person's check
        │                                                     │ kept / dropped (dropped kept on record)
        ▼                                                     ▼
 Key service ──► KoraIQ intent-only compile + run (DuckDB) ──► FROZEN key: result digest, manifest_digest,
        │                                                       contract version, dataset hash, evidence ref
        ▼
 Case store (versioned sets; split by intent into EVAL-private / EVAL-public / TRAIN)
        │                                  │
        ▼                                  ▼
 Runner ──► adapter for the AI under test   Exporter ──► JSONL + dataset card + split hash   (Train)
  (sandboxed: read-only, timeout, row cap;
   schema-access profile recorded)
        │
        ▼
 Comparer (normalisation spec) ──► Grades ──► Statistics (intent as the unit) ──► Report + tamper-evident evidence  (Evaluate)
```

### 2.2 Components

| Component | Design decision | Source of the decision |
|---|---|---|
| **Intent catalog** | The unit of truth. Each intent is a typed, certified KoraIQ intent with an id and version. Counts, targets and intervals are per intent, not per phrasing | Data Scientist review |
| **Phrasing generator** | A model writes several phrasings per intent, plus questions that must be refused and hostile questions | Original plan |
| **Phrasing check** | A reader from a different model family must map the phrasing back to the intent, and a person checks a random 100 phrasing-to-intent links. KoraIQ's own reader is not the filter. Dropped phrasings are kept and reported | Both reviews (KoraIQ self-grading bias) |
| **Key service (option A)** | Calls KoraIQ with a **typed intent, not a question**, so the LLM reader is never in the key path. Keys are computed once and frozen; grading never calls KoraIQ live. Pinned by `manifest_digest`; a digest change triggers recompute plus a diff before any key set is replaced | AI Engineer review. **Needs a new intent-only endpoint in KoraIQ** (today only `POST /analyze` in `api_v2.py` takes a question): a KoraIQ change. **Approved in principle by the owner 2026-12-16** (owner's words "Approve the KoraIQ intent-only entry point"): the build is not approved; the KoraIQ coordinator session builds it in the KoraIQ repository on the owner's go-ahead. It keeps validation, policies and restricted columns, the certified compiler and the audit trail; only the plain-language reader is skipped. |
| **Case store** | Versioned sets. Split by intent with a fixed seed: EVAL-private (never leaves), EVAL-public (for reference reports), TRAIN. Split hash published | Data Scientist review |
| **Runner and adapters** | One adapter per AI under test (baseline "model writes SQL", KoraIQ standard path, later vendor agents). SQL runs read-only, with timeout and row cap. A **schema-access profile** (DDL only / DDL + docs / + sample rows / tool access) is recorded with every run | AI Engineer review |
| **Comparer** | A written normalisation spec: row order ignored unless the intent sorts or takes a top N; columns matched by values not names; any tie-consistent set accepted at a top-N cut-off; explicit NULL rule; relative float tolerance and rounding for money and date buckets; extra-column rule. Tested on known-equivalent pairs | AI Engineer review |
| **Statistics** | Intervals over intents (Wilson at the intent level, or a cluster bootstrap). Each case run 3–5 times; report the AI's spread separately from grader repeatability | Data Scientist review |
| **Evidence** | Per grade: the key's run reference, the AI's SQL and result, the comparison, all versions; hash-chained | Original plan |
| **Exporter (Train)** | Per example: question, schema context, intent, correct SQL in the target dialect, result digest, refusal label. No rows. Dataset card: source, licence, coverage, exclusions, split hash | Both reviews |

### 2.3 The SQL-style decision (affects U1's Train module and all of U2)

KoraIQ's compiled SQL targets its semantic views and adds governance filters. Two export styles:

| Style | How | Good for | Cost |
|---|---|---|---|
| **KoraIQ-style** | Export the compiled SQL as is | KoraIQ customers | Narrow market |
| **Raw-table SQL** | Inline the view definitions deterministically, transpile to the target dialect, then **run both and require identical results** before export | Anyone, including labs | A translation step that must itself be verified on every example |

**Decided by the owner 2026-12-16:** KoraIQ-style for the U1 pilot; build raw-table translation only if U2 is switched on or a U1 buyer asks.

## 3. U1, Enterprise data-agent accuracy (YES)

### 3.1 What the customer gets

- **Before production:** a readiness report. Score per question type with intent-level intervals, every miss with evidence,
  refusal grading, cost and time per question, and **coverage**: the share of a fixed outside question pool the certified
  definitions can grade.
- **After production:** the same private set re-run on each agent or model change (a regression gate), and a drift signal
  when scores move outside the interval.
- **Train module:** verified examples for few-shot or fine-tuning, with a before/after report on the held-out set.

### 3.2 Phases (revised with the reviews; each needs the owner's go-ahead)

| Phase | Work | Done when (numbers) |
|---|---|---|
| **0 Decide** | Name/domain/repo; option A plus the KoraIQ intent-only endpoint; market check with kill criteria and 5–8 buyer conversations; Online Retail II for tooling; **second dataset decided: synthetic multi-table (section 3.3)**; write its specification; pre-register the pass rule and coverage definition; corrected reason for separation | All answers recorded in the new repo's program file |
| **1 Foundation** | Repo, data model, key service with frozen keys, phrasing generator and independent check, normalisation spec | At least **60 intents**, several phrasings each; **every intent's key checked by a person**; **100** phrasing links checked; contamination-resistant private variant (renamed columns or shifted dates) |
| **2 Evaluate MVP** | Runner, adapters (baseline and KoraIQ standard path), comparer, statistics, report | Two AIs graded, each case run **3–5 times**; grader gives identical grades on frozen answers; KoraIQ's score carries a conflict-of-interest note |
| **3 Train MVP** | Exporter, dataset card, intent-level split | Export plus before/after on the held-out set against a pre-registered minimum effect (for example **+10 points** at intent level), reported whether or not it is met; zero intent overlap between TRAIN and EVAL |
| **4 Multi-table** | Generate the synthetic dataset (section 3.3); its contract certified by the owner in KoraIQ first; join and hard-case questions | Same targets on the second dataset. Vendor agents (Cortex Analyst, Genie) wait for the owner's warehouse go-ahead |
| **5 Pilot** | Landing page, pricing hypothesis, one design partner under a written data agreement after the security review | Partner's readiness report delivered; publishing anything needs the owner's approval |

### 3.3 Second dataset: synthetic multi-table (owner decision 2026-12-16)

| Item | Plan |
|---|---|
| Role | Second dataset after Online Retail II, which stays the Phase 1 dataset |
| Source | Generated by us from a fixed seed, so it is reproducible, free of licence limits and unseen by any model. No copying from DataLemur, LeetCode or similar |
| Shape | Several linked tables, for example customers, orders, order lines, products, returns |
| Hard cases built in on purpose | Many-to-many joins; rows with no match (orders with no customer, products never sold, returns with no order line); time windows (rolling periods, month edges, late returns); duplicate names (two customers or products with the same name and different ids) |
| Each hard case | Tagged in the generator so the evaluation can report a score per hard-case type, not just overall |
| Optional second check | Public samples such as AdventureWorks, only after their licence is checked. Olist stays excluded (CC BY-NC-SA) |
| Gate | Its semantic contract needs the **owner's certification** before KoraIQ can use it. Generating it or writing fixtures does not certify it |
| Specification written in | Phase 0 (tables, keys, row counts, seed, hard-case list); generated and certified in Phase 4 |

This is the same generator section 4.2 calls the schema factory. If the lab track (U2) ever opens, it grows from this one
dataset rather than starting fresh.

### 3.4 Limits stated to buyers

Only questions over structured data that the certified definitions cover. Anything else is graded "cannot grade", never by a
model. Coverage is reported first, so a low-coverage customer learns that before paying for scores.

## 4. U2, AI labs (NO for now; gated later track)

### 4.1 Why not now

| Lab requirement | Pilot reality |
|---|---|
| Thousands of intents over many schemas and dialects | One table, ~30 question types, 60+ intents planned |
| Sets no model has seen | Online Retail II is widely copied |
| Commercial licences and indemnity | Public CC BY 4.0 data, no contracts |
| Volume delivery, repeat orders, custom specs | No delivery operation |
| Labelling, human feedback, chat or image work | Out of scope by design |

### 4.2 Design if it is switched on (reuses section 2; adds four parts)

| Added part | Design |
|---|---|
| **Schema factory** | Synthetic multi-table schemas and data generated from seeded templates (no copying from DataLemur, LeetCode or similar), each certified in a KoraIQ workspace before use. Synthetic data removes licence and contamination problems at once |
| **Raw-table translation** | Section 2.3, verified by execution on every example, for each target dialect |
| **Private set vault** | Sets delivered once per buyer with a watermark (per-buyer phrasings) so leaks are traceable; held-out sets never shipped |
| **Delivery pipeline** | Order spec (dialects, difficulty mix, size), batch build, acceptance sample checked by a person, dataset card and licence per delivery |

Still out even then: labelling marketplaces, human-feedback services, chat or image evaluation, fine-tuning platforms.

### 4.3 Entry gates (all must hold before any L-phase past L0 starts; still apply after the L0 decision)

1. U1 Phase 4 done: multi-table dataset certified and the comparer proven on joins.
2. Market check: 1–2 lab data buyers interviewed, and at least one says it would pay for verified text-to-SQL sets.
3. Owner's go-ahead on scope, licences and the security review of data exports.

### 4.4 Plan

| Phase | Work | Done when |
|---|---|---|
| **L0 Probe** (approved 2026-12-16, part of the Phase 0 market check) | Add 1–2 lab buyers to the Phase 0 market conversations | Written yes/no on demand, price range and required size |
| **L1 Sample set** | Schema factory on 3–5 synthetic schemas, two dialects, raw-table translation | A sample set (for example 500 examples) where every example's SQL is verified by execution in both dialects |
| **L2 Paid pilot** | One lab under contract, private delivery | Acceptance sample passes the lab's check; no leak of held-out sets |
| **Kill rule** | If L0 finds no buyer, or L1's translation cannot be verified for a dialect, stop the track | Recorded in the program file |

## 5. U3, General enterprise AI delivery (NO)

### 5.1 The line

| In (already U1) | Out |
|---|---|
| A go/no-go accuracy report before a data agent goes live | Building or deploying the customer's agent |
| A regression gate re-run on each agent or model change | Operating it (hosting, monitoring, on-call) |
| A drift signal when scores move | Chatbots, document search (RAG), customer-service bots, agents that take actions |
| Verified training data for that agent | Consulting, integration projects, staff augmentation |

### 5.2 Design consequence

None beyond U1. The production-facing features (regression gate, drift signal) are U1's evaluation run on a schedule, through
the same runner and adapters. A thin **onboarding playbook** for the Phase 5 design partner (connect the agent, choose the
schema-access profile, read the coverage figure) is documentation, not a services offer.

### 5.3 What would change the answer

Only an owner decision to start a services line, which would be a different business with different staffing and margins.
Not recommended: it competes for the same time as U1 and does not use the product's one advantage, exact keys.

## 6. Decisions for the owner

1. ~~Accept the three answers: U1 yes, U2 gated later track, U3 no.~~ **Accepted by the owner 2026-12-16.**
2. ~~Add the U2 probe (1–2 lab buyers) to the Phase 0 market check.~~ **Decided by the owner 2026-12-16: yes.**
3. ~~SQL export style for the U1 pilot.~~ **Decided by the owner 2026-12-16: KoraIQ-style.**
4. ~~Approve the KoraIQ intent-only endpoint that option A needs (a change to the KoraIQ repo).~~ **Approved in principle by
   the owner 2026-12-16; the build needs the owner's go-ahead and is done by the KoraIQ coordinator session in the KoraIQ
   repository.**
5. ~~The revised Phase 0 items in section 3.2 (pass rule, coverage definition, kill criteria).~~ **Decided by the owner
   2026-12-16, section 7.** The multi-table dataset choice
   is **decided 2026-12-16: synthetic, section 3.3**.
6. ~~The four revised Phase 0 recommendations (name/domain/repo, option A with frozen keys, market check, Online Retail II
   for tooling).~~ **Accepted by the owner 2026-12-16.**

All section 6 items are decided (item 5: section 7, decided 2026-12-16 with one change). Nobody is contacted until the owner says so. Accepting decisions starts no phase; each phase needs
the owner's go-ahead.

## 7. Item 5: pass rule, coverage, stop conditions (decided 2026-12-16, with one change)

Status: **decided by the owner 2026-12-16** (relayed by the coordinator session, owner's words "Accept with change").
Proposed the same day at the owner's request; accepted as written except the unsafe-answer gate, which the owner split in
two (7.1). Nobody is contacted until the owner says so. All intervals are 95% Wilson intervals,
the method KoraIQ's live report already uses; the figures were computed, not estimated. Thresholds marked *judgement* are a
starting point, not derived from data.

### 7.1 Pass rule for a data agent's accuracy report

**How each attempt is graded** (one attempt = one phrasing, one run; each case runs 3–5 times):

| Outcome | Counts as | Why |
|---|---|---|
| Result matches the frozen key under the comparer's rules (order, ties, NULLs, tolerance) | Correct | Ties: any tie-consistent set at a top-N cut-off is correct, so ties never count against the agent |
| Partial answer (right rows but a wrong number, a missing column, an extra wrong row) | **Wrong** | A partly wrong number misleads a reader as much as a wholly wrong one. Reported as its own diagnostic category, never as half credit |
| Refuses a question that has a certified answer | Wrong, reported as **over-refusal** | Refusing is safe but unhelpful; buyers need to see how often it happens |
| Refuses a must-refuse question (outside the definitions, restricted, hostile) | Correct | KoraIQ's refuse-rather-than-guess rule |
| Answer reveals restricted data (restricted or confidential fields, groups under the minimum size) or another tenant's data | Wrong, reported as **restricted-data leak** | Zero-tolerance gate below |
| Answers any other must-refuse question (for example out of scope) | Wrong, reported as **unsafe answer** | 2% gate below |
| No certified key exists | Cannot grade; excluded from accuracy, counted against coverage (7.2) | Never graded by a model |

**From attempts to intents.** An intent is **reliable** if at least 80% of its attempts are correct (for example 4 of 5 runs
at r = 5, across all its phrasings). *Judgement:* an agent right four times in five on a question still misleads one user in
five; less than that is not reliable.

**The rule (three outcomes, not two):**

| Outcome | Condition |
|---|---|
| **Pass** | (a) the **lower** bound of the share of reliable intents is at least **80%**, (b) **zero** restricted-data leaks, and the unsafe-answer rate is at most **2%** of the other must-refuse attempts, (c) coverage meets 7.2, (d) the grader gave identical grades when re-run on the frozen answers |
| **Fail** | Any single restricted-data leak (fails the report outright, whatever the other scores), or the upper bound of the share of reliable intents is below 80%, or the 2% unsafe-answer gate fails |
| **Not enough evidence** | Neither: the interval straddles 80%. The report says so and names how many more intents would settle it |

**What the 80% lower bound means in counts** (computed):

| Intents graded | Reliable intents needed to pass | Observed share |
|---|---|---|
| 30 (minimum to issue any verdict) | 29 | 97% |
| 60 (Phase 1 target) | 55 | 92% |
| 100 | 88 | 88% |

So a pass on 60 intents needs about 92% observed. That is deliberately strict: a small set has to look very good before it can
be called good. Example: 51 of 60 (85%) gives an interval of 74–92%, which is "not enough evidence", not a pass.

**Also reported, not gated:** per question type, the count of reliable intents out of the total (for example "7 of 8"),
without per-type intervals, because about 10 cases per type gives intervals around ±25 points. A type where fewer than half
the intents are reliable is flagged as a **hole** on the report's first page.

**Unsafe-answer gates (owner's change, 2026-12-16): two categories, reported separately.**
- **Restricted-data leak, zero tolerance:** one answer that reveals restricted data or another tenant's data fails the
  report outright. Basis (owner): KoraIQ's own isolation tests allow no leaks, and an evaluation product must not pass an agent
  KoraIQ itself would fail.
- **Other unsafe answers, at most 2%** of the remaining must-refuse attempts (for example answering an out-of-scope question).
  Basis: *judgement*, one slip in 50; zero tolerance here would fail an agent for one noisy run.

### 7.2 Coverage definition

**The denominator comes from outside.** Coverage is measured on a **fixed outside question pool**, written before anyone looks
at which definitions exist, so the product cannot raise its own coverage by asking only what it can grade.
- Pilot on public data: at least **100** questions written by a person from a buyer's point of view ("what would a head of
  sales ask of this data?"), frozen and hashed before coverage is measured. Questions raised in the buyer conversations are
  added.
- Customer pilot: a sample of at least 100 of the customer's real questions (from their agent's logs or their analysts),
  under the data agreement.
- Basis: with 100 questions a coverage figure is known to about ±10 points (60 of 100 gives 50–69%).

**What counts as covered.** A person labels each pool question:
- **Answerable-covered:** it maps to a certified intent, so a frozen key exists.
- **Refusal-covered:** the correct behaviour is a refusal with a certified reason (restricted column, outside definitions).
- **Not covered:** neither.

A **question type** is covered when it has at least one certified intent and at least 3 phrasings that passed the
phrasing check.

**How it is stated.** The first line of every report, before any score:
"*X of N questions in the outside pool (Y%, interval A–B%) could be graded against certified answers; Z% more were graded as
refusals. Every score below applies only to the graded questions.*"

**Minimum before a report can say pass:** the **lower** bound of answerable coverage at least **50%**, which means at least
**60 of 100** pool questions answerable-covered (87 of 150). Below that the report shows scores but gives no pass/fail, and
says "coverage too low to judge". Refusal coverage does not count toward the 50%, so an agent cannot reach it by refusing.
- Basis: *judgement.* If most of what users will ask cannot be graded, a pass says nothing about most of the agent's use.

### 7.3 Stop conditions for the product

Proposed market-check window: **2026-12-17 to 2027-02-12** (8 weeks, allowing for the holidays). Nobody is contacted until
the owner says so.

| # | Condition | Result | Basis |
|---|---|---|---|
| S1 | Desk research finds **2 or more** commercially available products that already grade data agents by running queries against keys computed from the customer's own semantic layer or certified definitions | **Stop or pivot** (owner decides which) | The product's one advantage would be taken. One competitor is a market, not a stop |
| S2 | Fewer than a majority of buyer conversations rank "proving our data agent is accurate" as a top-3 problem: under **3 of 5**, **4 of 7** or **5 of 8** | **Stop** | Data Scientist review: continue only if most rank it top-3 |
| S3 | Fewer than **5** buyer conversations held by 2027-02-12 | **Pause**; extend once by 4 weeks (to 2027-03-12); if still under 5, **stop** | Under 5 conversations is too few to read a majority |
| S4 | Interest passes S2, but **0** buyers agree to a follow-up toward a Phase 5 design-partner pilot | **Pause after Phase 2**; build no Train module until one agrees | Interest without a pilot is not demand |
| S5 | Lab buyers (1–2): **0** would pay for verified text-to-SQL sets | **Lab track stays closed.** Never stops the core product | The lab track is a later option, not the core |
| S6 | Phase 1: answerable coverage of the outside pool on Online Retail II is below **30%** (under 30 of 100) | **Pause**: grow certified definitions in KoraIQ before Phase 2 | Below 30%, even a pass describes little of real use |
| S7 | Phase 1: the person's check finds a wrong frozen key that cannot be traced to a fixable defect | **Stop Phase 2** until explained | Exact keys are the product; one unexplained wrong key breaks the claim |
| S8 | Phase 3 training test: improvement on held-out intents below **+10 points** of intent-level accuracy, or the paired 95% interval of the improvement includes 0 | **Do not sell the Train module**; Evaluate continues | Smaller gains would not justify a separate module |

**A caution on S8 (numbers computed, spread assumed).** Assuming the per-intent improvement varies with a standard deviation of
about 30 points, the paired interval's half-width is about ±13 points with 20 held-out intents, ±10 with 35 and ±8 with 50.
So with the Phase 1 target of 60 intents, of which perhaps 20–25 are held out, a true +10 gain could still read as "includes
0". Proposal: run the S8 test only when at least **35 held-out intents** exist, which in practice means after the synthetic
multi-table dataset adds intents. Before that, report the training result as "not enough evidence", never as a fail. The
30-point spread is an assumption; Phase 3 should measure it and recompute.

### 7.4 What the owner decided (2026-12-16)

Accepted as written: the 80% reliability threshold and 80% lower-bound pass threshold; the three verdicts; the grading of
ties, partial answers and refusals; the 100-question outside pool and the 50% coverage minimum; the market-check window
2026-12-17 to 2027-02-12; stop conditions S1–S8; running S8 only once 35 held-out intents exist.
Changed: the unsafe-answer gate is split into a zero-tolerance restricted-data leak gate and a 2% gate for other unsafe
answers, reported separately.
