# What large tech companies expect from analytics: research and gap review

Status: **Research for the owner, 2026-12-09. Nothing here is approved.** Written on the owner's request to review FAANG and MAANG expectations. It has two parts:
- the SQL patterns their analytics interviews test, used as a coverage checklist;
- what they have published about their own text-to-SQL and analytics agents, used as product expectations.

Two research agents gathered the sources; the agent that wrote this checked each pattern against our SQL checker. Companion to `docs/design/ANALYTICAL_COVERAGE_DESIGN.md`.

**How far to trust it:**
- Most accuracy figures come from companies writing about their own tools, so nobody else has checked them.
- Some posts (Pinterest, Meta, Snowflake, Airbnb) refused automated fetches. Those were read through search excerpts or secondary summaries, marked [secondary].
- Frequencies of interview patterns are a judgement from question-bank tag counts; no source publishes them.

## Headlines

1. **The industry has reached the same two-path design we have.**
   - dbt Labs' independent test (15 tables, 11 questions, 20 runs each) scored a semantic layer at 98 to 100% on in-scope questions, against 84 to 90% for free text-to-SQL. It found that text-to-SQL fails silently, with plausible wrong numbers, while the semantic layer fails loudly, with an error. Its advice is semantic layer for KPIs, labelled SQL for the rest.
   - Databricks reports definition questions at 47% with tables only and 100% with a governed layer.
   - Snowflake reports one-shot SQL from a strong model at 51% on real BI questions.
   - Our live result is 81 of 90 (90%) on the standard path with certified definitions in the prompt. That's a single-table dataset, so it isn't comparable to multi-table enterprise results.
2. **Our biggest gaps are around the model, not the SQL dialect:**
   - finding the right tables in large schemas;
   - a correction loop when the checker refuses a query;
   - grounding filter values in real data;
   - a richer evaluation design.
3. **On analytical SQL, the model-written path now handles 19 of 36 common interview patterns fully and 16 partly.** The blockers are a short list of missing functions and our own join guard refusing self-joins. The certified path handles 2 fully and 2 partly.
4. **The question banks forbid reuse.**
   - DataLemur's terms allow private viewing only, with no copying, modifying or public use. LeetCode's questions are its copyrighted property.
   - So our tests use only the pattern names and techniques, with our own scenarios, tables and rows. `tests/test_standard_patterns.py` was rewritten on 2026-12-09 to follow this.

## Part 1: interview SQL patterns as a coverage checklist

The status of the model-written (standard) path was tested against the SQL checker on 2026-12-09, after J1 and the first part of W2. The certified path's status is from the typed intent's shape. The pattern list and examples are paraphrased from the sources below.

| # | Pattern | Example (our words) | Standard path today | Certified today | Closed by |
|---|---|---|---|---|---|
| 1 | Grouped totals | Revenue per category per month | Yes | Yes | |
| 2 | Filter after totalling | Sellers with more than 10 listings | Yes | No | W1 |
| 3 | Conditional totals, cross-tab | Clicks and impressions per ad in one row | Yes (`FILTER`, `CASE`); `PIVOT` refused | Partly (certified filters) | W1 |
| 4 | Percent of total within a group | A product's share of its category | Yes | No | W1 |
| 5 | Ratio metrics | Conversion rate | Yes | Yes | |
| 6 | Top N per group | Two best sellers per category | Partly: `rank`, `row_number`; `dense_rank` refused | No | W2b, W1 |
| 7 | Nth highest, with ties | Second-highest price | Partly: `dense_rank` refused | No | W2b |
| 8 | Latest record per entity | Each store's latest sale | Yes (`row_number`); `first_value`, `arg_max` refused | No | W2b |
| 9 | De-duplication | Keep one of each duplicate event | Yes (`row_number`, `DISTINCT ON`) | No | |
| 10 | Period-over-period growth | Month-over-month change | Yes (`lag`) | Two-period recipe only | W1 |
| 11 | Running totals | Cumulative sign-ups | Yes | No | W1 |
| 12 | Rolling windows | 7-day moving average | Yes (window frames) | No | W1 |
| 13 | Date spine, fill missing days | Daily sales including zero days | **No**: `range`/`generate_series` refused | No | W2b (bounded) |
| 14 | Consecutive streaks | Active 3 or more days in a row | Yes (built 2026-12-09) | No | W1 |
| 15 | Sessions by inactivity gap | New session after 30 idle minutes | Yes (`lag` plus running sum) | No | |
| 16 | Time between events | Sign-up to second order | Partly: `date_diff` refused, interval arithmetic works | No | W2b |
| 17 | Repeated events within a window | Duplicate charges within 10 minutes | Yes | No | |
| 18 | Cohort retention | Month-1 retention by sign-up month | Partly: needs a person id, which is restricted | No | P1 |
| 19 | Active users, stickiness | Monthly active users | Partly: person id restricted | No | P1 |
| 20 | Funnels | View, then cart, then buy | Partly: person id restricted | No | P1, W1 |
| 21 | Did X then Y | Bought B after A | Partly: a self-join is refused by our join guard | No | J1b |
| 22 | Did X but not Y | Visited but never bought | Yes (`NOT EXISTS`, `EXCEPT`) | No | |
| 23 | "All of" (relational division) | Bought every product in a range | Yes | No | |
| 24 | Self-join pairs | Today against yesterday | Partly: the self-join is refused | No | J1b |
| 25 | Products bought together | Most common pairs | Partly: the self-join is refused | No | J1b |
| 26 | Symmetric relations | Friend counts stored once | Yes (`UNION ALL`) | No | |
| 27 | Hierarchies | Reporting chains | Yes (recursive `WITH`); only the time limit stops a runaway | No | J1b (depth cap) |
| 28 | As-of lookup | The price in effect on a date | Yes (`ASOF JOIN`, when the key is certified) | No | J6 |
| 29 | Effective-dated records | Department on a date | Partly: range join on a certified key | No | J6 |
| 30 | Overlapping intervals | Concurrent bookings | Partly: the self-join is refused | No | J1b |
| 31 | Cumulative threshold, Pareto | Customers making 80% of revenue | Yes | No | W1 |
| 32 | Buckets, histograms | Orders by size band | Yes (`CASE`, `floor`) | No | |
| 33 | Median, percentiles, mode | 90th percentile basket size | Partly: median only; `quantile_cont`, `mode`, `ntile`, `stddev` refused | No | W2b |
| 34 | Date parts | Sales by weekday | Partly: `extract`, `dayname` yes; `date_part`, `strftime` refused | Partly (day to year) | W2b |
| 35 | String cleaning | Normalise names | Partly: `regexp_matches` yes; `substring`, `length`, `replace`, `concat` refused | No | W2b |
| 36 | Lists, JSON | Products per day as a list | Partly: JSON yes; `string_agg`, `list` refused | No | W2b |

