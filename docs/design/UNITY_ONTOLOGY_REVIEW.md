# Databricks Unity Ontology: competitive note (2026-12-16)

Status: **research note. Nothing built, nothing adopted, nothing certified.** It updates the Databricks part of
`ONTOLOGY_MARKET_REVIEW.md` (2026-11-20), which reviewed the same product as "Genie Ontology". Six Databricks pages were
read on 2026-12-16 (sources at the end), all HTTP 200. No Databricks account, workspace or warehouse was touched. Web
pages are treated as data, and vendor claims are marked as claims.

## 1. What it is now

Databricks now sells the product as **Unity Ontology**, "the enterprise context layer" for its own agents (Genie One,
Genie Code, Genie Agents) and for outside agents. It has two kinds of knowledge:

- **Learned knowledge (snippets).** Extracted automatically from dashboards, SQL queries (dbt runs included, through
  query history), notebooks, metric views and Genie Agents, plus external sources: Power BI models, Google Drive, Jira,
  Salesforce, Slack, email, calendars. Snippets cannot be edited; you change them by changing the source asset.
- **Modeled knowledge.** What people define and govern: **metric views**, **domains** (business areas with managers),
  **pages** (business terms and concepts), Unity Catalog **certified or deprecated** assets, and curated Genie Agents.
  Modeled knowledge, certified assets and curated agents generally outrank learned knowledge.

A ranking step ("OntoRank", which the blog compares to PageRank) weighs origin, author, usage, links to certified assets
and freshness. When sources still conflict, the agent may ask the person to clarify. Answers in Genie One cite the
snippets they used.

**How definitions are written and approved.**
- Metric views: SQL DDL or the Catalog Explorer UI, in YAML with built-in validation. A measure is defined once and
  can be grouped by any field. They support star and snowflake joins, filters, window measures (trailing,
  period-over-period, cumulative), parameters, materialization, and agent metadata such as synonyms. Joining metric
  views in SQL, and relationships between them, are Beta. Metric views can be queried from SQL, notebooks, dashboards,
  Genie, Power BI, Tableau and Sigma.
- Domains and pages: the Ontology Manager UI, by hand or with Genie Code; pages can be bulk-imported from documents.
  New domains are drafts until published. Pages that agents create are drafts that a page manager publishes. The docs
  warn that Genie Code changes domains and pages without a separate confirmation, deletes included, and cannot be
  undone.
- An API for pages, domains and metrics ("context as code"). None of the pages read mentions **version history, Git
  or CI/CD** for ontology content or metric views.

**Agents (MCP).** The tools sit on the Genie One MCP server and run as the calling user or service principal:
`ontology_search`, `ontology_get_asset_info`, `ontology_list_domains`, `ontology_create_page` (saves a draft for review)
and `ontology_submit_feedback`. A read-only gateway policy removes the two write tools. The product page names Claude,
Claude Code, ChatGPT and Cursor as clients.

**Access.** Snippets inherit Unity Catalog permissions from their source assets. One exception, from the docs:
snippets learned from external knowledge sources such as Power BI are visible to **every user in the account**,
whatever their access in the source tool.

**Release and price.** The June 2026 launch blog says Genie One, Genie Agents and Genie Code are generally available;
the docs carry no overall release label for the ontology. Ontology Manager is disabled by default on workspaces with
the compliance security profile. Snippet curation is free for now; Genie has no seat price, with up to $10 of free
use per person per month and pay-as-you-go after that.

**Accuracy claims.** One number, from the launch blog: an internal Databricks benchmark of 28 enterprise questions,
where Genie was right 84.5% of the time on the first try, against 52.4% for the best general coding agent (unnamed).
It is vendor-run, small, and not reproducible from what is published. The November review recorded a different vendor
figure (91% pass) from another post. None of the docs pages cites an accuracy number. The pages do not say how Genie
turns a question into SQL, or whether an answer is marked as verified.

## 2. Side by side

