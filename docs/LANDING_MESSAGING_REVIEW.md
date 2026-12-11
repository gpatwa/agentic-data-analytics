# Landing page messaging review (for CEO, Founder, CPO, CMO)

Status: **Review brief, not an approval.** Prepared by the implementing agent. Nothing here is signed off; each decision below needs a named person's answer in their own words. Live page: https://analytics.koraiq.dev/welcome (Cloudflare; the Azure Static Web App was retired 2026-12-11) (source: `apps/landing/src/pages/Landing.tsx`, a separate marketing site from the product apps).

## What the page says today

| Element | Current copy |
|---|---|
| Headline | "Agentic analytics you can trust." (previous draft: "Answers you can defend.") |
| Subhead | "Your team asks. Compass answers from definitions you've certified, and shows the SQL and evidence behind every number." |
| Supporting line | "The model never writes SQL. A deterministic compiler builds each query from your certified metrics, under policy and budget checks, and a person reviews anything risky. If Compass cannot answer safely, it says so." |
| Positioning | Governed analytics: certified definitions, no model-written SQL, refuses instead of guessing, human review for risky queries, tamper-evident evidence trail |
| Stage statement | "Pilot-stage product"; "we have not completed a SOC 2 audit or a formal third-party security review" |
| CTAs | "Try Compass" (opens the analytics pilot app), "Talk to us about a pilot" (mailto demo@kavachiq.com) |
| Personas | Finance, RevOps, Data, Engineering, Security, Every team |

## Positioning choice and the research behind it

The message is **governed, trustworthy agentic analytics**, not "Agentic RAG". Agentic RAG describes how the older support and search products work; it is a technique, not a buyer's problem. Headline candidates considered: "Answers your auditors will accept" (accurate but flat, avoids buyer vocabulary), "Trusted AI analytics, with the guardrails on", "AI that shows its work", and the chosen "Agentic analytics you can trust" (category language plus the trust claim).

Desk research (web, October 2026). Sources are mostly vendors; Gartner full reports were paywalled; this is not buyer research.

