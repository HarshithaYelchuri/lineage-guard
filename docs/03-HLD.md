# LineageGuard — High-Level Design (HLD)

Related: [PRD](01-PRD.md) · [UML diagrams](02-UML.md) · [LLD](04-LLD.md) · [Strategy and plan](05-STRATEGY.md)

## 1. System context

```mermaid
flowchart LR
  dev["Data engineer"]
  rev["PR reviewer"]
  own["Report owner"]

  lg["LineageGuard"]

  sqlrepo[("SQL repository<br/>models and table definitions")]
  ghpr["GitHub pull requests"]

  dev -->|asks what breaks| lg
  own -->|asks what feeds a report| lg
  lg -->|reads SQL, never runs it| sqlrepo
  lg -->|comments on| ghpr
  rev -->|reads the comment| ghpr

  classDef core fill:#e6f4ff,stroke:#0958d9,color:#000
  class lg core
```

LineageGuard reads SQL files. It never connects to the company's warehouse and never runs their SQL.

## 2. The pipeline inside

```mermaid
flowchart LR
  A["1 Load<br/>SQL files and table definitions"] --> B["2 Resolve<br/>bind every column name to its source"] --> C["3 Graph<br/>refs and edges"] --> D["4 Store<br/>one snapshot per commit"]
  D --> E["5a Explore<br/>upstream and downstream"]
  D --> F["5b Analyse<br/>what breaks, where to fix"]
  classDef core fill:#e6f4ff,stroke:#0958d9,color:#000
  class B,F core
```

Steps 2 and 5b are where the project's own work is. Steps 1, 3 and 4 are plumbing.

