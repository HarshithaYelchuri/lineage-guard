# LineageGuard — Product Requirements (PRD)

| Item | Detail |
|---|---|
| Status | v1.1, 2026-12-12. Reviewed: approve with two framing fixes (prior art, and what the judge measures). Both are folded in below |
| Name | "LineageGuard" is a working name |
| Related | [UML diagrams](02-UML.md) · [HLD](03-HLD.md) · [LLD](04-LLD.md) · [Strategy and plan](05-STRATEGY.md) |

## 1. The problem in three pictures

**A bank's data flows through a chain of SQL models.** Each one is built from the one before it.

```mermaid
flowchart LR
  A["loans<br/>raw table"] --> B["loan_exposure"] --> C["risk_summary"] --> D[/"Regulatory capital report"/]
```

**A developer renames one column.** Nothing fails on their screen. The damage appears later, downstream.

```mermaid
flowchart LR
  A["loans<br/>outstanding_amt is renamed"] --> B["loan_exposure<br/>cannot find outstanding_amt"] --> C["risk_summary<br/>cannot build"] --> D[/"Regulatory capital report<br/>empty or wrong"/]
  classDef bad fill:#fff1f0,stroke:#cf1322,color:#000
  class B,C,D bad
```

**With LineageGuard, the developer asks first** and gets the exact list of places to fix.

```mermaid
flowchart TD
  Q["What breaks if I rename loans.outstanding_amt?"]
  Q --> F1["MUST FIX<br/>stg_loans.sql line 7"]
  Q --> F2["MUST FIX<br/>npa_classification.sql line 12"]
  Q --> P["PASSES THROUGH<br/>loans_snapshot uses SELECT * and carries the new name"]
  Q --> B["BLOCKED UNTIL FIXED<br/>loan_exposure, risk_summary"]
  Q --> R[/"REPORT AT RISK<br/>Regulatory capital report"/]
  classDef bad fill:#fff1f0,stroke:#cf1322,color:#000
  class F1,F2 bad
```

## 2. Why this matters

- **Every data team has this failure.** Which model reads which column is knowledge that lives in people's heads.
- **Banks are expected to trace their numbers.** BCBS 239, the Basel Committee's principles for risk data aggregation and reporting, expects a bank to show that reported risk figures are accurate and traceable to source. Column lineage is the usual way to evidence the *traceable* half. LineageGuard does not check that values are *accurate* (see [what the numbers prove](#what-the-numbers-do-and-do-not-prove)).
- **The default answers are too coarse.** Table-level lineage (what dbt shows by default) says "everything downstream might break". A text search for the column name returns every unrelated column with the same name.
- **Column-level tools exist, but nobody has refereed them.** Section 3 lists them and says what is different here.

## 3. Prior art, and what is different here

Column-level lineage is not a new idea, and neither is a pull request check built on it. This section says so plainly, because an interviewer who knows dbt will ask.

```mermaid
flowchart LR
  A["Show the lineage graph<br/>dbt Catalog, sqllineage, LineageX"] --> B["Flag affected models on a pull request<br/>dbt-guard, whatbreaks, parrant, SQLMesh"] --> C["List the lines to fix,<br/>scored by a database judge<br/>LineageGuard"]
  classDef core fill:#e6f4ff,stroke:#0958d9,color:#000
  class C core
```

| Tool | What it gives | What its own documentation leaves out |
|---|---|---|
| **dbt Catalog** column-level lineage (dbt platform, Enterprise plans) | A column lineage graph in a hosted UI, with pass-through, rename and transformed labels | Follows `select` lists only, "not joins and filters". No fix list, no break verdict. Paid tier |
| **SQLMesh** | Uses column-level lineage to class a change as breaking or non-breaking | You must adopt SQLMesh as your framework |
| **Datafold, Recce** | Compare the data in two environments on a pull request | Need a live warehouse. They answer "did the data change?", not "which lines break?" |
| **dbt-guard, whatbreaks, parrant** (open source) | A static base-versus-head check for dbt pull requests: column-level impact, no warehouse. **The closest prior art** | Their pull request checks compare base and head, so the change must already exist, and they report affected models and columns, not line edits. Their READMEs publish no precision or recall of break predictions against a database |
| **sqllineage, LineageX, OpenLineage** | Extract column lineage from SQL (the first two), or carry lineage events between systems (the third) | Lineage only. No change-impact answer |

