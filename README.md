# LineageGuard

Rename or drop a column in a SQL warehouse, and something downstream breaks later, in someone
else's model. LineageGuard answers the question before you merge:

**What breaks, and which lines do I edit?**

```
$ lineage-guard impact demo/banking loans.status --rename loan_status

Rename loans.status to loan_status

MUST FIX (2)
  models/npa_classification.sql:3:11  reads loans_snapshot.status in where
      - where status <> 'CLOSED'
      + where loan_status <> 'CLOSED'
  models/stg_loans.sql:11:5  reads loans.status in select
      - status
      + loan_status AS status

PASSES THROUGH (2)
  all_loans_history.status  (its star now emits the new name)
  loans_snapshot.status  (its star now emits the new name)

BLOCKED UNTIL FIXED (7)
  active_loans, branch_exposure, customer_exposure, large_exposures,
  loan_exposure, provisions, risk_summary

REPORTS AT RISK (3)
  Large exposure return, NPA dashboard, Regulatory capital report
```

The answer is worked out from the SQL alone. Nothing is executed, and no model is asked to guess.

The same question, asked of a pull request: compare the project before and after, and fail if
the change leaves a reader behind.

```
$ lineage-guard check main-copy/demo/banking demo/banking

2 column changes detected
  loans.outstanding_amt renamed to outstanding_amount
  products.product_code renamed to product_id

STILL BROKEN (3)
  models/loan_exposure.sql:10:24  products.product_code was renamed to product_id; rewrite this USING join with ON
      - join products p using (product_code)
  models/npa_classification.sql:9:5  loans.outstanding_amt was renamed to outstanding_amount
      - outstanding_amt,
      + outstanding_amount AS outstanding_amt,
  models/stg_loans.sql:7:5  loans.outstanding_amt was renamed to outstanding_amount
      - outstanding_amt as balance,
      + outstanding_amount as balance,

$ echo $?
1
```

Fix those three lines and it prints `Nothing is left broken.` and exits 0. Models that nobody
edited but whose output columns changed anyway, because a `SELECT *` carried the rename, are
listed as a notice either way.

And as a page: `lineage-guard serve demo/banking` draws the project, and clicking a column shows
what a drop or a rename would do.

![The explorer showing a rename of loans.status](docs/explorer.png)

## How it works

```mermaid
flowchart LR
  A["SQL models"] --> B["Resolver<br/>bind every written name"] --> C["Refs and Edges"] --> D["Break propagation"] --> E["Lines to fix"]
```

Each model is resolved once, parents first, into two kinds of record.

| Record | Means | Used for |
|---|---|---|
| **Ref** | A column name is written here, and it binds to this upstream column | The lines to fix |
| **Edge** | This upstream column feeds this output column, and whether a `SELECT *` carried it unchanged | Following the change into the next model |

Keeping them apart is the point. A column used only in `WHERE` or `JOIN` is a Ref with no Edge:
no output carries it, yet the model breaks. A `SELECT *` is an Edge with no Ref: nothing is
written, so there is nothing to edit, but the change travels on to that model's readers.

A proposed change is then walked through the graph:

- **Must fix:** every Ref to the column. The suggested edit keeps the model's own output name
  where it can (`new AS old`), so the break stops there.
- **Passes through:** every model whose star carries the column. Its readers are checked next.
- **Blocked:** models downstream of a must-fix model. They need no edit, only a fixed parent.
- **Check by hand:** anything behind SQL that could not be parsed. It is reported, not skipped.

`UNION` is positional, so it gets its own rule: a drop under a star breaks the union unless every
branch loses the same column, and a rename matters only in the branch that names the output.

**The pull request check** works the other way round, on purpose. It resolves the new version
of the project from scratch and reports every name that no longer binds to anything, so its
verdict does not rest on the walk above. The old version is used only to explain each finding:
which rename or drop caused it, and what the edit is. Trouble that was already there before the
change is not reported.

sqlglot does the parsing and attaches each column to a table alias. The Refs, the star tracking
across CTEs, subqueries and files, the propagation rules and the benchmark are this project's code.

## Does it work? The database is the judge

There is no standard benchmark for this, so the project builds one.

```mermaid
flowchart LR
  A["Every column of every table:<br/>drop it, rename it"] --> B["DuckDB rebuilds the<br/>downstream models"] --> C["Rejected models<br/>are the truth"] --> D["Score each strategy"]
```

For each change, DuckDB rebuilds the downstream models on empty tables and the ones it rejects
are the ground truth. The judge never calls LineageGuard. When a model breaks, the judge works
out on its own what a fixed version would emit (it rebuilds the model against a parent offering
both the old and the new column) so that the model's readers are judged fairly.

