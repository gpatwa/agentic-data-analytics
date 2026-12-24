# Vendor landscape: governed insight to action (as of 2026-12-12)

Scope note: research ran on a budget of about 20 tool calls across 16 products, including Hex, which was added mid-task. The depth is uneven. Palantir, Microsoft Fabric, Hex and Snowflake rest on primary docs. ThoughtSpot, Tableau, Aera, Tellius, Amplitude, o9 and Anaplan rest mostly on vendor press and blogs. Pyramid rests on a BARC review and vendor pages. Peak AI, Pecan AI, Mixpanel and Sisu returned no usable results, so their profiles are absent. Each finding is labelled DOC (product documentation), PRESS/BLOG (vendor marketing) or 3P (third party). Where a page showed no date, the note says "undated".

## How does each product generate "what to do" suggestions, and are they grounded in governed definitions or free model output?

### Takeaway
Almost every vendor now uses an LLM agent to produce the "what to do" text. Grounding varies:
- **Model-written suggestions, grounded in a semantic layer the vendor names:** Tableau Next (Tableau Semantics), Hex (Governed mode), Power BI Copilot (semantic-model quality).
- **Action catalog authored by people:** Palantir (action types), Fabric (Activator rules and declared actions), Aera (approved skills and policies). In this group the model picks from or proposes within the catalog; it does not invent the action.
- **Statistical "why" analysis with an LLM narrating it:** Tellius (correlation, segmentation, variance), Fabric Investigator insights.

