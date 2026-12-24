# Methods: from metric change to recommended action, and measuring whether the action worked (as of December 2026)

Research scope: metric/driver trees, KPI driver and contribution analysis, causal inference vs correlation, next-best-action decisioning, playbooks/runbooks, closed-loop measurement, Gartner decision intelligence and OMG DMN. Each section ends with how the method maps onto a governed analytics product: only human-certified metric definitions run, and the system refuses rather than guesses.

Source quality note: most practitioner material is vendor docs, training pages or blogs. Peer-reviewed sources are noted where found. Several primary pages could not be fetched (Gartner glossary returned 403; Sivasailam's Data Council slide PDF returned 404 after redirect; the Amplitude playbook chapters were read only through search snippets). Those are flagged in the Gaps sections.

## 1. Metric trees / driver trees (Sivasailam, SOMA, North Star, SaaS frameworks)

### Takeaway
A metric tree is a logical model of the growth model. An output metric (usually revenue) is broken into input metrics, either by an exact operator (components, e.g. revenue = customers x ASP) or by a weaker, hypothesised influence. The North Star framework is a shallow version: one North Star metric plus 3-5 inputs along breadth, depth, frequency and efficiency. Only operator edges support exact arithmetic attribution. Influence edges are causal hypotheses, and a product must label them that way.

### Cited Findings
- Abhi Sivasailam's talk "Designing and Building Metric Trees" (Data Council Austin, March 2023) presents a metric tree as a logical representation of a growth model. Trees "in the wild" usually start with revenue, and outputs break down into inputs (e.g. revenue -> customers x average selling price; profit -> COGS and other inputs). Use cases given include dashboarding and business reviews. The slides use the vocabulary of outputs, inputs, operators and growth levers. — [AI Council talk page](https://aicouncil.com/talks/designing-and-building-metric-trees); [Data Council 2023 slides (search snippet; PDF now 404)](https://www.datacouncil.ai/hubfs/Data%20Council/slides/austin23/Analytics_5_AbhiSivasailam_Designing%20and%20Building%20Metric%20Trees%20%5BDC%5D.pdf?hsLang=en)
- Sivasailam is listed as Founder & CEO of Levers Labs, formerly a growth and analytics leader at Flexport. The talk describes a metric lifecycle: design metrics as part of metric trees, build them on standard data contracts, then operationalise them. — [AI Council talk page](https://aicouncil.com/talks25/designing-and-building-metric-trees)
- SOMA ("Standard Operating Metrics & Analytics") is "an open-source, community-driven approach" to defining operating metrics. The B2B SaaS repo is owned by the Levers-Labs GitHub org and somastandard.com redirects to it. Its four scopes are: Definitions (logical definitions, semantics and metadata for Metrics and Terms, "the heart of SOMA"); Models (Activities = business events in append-only, immutable Activity Streams; Entities = wide denormalised tables generated from streams by SQL); Expression (semantic-layer views for LookML/Cube, and "Nets", immutable bi-temporal ledgers of pre-computed metric measurements, so restated values get new measurement dates); and Consumption ("Exposures": dashboard and analysis templates). Governance is by monthly domain committees, and the file layout suggests a dbt project. The README does not describe how owners or levers attach to tree nodes, and gives no licence name. — [SOMA-B2B-SaaS GitHub](https://github.com/Levers-Labs/SOMA-B2B-SaaS)
- Amplitude's North Star framework links customer needs, product work and business outcomes through a single North Star Metric. The playbook says "there are no silver bullets" and includes a chapter on changing the North Star. — [Amplitude North Star Playbook](https://amplitude.com/books/north-star/about-north-star-framework)
- Amplitude suggests breadth (how many users perform the valued action), depth, frequency and, in some cases, efficiency as the input dimensions. The North Star is framed as a function of these. — [Amplitude blog: Every product needs a North Star](https://www.amplitude.com/blog/product-north-star-metric)
- A third-party summary attributes to the playbook a guideline of 3-5 inputs across the four dimensions. It also notes that the North Star rarely moves directly, so teams act on the inputs. — [Koji cheat sheet](https://www.koji.so/visuals/north-star-input-metrics-four-dimensions) (secondary)
- Example from the playbook material: Burger King's digital team used "digital transactions per user", with inputs of new-user activation, registration and frequency. — [Amplitude North Star Playbook (search snippet)](https://amplitude.com/books/north-star/amplitudes-north-star-metric-and-inputs.md)

### Inferences
- Edges split into two classes with different epistemic status:
  - Identity edges (multiplicative or additive operators: revenue = customers x ARPA; ARR = new + expansion - contraction - churn) let the system attribute change exactly and deterministically.
  - Influence edges (e.g. "activation rate influences retention") are causal hypotheses. They need evidence (experiments, quasi-experiments) before the system says "X moved Y".
  A governed product should store the edge type in the certified definition. It should only produce arithmetic contributions along identity edges, and should label influence edges "hypothesised".
- Owners and levers belong as metadata on nodes: owner, lever (the action family that can move this input), certified definition version, and grain. A recommendation then resolves as: metric moved, then decompose down identity edges, then find the input node with the largest contribution, then name that node's owner and the playbooks registered for it. The product never invents a lever that is not registered.
- SOMA's immutable, bi-temporal "Nets" fit a governed product's need for reproducible "what did we know when" answers to restated metrics.

### Gaps
- I could not retrieve the slide text that defines Sivasailam's exact node and edge taxonomy (e.g. "components" vs "influences", how owners and levers are encoded). The PDF now 404s. The edge-type distinction above is an inference built on the slides' "operators" vocabulary, not a verified quote.
- No Lenny's Newsletter source was retrieved on metric trees or North Star (not searched within budget).
- No primary source was found on SaaS metric frameworks (e.g. ARR bridges, SaaS "magic number") in this pass.
- I found no public description of Levers Labs' commercial product features.

## 2. KPI driver analysis, contribution and root-cause analysis

### Takeaway
Mix vs rate (shift-share / Kitagawa) decomposition splits a change in a weighted-average KPI into a composition (mix) effect and a within-segment rate effect, plus any interaction. Shapley-style allocation gives order-independent additive contributions across many factors. Dimensional drill-down tools (e.g. LinkedIn ThirdEye) rank segments by contribution to change. All of these are accounting identities: they say where a change came from, not why, and they are vulnerable to Simpson's paradox, multiple comparisons and noisy small segments.

### Cited Findings
- Computation: treat the KPI as a weighted average, KPI = sum over segments of (segment weight x segment rate). Split the change into a rate effect within segments and a mix effect from shifting weights. Demographers have used the method since 1955 (Kitagawa). An LMDI-style (log-mean Divisia) variant allocates a funnel change across stages (sessions, signup, trial, payment). — [Koji: Mix shift (2026)](https://www.koji.so/docs/mix-shift-rate-composition-decomposition); [FitGap guide](https://us.fitgap.com/stack-guides/explaining-kpi-trends-with-mix-vs-rate-driver-decomposition) (practitioner sources)
- Worked example: US users at 10 min/day and rest-of-world at 5 min/day give 9 min/day overall at an 80/20 split. Flipping to 20/80 gives 6 min/day with no change in any segment, so the change is pure mix. Raising US to 20 at constant shares gives 17, so the change is pure rate. Amazon Prime's average transaction value fell in 2016-17 through customer mix (more student and monthly members), not price changes. Advice: get full mix information and form a hypothesis about mix before analysing. — [Sequoia Data Science: Analyzing Metric Changes Part V: Mix Shift (undated; image metadata suggests ~2018)](https://articles.sequoiacap.com/metrics-mix-shift)
- Simpson's paradox: the blended KPI can fall while every segment improves. Dandy Engineering reports average order value rising within every product line while the overall average fell. — [Dandy engineering: What-If analysis](https://medium.com/dandy-engineering-blog/what-if-analysis-a-framework-for-explaining-metric-variation-b0701aeb675f); [Koji](https://www.koji.so/docs/mix-shift-rate-composition-decomposition)
- Practical guards: fix the segmentation and baseline before looking at the data. Report pooled and mix-adjusted (standardised) effects side by side, and treat a sign reversal as a warning. Compare each segment's share of the change with its share of the baseline (a segment with 10% of the base and 90% of the change is anomalous). Decomposition "cannot tell you why" and cannot say whether the change is good. Use counterfactuals to validate root causes when action is at stake. — [FitGap](https://us.fitgap.com/stack-guides/explaining-kpi-trends-with-mix-vs-rate-driver-decomposition); [TDS: Making sense of KPI changes](https://towardsdatascience.com/making-sense-of-kpi-changes/)
- Ordered (sequential) decomposition and Shapley allocation can attribute differently to the same segments. — search synthesis of [FitGap](https://us.fitgap.com/stack-guides/explaining-kpi-trends-with-mix-vs-rate-driver-decomposition) and [arXiv 2604.26266](https://arxiv.org/html/2604.26266v1)
- A 2026 arXiv paper proposes a unified Shapley framework for additive attribution of changes in arbitrary aggregated measures, and reports integrating it into five existing root-cause systems. — [arXiv 2604.26266, "Explaining the 'Why'"](https://arxiv.org/html/2604.26266v1)
- Amazon researchers frame metric-change attribution as a causal distribution-change problem, with recursive decomposition for multi-level drill-down. — [Amazon Science: A Unified Approach to Interpretable Causal Root Cause Attribution](https://cdn.amazon.science/bc/dd/f39d8aaf426db95869d76eb2f52b/scipub-approval152134-47263635-a-unified-approach-to-interpretable-causal-root-cause-attribution.pdf)
- Counterfactual-Shapley value (2022) attributes changes in a large ad system's output metric by exploiting the system's known computational structure, i.e. a known formula graph. — [arXiv 2208.08399](https://arxiv.org/pdf/2208.08399)
- LinkedIn ThirdEye (2020) scores segments by change ratio, change difference and contribution to overall change. It notes that small segments with large relative swings can be overlooked, or over-weighted, depending on the score. — [LinkedIn Engineering: Analyzing anomalies with ThirdEye](https://engineering.linkedin.com/blog/2020/analyzing-anomalies-with-thirdeye)
- Vendors such as Tellius market automated RCA as traversing dimension hierarchies, applying significance tests and ranking drivers by Shapley attribution (marketing claim). — [Tellius blog](https://www.tellius.com/resources/blog/ai-powered-root-cause-analysis-from-what-happened-to-why-in-60-seconds)
- Research on "De-paradox trees" (2026) partitions data to detect Simpson's-paradox reversals automatically. — [arXiv 2603.02174](https://arxiv.org/pdf/2603.02174)

### Inferences
- In a governed product, decomposition is the deterministic part. It is fully computable from certified definitions: the KPI, its certified dimensions and the identity edges of the tree. The compiler can run it with no model judgement. The LLM's role should stop at choosing which certified decomposition to run.
- Guards the product should enforce rather than leave to the user:
  - Pre-declare which dimensions are eligible (certified drill-down dimensions only).
  - Suppress, or flag as "insufficient sample", segments below a minimum size. Tie this to the existing small-group and privacy suppression policy.
  - When many segments are scanned, either apply a multiple-comparison correction (e.g. Benjamini-Hochberg FDR) to segment significance tests, or present results as descriptive contributions with no significance claim.
  - Always show the mix and rate split, and warn when the pooled and within-segment directions disagree (a Simpson flag).
- Wording rule: "Segment A accounted for 62% of the change (mix 40%, rate 22%)" is supportable. "Segment A caused the drop" is not.

### Gaps
- No source found here specifically on FDR or multiple-testing control in dimensional drill-down. The recommendation above is standard statistics practice, not drawn from a retrieved source.
- Anomaly-detection methods (seasonal decomposition, forecast-interval alerts) were not researched in depth. ThirdEye is the only cited system.
- Kitagawa's 1955 paper itself was not retrieved; the date comes from a practitioner source.

## 3. Causal inference vs correlation: when "why" claims are justified

### Takeaway
"Why" or "the action caused the change" claims are justified only with a design that supplies a counterfactual:
- a randomised experiment or holdout (strongest);
- difference-in-differences, if parallel trends is credible;
- synthetic control, if a weighted donor pool tracks the pre-period well;
- uplift models, for targeting, trained and evaluated on randomised data.
With observational data only, a product should report associations and decompositions, state the identifying assumption it would need, and suggest a test, not assert causation.

### Cited Findings
- Arkhangelsky and Imbens (2024 survey) review causal panel-data methods (DiD/TWFE, synthetic control). They note that TWFE assumptions are criticised as too strong and that parallel trends is unlikely to hold over extended periods. — [arXiv 2311.15458](https://pdf.arxiv.org/pdf/2311.15458); also [NBER w31942](https://nber.org/system/files/working_papers/w31942/w31942.pdf)
- A health-policy DiD review (Aug 2024) focuses on assessing parallel trends, relaxing it, handling staggered treatment timing, and inference. — [arXiv 2408.04617](https://arxiv.org/abs/2408.04617)
- World Bank synthesis of recent DiD literature: staggered adoption and heterogeneous effects bias naive two-way fixed-effects estimates. — [World Bank Development Impact blog](https://blogs.worldbank.org/en/impactevaluations/new-synthesis-and-key-lessons-recent-difference-differences-literature)
- DiD is not robust to departures from parallel trends. Synthetic control was introduced to address this by weighting all control units, and its estimates tend to be less variable than one-to-one matching. Synthetic control is itself subject to regression-to-the-mean bias when units are selected on extreme pre-period outcomes. — [arXiv 1909.04706, Regression to the mean's impact on SCM](https://arxiv.org/pdf/1909.04706)
- Choosing a control group that satisfies parallel trends "requires domain knowledge rather than data". With two or more control groups, overidentification tests become possible. — [arXiv 2503.11375, DiD meets synthetic control](https://arxiv.org/pdf/2503.11375)
- A 2025 paper shows that DiD and synthetic control can both be expressed as weight choices relating pre-period trends to the counterfactual, and proposes "Synthetic Parallel Trends". — [arXiv 2511.05870](https://arxiv.org/abs/2511.05870)
- Uplift modelling estimates individual treatment effect for targeting. It is evaluated by Qini or uplift curves: rank by predicted uplift and plot cumulative treated-minus-control responders. Under random assignment, the Qini curve is roughly proportional to the uplift curve. Non-random assignment breaks this. — [arXiv 2107.00537](https://arxiv.org/pdf/2107.00537); [arXiv 2611.20752 (telemonitoring uplift, 2026)](https://arxiv.org/pdf/2611.20752)
- Qini can prefer a model with lower true causal gain in simulation. One author proposes doubly robust scores instead (single practitioner source). — [TDS: When Qini rewards the wrong uplift model](https://towardsdatascience.com/when-qini-rewards-the-wrong-uplift-model-use-doubly-robust-scores/)
- Selection bias: a naive treated-vs-untreated gap reflects who chose the treatment (e.g. heavy users adopt features), not the treatment's effect. — [freeCodeCamp: Uplift modeling for personalized AI rollouts](https://www.freecodecamp.org/news/uplift-modeling-for-personalized-ai-rollouts-in-python/)
- Amazon's causal root-cause attribution needs a causal graph. Without one, attribution is descriptive. — [Amazon Science PDF](https://cdn.amazon.science/bc/dd/f39d8aaf426db95869d76eb2f52b/scipub-approval152134-47263635-a-unified-approach-to-interpretable-causal-root-cause-attribution.pdf)

### Inferences
- Claim ladder for a governed product. Each answer should carry one of these labels, and the product should refuse to phrase above its level:
  1. Descriptive: the metric changed by X.
  2. Decomposition: segment or input contributions (an arithmetic identity along certified edges).
  3. Associational: input A co-moved with output B; no causal claim.
  4. Quasi-experimental: DiD or synthetic control estimate, with the named assumption, a pre-trend check and a placebo result.
  5. Experimental: randomised test or holdout estimate with a confidence interval.
- When only observational data exists, the product should say so explicitly. Suggested wording: "This is a decomposition, not a causal estimate. To test whether <lever> moves <metric>, run <holdout design>."
- Quasi-experimental estimators involve analyst judgement (choosing the control pool, the window). In a governed product they fit best as certified analysis templates, with the donor pool, pre-period and assumptions approved by a human, rather than ad hoc LLM-chosen designs.

### Gaps
- No single 2024-2026 head-to-head review of DiD vs synthetic control limits was found. The findings come from several papers.
- I did not retrieve practitioner guidance (e.g. from Lenny's Newsletter or experimentation vendors) on how analytics products should word observational-only answers. The claim ladder is my own synthesis.

## 4. Next-best-action and decisioning systems (Pega, Salesforce)

### Takeaway
Enterprise NBA systems are a pipeline:
1. A human-authored catalogue of actions.
2. Rule-based engagement policies (eligibility, applicability, suitability) that filter it.
3. Predictive models that score propensity.
4. An arbitration formula (Pega: Propensity x Context weight x Value x Levers) that ranks what remains.
5. Business-owned levers that let humans override the ranking.
Salesforce NBA follows the same load, filter, sort, limit pattern in Flow. The model never invents actions. It only ranks pre-approved ones that pass the rules.

### Cited Findings
- Pega Customer Decision Hub arbitration selects and prioritises "the best actions that are most relevant for the customer at the present time". Its components:
  - Propensity (P): AI-predicted likelihood of a positive response; the foundation of arbitration.
  - Context weighting (C): situational relevance, 0-100% per action.
  - Business value (V): a financial value per action, normalised across issues and groups.
  - Business levers (L): manual 0-100% nudges for external factors.
  Priority = P x C x V x L, and the top results are selected. Example: a 25-year mortgage outranks a 15-year one on higher value. — [Pega Academy: Action arbitration](https://academy.pega.com/topic/action-arbitration/v3/in/69621)
- Pega engagement policies are "a set of business rules and practices ... to determine which customers are eligible for which next best actions". There are three condition types:
  - Eligibility: is the customer allowed this action at all?
  - Applicability: does it fit their situation?
  - Suitability: is it appropriate "for ethical or empathetic reasons"?
  Policies are set in Next-Best-Action Designer at group or action level (modules cover CDH '24.1-'26). — [Pega Academy: Eligibility, applicability, suitability](https://academy.pega.com/ja/topic/defining-eligibility-applicability-and-suitability-rules/v4/in/90841); [Pega Academy student guide 2026-08](https://academy.pega.com/sites/default/files/media/documents/2026-08/MIS23971-10-EN-Student%20Guide.pdf)
- Salesforce NBA strategies use "business rules, predictive models, and other data sources" to filter recommendations. The Flow pattern is: Load recommendations, Filter, Branch Select, Sort, Map (build recommendation objects from records), and limit. — [Salesforce Admins blog 2024: NBA and Agentforce](https://admin.salesforce.com/blog/2024/deliver-improved-recommendations-through-next-best-action-and-agentforce); [Salesforce Admins 2019: NBA with Flow](https://admin.salesforce.com/blog/2019/use-einstein-next-best-action-with-flow)
- Salesforce (2024): Flow Builder now matches Strategy Builder except for the Einstein Load node. Both Einstein Recommendation Builder and Strategy Builder "will be sunset", and customers are advised to move to Flow. — [Salesforce Admins blog 2024](https://admin.salesforce.com/blog/2024/deliver-improved-recommendations-through-next-best-action-and-agentforce)
- The RecommendationStrategy metadata type has node arrays for loads, filters, sorts and recommendation limits, plus `limitRepetitions` (cap how often the same recommendation appears per record or user in a period; API v55+). — [Salesforce Metadata API: RecommendationStrategy](https://developer.salesforce.com/docs/atlas.en-us.260.0.api_meta.meta/api_meta/meta_recommendationstrategy.htm)

### Inferences
- The NBA pattern maps directly onto a governed product:
  - The action catalogue = certified playbooks, each linked to the metric-tree nodes it targets.
  - Engagement policies = deterministic, certified preconditions (e.g. "only if churn-risk input is certified and sample >= N").
  - Propensity or value = optional model scores, labelled as estimates.
  - Levers = owner-set weights.
  The LLM's role is to map a question to a typed intent. Selecting among actions stays deterministic and auditable.
- "Suitability" is a useful precedent for a refusal class: the system can refuse to recommend an action that is technically eligible but inappropriate under policy.
- `limitRepetitions` is a precedent for suppressing repeated alerts or recommendations (alert-fatigue control).

### Gaps
- I could not confirm Pega's Universal Control Group or holdout mechanics from a retrieved source. Search returned nothing specific.
- Pega's adaptive model details (e.g. its Bayesian adaptive models, explore and exploit) were not retrieved.
- Agentforce-era changes to NBA beyond the 2024 admin blog were not researched.

## 5. Playbooks and runbooks: "if metric X does Y, do Z", with owners

### Takeaway
Operations disciplines codify metric-to-action mappings as threshold or state-change triggers that create an owned task with a playbook attached:
- Customer success (Gainsight): health score turns red, a CTA is created and assigned to the CSM, and a playbook is attached.
- SRE (Google SRE Workbook): SLO error-budget burn rate exceeds a multi-window threshold, someone is paged, and they follow the runbook.
These are human-authored rules with named owners. Their "intelligence" lies in choosing an actionable trigger, not in causal inference.

### Cited Findings
- GitLab's CS team uses the Gainsight Rules Engine to create a CTA every time a Product Health Score drops from Green to Yellow/Red or Yellow to Red. Rules run daily (CTA rules at 4:30 AM PST). Scorecard rules update sub-scores that roll up to the overall score. — [GitLab Handbook: Gainsight GTM technical docs](https://handbook.gitlab.com/handbook/sales/field-operations/customer-success-operations/gainsight/gainsight-gtm/); [GitLab Handbook: health scoring](https://handbook.gitlab.com/handbook/customer-success/product-usage-data/use-case-adoption/)
- Example compound trigger: a playbook fires when a priority 1 or 2 customer has had no logged calls or meetings in over 60 days. — [GitLab Handbook: non-engaged customer strategies](https://handbook.gitlab.com/handbook/customer-success/csm/engagement/non-engaged-customer-strategies/)
- Gainsight's Adoption Playbooks run when a product-adoption health score is red or orange (once a quarter). In the Rules Engine, if an existing CTA has no playbook and the new one does, the playbook is applied. — [Gainsight Marketplace: Adoption Playbooks](https://www.gainsight.com/marketplace/item/adoption-playbooks/); [Gainsight: Creating and closing CTAs from Rules Engine](https://support.gainsight.com/Gainsight_NXT/04Cockpit_and_Playbooks/03Admin_Guides/Creating_and_Closing_CTAs_from_Rules_Engine)
- Caveats: Gainsight's own tutorial on health-score-change triggers is marked "[OBSOLETE]". A community thread reports that previous and current score can read the same in the Rules Engine, which breaks score-delta triggers. — [Gainsight obsolete tutorial](https://support.gainsight.com/Cockpit_and_Playbooks/Examples_and_Tutorials/Tutorial%3A_Trigger_a_CTA_based_on_a_change_in_health_score); [Gainsight community](https://communities.gainsight.com/customer-success-cs-15/how-can-i-trigger-a-cta-when-automated-health-score-dropped-by-10-5706)
- The Google SRE Workbook's "Alerting on SLOs" chapter turns SLOs into "actionable alerts on significant events". It compares six alerting approaches, the most advanced being multiwindow, multi-burn-rate alerts, which catch big problems fast and small ones over longer windows. — [Google SRE Workbook ch. 5](https://sre.google/workbook/alerting-on-slos/)
- Commonly cited tiers from the workbook:
  - Page when burn rate >= 14.4 over 1 h (5 min short window), i.e. 2% of a 30-day budget gone in an hour.
  - Page when burn rate >= 6 over 6 h (30 min short window), i.e. 5% of the budget.
  — [Pydantic: SLO monitoring](https://pydantic.dev/articles/slo-monitoring-logfire) (secondary; verify against the workbook table)
- Burn rate = budget consumed x SLO period / alert window. — [Google Cloud: alerting on budget burn rate](https://docs.cloud.google.com/stackdriver/docs/solutions/slo-monitoring/alerting-on-budget-burn-rate); [Medium: How to alert on SLOs](https://medium.com/google-cloud/how-to-alert-on-slos-2a5ce8c4e7dd)

### Inferences
- A common schema emerges for a governed "metric to playbook" binding:
  - certified metric ID and version;
  - trigger (threshold, state change or burn rate over a window);
  - minimum sample or eligibility guard;
  - owner (role or person);
  - the playbook (ordered steps and the lever it pulls);
  - expected effect and the measurement plan;
  - a cool-down or repetition limit.
  This is close to a DMN decision table (section 7) and can be certified the same way metric definitions are.
- The SRE lesson for business metrics: trigger on rate of consumption against a target over multiple windows, not on raw point drops. This cuts noise-driven actions, which regression to the mean (section 6) would otherwise make look successful.
- RevOps examples (e.g. pipeline coverage below 3x, then trigger a pipeline-generation play) are common practice, but I found no primary source in this pass.

### Gaps
- No retrieved source for RevOps-specific metric-to-playbook mappings (pipeline coverage, win-rate, stage conversion triggers).
- Current (2025-2026) Gainsight docs on score-change triggers were not confirmed, since the tutorial is obsolete.
- PagerDuty or incident.io runbook-automation specifics were not researched.

## 6. Closed-loop measurement: action logging, holdouts, pre/post caveats, decision journals

### Takeaway
To learn whether an action worked, log the action (what, who, when, which units, expected effect) and compare against a counterfactual. The best counterfactual is a randomised holdout. Variance can be reduced with pre-period covariates (CUPED). Naive pre/post comparisons are confounded by seasonality, concurrent changes and regression to the mean, especially when the action was triggered because the metric was extreme.

### Cited Findings
- CUPED (Deng et al., 2013) reduces metric variance using data captured before experiment exposure. The adjustment is zero in expectation, so it targets the same lift as the unadjusted estimate. Missing pre-period data is handled without dropping subjects (paper section 4.2). — [Datadog Experiments docs: CUPED](https://docs.datadoghq.com/experiments/statistics/cuped/)
- CUPED is a special case of ANCOVA, with the pre-period outcome as a single covariate. LaunchDarkly applies it only to metrics with events in the 7 days before the experiment starts. — [LaunchDarkly: Covariate adjustment and CUPED](https://launchdarkly.com/docs/fed-docs/guides/statistical-methodology/cuped)
- The variance reduction achieved depends on the correlation between the auxiliary data and the outcome. — [arXiv 2410.09027](https://www.arxiv.org/pdf/2410.09027)
- Selecting units on extreme pre-period outcomes induces regression-to-the-mean bias, even in synthetic control. — [arXiv 1909.04706](https://arxiv.org/pdf/1909.04706)
- Parallel trends rarely holds over long horizons, so long pre/post windows weaken DiD-style inference. — [Arkhangelsky & Imbens 2024](https://pdf.arxiv.org/pdf/2311.15458)
- Qini and uplift evaluation needs randomised treatment and control groups to be interpretable. — [arXiv 2107.00537](https://arxiv.org/pdf/2107.00537)

### Inferences
- A closed loop for a governed product:
  1. Every recommended or taken action is written to an append-only action log: action ID, playbook version, triggering metric value and definition version, target units, owner, timestamp, expected direction and size, and measurement plan.
  2. Where feasible, a holdout is reserved at trigger time. Without one, the follow-up answer is capped at "pre/post, not causal".
  3. Follow-up evaluation runs as a certified analysis on certified metrics. It reports the estimate, the interval, the design used and the caveats it carries (seasonality, concurrent launches, regression to the mean when the trigger was a threshold breach).
- Threshold-triggered actions are the textbook regression-to-the-mean case: the metric was selected because it was extreme, so it will tend to improve on its own. A product should automatically attach this caveat to any pre/post result whose action was triggered by a threshold rule.
- Comparing against the same period last year, or a seasonally adjusted forecast, as the baseline is a partial guard against seasonality. It does not identify causation.

### Gaps
- No retrieved source on decision journals (e.g. Annie Duke's or Farnam Street's decision-journal practice), or on decision logging in analytics products. These are omitted as uncited.
- No retrieved citable source specifically on regression to the mean in business pre/post evaluation, other than the SCM paper. The general statistical point is well established but uncited here.
- I found no source on how large companies size or rotate long-term universal holdouts.

## 7. Gartner decision intelligence and decision modelling (DMN)

### Takeaway
Gartner narrowly defines decision intelligence as the practice of documenting and engineering how decisions are made. Its market framing (2024 market guide, 2026 Magic Quadrant) centres on platforms that combine explicit decision modelling with AI and analytics to support, augment or automate decisions, with monitoring, governance and learning from outcomes. OMG's DMN standard (current published line 1.x; 1.5) gives that a formal notation:
- decision requirements diagrams (DRDs) that link decisions to inputs and knowledge sources;
- decision tables with hit policies that make rule conflicts explicit.

### Cited Findings
- Gartner "narrowly defines decision intelligence as the process of documenting and engineering how decisions are made" (as reported by TechTarget; the Gartner glossary page returned 403 to the fetch). — [TechTarget: What is decision intelligence](https://www.techtarget.com/searchbusinessanalytics/definition/decision-intelligence); [ComputerWeekly DE](https://www.computerweekly.com/de/definition/Entscheidungsintelligenz-Decision-Intelligence)
- Gartner's July 2024 Market Guide describes DI platforms as combining "explicit decision modeling", AI and analytics to support, augment or automate decision making, driving business outcomes. — [Gartner document abstract 5609191](https://www.gartner.com/en/documents/5609191)
- FICO, citing Gartner's 2026 Magic Quadrant for DI platforms: software that supports, augments and automates decision making, with monitoring, governance and learning from outcomes (vendor secondary source). — [FICO blog](https://www.fico.com/blogs/what-decision-intelligence-software-and-should-you-invest-it)
- Gartner's Roy Schulte (2021 presentation) calls DI a practical discipline and recommends starting from a business-driven decision model built from analytics, rules and business logic, which feeds a runtime decision service. The extracted text was fragmentary. — [BrightTALK / Gartner slides](https://www.brighttalk.com/resource/core/365232/oct8rschulte_793834.pdf)
- OMG DMN 1.5 (document dtc/23-02-10) is the current specification line. — [OMG DMN 1.5 PDF](https://omg.org/spec/DMN/1.5/PDF); [Beta1](https://www.omg.org/spec/DMN/1.5/Beta1/PDF)
- DMN decision table hit policies make overlapping rules explicit:
  - Unique: only one rule may match; overlap is an error.
  - First: the first match in rule order.
  - Any: overlaps are allowed only if outputs are identical.
  - Rule Order: all matches, in order.
  - Collect: all matches, optionally aggregated with Sum, Min, Max or Count.
  — [Red Hat Decision Manager: DMN elements](https://docs.redhat.com/en/documentation/red_hat_decision_manager/7.0/html/designing_a_decision_service_using_dmn_models/dmn-elements-ref); [Camunda: DMN hit policy](https://docs.camunda.io/docs/components/modeler/dmn/decision-table-hit-policy/); [Laserfiche: Hit policies](https://doc.laserfiche.com/laserfiche/en-us/content/pa-rl-tables-hit-policies.htm)
- An OMG issue (DMN14-88) on First and priority under partial inputs was closed with no change. — [OMG issue DMN14-88](https://issues.omg.org/issues/DMN14-88)

### Inferences
- DMN fits a refuse-don't-guess product well:
  - A Unique hit policy turns ambiguous metric-to-playbook rules into a validation error at certification time, not a runtime guess.
  - A DRD records which certified metrics and which knowledge sources (e.g. experiment results) each decision depends on, which also gives lineage for audit.
  - Gartner's "documenting and engineering how decisions are made" matches the human-certification gate: decision models, like metric definitions, should be Git-backed, reviewed and versioned.
- Gartner's "learning from outcomes" is the closed loop in section 6. Without action logging and holdouts, a DI platform cannot honestly claim it.

### Gaps
- The exact current wording on Gartner's own glossary page was not retrieved (403).
- The DMN 1.5 hit-policy text was read only through vendor implementations, not the specification PDF itself. Whether 1.5 is formally released or still beta in December 2026 was not confirmed (the Beta1 page listed the release date as TBD).
- Gartner's "decision modeling practices" beyond the 2021 slides (e.g. any 2025-2026 DI hype cycle notes) were not retrieved.