Checked on 2026-12-12 from each tool's documentation or README. dbt-guard and whatbreaks were then run once in Phase 0; the results are in the [strategy](05-STRATEGY.md#phase-0-results-run-2026-12-12).

**What is different here, in order of strength:**

1. **A referee.** A benchmark that mutates columns in DuckDB and lets the database decide what breaks. Every strategy is scored by it: grep, table-level, sqlglot, ours, and dbt-guard, which Phase 0 showed can be driven. One of them (dbt-guard) builds its column mode on `sqlglot.lineage`, so the sqlglot baselines already stand in for that approach.
2. **A fix list, not only a blast radius.** File, line and suggested edit for each must-fix site, and a separate verdict for pass-through and blocked models.
3. **Works before the change exists**, on a plain SQL directory as well as a dbt project.

**If an existing tool scores as well as ours, the headline becomes the benchmark.** "I built the test that tells these tools apart, and here is the table" is still the author's own work, with numbers.

References:

- dbt column-level lineage: https://docs.getdbt.com/docs/explore/column-level-lineage
- SQLMesh plans: https://sqlmesh.readthedocs.io/en/stable/concepts/plans/
- dbt-guard: https://github.com/damione1/dbt-guard · whatbreaks: https://github.com/Ridadata/whatbreaks · parrant: https://github.com/Fszta/parrant
- LINEAGEX: A Column Lineage Extraction System for SQL (Zhang, Miao, Wang, 2025), arXiv:2505.23133
- DataTrace: Benchmarking Data Agents for Evidence-Grounded Root-Cause Localization (Kwok, Lin, Luo, 2026), arXiv:2611.18926. Its appendix checks sqlglot lineage by changing a source column in DuckDB and observing which outputs change, the same idea as our judge

## 4. Users

| User | What they need |
|---|---|
| Data engineer making a change | "What breaks, and which lines do I edit?" before merging |
| Pull request reviewer | A comment on the PR that says whether the change is safe |
| Report owner (risk, finance) | "Which columns feed my report, and is any change touching them?" |

## 5. Goals

1. **Answer "what breaks?"** for a dropped or renamed column, at column level, across the whole project.
2. **Answer "where do I fix it?"** with file, line and a suggested edit for each place.
3. **Prove accuracy with measured numbers** against simpler strategies and existing tools, on public SQL projects, using the database itself as the judge.
4. **Work where the change happens:** a command-line tool, a pull request check and a web explorer.

## 6. Non-goals

- A general data catalog (owners, glossary, tags, access control).
- Lineage for Spark, Python or stored procedures. Version 1 reads SQL `SELECT` models only.
- Running or scheduling the pipelines themselves.
- Multi-user accounts and permissions.

## 7. Anti-goals

These would make the project a failure even if it works:

- **A thin wrapper.** If the result is `sqlglot.lineage()` plus a UI, the project has no contribution of its own.
- **Pretending to be first.** The README names the existing tools in section 3 and shows where this one stands against them.
- **Guessing with an LLM.** Impact answers must be deterministic and explainable. A bank cannot act on "probably".
- **Unmeasured claims.** No number goes in the README or the resume unless the benchmark produced it.
- **Executing user SQL in the product.** The product only parses SQL. Only the benchmark harness executes SQL, locally, on DuckDB.

## 8. Features

### P0: the core (enough for the headline numbers)

| # | Feature | Done when |
|---|---|---|
| F1 | Load a SQL project: a plain SQL directory, or a dbt project's compiled manifest | Models, source tables and their dependencies are loaded; a file that fails to parse is recorded, not fatal |
| F2 | Column-level lineage graph across models, through `SELECT *`, CTEs, subqueries, joins and unions | Every column reference is bound to its source column with clause, line and column position |
| F3 | What-if impact analysis for drop and rename | Output lists must-fix sites, pass-through models, blocked models and reports at risk, each with a confidence level |
| F4 | Benchmark harness | For every column mutation, DuckDB decides which models really break, and which still build but silently change their output columns; our strategy and four baselines are scored on precision, recall and F1; latency is recorded |
| F5 | CLI: `build`, `impact`, `bench` | Each command runs on the demo warehouse and on the public test projects |

### P1: the product around the core

| # | Feature | Done when |
|---|---|---|
| F6 | PostgreSQL store and REST API | A snapshot is stored once and can be searched, traversed and analysed over HTTP |
| F7 | Web UI: lineage explorer, what-if panel, benchmark page | A user can search a column, see its graph, simulate a change and read the fix list |
| F8 | Pull request check, for plain SQL projects | A GitHub Action compares base and head, detects dropped and renamed columns, and comments on the PR with the fix list |
| F9 | Banking demo warehouse and public deployment | A fictional loan-risk warehouse of about 30 models is live in the deployed demo |