### Cited Findings
**Microsoft Fabric Activator / operations agents / Power BI**
- (DOC) Activator rules are deterministic conditions authored by people. Built-in actions are email, Teams messages, and launching Fabric items: pipelines, notebooks, Spark job definitions, Dataflows, and User Data Functions (preview). — [MS Learn: Activator rule actions](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/data-activator/rule-actions); [Activator introduction](https://learn.microsoft.com/en-us/fabric/data-activator/data-activator-introduction)
- (DOC) Operations agents (Real-Time Intelligence) use an LLM to choose an action. Each action has a name, a description and parameters, and "the agent uses this information to decide which action is appropriate when conditions are met." Teams messages include "a summary of the insights and recommended actions." — [MS Learn: Operations agent actions, updated 2026-07-02](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/operations-agent-actions)
- (DOC) Investigator insights (preview) run automatically on an anomaly. They detect "correlated or explanatory patterns" and produce "a summary of the root cause". If nothing is found, the agent says it found "no statistically significant patterns". It may suppress results that contradict the alert logic or are irrelevant. — [same page, 2026-07-02](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/operations-agent-actions)
- (DOC) Copilot in Fabric/Power BI: Microsoft says responses "might include inaccurate or low-quality information" and are "non-deterministic". Quality "depends significantly on the quality of the semantic model". Copilot only retrieves data the user is permitted to see. — [MS Learn: How Copilot works (undated)](https://learn.microsoft.com/en-us/fabric/fundamentals/how-copilot-works)

**ThoughtSpot**
- (PRESS) Spotter agents were announced 2025-12-10. ThoughtSpot says Spotter can "suggest and even take actions on your behalf"; that phrasing is aspirational and in the future tense. — [SiliconANGLE 2025-12-10](https://siliconangle.com/2025/12/10/thoughtspot-agents-aimed-automating-analytics-lifecycle/); [ThoughtSpot blog (undated, likely 2025)](https://www.thoughtspot.com/blog/insights-to-actions-with-agentic-analytics)
- (BLOG) Next-gen Spotter lists "change analysis" for "why" questions and conversational deep analysis. The blog does not mention SpotIQ, and documents no action types, permissions, write-back or audit trail. — [ThoughtSpot blog](https://www.thoughtspot.com/blog/insights-to-actions-with-agentic-analytics)

**Salesforce Tableau Next / Pulse**
- (PRESS) Tableau Next ships three agent skills: Data Pro, Concierge and Inspector. Concierge offers natural-language Q&A "suggesting root causes and next-best actions". Inspector tracks metrics and sends real-time alerts. All three are "underpinned by Tableau Semantics". — [Salesforce press 2025-04-15](https://www.salesforce.com/news/press-releases/2025/04/15/tableau-next-announcement/); [TechTarget](https://www.techtarget.com/data-technologies/news/366622614/Tableau-enters-the-agentic-AI-era-with-the-launch-of-Next)
- (BLOG) "Proactive intelligence" in Tableau Next delivers insights "with recommended actions", ranked by urgency in Slack. Setup requires an AI-ready semantic model, Slack connected to Salesforce, and an Agentforce agent assigned per user. — [Salesforce blog (undated)](https://www.salesforce.com/blog/how-to-set-up-proactive-intelligence-tableau-next/)
- (PRESS) Pulse uses AI to surface key metrics into Slack, email and Salesforce. Its Slack digests are AI-generated summaries. — [Tableau Pulse page](https://salesforce.com/products/tableau-pulse)

**Palantir AIP / Foundry**
- (DOC) Actions are action types authored by people in the Ontology. AIP Logic functions (LLM-backed) can propose Ontology edits. With staged writes, edits are held in temporary storage and can be "automatically applied or staged for human review". — [Palantir: Staged writes in AIP Logic (beta per JP page; undated)](https://palantir.com/docs/foundry/logic/staged-writes/); [AIP Logic overview](https://www.palantir.com/docs/foundry/logic/overview/)
- (DOC) A Logic function's edits are written to the Ontology only when it is executed through an action. — [AIP Logic docs](https://www.palantir.com/docs/foundry/logic/)

**Tellius**
- (BLOG) Agent Mode was announced in October 2025. A "why" question makes Kaiya run "correlation, segmentation, and variance analysis" through specialist agents for SQL, statistics, ranking and synthesis. A "Validator" checks results. — [Tellius: Agent Mode](https://www.tellius.com/resources/blog/tellius-agent-mode-agentic-analytics); [Deep Insights](https://www.tellius.com/guided-insights)
- (BLOG) Tellius claims Dresner ranked it #1 in an Agentic AI report (Nov 2025). Not independently verified. — [Tellius blog](https://www.tellius.com/resources/blog/what-is-agentic-analytics)

**Aera Technology**
- (PRESS) June 2025 release: in "Skill Building", a user describes a problem and the system "proposes a plan, which the user reviews, refines and approves before it becomes governed decision automation". "Policy Studio" drafts rules from a policy document "for human approval". — [Unite.ai](https://unite.ai/aera-six-updates-building-governing-enterprise-ai-decisions); [BusinessWire 2025-06-11](https://www.businesswire.com/news/home/20250611030397/en/Aera-Technology-Advances-People-Centric-Decision-Intelligence-with-Agentic-AI)
- (VENDOR FAQ) In augmentation mode, "AI recommends specific actions with full context and projected impact." — [Aera FAQ (undated)](https://www.aeratechnology.com/decision-intelligence-faq/)

**Snowflake Intelligence / Cortex Agents (now also branded CoWork in newer guides)**
- (DOC) Cortex Agents route between Cortex Analyst (semantic views/models), Cortex Search and "custom tools". Custom tools are stored procedures or UDFs implementing business logic or calling backend systems. — [Snowflake docs: Cortex Agents](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents)
- (DOC/quickstart) The canonical action example is a `SEND_EMAIL` stored procedure. The LLM fills the email body; the quickstart says that if no body is given, the agent should "summarize the last question". — [Snowflake quickstart](https://quickstarts.snowflake.com/guide/getting-started-with-snowflake-intelligence/index.html)

**Databricks Genie / Agent Bricks**
- (DOC) Supervisor Agent orchestrates Genie spaces and other sub-agents. Current docs label it legacy and point new low-code agents to "Genie Agents". The Supervisor Agent GA blog is dated 2026-02-10. — [Databricks docs](https://docs.databricks.com/aws/en/agents/agent-bricks/multi-agent-supervisor); [Databricks blog](https://www.databricks.com/blog/agent-bricks-supervisor-agent-now-ga-orchestrate-enterprise-agents)

**Hex (added at owner request)**
- (DOC) Threads is a conversational agent over warehouse tables and semantic models. It "heavily prioritizes semantic models" and prioritizes endorsed data. Governed mode lets an admin limit the agent to Endorsed data, Semantic models only, or a custom set. Admins can make Governed mode required for Explorers or the default. — [Hex docs: Threads (undated)](https://learn.hex.tech/docs/explore-data/threads)
- (DOC/BLOG) The Notebook Agent can use "any data connection or semantic model a user has access to". The Fall 2025 launch added semantic-catalog tools and a Modeling Agent. Semantic models sync from dbt MetricFlow, Cube or Snowflake. — [Hex docs: Notebook agent](https://learn.hex.tech/docs/explore-data/notebook-view/notebook-agent); [Hex Fall 2025 launch](https://hex.tech/blog/fall-2025-launch/); [Context Studio](https://hex.tech/product/context-studio/)
- (DOC changelog) Views on semantic models (2025-11-19); Databricks Metric Views integration (2025-10-15); Threads can write Python (2026-03-24). — [Hex changelog](https://learn.hex.tech/changelog)
- (DOC) Hex documents no "recommended action" feature. Threads output is analysis, not action proposals.

**Amplitude**
- (PRESS) AI Agents launched 2025-06-10. An agent "develops data-backed hypotheses about what's causing the friction, designs targeted A/B tests ... and requests your permission to run experiments". A 2026-02-17 release added a Global Agent plus four specialist agents (dashboard monitoring, session review, experiments, feedback) that "recommend actions to take in real time". — [Amplitude press](https://amplitude.com/press/ai-agents); [Amplitude press 2026-02-17](https://amplitude.com/press/amplitude-introduces-agentic-ai-analytics-for-the-next-era-of-product-experiences)
- (3P/partner) Amazon Bedrock models generate code for the web variants. — [AWS APN blog](https://aws.amazon.com/blogs/apn/accelerate-product-growth-with-amplitude-ai-agents-and-amazon-bedrock)

**o9 / Anaplan**
- (PRESS) June 2025: o9 piloted agents that "surface insights, evaluate scenarios, and recommend actions autonomously". They are built on generative AI plus its Enterprise Knowledge Graph. — [BusinessWire 2025-06-03](https://www.businesswire.com/news/home/20250603593068/en); [Computer Weekly](https://www.computerweekly.com/blog/CW-Developer-Network/o9-Solutions-aim10x-2025-Inside-new-agentic-functions-in-demand-planning)
- (PRESS) 2025-12-09: Anaplan announced CoModeler, a role-based agent that builds planning models. It said its first autonomous agents would come in H1 2026 "with actions kept under human oversight". — [Anaplan news 2025-12-09](https://www.anaplan.com/news/anaplan-introduces-new-suite-role-based-ai-agents/)

**Pyramid Analytics**
- (VENDOR) GenBI turns natural-language requests into insights and visualizations. Pyramid positions it as a "decision intelligence" platform combining data prep, BI and data science. — [Pyramid GenBI](https://pyramidanalytics.com/generative-bi)

### Inferences
- The market has converged on one pattern: an LLM narrates and selects, and an action catalog authored by people bounds what can happen. That holds for Palantir action types, Fabric declared actions, Snowflake custom tools and Aera skills. Free-form, model-invented actions are not the documented norm; they appear only in aspirational marketing (ThoughtSpot, o9 "autonomously").
- Fabric and Tellius are the only products found that document the "why" as statistical, not purely LLM output. Fabric also documents an explicit "no significant pattern" outcome. That is the closest documented analogue to a typed refusal.
- Hex's Governed mode with "semantic models only" is the closest documented analogue to a certified-only answer path.

### Gaps
- Tableau Pulse insight generation method: my prior knowledge is that it uses statistical insight types with an LLM summary, but this was not re-verified from help.salesforce.com in this pass.
- ThoughtSpot SpotIQ's current status and its relationship to Spotter change analysis: not found in docs.
- Power BI Copilot "what to do" suggestions (as distinct from Q&A): no documentation found.
- Peak AI, Pecan AI and Mixpanel (Spark AI / agents): no results found in this pass. No claims are made.
- Snowflake's acquisition of Sisu Data (reported around 2023, so possibly dated) and whether Sisu's "why" analysis survives in Cortex: not verified in this pass.
- Databricks Genie Agents' action/tool capabilities: not documented in sources found.

## Who authors/approves action logic (business owner, data team, admin), and is there an approval step before an action fires?

### Takeaway
Three vendors document a concrete per-action human approval: Palantir (staged writes as proposals), Fabric operations agents (a recipient approves a recommendation in Teams) and Databricks Supervisor API (MCP tool-call approval). Aera and Amplitude claim approval in press material. Activator rules and Snowflake custom tools fire with no per-event approval once the author has built and started them.

### Cited Findings
- (DOC) Palantir submission criteria (formerly "validations") gate whether an action can be submitted. They are built from conditions on the current user (ID, groups), parameters and execution context, combined with all/any/none operators. "Actions can only be submitted if all the submission criteria are met." Each root condition carries a failure message shown to end users. Builders test criteria in Ontology Manager. Attachment and object-set parameters are not supported. The docs warn that `NOT` conditions on group membership can pass unintentionally with scoped tokens. — [Palantir: Submission criteria (undated, (c) 2026)](https://palantir.com/docs/foundry/action-types/submission-criteria/)
- (DOC) Creating or editing action types requires the actions-admins group (per Workshop docs). — [Palantir: Use actions in Workshop](https://palantir.com/docs/foundry/workshop/actions-use/)
- (DOC) Palantir Automate can stage actions backed by staged-write functions as proposals for human review. — [Palantir: Staged writes](https://palantir.com/docs/foundry/logic/staged-writes/)
- (DOC) Fabric operations agent: "When a recipient approves a recommendation, the agent executes the action on behalf of the creator, using the creator's permissions." Recipients must be in the organization and have write permission on the agent item. — [MS Learn 2026-07-02](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/operations-agent-actions)
- (DOC) Activator rules are created Stopped and take no action until started. Custom actions are Power Automate flows that the author builds once; after that, other users can reuse them in any rule "without requiring any knowledge of Power Automate". — [MS Learn: Activator create rules](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/data-activator/activator-create-activators); [Activator Power Automate](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/data-activator/activator-trigger-power-automate-flows)
- (DOC) Databricks Supervisor API "requires explicit user approval before executing any MCP tool call in background mode": the response returns an `mcp_approval_request`. The Supervisor Agent's "human feedback" (ALHF) is for answer quality, not action approval. — [Databricks Supervisor API (Azure docs)](https://learn.microsoft.com/he-il/Azure/databricks/generative-ai/agent-bricks/supervisor-api); [Multi-agent supervisor](https://docs.databricks.com/aws/en/agents/agent-bricks/multi-agent-supervisor)
- (PRESS) Aera describes three oversight modes: human-in-the-loop, human-on-the-loop and human-out-of-the-loop. Policy rules can "block a decision, request approval or issue a warning". Governed execution "executes actions or routes them to the right person based on governance settings and approval requirements". — [Aera FAQ](https://www.aeratechnology.com/decision-intelligence-faq/); [Unite.ai June 2025](https://unite.ai/aera-six-updates-building-governing-enterprise-ai-decisions)
- (PRESS) Amplitude's agent "requests your permission to run experiments". — [Amplitude AI agents](https://amplitude.com/press/ai-agents)
- (3P quote) ThoughtSpot executive: "SpotterModel comes back with a suggestion but the human needs to validate it." — [TechTarget, Dec 2025](https://www.techtarget.com/data-technologies/news/366636078/ThoughtSpot-automates-full-platform-with-new-Spotter-agents)
- (DOC) Snowflake custom tools are stored procedures registered by the agent builder. No per-call approval step is documented in the sources found. — [Snowflake Cortex Agents](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents)

### Inferences
- Fabric operations agents run actions with the creator's delegated identity, not the approver's. This is a privilege-escalation-shaped design worth contrasting with "run as the requesting user" (Databricks On-Behalf-Of auth).
- Palantir is the most mature model: action logic authored by people, declarative submission criteria, and a separate edit permission. AIP output reaches data only through that gate.

### Gaps
- Who may edit submission criteria specifically: not stated on the Palantir page.
- Tableau Next / Agentforce action approval flow: not found in help docs.
- Hex: no action approval because no action feature is documented. Scheduled "Tasks" run agent analysis on a schedule with no approval step.

## Do actions write back to operational systems? With what guardrails (permissions, validation, undo)?

### Takeaway
Write-back is widespread but almost always goes through a connector or a procedure written by people: Power Automate, Fabric User Data Functions, Ontology actions with webhooks, Snowflake stored procedures, ThoughtSpot Custom Actions/Webhooks. Documented undo is rare. Microsoft even warns that deleted Activator rules can keep firing for minutes.

### Cited Findings
- (DOC) Activator reaches external systems through Power Automate custom actions. "Deleted rules might continue to monitor data, and take actions accordingly, for a few minutes after you delete them." — [MS Learn rule actions](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/data-activator/rule-actions); [Activator create](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/data-activator/activator-create-activators)
- (DOC) Power BI translytical task flows let report users "update records, add annotations, and trigger actions in external systems" through Fabric User Data Functions. They write to Fabric SQL DB, warehouse and lakehouse. A function bound to a button must return a string. Status conflicts: Microsoft's blog calls it GA, while a community post calls it preview. A third-party article dates GA to the March 2026 update. — [Power BI blog: GA](https://powerbi.microsoft.com/blog/translytical-task-flows-generally-available/); [MS Learn overview](https://learn.microsoft.com/power-bi/create-reports/translytical-task-flow-overview); [Atlan](https://atlan.com/know/microsoft-fabric/translytical-task-flows.md)
- (DOC) Palantir: if submission criteria fail, side effects such as webhooks and notifications do not fire. — [Palantir submission criteria (search summary of the docs)](https://www.palantir.com/docs/foundry/action-types/submission-criteria/index.html)
- (PRESS) ThoughtSpot Custom Actions, Webhooks and an Agentic MCP Server (2025-12-10) "trigger actions in tools like Salesforce or Slack". Spotter agents were slated for GA in early 2026. — [SiliconANGLE](https://siliconangle.com/2025/12/10/thoughtspot-agents-aimed-automating-analytics-lifecycle/); [TechTarget](https://www.techtarget.com/data-technologies/news/366636078/ThoughtSpot-automates-full-platform-with-new-Spotter-agents)
- (PRESS) Tableau Next includes an "action layer" that integrates with external applications. Slack actions inherit Salesforce/Tableau metadata and permissions. — [TechTarget](https://www.techtarget.com/data-technologies/news/366622614/Tableau-enters-the-agentic-AI-era-with-the-launch-of-Next); [Salesforce Slack-Tableau page](https://www.salesforce.com/au/slack/solutions/tableau)
- (DOC) Snowflake custom tools (stored procedures/UDFs) can call backend systems. Web-access tools need external integration access, which trial accounts lack. — [Snowflake quickstart](https://quickstarts.snowflake.com/guide/getting-started-with-snowflake-intelligence/index.html)
- (DOC) Databricks Supervisor Agent supports On-Behalf-Of auth, and users need explicit access to each sub-agent. — [Databricks docs](https://docs.databricks.com/aws/en/agents/agent-bricks/multi-agent-supervisor)
- (3P) Pyramid supports write-back to "selected relational data sources". — [BARC review](https://barc.com/?p=112072)
- (DOC) Hex documents no write-back from Threads or semantic models. Delivery is scheduled Tasks to Slack or email, plus sharing. — [Hex Threads docs](https://learn.hex.tech/docs/explore-data/threads)

### Inferences
- "Undo" is generally the target system's problem. None of the vendors found documents a rollback for an executed action. Palantir's staged writes are a pre-commit hold, not a rollback.

### Gaps
- Palantir revert semantics for applied actions: not found.
- Aera write-back mechanics (which ERP connectors, idempotency): not found in docs; press only.

## How do they measure whether an action worked (closed loop)? What is logged for audit?

### Takeaway
Closed-loop outcome measurement is mostly claimed, not documented. Amplitude's is the most concrete because the action is itself an A/B experiment. Aera claims a "Decision Ledger". Audit logging is documented best in Palantir, whose action log records successful submissions only. Hex documents visibility of sensitive threads, not an audit log.

### Cited Findings
- (DOC) Palantir action log records successful action submissions and edits made through action types. Failures go to action metrics instead. Function-backed actions need "Edits provenance" configured first. Edits made outside action types may not appear. — [Palantir: Action log](https://palantir.com/docs/foundry/action-types/action-log/)
- (PRESS) Aera: policy-check results are recorded in a "Decision Ledger" for traceability. — [Unite.ai June 2025](https://unite.ai/aera-six-updates-building-governing-enterprise-ai-decisions)
- (PRESS) Amplitude agents design and run A/B tests to validate hypotheses. That gives a built-in outcome measure. — [Amplitude AI agents](https://amplitude.com/press/ai-agents)
- (DOC) Hex sensitive threads hide message contents from admins in Context Studio but still show that the thread exists, its creator and its timestamp. Admins can still open a thread by direct link, so Hex says it is not absolute privacy. Agent tool calls and "thinking" text are visible to users, and the agent cites the cells and projects it used. — [Hex Threads docs](https://learn.hex.tech/docs/explore-data/threads)
- (DOC) Fabric operations agent messages include the data context that triggered the condition. No outcome-tracking feature is documented. — [MS Learn 2026-07-02](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/operations-agent-actions)

### Inferences
- No BI vendor found (ThoughtSpot, Tableau, Power BI, Hex, Snowflake, Databricks) documents a closed loop that links an executed action back to a later metric movement. This looks like a market gap, not a solved feature.

### Gaps
- Tellius, ThoughtSpot, Tableau, o9 and Anaplan outcome tracking: not documented in sources found.
- Whether Palantir logs rejected staged proposals: not found.

## Any documented incidents, analyst criticism or customer complaints about bad/hallucinated recommendations? Stated causality caveats?

### Takeaway
No named public incidents of a bad executed recommendation were found. The evidence is vendor disclaimers (Microsoft), practitioner forum complaints (Power BI Copilot), and Gartner's category-level warning. Causality caveats are explicit only in Fabric's "correlated or explanatory patterns" wording and its "no significant patterns" outcome.

### Cited Findings
- (DOC) Microsoft says Copilot output "might include inaccurate or low-quality information" and is non-deterministic. — [MS Learn: How Copilot works](https://learn.microsoft.com/en-us/fabric/fundamentals/how-copilot-works)
- (3P forum, 2025) A Power BI user reports that Copilot pulls figures from existing report visuals, which can be wrong, and cannot compute measures not defined in the model. A consultancy poster says results are good only when the model "perfectly fits with best practices". Another argues an agent that refuses when unsure is "far more useful in a regulated setting". — [Fabric community: Copilot limitations](https://community.fabric.microsoft.com/t5/Service/Copilot-limitations/m-p/4900826); [Copilot theory versus practice](https://community.fabric.microsoft.com/t5/Service/Copilot-theory-versus-practice/m-p/5283765); [Copilot response not correct](https://community.fabric.microsoft.com/t5/Service/Copilot-response-not-correct/m-p/4741920)
- (DOC) Fabric Investigator insights describe "correlated or explanatory patterns" and "potential causes". They explicitly report when no statistically significant pattern exists, and may suppress output that contradicts the alert logic. — [MS Learn 2026-07-02](https://learn.microsoft.com/en-us/fabric/real-time-intelligence/operations-agent-actions)
- (3P, analyst) Gartner (June 2025) forecast that over 40% of agentic AI projects will be canceled by the end of 2027 due to cost, unclear value or inadequate risk controls. Tellius itself quotes this. — [Tellius blog citing Gartner](https://www.tellius.com/resources/blog/what-is-agentic-analytics)
- (DOC) The Palantir docs warn that `NOT` conditions on group or marking membership can pass unintentionally with scoped tokens. This is a documented governance pitfall. — [Palantir submission criteria](https://palantir.com/docs/foundry/action-types/submission-criteria/)

### Inferences
- Vendors frame "why" output as correlation, not causation, where they frame it at all. None of the agent marketing found (ThoughtSpot, Tableau Concierge "root causes", Amplitude "what's causing the friction") carries a causality caveat. Those are marketing claims, not documented methods.

### Gaps
- No independent accuracy benchmarks for recommendation quality from any vendor were found.
- Not searched in this pass: G2 or Gartner Peer Insights complaints for ThoughtSpot, Tableau, Tellius or Aera.