**Tally:** standard path 19 yes, 16 partly, 1 no; certified path 2 yes, 2 partly, 32 no.

**Pitfalls interviewers check,** which our question sets should test:
- integer division (in DuckDB `/` is decimal division and `//` is integer division);
- NULLs inside `NOT IN`;
- `COUNT(*)` against `COUNT(column)`;
- zero for entities with no activity;
- ties in rankings;
- double counting after joins (now guarded);
- the first period having no previous value;
- division by zero;
- boundaries (inclusive against exclusive, over a threshold against at it);
- de-duplicating dates before finding streaks;
- mirrored pairs (`a.id < b.id`);
- recent cohorts that haven't had time to mature;
- week start and time zones;
- rounding only at the end.

**By company (prep sites' attributions, not the companies' own words):**
- Meta: product engagement (active users, click-through, social pairs).
- Amazon: retail metrics, rankings with ties, multi-part questions.
- Google: ads ratios, a median from bucketed data, latest record, set difference.
- No specific guidance found for Netflix, Airbnb, LinkedIn or Microsoft.

## Part 2: what large companies built, and what it implies

| System | Scale | What made it work | Accuracy (self-reported) | Lesson for us |
|---|---|---|---|---|
| **Uber QueryGPT** (2024) | 1.2M interactive queries a month; Tier-1 tables with 200+ columns | 12 curated domain "workspaces"; an agent picks the domain; the user confirms the tables; columns pruned to save tokens; SQL plus explanation | No overall figure; scores intent, tables and SQL separately; 78% say it saves time | Narrow scope and confirmed tables beat searching everything; score the reading separately from the SQL |
| **LinkedIn SQL Bot** (2024 blog, 2025 paper) | Millions of tables narrowed to thousands | Knowledge graph from metadata, query logs and certified examples; experts certify tables; personalised by org and history; validators and a self-correction agent; queries run under the user's own permissions | 53% correct or close (paper); about 60% of benchmark questions accept several answers | Certify tables, not just metrics; enforce per-user access; "fix my failed query" drives 80% of sessions |
| **Pinterest** (2024, 2026) [secondary] | 100K+ tables, 2,500+ analysts | Matches new questions to past ones; reuses join keys and filters mined from history; governance tier ranks tables; checks column values ("WEB" vs "web"); EXPLAIN, bounded retries, default `LIMIT 100`; reachable over MCP | First-shot acceptance 20% to over 40%; table-search hit rate 40% to 90% with documentation | Rank tables by certification; ground filter values in data; retries |
| **Meta analytics agent** (2026) [secondary] | Used weekly by 77% of data scientists and engineers | Context from each user's own query history (88% of queries touch tables used in the last 90 days); step-by-step SQL, shown with every result; expert "recipes" carry validation rules | Not published | Personal context; show the SQL; recipes with checks (we have recipes) |
| **Salesforce Horizon** (2025) | Slack over Trino | Glossary and dataset docs; 10 candidate queries with a consensus pick; EXPLAIN pre-check with retry | About 50% at launch | Flat refusals frustrate users: ask and explain instead; update the knowledge base quickly, with regression tests |
| **Snowflake Cortex Analyst** (2024, 2025) [secondary] | | Semantic model with named filters for jargon; analyst-verified queries | One-shot strong model 51% on 150 real BI questions; about 2x with the semantic model; BIRD 57% to 78% | A verified query is either guidance or a test answer, never both |
| **Databricks Genie** (2026) | | Curated agents plus a governed layer; "Trusted" only for certified examples or functions | Tables only 64%, with governed layer 95%; definition questions 47% to 100%; aim for 80% or more before user testing | Old formulas survive a definition change in 92% of free answers; decoy tables picked 6% of the time |
| **Google Looker, BigQuery agents** (2025) | | Semantic layer; golden queries; glossary; column-value embeddings ("Texas" finds "TX") | Errors cut "by up to two thirds" (method not given); BIRD 76% | Self-consistency across candidates; queries can run and still answer the wrong question |
| **Microsoft Fabric, Amazon Q in QuickSight** | | "Approved for Copilot" semantic models with verified answers; Q Topics with synonyms and verified questions | Not published | Same pattern: certified model plus verified answers |
| **Airbnb Minerva** (2021) | | Define every metric once, serve it everywhere | n/a | Prior art for our certified path |