Every strategy sees the same changes:

| Strategy | Predicts as broken |
|---|---|
| Grep | Downstream models whose SQL contains the column name |
| Table-level | Every downstream model. This is what a model-level DAG gives you |
| sqlglot lineage, out of the box | Models with an output column that `sqlglot.lineage()` traces to the changed column, knowing only source table schemas |
| sqlglot lineage, best case | The same, but handed every model's columns as worked out by LineageGuard |
| sqlglot lineage, best case, direct readers only | A kinder reading of the same lineage: only models that read the changed column itself |
| Column graph (ours) | Models with a must-fix site. This is what `impact` reports |
| Re-resolve (ours) | Models where a name stops binding once the change is made and the readers are resolved again. This is what `check` relies on |

### Results

Measured on 2026-12-12 with DuckDB 2.0.1 and sqlglot 30.40.0. Each cell is F1 for "which models stop building".

| Strategy | dbt-labs/jaffle-shop<br/>13 models, 223 changes | OHDSI/dbt-synthea<br/>87 models, 2,624 changes | Banking demo<br/>15 models, 284 changes |
|---|---|---|---|
| Grep | 0.878 | 0.681 | 0.730 |
| Table-level | 0.412 | 0.166 | 0.316 |
| sqlglot lineage, out of the box | 0.598 | 0.453 | 0.611 |
| sqlglot lineage, best case | 0.584 | 0.420 | 0.543 |
| sqlglot lineage, best case, direct readers only | 0.711 | 0.583 | 0.688 |
| **Column graph (ours)** | **1.000** | **1.000** | **1.000** |
| **Re-resolve (ours)** | **1.000** | **1.000** | **1.000** |

The two methods of this project share the resolver but not the rules for following a change, so
each is a check on the other. The first run of the second one scored 0.994 on the banking demo
and 0.998 on dbt-synthea; the judge had found names in `QUALIFY` going unreported, and readers
of a broken `UNION` being blamed for it. Both are fixed and covered by tests.

The two public projects were written by other people. The banking demo was written for this project.

Precision and recall on the largest project, dbt-synthea:

| Strategy | Precision | Recall | F1 | False alarms on harmless changes |
|---|---|---|---|---|
| Grep | 0.520 | 0.984 | 0.681 | 0.058 |
| Table-level | 0.091 | 1.000 | 0.166 | 0.332 |
| sqlglot lineage, out of the box | 0.596 | 0.366 | 0.453 | 0.000 |
| sqlglot lineage, best case | 0.384 | 0.462 | 0.420 | 0.097 |
| sqlglot lineage, best case, direct readers only | 0.822 | 0.452 | 0.583 | 0.097 |
| Column graph (ours) | 1.000 | 1.000 | 1.000 | 0.000 |

**What each piece is worth.** The column graph with one piece switched off, as recall (precision stays 1.000):

| Switched off | dbt-labs/jaffle-shop | OHDSI/dbt-synthea | Banking demo |
|---|---|---|---|
| Expanding `SELECT *` across files | 0.426 | 0.362 | 0.440 |
| Refs outside the select list (WHERE, JOIN, GROUP BY, windows) | 0.902 | 0.782 | 0.681 |
| Following a change through stars to the next model | 0.869 | 0.996 | 0.868 |

**Beyond "what breaks":**

| Check | dbt-labs/jaffle-shop | OHDSI/dbt-synthea | Banking demo |
|---|---|---|---|
| Pass-through list against models that still build with changed columns (F1) | 1.000 | 1.000 | 1.000 |
| Renames where applying every suggested edit makes the project build again | 55 of 55 | 609 of 609 | 68 of 68 |
| Renames with a site that needs a hand edit (a `USING` join) | 0 | 0 | 3 |
| What-if latency, p95 | 0.19 ms | 0.24 ms | 0.21 ms |

A score of 1.000 means the analysis and DuckDB agreed on all 3,131 changes tried here. It does not mean the analysis is always right; see the limits below.

**Size.** Generated projects of 50-column relations (`lineage-guard scale`):

| Columns | Models | Column references | Build | What-if p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| 1,000 | 18 | 696 | 0.1 s | 0.01 ms | 0.02 ms | 0.04 ms |
| 10,000 | 180 | 7,090 | 0.7 s | 0.01 ms | 0.04 ms | 0.05 ms |
| 100,000 | 1,800 | 69,871 | 7.9 s | 0.01 ms | 0.68 ms | 0.96 ms |

### What the numbers do and do not show

