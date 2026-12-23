# Plan: an AI evaluation and training-data product, separate from KoraIQ

Status: **plan for the owner's decision, 2026-12-16. Nothing here is approved, built or certified.** The owner decided on
2026-12-16 that AI evaluation and AI training data are a separate product from KoraIQ. On the same day the owner chose
**one product with two modules (Evaluate and Train)**.

Market statements below are from memory, not from research done for this plan. Phase 0 checks them.

## 1. What the product is

**Thesis: ground truth for AI that answers questions over business data.** Most teams building text-to-SQL tools, BI
copilots or data agents cannot say how often their AI is right, because nobody has the correct answers. This product makes
correct answers from definitions a person certified, computes them deterministically (never asks a model to judge), and
uses them two ways:

| Module | What it does | Output |
|---|---|---|
| **Evaluate** | Generates question sets from certified definitions, runs the customer's AI on them, grades each answer against the computed key, and keeps evidence | A score per question type with confidence intervals, every wrong answer with its evidence, refusals graded too |
| **Train** | Exports verified examples (question, reading, query, answer) for fine-tuning or few-shot prompts, with train/test separation from the evaluation sets | Versioned datasets with a dataset card (source, licence, coverage, what was excluded) |

**What makes it different:** answer keys are computed by a deterministic compiler from certified definitions, so grading is
exact. Generic evaluation tools mostly rely on a model judging another model, or on hand-written test cases.

**What it is not (first two years):** a labelling marketplace, human-feedback service, image or chat evaluation, or a
fine-tuning platform. Those are different products with crowded markets.

## 2. Relationship to KoraIQ

- **Separate repository, product name, landing page and evaluation records.** Same rule as the agents store: no code imported
  from KoraIQ, and KoraIQ imports nothing back.
- **How it uses KoraIQ's strengths without copying code.** Three options, decided in Phase 0:

| Option | How | For | Against |
|---|---|---|---|
| **A. KoraIQ as the answer-key service (recommended to start)** | The new product calls KoraIQ's certified path through its API or MCP to compute keys | Fastest; one compiler to keep right; KoraIQ's evidence comes with every key | Every customer needs a KoraIQ deployment; ties the two release cycles |
| B. Own compiler | Write a second, smaller compiler | Independent | Two compilers that can disagree, which defeats exact grading |
| C. Shared library | Move the contract format and compiler into a versioned package both depend on | Clean long term | Changes KoraIQ's repo and release manifest; needs its own approval |

  Recommendation: **A** for the pilot on public data, revisit **C** once a paying customer needs the product without KoraIQ.
- **Cross-selling:** "here is how often your AI analyst is wrong against your own certified numbers" sells KoraIQ; KoraIQ's
  live evaluations (270 standard-path cases on Online Retail II) become the new product's first reference report.

## 3. Who buys it