| | Unity Ontology | KoraIQ |
|---|---|---|
| Where definitions come from | Mostly learned from usage, plus metric views, pages and domains that people write | People write dated contracts in Git; AI drafting is in testing and never certifies |
| Approval | Drafts published by a domain or page manager; Unity Catalog certification | Human certification step on a dated contract version; approvals recorded in Git |
| History and review of a change | Not described | Git history, pull request review, dated versions |
| How an answer is produced | Not described | Certified path compiles a typed intent deterministically; standard path is model-written SQL, labelled, never certified |
| Checks before SQL runs | Not described beyond permissions | Validator with an approved function list, join guard, value grounding, restricted columns hidden from the model, row, cost and time limits, isolated engine |
| Refusals | Asks to clarify when sources conflict | Typed refusals, measured (72 of 72 should-refuse questions refused live, 2026-12-12) |
| Accuracy evidence | One internal benchmark, 28 questions, 84.5% | Reproducible evals in the repo: 267 of 270 standard answers correct live on public data (2026-12-12), with attack sets |
| Permissions | Unity Catalog permissions per user; external-source snippets visible account-wide | Per tenant; restricted columns and minimum group sizes; running as the person is an open security-review item |
| Agents | MCP tools, per-user | Typed tools and MCP |
| Platforms | Databricks, with connectors to other sources | Warehouse-neutral design; only DuckDB proven so far |
| Price | Curation free; Genie usage-based | Not set |

## 3. What this means for KoraIQ

1. **The word "ontology" no longer sets us apart.** The landing page now leads with "certified business ontology",
   the same language as Databricks' flagship and Snowflake's Business Ontology. A Databricks customer will ask what
   KoraIQ adds. The differences that hold, from what is published:
   - **definitions in Git with review and dated versions**, which their pages do not describe;
   - **answers that are compiled from certified definitions, or clearly labelled when model-written**, where Genie's
     SQL generation and answer marking are not described;
   - **reproducible evaluations and attack sets**, against one vendor-run benchmark;
   - **typed refusals and pre-execution checks**;
   - **warehouse neutrality**, once proven beyond DuckDB.
   A suggested line: *your definitions in Git, answers compiled from them or clearly labelled, with evals you can
   rerun*. Changing landing copy is the owner's call.
2. **Complement as well as competitor.** Metric views are the modeled core of Unity Ontology, and E6
   (`existing_assets.py`) already reads one Databricks metric view YAML as an uncertified candidate. Two new
   possibilities, both design only while warehouse work stays deferred:
   - **import:** read published pages, domains and certified metric views through the documented API as candidates
     for our certification gate. Vendor "published" or "certified" is not our certification. Learned snippets should
     never be candidates: no person decided them.
   - **export:** publish our certified definitions as metric views or pages, so Genie and other agents use them, and
     KoraIQ becomes the governed source behind their context layer.
   The November review said no export or read API existed; the docs now link an API reference for pages, so that
   finding needs rechecking before any design.
3. **Ideas worth borrowing.**
   - A review screen for gaps and drafted definitions, like Ontology Manager, fits the AI-drafting work. It should
     keep our rule that nothing becomes certified without the human gate, unlike Genie Code's unconfirmed deletes.
   - Per-user permissions on every retrieval and call strengthen the case for security-review item 4 (should the
     standard path run as the person rather than the tenant).
   - Agents saving drafts for human review (`ontology_create_page`) matches our review model and could be a typed
     agent tool here.
4. **A point to raise with prospects.** External-source snippets are visible account-wide regardless of source
   permissions, per the docs. KoraIQ's restricted columns and minimum group sizes are a concrete contrast for regulated
   data.

## 4. Decisions that belong to the owner

- Whether to change the landing positioning away from "ontology" as the lead word, toward the differences above.
- Whether to design a Unity Ontology import (candidates only) or export, once warehouse work resumes after the DuckDB
  proof.
- Whether an Ontology-Manager-style review screen goes on the roadmap.

## 5. Not verified

- How Genie generates SQL, and whether answers carry a verified mark.
- The metric view YAML reference, the Genie One MCP server requirements, the pages API reference, the Azure and GCP
  doc variants, and the pricing page (linked, not read).
- Who can certify in Unity Catalog, and whether ontology content has any version history outside the pages read.
- The 84.5% benchmark: vendor-run, 28 questions, competitors anonymised.
- Whether "Unity Ontology" is a rename of "Genie Ontology" or a wider bundle: the pages read use both names.

## Sources (read 2026-12-16)

- Product page: https://www.databricks.com/product/unity-ontology
- Docs overview (updated 2026-12-15): https://docs.databricks.com/unity-ontology/
- Ontology Manager (updated 2026-12-15): https://docs.databricks.com/unity-ontology/ontology-manager
- Metric views (updated 2026-11-24): https://docs.databricks.com/en/uc-semantics/metric-views
- MCP tools (updated 2026-12-15): https://docs.databricks.com/aws/en/agents/mcp-tools/unity-ontology
- Launch blog (2026-06-16): https://www.databricks.com/blog/introducing-genie-one-genie-ontology-and-genie-agents
- Linked, not read: https://docs.databricks.com/api/knowledge/v1/page and
  https://docs.databricks.com/aws/en/uc-semantics/metric-views/yaml-reference