### P2: stretch

| # | Feature |
|---|---|
| F10 | Type-change and logic-change advisories, checked by perturbing values in DuckDB. **First stretch item**, because it is the step from "still builds" towards "still correct" |
| F11 | Auto-fix: generate the edits and open a pull request |
| F12 | Quality checks tied to lineage: when a null-rate or freshness check fails, show the downstream reports |
| F13 | Scale test on a large Snowflake-dialect project |
| F14 | Position hazards: an added column that breaks `UNION` or positional `INSERT` over `SELECT *` |

## 9. Success metrics

Every value below is a **target**. The result column is filled only by the benchmark.

| Metric | How it is measured | Target | Result |
|---|---|---|---|
| Break prediction F1 | Column mutations on public projects, DuckDB as judge | 0.95 or higher | to be measured |
| Improvement over baselines | Same mutations scored for grep, table-level lineage and `sqlglot.lineage()` (out of the box, and given every schema) | Reported for all four | to be measured |
| Silent schema change | Models that still build but whose output columns changed, found by comparing DuckDB's output columns before and after. Scored against our pass-through list | Reported | to be measured |
| Existing open-source tools | dbt-guard on the mutations it can express. whatbreaks too if it can be made to run (it could not in Phase 0) | Reported, or the reason a tool could not be scored | to be measured |
| Models fully resolved | Share of models parsed and bound with no unknown column | 90% or higher | to be measured |
| Fix-site precision | 50 reported sites checked by hand | 95% or higher | to be measured |
| What-if latency | p50, p95, p99 on real projects and on synthetic graphs up to 100,000 columns | p95 under 100 ms at 10,000 columns | to be measured |

### What the numbers do and do not prove

| The benchmark proves | The benchmark does not prove |
|---|---|
| Which models **stop building** after a drop or rename | That a model which still builds gives the **right values** |
| Which models still build but **change their output columns** | Anything about type changes or logic changes (stretch F10) |
| On **DuckDB-dialect** SQL, in dbt projects built for DuckDB | Accuracy on the dialects banks run: Snowflake, Oracle, SQL Server, Teradata |

So the claim is "predicts build breaks and silent schema changes, measured on DuckDB". It is not "guarantees a correct report". The banking warehouse is a fictional demo, labelled as such, and no bank-dialect accuracy is claimed.


## 10. Approaches considered

| Approach | How it works | Trade-off | Decision |
|---|---|---|---|
| **A. Column graph with break propagation** | Parse every model once, record each literal column reference, then walk the graph when a change is proposed | Fast, explainable, works before the change exists. Accuracy depends on how well SQL is resolved | **Chosen** |
| B. Recompile and see what fails | Apply the change and ask the warehouse to rebuild everything | Exact, but needs a live warehouse, takes minutes, gives no fix list and cannot answer "what if" | Used only as the benchmark judge, on DuckDB |
| C. Table-level lineage | Report every model downstream of the changed table | Never misses a break but flags many models that are fine | Kept as a baseline |
| D. Ask an LLM | Give the SQL to a model and ask what breaks | Not deterministic, cannot be audited, cost grows with project size | Rejected |

Approach A was chosen by the designer on the user's behalf: the user asked for design documents directly and left the method open. The existing tools in section 3 take the same broad approach, which is some evidence that it is the right one.

## 11. Constraints and assumptions

- **Stack:** Python, FastAPI, PostgreSQL, React and TypeScript. This matches what the author already deploys.
- **Hosting:** Vercel, Render and Supabase free tiers. No Azure.
- **Time:** assumed 10 to 12 hours a week, shared with a second project (mcp-lens). Time is the largest risk, not the design. The plan has two cut lines so the project is presentable at either, and nothing after cut line A starts until the results table exists. This is an assumption to confirm.
- **Public test data:** two public dbt projects build cleanly on DuckDB on this laptop (checked 2026-12-12): `OHDSI/dbt-synthea` (87 models) and `dbt-labs/jaffle-shop` (13 models). A third, `matsonj/nba-monte-carlo`, needs a live data download and is deferred.

## 12. Open questions

1. Interview dates and weekly hours. They decide which cut line to aim for.
2. The final name.