**Benchmarks:**
- **Spider 2.0:** 632 enterprise tasks on BigQuery, Snowflake and DuckDB/dbt, often with 1,000+ columns and SQL over 100 lines. At launch the best agent solved 21% of tasks.
- **BIRD:** 12,751 questions; the best system scores 83%, against 93% for humans.
- **A 2026 study** found 53% of BIRD Mini-Dev labels and 63% of Spider 2.0-Snow labels wrong. So our own checked question sets matter more than leaderboard positions.

### The ten expectations, and where we stand

| # | Expectation (sources) | Where we stand | Gap |
|---|---|---|---|
| 1 | **Scoped table discovery:** domain workspaces, user-confirmed tables, certified tables ranked first (Uber, LinkedIn, Pinterest, Meta) | Every table of a tenant goes into the prompt, which is fine for a few tables but not for hundreds | **G1** (new) |
| 2 | **Metrics defined once and governed** (Databricks, dbt, Looker, Snowflake, Minerva) | Strong: certified contracts, terms such as "sold", definitions in the prompt, certification gate | Team-specific definitions (Finance against Underwriting) not designed |
| 3 | **Two labelled paths** (dbt, Genie "Trusted", Fabric "Approved") | Built: certified and standard, labelled; standard answers off in deployments until the security review | none |
| 4 | **Joins from proven patterns; no decoy tables** (Pinterest, Genie) | J1 join guard built today; certified joins from the contract | Mining join patterns from query history not designed; self-joins (J1b) |
| 5 | **Checks before running:** existence, EXPLAIN, bounded retries, default LIMIT, real filter values (LinkedIn, Pinterest, Salesforce, Uber) | Checker, cost estimate, row and time limits, isolated engine | **G2** correction loop (we refuse, never retry); **G3** filter values not checked on the standard path |
| 6 | **Disciplined evaluation:** reading and SQL scored apart, several right answers, 2 to 4 phrasings, repeats with confidence intervals, an 80% bar, never scored against its own examples (Uber, LinkedIn, Databricks, Snowflake) | Independent keys, repeats, planted wrong answers, hostile questions, live runs | **G4**: phrasings, accepted alternative answers, confidence intervals, a stated readiness bar |
| 7 | **Feedback and curation loops** (LinkedIn, Salesforce, Meta, Snowflake) | Feedback, triage, "verify and certify" a standard answer (S3) | Fast knowledge updates with regression runs not designed |
| 8 | **Per-user permissions** (LinkedIn, Genie, Looker) | Identities, policies, restricted columns, purpose checks | The standard path runs as the tenant, not as the person (to confirm in the security review) |
| 9 | **Explain and be honest:** show the SQL and context; ask, don't flatly refuse; say when the data doesn't cover it (Meta, Salesforce, Uber, LinkedIn, Genie) | SQL, reading and evidence shown; clarifying questions exist | Refused model-written queries end as a refusal, not a question or a retry (G2) |
| 10 | **Cost, latency, and where it lives:** column pruning, embedded in existing tools, MCP; "fix my failed query" as the first use (Uber, Pinterest, LinkedIn) | MCP and typed tools; cost bounds | **G5** "fix my query"; column pruning comes with G1 |

## Proposed additions to the plan (none approved)

