# LineageGuard — Strategy and plan

Related: [PRD](01-PRD.md) · [UML diagrams](02-UML.md) · [HLD](03-HLD.md) · [LLD](04-LLD.md)

## 1. The strategy in one picture

```mermaid
flowchart LR
  A["Five ways to answer<br/>what breaks?"] --> B["Same mutations<br/>for all five"] --> C["DuckDB decides<br/>what really broke"] --> D["Measured table<br/>precision, recall, F1, latency"] --> E["Resume bullets<br/>and interview answers"]
  classDef core fill:#e6f4ff,stroke:#0958d9,color:#000
  class C core
```

The project is built to produce one results table. Everything else exists to make that table true and to show it off.

## 2. The competing strategies

| # | Strategy | What it does | Expected weakness (to be tested, not assumed) |
|---|---|---|---|
| 1 | Grep | Search downstream SQL for the column name | Flags unrelated columns with the same name |
| 2 | Table-level lineage | Flag every model downstream of the table | Flags models that never touch the column |
| 3 | `sqlglot.lineage()`, out of the box | Trace each output column back to its sources, given only the source table schemas | Cannot follow `SELECT *` across files. Misses columns used only in WHERE or JOIN |
| 4 | `sqlglot.lineage()`, best case | The same, given our full catalog of every model's columns | Still misses WHERE and JOIN columns. Cannot tell must-fix from pass-through or blocked |
| 5 | **Column graph (ours)** | Refs, star carrying, break propagation | Whatever SQL the resolver cannot read |

Strategy 4 is the comparison that matters. It gives the library every input it could ask for, so nobody can call the baseline a strawman.

Results table to fill in. Nothing goes in a cell unless the benchmark printed it.

| Strategy | Precision | Recall | F1 | Exact match | False alarms | p95 latency |
|---|---|---|---|---|---|---|
| Grep | | | | | | |
| Table-level | | | | | | |
| sqlglot lineage, out of the box | | | | | | |
| sqlglot lineage, best case | | | | | | |
| Column graph | | | | | | |
| Column graph, counting POSSIBLE findings | | | | | | |
| Column graph, no cross-file stars | | | | | | |
| Column graph, no WHERE and JOIN refs | | | | | | |
| Column graph, no star carrying | | | | | | |
| dbt-guard, column lineage on | | | | | | |
| whatbreaks (only if it can be made to run; it could not in Phase 0) | | | | | | |

The three "Column graph, no ..." rows are ablations. They answer "what did each piece of your work add?" with a number. The last two rows are existing open-source tools, scored by the same judge on the mutations they can express. A second, smaller table reports how well our pass-through list predicts models that still build but silently change their output columns.

**If the gap is small, the headline changes, on purpose.** Should best-case sqlglot or an existing tool land within a hair of ours, the lead stops being raw F1 and becomes: the benchmark that tells these tools apart, fix-site precision, deterministic answers that can be explained line by line, and the pull request check. The numbers are reported as they are either way.

## 3. Test projects

| Project | Models | Why | Status |
|---|---|---|---|
| Banking demo (written for this project) | about 30 | The demo story. Small enough to check by hand | To be written |
| `OHDSI/dbt-synthea` | 87 | Real healthcare ETL, built for DuckDB, Apache-2.0 | **Builds locally: 87 of 87** (2026-12-12) |
| `matsonj/nba-monte-carlo` | 64 SQL models and 4 Python models | Real analytics project, built for DuckDB, MIT | **Does not build as it stands** (needs a live data download). Deferred |
| `dbt-labs/jaffle-shop` | 13 | Small and well known. Good for the first judge test | **Builds locally: 13 of 13** (2026-12-12) |
| Generated graphs | 1,000 to 100,000 columns | Latency only | To be written |
| Large Snowflake-dialect project | large | Parse coverage at scale. Stretch | Not confirmed. GitLab's published dbt docs site refused automated access on 2026-12-12 |

Accuracy is reported separately for the banking demo and for the public projects. Numbers from a project the author wrote are weaker evidence than numbers from someone else's SQL, and the README says so.