| They show | They do not show |
|---|---|
| Which models **stop building** after a drop or rename | That a model which still builds computes the **right values** |
| Which models still build but silently **change their output columns** | Anything about type changes or logic changes |
| That the suggested edits, applied, make the project build again | Results on Snowflake, Oracle, SQL Server or Teradata SQL. Everything here is DuckDB dialect |

The public projects are small and clean: every model parsed and every name resolved. Larger,
messier projects will have SQL the resolver cannot read, and those models are reported as
"check by hand", which costs recall. The banking demo was written by the author, so it is the
weakest evidence of the three and is reported separately for that reason.

## Prior art

Column-level lineage is not new, and neither is a pull request check built on it.

| Tool | What it gives | How this differs |
|---|---|---|
| dbt Catalog column-level lineage (Enterprise plans) | A lineage graph in a hosted UI | Its docs say it follows select lists, not joins and filters. No fix list |
| SQLMesh | Classes a change as breaking or non-breaking | Requires adopting SQLMesh |
| Datafold, Recce | Compare data between two environments | Need a live warehouse. They answer "did the data change?" |
| dbt-guard, whatbreaks, parrant | Static pull request checks for dbt that flag affected models | Closest to this project. They report affected models for a change that already exists. This project reports lines and edits, and scores itself against a database |

dbt-guard and whatbreaks are not in the results table yet. Scoring them needs a compiled dbt
manifest per change, which the harness does not produce so far.

## Run it

```
uv sync
uv run lineage-guard build  demo/banking
uv run lineage-guard impact demo/banking loans.outstanding_amt --rename outstanding_amount
uv run lineage-guard impact demo/banking loans.status            # a drop
uv run lineage-guard check  path/to/base/project path/to/changed/project
uv run lineage-guard serve  demo/banking                         # then open http://127.0.0.1:8000
uv run pytest
```

`serve` needs the web extra (`uv sync --extra web`, or the dev group that `uv sync` installs).
The API behind the page is two calls, `GET /api/project` and `GET /api/impact`, documented at `/api/docs`.

For a dbt project, compile both versions and hand over the two manifests, plus the DuckDB file
the project is built into (the columns of sources and seeds are read from it). Line numbers
then refer to the compiled SQL:

```
uv run lineage-guard check base/target/manifest.json target/manifest.json --dbt path/to/project.duckdb
```

In GitHub Actions, check the base branch out next to the pull request and add `--github` to get
an annotation on each line. `.github/workflows/ci.yml` does this for the demo warehouse:

```yaml
- uses: actions/checkout@v4
- uses: actions/checkout@v4
  with: { ref: "${{ github.base_ref }}", path: .base }
- run: uv run lineage-guard check .base/demo/banking demo/banking --github
```

A project is a directory with `sources.sql` (the raw tables as `CREATE TABLE`), `models/*.sql`
(one `SELECT` per file, named after the model) and an optional `exposures.yml` listing reports
and the models they read. `demo/banking` is a fictional loan-risk warehouse in that layout.

## Reproduce the numbers

```
uv run lineage-guard bench demo/banking
uv run lineage-guard scale 20 200 2000
```

For a dbt project, build it into a DuckDB file first, then point the benchmark at its manifest:

```
git clone https://github.com/dbt-labs/jaffle-shop && cd jaffle-shop
dbt deps && dbt seed --vars '{"load_source_data": true}' && dbt run     # with a dbt-duckdb profile
uv run lineage-guard bench --dbt target/manifest.json path/to/jaffle.duckdb
```

The raw counts behind every table above are in `results/`.

## Layout

```
src/lineage_guard/
  model.py      data classes: Relation, Ref, Edge, Change, ImpactReport
  resolver.py   bind written column names; track what each star carries
  graph.py      resolve a project parents first; index Refs and Edges
  impact.py     break propagation
  diff.py       the pull request check: what changed between two versions, what is left broken
  loaders.py    plain SQL directory, dbt manifest
  web.py        the explorer's API (FastAPI); explorer.html is the page, plain JavaScript and SVG
  cli.py        build, impact, check, serve, bench, scale
  bench/        DuckDB judge, baseline strategies, runner, generated projects
demo/banking/   fictional loan-risk warehouse
media/explainer/  the narrated explainer video: a page animated from real demo output, recorded by build.py
docs/           design documents, written before the code. Where they differ, the code and this file are current
```

## Not built yet

- A hosted copy of the explorer. It runs locally today. On any Python host: `pip install ".[web]"`, then `lineage-guard serve demo/banking --host 0.0.0.0 --port $PORT`.
- Type-change and logic-change advisories.