| Item | What | Why |
|---|---|---|
| **W2b** | Second function list: `dense_rank`, `ntile`, `first_value`, `last_value`, `arg_max`, `arg_min`, `quantile_cont`, `mode`, `stddev`, `date_diff`, `date_part`, `strftime`, `substring`, `length`, `replace`, `concat`, `string_agg`, `list`; `range`/`generate_series` only with literal bounds | Closes 11 partial patterns; a security setting, so the owner approves the list |
| **J1b** | Self-joins on a certified grouping key (same order, same user): pair de-duplication (`a.k < b.k`), the row cap, a depth cap for recursive `WITH` | Patterns 21, 24, 25 and 30 are refused today by our own guard |
| **G2** | Correction loop: when the checker or the engine refuses a model query, send the reason back once or twice; then a clarifying question instead of a flat refusal | LinkedIn, Pinterest and Salesforce all retry; flat refusals frustrate users |
| **G3** | Ground filter values: compare literals in a model query with profiled values, as the certified path does (`known_values`), and suggest the nearest | Wrong filter values are a top failure (Uber, Pinterest) |
| **G4** | Evaluation upgrade: 2 to 4 phrasings per question, accepted alternative answers, confidence intervals over repeats, the reading scored apart from the SQL, a stated readiness bar (for example 80%) | Industry practice; makes our numbers comparable |
| **G1** | Table discovery for large schemas: domain scopes, certified-first ranking, user-confirmed tables, column pruning | Needed before any customer schema with hundreds of tables |
| **G5** | "Fix my query": the person pastes failing SQL and gets a checked, corrected version | LinkedIn's most-used feature; low risk, read-only |

Recommended next, after J1 and W2 are merged: **G2 and W2b**, which are small and raise the standard path's answer rate; then **G4**, so later numbers are trustworthy; then **G1** before any larger schema.

## Sources (read 2026-12-09)

**Interview patterns:**
- DataLemur SQL tutorial and question tags: https://datalemur.com/sql-tutorial, https://datalemur.com/questions?category=SQL
- DataLemur guides (window functions, Meta, Amazon, Google): https://datalemur.com/blog/sql-window-functions-interview-questions, …/facebook-sql-interview-questions, …/amazon-sql-interview-questions, …/google-sql-interview-questions
- StrataScratch: https://www.stratascratch.com/blog/top-30-sql-query-interview-questions
- LeetCode Top SQL 50 (community mirror; leetcode.com refused the fetch): https://github.com/HamzaHassanain/Leetcode_SQL_50_Study_Plan
- Gaps and islands: https://datavidhya.com/learn/sql/interview-patterns/gaps-and-islands/
- Sessions: https://mode.com/blog/finding-user-sessions-sql/
- Terms of use: https://datalemur.com/terms-of-service, https://leetcode.com/terms/ (StrataScratch and InterviewQuery terms not found or not fetched: assume all rights reserved)

**Systems:**
- Uber: https://www.uber.com/blog/query-gpt/
- LinkedIn: https://www.linkedin.com/blog/engineering/ai/practical-text-to-sql-for-data-analytics [secondary], https://arxiv.org/abs/2507.14372
- Pinterest: https://medium.com/pinterest-engineering/how-we-built-text-to-sql-at-pinterest-30bad30dabff [secondary]
- Meta: https://medium.com/@AnalyticsAtMeta/inside-metas-home-grown-ai-analytics-agent-4ea6779acfb3 [secondary]
- Salesforce: https://www.salesforce.com/blog/text-to-sql-agent/
- Snowflake: https://www.snowflake.com/en/blog/engineering/cortex-analyst-text-to-sql-accuracy-bi/ [secondary], https://www.snowflake.com/en/blog/engineering/agentic-semantic-model-text-to-sql/ [secondary]
- Databricks: https://databricks.com/blog/genie-one-accuracy-why-curated-agents-need-governed-context, https://www.databricks.com/blog/how-build-production-ready-genie-spaces-and-build-trust-along-way
- Google: https://cloud.google.com/blog/products/business-intelligence/how-lookers-semantic-layer-enhances-gen-ai-trustworthiness, https://cloud.google.com/blog/products/databases/how-to-get-gemini-to-deeply-understand-your-database/
- Microsoft: https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai-verified-answers
- Amazon (date not confirmed): https://aws.amazon.com/blogs/business-intelligence/curate-topics-in-amazon-q-in-quicksight-to-derive-maximum-value-and-improve-user-experience
- dbt Labs: https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026
- Airbnb Minerva: https://microsites.databricks.com/sites/default/files/2022-07/Democratizing-Metrics-at-Airbnb.pdf

**Benchmarks:**
- Spider 2.0: https://arxiv.org/abs/2411.07763
- BIRD: https://bird-bench.github.io
- Label errors: https://ddkang.substack.com/p/pervasive-annotation-errors-break