There is no standard public benchmark for column lineage. Using the database as the judge follows the same idea as DataTrace (Kwok, Lin, Luo, 2026, arXiv:2611.18926), whose appendix checks sqlglot lineage by changing one source column in DuckDB and observing which outputs change. Full references are in the [PRD](01-PRD.md#3-prior-art-and-what-is-different-here).

**Dialect.** Every test project here is DuckDB-dialect. The banking demo is fictional and also DuckDB-dialect. Real banks run Snowflake, Oracle, SQL Server or Teradata, and accuracy there is unmeasured. The README says so, and no bank-dialect claim is made.

## 4. Build phases

Assumes 10 to 12 hours a week. Each phase ends with something that runs.

```mermaid
flowchart LR
  P0["Phase 0<br/>Feasibility<br/>2 to 3 days"] --> P1["Phase 1<br/>Engine<br/>week 1 to 2"] --> P2["Phase 2<br/>Benchmark<br/>week 2 to 3"] --> P3["Phase 3<br/>Store, API, UI<br/>week 3 to 5"] --> P4["Phase 4<br/>PR check<br/>week 5 to 6"] --> P5["Phase 5<br/>Stretch"]
  classDef cut fill:#f6ffed,stroke:#389e0d,color:#000
  class P2,P4 cut
```

| Phase | Builds | Exit test |
|---|---|---|
| **0. Feasibility** (throwaway code) | Try to build the three public projects on DuckDB. Check that sqlglot keeps line numbers after qualifying. Run the judge by hand on 10 jaffle-shop mutations, including its healing step on a `SELECT * ... WHERE` model. Run dbt-guard and whatbreaks on one jaffle-shop mutation to see whether they can be scored and what they already catch | A yes or no for each. If a public project will not build, it is replaced before any engine code is written. If an existing tool already produces a line-level fix list, section 3 of the PRD is rewritten before any engine code is written |
| **1. Engine** | Data classes, SQL directory loader, resolver, graph builder, impact analyzer, CLI `build` and `impact`. First 10 banking models | Every binding rule has a passing test. What-if output on the 10 models matches a hand-written answer |
| **2. Benchmark** | dbt manifest loader, DuckDB judge, mutations, the five strategies, metrics, CLI `bench`, rest of the banking demo | The results table is filled in for the banking demo and at least two public projects |
| **Cut line A** | | **Resume-ready:** an engine, a benchmark, measured numbers, a README |
| **3. Store, API, UI** | Postgres schema, snapshot store, recursive queries, FastAPI, React explorer, what-if panel, benchmark page, deployment | The deployed demo answers a what-if on the banking warehouse |
| **4. PR check** | Schema differ, CLI `check`, GitHub Action, demo repository with scripted pull requests | The bot comments correctly on a real pull request |
| **Cut line B** | | **Full story:** everything in P0 and P1 of the PRD |
| **5. Stretch** | Type-change advisory, auto-fix, quality checks, large-project scale test | One at a time, each with its own measurement |

Working style inside each phase: one feature, test first, verify, commit, then the next.

### Phase 0 results (run 2026-12-12)

Throwaway code in `spike/phase0`. dbt-core 1.12.8, DuckDB 2.0.1, sqlglot 30.40.0, Python 3.12.

```mermaid
flowchart LR
  A["2 of 3 public projects<br/>build on DuckDB"] --> B["sqlglot keeps<br/>line positions"] --> C["Judge and heal step<br/>13 of 13 by hand"] --> D["dbt-guard can be scored<br/>whatbreaks not yet"]
  classDef ok fill:#f6ffed,stroke:#389e0d,color:#000
  class A,B,C ok
```

| Check | Answer | What was seen |
|---|---|---|
| `dbt-labs/jaffle-shop` builds on DuckDB | **Yes** | 13 of 13 models. Needs `--no-version-check`, because the project asks for dbt 2.0 or later |
| `OHDSI/dbt-synthea` builds on DuckDB | **Yes** | 87 of 87 models, from the seed data in the repository |
| `matsonj/nba-monte-carlo` builds on DuckDB | **No, not as it stands** | 7 of 64 SQL models. Two raw models read game files that its own ingestion scripts download, and the rest depend on them. Its 4 Python models were not tried. Deferred: two public projects are enough for cut line A |
| sqlglot keeps positions after qualifying | **Yes** | 100 models from the two projects, 0 parse or qualify failures. All 1,653 written column references still carry a position afterwards. Columns added by expanding a star have none, as expected |
| The judge, with its heal step | **Yes** | 13 column changes on jaffle-shop, plus two added `SELECT * ... WHERE` readers. 13 of 13 match answers written by hand first. The heal step fired on 3 different models |
| dbt-guard can be scored | **Yes** | Run on 2 column removals in `stg_orders`. It lists affected models, not lines. On one it named all 3 models that break. On the other it named 2, where one really breaks and the other still builds with a changed column |
| whatbreaks can be scored | **Not yet** | Every model came back "partial, qualify_error" in three attempts, including one with source columns declared. Cause not found. It gets no row until it runs |

Two changes are far too few to rank dbt-guard. They do show that a model-level comparison with it may be close on a small project, so the line-level fix list and the split between "breaks" and "still builds with changed columns" are where this project has to show its value.

Notes for the builder: sqlglot's `col` is the column where a name ends, so use the `start` and `end` offsets. Qualifying can copy a node, so remove duplicate references by offset. The judge works by copying a small database of empty tables for each change, and the heal step by adding the old and new column to the parent with `ALTER TABLE`.

## 5. Risks

| Risk | Likelihood | What we do |
|---|---|---|
| A public project does not build on DuckDB | Happened for one of three | Two build cleanly, which is enough for cut line A. A third can be added later, or TPC-H and TPC-DS queries, which ship with DuckDB |
| sqlglot loses token positions during qualifying | Retired by Phase 0 | Positions survive on all 100 models tried |
| Our result is barely better than plain sqlglot, or than an existing open-source tool | Medium | Report it honestly and switch the headline as described in section 2. The benchmark, ablations, fix sites and the PR check remain |
| An interviewer knows dbt's column lineage, or whatbreaks, and asks "doesn't that already exist?" | High | Named up front in the PRD and README, with a measured answer. Never claim to be first |
| The banking story promises more than is measured | Medium | Say "build breaks and silent schema changes, on DuckDB". Never say "guarantees correct reports" |
| Real SQL uses features the resolver does not handle | High | Such models become opaque and POSSIBLE. Coverage is a reported metric, not a hidden one |
| Scope grows before cut line A | High | Nothing from Phase 3 onward starts until the results table exists |
| Two projects in progress at once (mcp-lens is also active) | **High. The most likely reason this stalls** | Cut line A is deliberately small, about three weeks. Fixed days of the week for each project. Phase 3 does not start until the results table exists, whatever else is tempting |
| Free hosting sleeps or pauses | Low | CLI and PR check need no server. A recorded demo backs up the live one |

## 6. Interview strategy

**One sentence:** "Schema changes silently break downstream reports. I built a tool that tells you, before you merge, exactly which lines break, and I measured it against four other methods, using the database itself as the judge."

**Order when describing it:** problem, then your own work, then the number. Tools last.

**Resume bullets, blanks filled only from the benchmark:**

- Built a column-level SQL lineage engine that binds every column reference across ___ models, including `SELECT *` chains, CTEs and join and filter columns, resolving ___% of models in ___ public projects
- Designed a break-propagation algorithm that separates must-fix lines, pass-through models and blocked models, reaching ___ F1 against ___ for table-level lineage and ___ for `sqlglot.lineage()` given full schemas
- Built a benchmark harness that applies ___ column mutations in DuckDB and uses the database's own errors as ground truth, with no hand labelling and no dependence on the tool being judged; scored ___ strategies and existing tools with it
- Answered what-if queries in ___ ms at p95 on graphs of ___ columns. Shipped a GitHub pull request check, a FastAPI and PostgreSQL service and a React lineage explorer

**"Isn't this just sqlglot?"**
"sqlglot is the parser. Its lineage function traces output columns only. It does not see a column used in a WHERE or JOIN, and it has no idea of must-fix, pass-through or blocked. I measured it as a baseline twice: out of the box it scores ___, and when I hand it every schema my tool worked out it scores ___. Mine scores ___. The ablation table shows which of my pieces closed the gap."

**"Doesn't dbt Cloud already do column-level lineage?"**
"Yes, on its Enterprise plan, and its docs say it follows select lists only, not joins and filters. It shows the graph. It does not give a list of lines to fix or a verdict on what breaks. Open-source checks like dbt-guard and whatbreaks are closer to mine: they flag affected models on a pull request. What I added is the list of exact lines with a suggested edit, the split into must-fix, pass-through and blocked, and a benchmark where the database decides who is right. I scored ___ against ___ for ___."

**"What does your benchmark not prove?"**
"It proves which models stop building, and which still build but change their columns. It does not prove the values are right: a model can build and still compute a wrong number. And it is measured on DuckDB, not on a bank's Snowflake or Oracle SQL. Value checks are the first stretch item."

**Decisions to be ready to defend** (details in the [HLD](03-HLD.md#4-key-decisions)):

1. Refs and Edges are separate. Why?
2. Postgres with a recursive query, not a graph database. Why `UNION` and not `UNION ALL`?
3. The database is the judge. Why not hand labels?
4. The judge heals a broken model before judging its readers, and does it without calling your own analysis. What goes wrong otherwise?
5. Unparseable SQL becomes POSSIBLE. Why not skip it or fail?

**60-second demo:** open the banking warehouse, click `loans.outstanding_amt`, choose Rename, show the two red fix lines and the regulatory report at risk. Then open the pull request where the bot posted the same list.

## 7. Done means

- The results table in section 2 is filled in by the benchmark and matches the README.
- Every number on the resume can be reproduced with one command.
- A stranger can clone the repository, run the benchmark, and get the same table.