- **First buyer:** the head of data or analytics engineering whose company is rolling out a data agent (in-house text-to-SQL,
  or a vendor's) and must show it is accurate before wider use.
- **Second buyer:** an AI or ML team fine-tuning a text-to-SQL model, who needs clean, licensed, verified training data.
- **Not first:** model labs buying bulk data (different scale, contracts and data rights).

## 4. Safety and governance rules (carried over, not optional)

- **Refuse rather than guess:** a question the certified definitions do not cover is "cannot grade", never graded by a model.
- **Aggregates, not rows:** training exports carry aggregate answers. Row-level exports, restricted or confidential fields, and
  groups under the minimum size are never exported. Any change needs the security review.
- **Customer data stays the customer's:** no customer data, questions or answers are used to train anything for anyone else.
  Public datasets with clear licences only until a customer contract says otherwise.
- **Labels stay honest:** a graded answer says whether its key came from a certified definition; nothing a model wrote is
  presented as certified.
- **Evidence for every grade:** the key's run, the AI's answer, the comparison and the versions used, tamper-evident.
- **Human gates** (owner's explicit words, recorded): product scope, name and domain, the security review of running a
  customer's AI against their warehouse and of exporting training data, dataset licences, pass thresholds, and publishing
  any benchmark result.

## 5. Phases

Each phase needs the owner's go-ahead. Local and public data first (DuckDB-first rule): no Databricks, Snowflake, Azure or
live warehouse work until the local proof is done.

### Phase 0: decide (owner, about a week)
1. ~~One product with two modules, or two products.~~ **Decided 2026-12-16: one product, two modules.**
2. Name and domain under koraiq.dev (for example `eval.koraiq.dev`), and the repository name.
3. Answer-key option A, B or C (section 2).
4. Market check: a short research report on evaluation tools (Braintrust, LangSmith, Arize and similar), training-data
   vendors (Scale AI, Snorkel, Labelbox and similar), and text-to-SQL benchmarks (Spider, BIRD), to confirm the gap is real.
5. First dataset: Online Retail II (CC BY 4.0, already certified in KoraIQ) is the default.

**Done when:** the five answers are recorded in the new repo's program file.

### Phase 1: foundation (new repo, local only)
- Repository with its own CLAUDE.md, CI and release rules.
- Data model: evaluation set, case, answer key, run, grade, dataset, dataset card; each versioned.
- Key service adapter for option A: ask KoraIQ's certified path locally (DuckDB) for a key and keep its evidence reference.
- Question generation: from certified intents, a model writes several phrasings; KoraIQ must read each phrasing back to the
  same intent, or it is dropped (keeps labels correct). Includes questions that must be refused and hostile questions.

**Done when:** one command builds a versioned evaluation set of at least 300 cases on Online Retail II, every key with
evidence, and a 10% sample checked by a person.

### Phase 2: Evaluate MVP
- Adapters for the AI under test: a plain "model writes SQL" baseline and KoraIQ's own standard path.
- Grading: exact table comparison with stated tolerances, alternative correct keys, refusal grading, Wilson intervals
  (the method KoraIQ's live report already uses).
- Report: score per question type, every miss with evidence, cost and time per question.

**Done when:** a report grades two AIs on the Phase 1 set, and a second run gives the same grades.

### Phase 3: Train MVP
- Export verified examples as versioned JSONL with a dataset card.
- Leakage control: training data never shares question templates or phrasings with the evaluation sets.
- Proof: few-shot or fine-tuned use of the exported data improves the baseline's score on the held-out set (or honestly
  does not).

**Done when:** a dataset export plus a before/after report on the held-out set.

### Phase 4: second dataset and third-party agents
- A second public dataset with a different shape (joins, several tables), certified in KoraIQ first.
- Adapters for vendor agents (for example Snowflake Cortex Analyst, Databricks Genie): **needs warehouse work, so it waits
  for the owner's go-ahead under the DuckDB-first rule.**

### Phase 5: pilot and launch
- Landing page, pricing hypothesis, a public reference report on public data (publishing needs the owner's approval).
- One design partner, under a written data agreement, after the security review.

## 6. Measures

- Share of a customer's questions the certified definitions cover (what can be graded at all).
- Agreement between computed grades and a person's spot check (target: no disagreements on the sample, every miss explained).
- Repeatability: the same AI and set give the same grade.
- For Train: improvement on the held-out set, and zero leakage between training and evaluation sets.

## 7. Risks

| Risk | Why it matters | What to do |
|---|---|---|
| Coverage is narrow | Only certified questions can be graded | Report coverage first; grow definitions in KoraIQ, not by letting a model grade |
| Crowded market | Big evaluation and data vendors already sell here | Stay on structured-data AI where exact keys are possible; verify in Phase 0 |
| Dependence on KoraIQ (option A) | Outages or releases in one product hit the other | Pin versions; plan option C if customers want it standalone |
| Benchmark gaming | Customers or vendors tune to the public set | Private held-out sets; rotate phrasings |
| Data rights | Training data from customer warehouses | Public data only until a contract and security review |
| Small proof | One dataset, about 30 question types today | Do not sell results as a benchmark before Phase 4 |

## 8. Decisions needed now

1. ~~One product or two.~~ Decided 2026-12-16: one product, two modules.
2. Go-ahead for Phase 0: name and domain, answer-key option, market research, first dataset.

Nothing else should start before these two answers.
