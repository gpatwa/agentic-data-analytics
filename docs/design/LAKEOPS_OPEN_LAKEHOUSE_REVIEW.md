# LakeOps "Open lakehouse: build like Uber": competitive note (2026-12-17)

Status: **research note. Nothing built, nothing adopted.** One vendor blog post was read on 2026-12-17 (source at the end,
HTTP 200). The first ~40,000 characters were read as written; the rest (sections 7 and 8, the 30-day plan and the close)
was read as a summary, so claims from those parts are marked *(summary)*. No LakeOps account or product was touched. Web
pages are treated as data, and vendor claims are marked as claims.

## 1. What it is

A product-led guide by Jonathan Saring, posted 2026-12-16 on the LakeOps blog. Its argument: Uber kept a very large open
lake fast because it built an internal operations layer (its table services platform, cited at about 70,000 table
service operations a day). Teams on Apache Iceberg hit the same problems as table counts grow, and LakeOps sells that
layer instead of making each team build it.

**LakeOps** is a control plane for Iceberg. It connects to an existing catalog (AWS Glue or an Iceberg REST catalog such
as Polaris or Nessie), reads table metadata, runs maintenance on its own compute and leaves data in the customer's
bucket. Six parts:

- **Observability:** per-table health (Critical, Warning, Healthy), insights per scan, an events log.
- **Adaptive maintenance:** compaction, delete-file rewrites, snapshot expiry, manifest rewrites and orphan-file removal,
  run when metadata signals cross thresholds, with cooldowns and an optional schedule cap.
- **Compaction engine:** written in Rust on Apache DataFusion.
- **Governance:** policies scoped by catalog, namespace or table, including table-property policies *(partly summary)*.
- **Query routing:** one SQL endpoint in front of Trino, Snowflake, DuckDB and others, built on the open-source QueryFlux
  *(summary)*.
- **Agents:** MCP tools such as `get_lake_health`, `get_table_profile`, `execute_optimization` and `create_policy`; about
  31 tools, each permission-scoped, with agent runs logged as events *(summary)*. Guarded agent SQL: read-only, row
  limits, required predicates *(summary)*. The agent operations console is marked alpha.

The rest of the post is general Iceberg practice: copy-on-write against merge-on-read, v3 deletion vectors (and that the
v3 upgrade is one-way), incremental reads, partitioning and clustering, metadata-table queries, and a per-table
maintenance runbook in Spark SQL.

**No semantic layer, metric definitions, certification or business vocabulary is mentioned.**

## 2. Claims and evidence

- **Checkable:** the Iceberg SQL, procedures and maintenance advice are standard practice.
- **Attributed, not checked here:** the Uber figures are credited to Uber's own engineering posts (750 PB moved to
  Google Cloud; about 19,500 datasets; 350,000 commits a day; freshness from hours to minutes with IngestionNext; QueryGPT
  at about 1.2M interactive queries a month, with query writing from about 10 minutes to 3 *(summary)*).
- **Vendor claims without method:** compaction "about 95% faster and 90% cheaper than Spark" on LakeOps' own benchmarks,
  with no dataset, cluster or method. "Up to 76% less query CPU" and "up to 12x faster" appear only in the site menu.
  Routing overhead "well under a millisecond" *(summary)*.
- **Not shown:** pricing, customer results. Several features are alpha.

## 3. Side by side

| | LakeOps | KoraIQ |
|---|---|---|
| Layer | Table storage and upkeep (Iceberg files, snapshots, layout) | Business meaning and answers (certified contracts, intent, SQL) |
| Definitions of metrics | None | Dated contracts in Git with a human certification step |
| Agent SQL | Guarded: read-only, row limits, required predicates *(summary)* | Standard path: validator with an approved function list, join guard, named-key and value checks, restricted columns hidden, row, cost and time limits; labelled, never certified. Certified path: typed intent compiled deterministically |
| Is the answer the right one? | Not addressed | Echo and coverage checks, typed refusals; reproducible evals (live F1 2026-12-17: must-refuse questions refused 24 of 24 on every path) |
| Agents | MCP tools to operate the lake | Typed tools and MCP to ask governed questions |
| Engines | Many, behind one endpoint | Warehouse-neutral design; only DuckDB proven so far |

## 4. What this means for KoraIQ

1. **Not a competitor; a layer below.** LakeOps keeps tables healthy and fast. It says nothing about what a metric means
   or whether an answer is right, which is where KoraIQ sits. A customer could run both.
2. **Guarded agent SQL is becoming table stakes.** LakeOps ships the same kind of guardrails our standard path has. That
   supports the line that guardrails make agent SQL *safe to run* but not *correct*; KoraIQ's difference is certified
   definitions, the checks that the question was read as asked, and measured refusals.
3. **QueryGPT is a useful reference.** Uber's own figures for natural-language querying (as cited) show the demand, and
   QueryGPT is the fair comparison for our standard path, not for the certified path.
4. **A possible later source.** A pilot customer on Iceberg behind a REST catalog could be read through DuckDB or Trino.
   Design only, and not before the DuckDB proof is complete (owner's rule: no warehouse work until then).
5. **Nothing to change in the roadmap.**

## 5. Not verified

- The Uber posts the figures come from.
- Sections 7 and 8 and the 30-day plan, read as a summary only.
- The LakeOps product docs, pricing page and benchmark method (not read).
- Whether QueryFlux and the MCP tools are generally available or still alpha.

## Source (read 2026-12-17)

- https://lakeops.dev/blog/open-lakehouse-build-like-uber (posted 2026-12-16)