The parts and where they run are drawn in the [component diagram](02-UML.md#2-component-diagram) and the [deployment diagram](02-UML.md#3-deployment-diagram).

## 3. Layers

| Layer | What it contains | Depends on |
|---|---|---|
| Entry points | CLI, REST API, GitHub Action | Engine, store |
| Engine | Loaders, resolver, graph builder, schema differ, impact analyzer | sqlglot only |
| Store | Snapshot repository on PostgreSQL | Engine's data classes |
| Benchmark | DuckDB judge, strategies under test, metrics | Engine, DuckDB |
| Web UI | Lineage explorer, what-if panel, benchmark page | REST API |

**Rule:** the engine imports nothing from the other layers. It can be tested with plain Python objects, and the CLI, API and PR check cannot disagree, because they call the same code.

## 4. Key decisions

Each row is a decision to be ready to defend in an interview.

| # | Decision | Chosen | Why | Rejected alternative |
|---|---|---|---|---|
| D1 | How to find breaks | Record every literal column reference at build time, then walk them at question time | Answers in milliseconds, works before the change exists, gives exact lines | Re-running the warehouse build: exact but slow, needs credentials, gives no fix list |
| D2 | Two kinds of link | **Refs** (where a name is written) give the fix list. **Edges** (where data flows) serve the explorer and, when a star made them, carry a change onward | A rename breaks only places that write the name. Data flow goes much further and would over-report | One edge type for both: either misses filter-only uses or flags every downstream model |
| D3 | `SELECT *` | Expand it using the real upstream column list, and mark the resulting Edges as star-carried | A star does not break on rename, but it passes the new name to its readers. A star inside a `UNION` is different again: it lines up by position. These are the cases simple tools get wrong | Treating a star as a normal reference (false alarms) or ignoring it (missed breaks) |
| D4 | SQL parser | sqlglot | Mature, many dialects, keeps token positions. Writing a parser is not the point of the project | Own parser: months of work, worse result |
| D5 | Graph storage | PostgreSQL tables, traversal by recursive query with `UNION` | One database to run and deploy. `UNION` removes repeats, so the walk ends even on a cycle and does not explode on diamond shapes | Neo4j: a second database to host and keep in step with the first, for a graph small enough for Postgres. The latency benchmark tests this claim |
| D6 | Where break analysis runs | In the engine, in memory, on a graph loaded from the store and cached per snapshot | One implementation shared by CLI, API and PR check | Writing the same logic again in SQL: two versions to keep in step |
| D7 | Snapshots | Immutable, one per commit | A PR check is a comparison of two snapshots. Nothing is ever updated in place | A single mutable graph: no way to compare before and after |
| D8 | Uncertainty | Every finding is CERTAIN or POSSIBLE. A model that cannot be parsed is reported as POSSIBLE, never dropped | A tool that silently skips what it cannot read gives false comfort | Failing the whole build on one bad file, or ignoring the file |
| D9 | Proof of accuracy | Mutate columns in DuckDB and let the database decide what breaks. The judge never calls LineageGuard's own analysis. It judges two things: which models stop building, and which still build with changed output columns. It does not judge values | Many test cases with no hand-labelling, and a judge that is independent of the tool | Hand-labelled answers: slow, small, and open to the author's own mistakes |
| D10 | How snapshots get in | Snapshots are built by the CLI and written straight to Postgres | No upload endpoint, no job queue, no file handling on a public server | Zip upload plus a worker queue: more moving parts than the demo needs |
| D11 | No LLM | None in the analysis path | Results must be the same every run and explainable line by line | LLM-judged impact |

## 5. Technology

| Area | Choice |
|---|---|
| Language | Python 3.12, managed with uv |
| SQL parsing | sqlglot |
| API | FastAPI, Pydantic |
| Database | PostgreSQL (Supabase), psycopg 3 |
| Benchmark judge | DuckDB, local file |
| Web UI | React, TypeScript, Vite, React Flow for the graph |
| CI | GitHub Actions: tests on every push, and the PR check itself |
| Hosting | Vercel (UI), Render (API container), Supabase (database) |
| Tests | pytest |

## 6. Quality targets

All figures are targets until the benchmark measures them.

| Quality | Target | How it is achieved |
|---|---|---|
| Correctness | F1 of 0.95 or higher on the mutation benchmark | Resolution by schema, not by name matching. Every SQL feature has unit tests |
| Speed | What-if p95 under 100 ms at 10,000 columns | Refs indexed by source column. No parsing at question time |
| Build time | A 100-model project builds in under 30 s | One parse per model, parents first |
| Determinism | Same input gives byte-identical output | Sorted traversal and output. No randomness, no network calls |
| Honesty under failure | Nothing unreadable is silently skipped | Opaque models and ambiguous names surface as POSSIBLE |

## 7. Failure handling

| What goes wrong | What the system does |
|---|---|
| A model does not parse | It is stored as opaque with its parents. It is assumed to read and re-emit every upstream column, so a change upstream reports it, and its readers, as POSSIBLE |
| A source table has no known columns | Columns read from it are bound by name only and marked POSSIBLE |
| An unqualified column could belong to two tables | Bound to both, marked POSSIBLE |
| Models form a cycle | The build reports the cycle and stops. A valid project has none |
| The database is unreachable | CLI and PR check still work, since they do not need it. The API returns 503 |
| Render free tier is asleep | First request is slow. The UI shows a waking-up message |

## 8. Security

- **SQL is data.** The product path parses SQL and never executes it. Only the benchmark executes SQL, on a local DuckDB file, on projects the developer chose.
- **No public write path.** Snapshots are written by the CLI with a database credential. The public API only reads, apart from logging each analysis it runs.
- **Stored SQL.** A snapshot includes each model's SQL text, so the fix line can be shown. Only projects meant to be public go into the public demo.
- **Secrets** live in environment variables on Render and in GitHub Actions secrets. None are committed.
- **Demo data is fictional.** The banking warehouse is synthetic and labelled as such.

## 9. Limits of version 1

- Reads `SELECT` models and `CREATE TABLE` definitions. No stored procedures, no dynamic SQL.
- dbt projects are supported for lineage and the benchmark only. They must be compiled and built into DuckDB first, and line numbers refer to the compiled SQL.
- The PR check supports plain SQL projects only.
- For a rename, the tool gives the full fix list. For a drop, it gives the first places that fail; what lies behind them depends on how the developer replaces the column, so it is reported as blocked.
- Type changes are advisory only (stretch feature).
- **The judge measures build breaks and silent schema changes, not correct values.** A model that still builds but computes a wrong number is outside what version 1 measures. Stretch feature F10 is the first step towards that.
- **Accuracy is measured on DuckDB-dialect SQL only.** sqlglot reads Snowflake, Oracle and SQL Server SQL, so the tool will run on them, but no accuracy is claimed there until it is measured.
- **Not the first tool of its kind.** Existing column-level tools are listed in the [PRD](01-PRD.md#3-prior-art-and-what-is-different-here), with what is different here.