| Finding | Source | Reliability |
|---|---|---|
| Market is crowded: warehouse-native agents (Snowflake Cortex Analyst, Databricks Genie), BI vendors (ThoughtSpot, Omni, Sigma, Power BI, Looker), semantic-layer vendors (Cube, dbt), AI-analyst startups (Zenlytic, Hex) all pitch governed or trusted answers | [Rework guide](https://resources.rework.com/tools/ai-agents/best-ai-agents-for-data-analysis-2026), [ThoughtSpot](https://thoughtspot.com/press-releases/thoughtspot-expands-governed-enterprise-ai-with-snowflake-cortex-ai-and-semantic-views), [Omni vs Zenlytic](https://www.basedash.com/vs/omni-vs-zenlytic) | Vendor-sourced |
| Semantic-layer-grounded, deterministic query generation beats free-form text-to-SQL on enterprise accuracy | [dbt](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026), [Strategy](https://software.strategy.com/blog/70-80-percent-accuracy-isnt-good-enough-for-enterprise-ai), [arXiv paper](https://arxiv.org/pdf/2606.31041) (94% on Spider2-snow) | Two vendor, one academic |
| Buyers lack confidence in agent governance: 13% had governance structures, 19% high confidence in vendor hallucination protection, 75% piloting some agents but 15% fully autonomous | [IDM on Gartner](https://www.idm.net.au/node/15402), [The Register](https://theregister.com/2025/10/01/gartner_ai_agents) | Secondary reports of a Gartner survey of IT application leaders (2025) |
| Gartner (2026): agentic analytics adopters struggle with ROI, trust, governance, cost control; advice to enforce deterministic controls regardless of agent behavior | [Gartner abstracts](https://www.gartner.com/en/documents/8273821), [Gartner](https://www.gartner.com/doc/7412630) | Abstract only |
| Audit trails and approvals scaled to risk are rising requirements | [Immuta](https://www.immuta.com/blog/to-trust-ai-you-need-to-trust-your-data/), [Akka](https://trust.akka.io/csa-atf), [Saviynt](https://saviynt.com/blog/building-trust-ai-agents-accountability-audit) | Vendor opinion |

Implication: the architecture (semantic layer, deterministic compile) is table stakes, not a moat. The candidate edge is the combination of no model-written SQL, designed refusal, separation of duties (requesters cannot approve their own runs; AI assistants cannot decide), and a replayable tamper-evident evidence trail. We have **not** verified that competitors lack comparable approval gates, so the page must not say "no one else does this".

Not done: competitor product-documentation comparison, buyer interviews, pricing or willingness-to-pay work, Wren AI and Databricks Genie details.

## Claims and the evidence behind them

| Claim | Evidence | Confidence |
|---|---|---|
| Model never writes SQL; a deterministic compiler does | Code and adversarial tests (graph corpus, poisoning corpus) | High |
| Refuses or asks instead of guessing | Observed on the live pilot ("show me all orders" refused; small groups refused) | High |
| Small groups are suppressed (min group size 10) | Observed on the live pilot | High |
| Human review for costly/sensitive queries; requester cannot approve own run | Code and tests; review flow not yet exercised by real reviewers | Medium |
| Tamper-evident evidence trail; rows not stored in the audit record | Code and tests | High (tested), unproven at scale |
| Tenant isolation | Adversarial tests; one tenant only in the pilot | Medium |
| Read-only database role | Verified locally and in bootstrap | High |
| "Agentic analytics" category fit | Matches Gartner's category name; our runtime is a governed multi-step graph, not an open-ended autonomous agent | Medium: confirm the term fits how we want to be perceived |
| Works on PostgreSQL and DuckDB | Code and tests; one live PostgreSQL pilot | Medium |
| Answers for your own data in minutes | Not evidenced; the pilot uses sample data | Do not claim |

Removed because unevidenced: SOC 2 / GDPR status, aggregate rating, the 70% testimonial, Jira/Salesforce/on-call actions, SaaS connector list, "Backed by Anthropic", "Built in the open".

## Questions per role

**CEO**
0. Is trust the lead message ("Agentic analytics you can trust") given every competitor also claims governed or trusted answers, and is "pilot-stage" honesty a strength or a cost?
1. Is "governed answers, with proof" the story we want to lead with, or a growth/ROI story? (We have no ROI evidence yet.)
2. Who is the first buyer: data leader, security/compliance, or a business unit head?
3. Is stating "pilot-stage" and "no SOC 2 yet" acceptable externally, or do we withhold until we have a design partner?

**Founder**
1. Is the differentiation (no model-written SQL, refuses when unsure) accurate to the product vision, and is anything important missing (e.g. the knowledge/judgment graph direction, which is roadmap only)?
2. Which claims are you willing to defend in front of a skeptical customer today?
3. Is "Compass" the final name? The footer and SEO currently use it.

**CPO**
1. Does the page describe the product a pilot user actually gets today (analytics web app with a pasted access token, single dataset)?
2. Which persona pages (Finance, RevOps, Engineering, Security) are true enough to keep, given only one dataset type is supported?
3. Where should "Try Compass" lead? Today it links to the support app home, which has no backend on the landing site; the analytics app needs a token. A real sign-in flow is not built.

**CMO**
0. Does "Agentic analytics you can trust" differentiate, or should we hold "Answers your auditors will accept" / "AI that shows its work" for proof lines and social? Is "agentic" the right category word for us?
1. Is "Answers you can defend" a category-defining line or generic? What is the one-sentence positioning against "chat with your data" tools and BI copilots?
2. Who is the audience for the page (data leader, security/compliance, business unit head), and does the tone fit them? Is the pilot-stage honesty a trust asset or a conversion cost?
3. Proof: with no customers, which proof points can we show honestly (live demo, evidence trail screenshot, a sample refusal) instead of testimonials and ratings?
4. Naming and brand: is "Compass" cleared for use (trademark, domain), and what are the domain, SEO, and social-card plans? The page currently lives on an Azure default hostname.
5. Persona pages: which of Finance, RevOps, Data, Engineering, Security get dedicated campaigns, and does each message match something the product demonstrably does?
6. Call to action: "Try Compass" versus "Talk to us about a pilot". Which funnel do we want while we are pilot-only?

## Decisions to record

| Decision | Owner | Answer |
|---|---|---|
| Lead message and first buyer | CEO | |
| Which claims stay | Founder | |
| CTA destination and persona pages | CPO | |
| Public pilot-stage and no-SOC-2 wording | CEO + Founder | |
| Positioning line, brand/naming, domain, proof points | CMO | |

Known follow-ups regardless of answers: add a real domain (currently an Azure default hostname), fix the CTA target, and decide whether the in-app Agents page (which lists connectors and actions we do not ship) should be trimmed to match.

## Update 2026-11-13: context layers and auto ontology

Desk research (web, November 2026; vendor sources, not buyer research): Databricks announced Genie Ontology (learned context, early access) over Unity Catalog metric views; WisdomAI sells an "Enterprise Context Layer" that learns from usage and argues classic semantic layers are built for human analysts; NVIDIA's open-source Auto Ontology drafts an ontology from database profiling and has experts certify it; Microsoft Fabric generates ontologies from semantic models. The common pattern is AI-drafted context with a human gate.

Copy changes in this update, each limited to what the product demonstrably does:
- **SQL claims removed.** The page said answers "show the SQL". The governed v2 path does not return generated SQL (the live validation of 2026-11-13 showed `evidence.generated_sql` absent; the SQL panel in the web app belongs to the older v1 path). Copy now says definitions used, filters, policy decision, result fingerprint and an evidence trail. Restoring "shows the SQL" is a product and security decision (what end users may see), not a copy fix.
- **Two FAQs added.** "Does Compass build the ontology automatically?" says not yet: definitions are certified by the data team in Git; in pilot Compass reads dbt/OpenMetadata metadata and turns feedback into proposals a person reviews (ADS-044, ADS-052, ADS-053: implemented locally on fakes, still at `review`); automatic drafting from a schema is roadmap only. "Why certified definitions instead of learned context?" frames certification as the control against silent drift.
- Headline unchanged.

Decisions for the named owners: whether to lead the headline with the certified-versus-learned contrast, whether the SQL should be exposed on v2 answers, and whether to name competitors anywhere (the copy does not).

## Update 2026-11-19: Connect mode, data sources, drafted definitions, and what we measured about ourselves

Consulted (two read-only reviews, fed the same claims ledger): a CMO-style messaging review and a design-lead review. Where they disagreed, the owner chose: **a full "Connect your own warehouse" section** (the CMO had recommended a roadmap card and one FAQ), **a card on the page for the refusal-gap finding** (the CMO had recommended one line and a linked note), and **"Talk to us about a pilot" as the primary button with "Try the demo workspace" secondary** (as both recommended).

Changes, each limited to evidence and each non-shipped item labelled with a status badge (`Live in pilot`, `In internal validation`, `Not available to customers`, `Planned`; an icon and the words carry the stage, never colour alone):
- **Subhead** now says the model interprets and certified definitions, a deterministic compiler and a human decide what runs. Headline unchanged.
- **"What we saw when we tested it end to end"** replaces "Seen on the pilot": seven observations from the 2026-11-18 Databricks sandbox run (`docs/design/CONNECT_C5_RESULTS.md`), captioned as validation on 30 synthetic rows, ten questions, one tenant of ours, not a customer result and not a benchmark. The two earlier pilot refusals stay as one line.
- **Data sources**: PostgreSQL and DuckDB `Live in pilot`; Snowflake and Databricks `In internal validation` and `Not available to customers`; other warehouses `Planned`. Sources: `docs/WAREHOUSE_CONNECTOR_CAPABILITIES.md`, the Connect results documents.
- **Connect your own warehouse** (three steps, what you can inspect, an inline SVG): the generated script, the read-only identity limited to named tables, custody and rotation. It says the production secret store has only been tested against stand-ins and that no customer has connected a warehouse.
- **Business definitions for AI** (Draft, Certify, Run): Draft is `In internal validation`, run against a real PostgreSQL pilot server and a Databricks sandbox; Certify and Run are `Live in pilot`. No accuracy figures. Consistent with `docs/AUTO_ONTOLOGY_NARRATIVE.md`: nothing is claimed beyond "AI drafts, people certify, only then does anything run".
- **What we measured about ourselves**: the refusal gap and the offline synonym and coverage figures (`docs/evaluation/semantic-synonyms-s3-report.md`, `intent-coverage-k2-report.md`), each labelled as offline, author-written and not a real-workload figure, with the trade-off (4 of 20 valid questions newly refused) stated. Both features are described as not available and not enforced.
- **Roadmap** now lists the unshipped items with badges; Personas merged into Security; "Scoped to the asker" merged into Security; the duplicate "Certified analytics path" section removed; the trust strip carries a label legend and "Refuses instead of guessing"; four FAQ answers updated or added, each with the stage word in its first sentence because the FAQ is also published as structured data.

Not claimed, and why: Snowflake or Databricks "support" (only our own sandboxes), any accuracy percentage on real data, "minutes to value", certifications, customers, MCP or agent integrations (not mounted), that synonyms or the coverage check are live, and anything about competitors.

**Open items for the owner:** (1) the FAQ "Does Compass build the ontology automatically?" and the older sentence that Compass "can read dbt and OpenMetadata metadata" in pilot predate this update; the 2026-11-13 note above records those paths as implemented locally on fakes, so confirm that wording is still true. (2) The FAQ points to a "current security and evidence summary" on request: make sure one exists before publishing, because the new sections invite the question. (3) Publishing was then a separate manual deploy (`deploy-landing-azure.yml`). Since 2026-12-11 the landing site is on Cloudflare and every merge to `main` that changes it is published automatically (`deploy-landing-cloudflare.yml`).

## Update 2026-12-07: two answer paths (S4 of `docs/design/TWO_ANSWER_PATHS_STRATEGY.md`, ADR-ADS-010)

The owner's direction is "answers from day one, certified answers when they matter". The landing page does not say that yet, because the
standard path is off in every deployment until the security review's findings are fixed and decision 5 is decided. Changes:
- **FAQ "How is Compass different..."**: "Compass never runs model-written SQL" becomes "Compass as available today never runs
  model-written SQL" (true now; does not become false the day standard answers ship).
- **Roadmap**: "Standard answers, labelled, with a path to certified", badges `In internal validation` and `Not available to customers`.

Left unchanged on purpose: the subhead and the trust strip's "No model-written SQL" (true of the product as available). When standard
answers ship, both must change in the same release, to: "Answers from day one, labelled. Certified answers when they matter: the model
never writes SQL for a certified answer." Not claimed: any accuracy figure for standard answers (no live-model measurement yet).
