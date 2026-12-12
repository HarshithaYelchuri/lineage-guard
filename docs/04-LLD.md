# LineageGuard — Low-Level Design (LLD)

Related: [PRD](01-PRD.md) · [UML diagrams](02-UML.md) · [HLD](03-HLD.md) · [Strategy and plan](05-STRATEGY.md)

Classes are drawn in the [domain model](02-UML.md#4-class-diagram-domain-model) and the [engine diagram](02-UML.md#5-class-diagram-engine-and-benchmark).

## 1. Code layout

```
lineage-guard/
  src/lineage_guard/
    model.py         data classes: Project, Relation, Column, Ref, Edge, Change, ImpactReport
    loaders.py       SqlDirLoader, DbtManifestLoader
    resolver.py      parse, expand stars, bind column names
    graph.py         LineageGraph, GraphBuilder
    impact.py        ImpactAnalyzer (break propagation)
    diff.py          SchemaDiffer (base vs head)
    store.py         PostgreSQL snapshot repository
    api.py           FastAPI app
    cli.py           build, impact, check, bench
    bench/
      oracle.py      DuckDB judge
      strategies.py  the strategies under test
      runner.py      mutations, metrics, latency
  tests/
  demo/banking/      fictional loan-risk warehouse
  web/               React app
  docs/
```

A few cohesive modules, one job each. Nothing is created before the phase that needs it.

## 2. Input formats

**Plain SQL directory** (used by the banking demo and the PR check):

```
warehouse/
  sources.sql          CREATE TABLE statements for raw tables
  models/
    stg_loans.sql      one SELECT per file; the file name is the model name
    loan_exposure.sql
  exposures.yml        optional: reports and the relations they read
```

A model's parents are the relations named in its `FROM` and `JOIN` clauses. If a file cannot be parsed, its parents are found by searching its text for known relation names as whole words.

**dbt project** (used by the public test projects in the benchmark): read `target/manifest.json` for each model's compiled SQL, file path and parents. Source table columns come from the DuckDB database the project was built into.

## 3. Resolving one model

This is the first half of the project's own work. Input: one model's SQL and the catalog of every relation resolved so far. Output: the model's columns, its Refs and its Edges.

```mermaid
flowchart TD
  a["Parse the SQL into a tree"] --> b{"Parsed?"}
  b -->|no| z["Mark the model opaque<br/>parents only, columns unknown"]
  b -->|yes| c["Note every SELECT * and where it is written"]
  c --> d["Qualify: attach each column name to its table,<br/>expand stars using the catalog"]
  d --> e["Walk every scope: main query, CTEs, subqueries"]
  e --> f["For each written column name: create a Ref<br/>source column, clause, line, position"]
  e --> g["For each output column: create Edges<br/>from every source column that feeds it"]
  f --> h["Register the model's output columns in the catalog"]
  g --> h
```

### Two records

| Record | Means | Used for |
|---|---|---|
| **Ref** | A column name is literally written here, and it binds to this column of another relation | Finding the lines to fix |
| **Edge** | This source column feeds this output column | Following a change to the next model, and the explorer |

An Edge has a `star` field that says whether a `SELECT *` carried the column to the output unchanged:

| `star` value | Meaning |
|---|---|
| NONE | The output column comes from a written expression |
| PLAIN | A star carried it. The output column has the same name as the source |
| UNION_FIRST | A star in the first branch of a `UNION`, `INTERSECT` or `EXCEPT`. This branch names the output |
| UNION_OTHER | A star in a later branch. Columns line up by position and the name is ignored |

### Binding rules

| Situation | Records created |
|---|---|
| `SELECT amount FROM loans` | Ref to `loans.amount`, clause SELECT. Edge to `model.amount`, star NONE |
| `SELECT amount * rate AS interest` | Two Refs. Two Edges to `model.interest` |
| `WHERE status = 'ACTIVE'` | Ref to `loans.status`, clause WHERE. No Edge: no output column carries it |
| `JOIN ... ON l.cust_id = c.id` | Refs with clause JOIN. No Edge |
| `SELECT * FROM loans` | No Ref: no name is written. One Edge per column, star PLAIN |
| `SELECT * EXCLUDE (amount) FROM loans` | Ref to `loans.amount`: the name is written. Star Edges for the other columns |
| `SELECT count(*) FROM (SELECT * FROM loans) t` | Nothing for the inner star: none of its columns reaches the output |
| `WITH x AS (SELECT * FROM loans) SELECT amount FROM x` | The outer `amount` is a Ref to `loans.amount`: it binds through the CTE's star |
| `WITH x AS (SELECT amount AS amt FROM loans) SELECT amt FROM x` | The inner `amount` is the Ref. The outer `amt` is internal to the model |
| `SELECT * FROM a UNION ALL SELECT * FROM b` | Edges from `a` with star UNION_FIRST, from `b` with star UNION_OTHER. Each star Edge keeps the position of its `*` |
| Parent is an opaque model | Refs to its columns are bound by name, confidence POSSIBLE |
| Name could come from two tables, schema unknown | Ref to each candidate, confidence POSSIBLE |

**The rule behind the table:** a Ref exists wherever a column name is *literally written* and binds, through scopes inside the same model, to a column of another relation. Binding passes through an inner scope only when that scope carried the column by star. An Edge exists only when the column reaches the model's final output.

### What plain `sqlglot.lineage()` does not give

| Need | sqlglot's lineage function | LineageGuard |
|---|---|---|
| Columns used only in WHERE, JOIN, GROUP BY | Not reported: it traces output columns only | Recorded as Refs with their clause |
| Stars across files | Needs the upstream schema supplied by the caller | Catalog is filled model by model, parents first |
| Where the name is written | Returns a lineage tree, not fix locations | Line and position of every Ref |
| Must-fix versus pass-through versus blocked | Not a concept | Section 4 |
| Unparseable model | Raises an error | Opaque model, POSSIBLE findings |

## 4. Break propagation

This is the second half of the project's own work. The flow is drawn in the [activity diagram](02-UML.md#9-activity-break-propagation).

### What "must fix" means

The tool assumes the developer makes the **natural fix**: edit each place where the name is written, and leave everything else alone.

| Site | Suggested edit for a rename | After the fix |
|---|---|---|
| Bare column in the select list: `SELECT amt` | `SELECT new_amt AS amt` | The model's own output keeps its name, so its readers are untouched |
| Anywhere else: an expression, an alias, WHERE, JOIN | Replace the name | Same |
| `SELECT *` | Nothing to edit | The star now emits the new name, so the model's readers are checked next |

For a **drop** there is no suggested edit: the developer must decide what replaces the column. The tool reports the first places that fail as must-fix, and everything behind them as blocked, to be reviewed once the fix is chosen.

### Algorithm

```
analyze(graph, change):                    # change = Drop(R, c) or Rename(R, c, new)
    queue = [(R, c, CERTAIN)]
    seen  = {(R, c)}
    must_fix, carriers, broken = [], [], set()

    while queue:
        rel, col, certainty = queue.pop()

        for ref in graph.refs_to(rel, col):               # the name is written here
            must_fix.append(FixSite(ref, weakest(certainty, ref.confidence)))
            broken.add(ref.model)

        for edge in graph.star_edges_from(rel, col):      # a star carried it onward
            if change is Drop and edge.star in (UNION_FIRST, UNION_OTHER):
                must_fix.append(FixSite at the star: "UNION branches no longer line up")
                broken.add(edge.model)
                continue
            if change is Rename and edge.star == UNION_OTHER:
                continue                                  # the first branch names the output
            carriers.append(edge.dst)                     # the reader's own copy of the column
            if (edge.model, col) not in seen:
                seen.add((edge.model, col)); queue.append((edge.model, col, certainty))

        for model in graph.opaque_readers(rel):           # could not be parsed
            if (model, col) not in seen:                  # assume it reads and re-emits the column
                seen.add((model, col)); queue.append((model, col, POSSIBLE))
                must_fix.append(FixSite for the whole file, POSSIBLE)

    blocked   = graph.downstream_models(broken) - broken
    exposures = exposures that read R, or any model in broken, blocked or carriers
    return ImpactReport(must_fix split into CERTAIN and POSSIBLE, carriers, blocked, exposures)
```

### Worked example

```mermaid
flowchart LR
  L["loans<br/>outstanding_amt"]
  S["loans_snapshot<br/>SELECT * FROM loans"]
  A["stg_loans<br/>SELECT outstanding_amt AS balance"]
  N["npa_classification<br/>SELECT outstanding_amt FROM loans_snapshot"]
  E["loan_exposure<br/>SELECT balance FROM stg_loans"]
  R[/"Regulatory capital report"/]

  L --> S
  L --> A
  S --> N
  A --> E
  E --> R

  classDef bad fill:#fff1f0,stroke:#cf1322,color:#000
  classDef carry fill:#fffbe6,stroke:#d48806,color:#000
  class A,N bad
  class S carry
```

Rename `loans.outstanding_amt` to `outstanding_amount`:

| Model | Result | Suggested edit |
|---|---|---|
| `stg_loans` | MUST FIX | `outstanding_amount AS balance` |
| `loans_snapshot` | PASS-THROUGH | None. Its star now emits the new name |
| `npa_classification` | MUST FIX | `outstanding_amount AS outstanding_amt` |
| `loan_exposure` | BLOCKED | None. It reads `balance`, which survives the fix |
| Regulatory capital report | AT RISK | Reads a blocked model |

Table-level lineage would flag all four models. A walk over data-flow edges alone would flag `loan_exposure` as broken, and would miss a model that only filters on the column.

**Cost:** each Ref and each star Edge is visited at most once. Time grows with what the change touches, not with the size of the project.

## 5. Schema diff and the PR check

Version 1 supports the plain SQL directory format.

### Finding what changed

Only relations whose own definition changed between base and head are compared. A model whose SQL is identical is skipped, even if its columns changed because a star carried an upstream change.

| Case | Detected as |
|---|---|
| Source column in base, absent in head | Drop, CERTAIN. If a new column sits at the same position with the same type, a rename hint is attached |
| Model column absent in head, and a new column has the same defining expression | Rename, CERTAIN |
| Model column absent in head, no match | Drop, CERTAIN |

**Same defining expression** means the two expressions are equal after qualifying every column, mapping already-detected upstream renames back to their base names, and printing in a normal form. Relations are compared parents first so that those upstream renames are known.

A break is CERTAIN whether the cause was a rename or a drop. A rename hint only changes the suggested edit.

### Deciding what the pull request left broken

A finding is reported if it is either:

1. **A new unresolved reference in head:** a written column name that binds to nothing in head, and that was not already unresolved in base. This covers models added by the pull request.
2. **A must-fix site from `analyze` on the base graph that head still contains.** This covers breaks that are not a missing name, such as a `UNION` whose branches no longer line up.

Each finding is matched to the Change that caused it, which supplies the suggested edit. The check exits with code 1 if any CERTAIN finding remains.

## 6. Database schema

```mermaid
erDiagram
  PROJECT ||--o{ SNAPSHOT : has
  SNAPSHOT ||--o{ RELATION : contains
  RELATION ||--o{ REL_COLUMN : has
  SNAPSHOT ||--o{ REF_SITE : contains
  SNAPSHOT ||--o{ COLUMN_EDGE : contains
  SNAPSHOT ||--o{ EXPOSURE : contains
  EXPOSURE ||--o{ EXPOSURE_DEP : reads
  RELATION ||--o{ EXPOSURE_DEP : feeds
  REL_COLUMN ||--o{ REF_SITE : read_at
  RELATION ||--o{ REF_SITE : written_in
  REL_COLUMN ||--o{ COLUMN_EDGE : src
  REL_COLUMN ||--o{ COLUMN_EDGE : dst
  SNAPSHOT ||--o{ IMPACT_RUN : records

  PROJECT {
    bigint id PK
    text name
    text dialect
    timestamptz created_at
  }
  SNAPSHOT {
    bigint id PK
    bigint project_id FK
    text git_ref
    text status
    jsonb stats
    timestamptz created_at
  }
  RELATION {
    bigint id PK
    bigint snapshot_id FK
    text name
    text kind
    text file_path
    text sql_text
    text parse_status
  }
  REL_COLUMN {
    bigint id PK
    bigint relation_id FK
    text name
    int ordinal
    text data_type
  }
  REF_SITE {
    bigint id PK
    bigint snapshot_id FK
    bigint model_id FK
    bigint src_column_id FK
    text clause
    int line
    int col_start
    int col_end
    text confidence
  }
  COLUMN_EDGE {
    bigint snapshot_id FK
    bigint src_column_id FK
    bigint dst_column_id FK
    text star
    int star_line
  }
  EXPOSURE {
    bigint id PK
    bigint snapshot_id FK
    text name
  }
  EXPOSURE_DEP {
    bigint exposure_id FK
    bigint relation_id FK
  }
  IMPACT_RUN {
    bigint id PK
    bigint snapshot_id FK
    jsonb request
    jsonb result
    real duration_ms
    timestamptz created_at
  }
  BENCHMARK_RESULT {
    bigint id PK
    text corpus
    text strategy
    int mutations
    real prec
    real recall
    real f1
    real p95_ms
    timestamptz created_at
  }
```

`RELATION.sql_text` holds each model's SQL so the API can show the line to fix. `BENCHMARK_RESULT` is written by `lineage-guard bench` and stands alone.

### Indexes

| Index | Serves |
|---|---|
| `ref_site (snapshot_id, src_column_id)` | "Where is this column written?", the inner step of break propagation |
| `column_edge (snapshot_id, src_column_id)` | Downstream walk |
| `column_edge (snapshot_id, dst_column_id)` | Upstream walk |
| `relation (snapshot_id, name)` unique | Lookup by name |
| `rel_column (relation_id, name)` unique | Lookup by name |
| Trigram index on `rel_column.name` | Search box |

### Downstream query

```sql
WITH RECURSIVE down(column_id) AS (
    SELECT dst_column_id
    FROM column_edge
    WHERE snapshot_id = $1 AND src_column_id = $2
  UNION
    SELECT e.dst_column_id
    FROM down d
    JOIN column_edge e
      ON e.snapshot_id = $1 AND e.src_column_id = d.column_id
)
SELECT column_id FROM down;
```

`UNION`, not `UNION ALL`: each column enters the result once, so the query ends even if the data has a cycle, and a diamond-shaped graph does not multiply rows.

## 7. REST API

| Method | Path | Returns |
|---|---|---|
| GET | `/api/projects` | Projects with their latest snapshot |
| GET | `/api/snapshots/{id}` | Status and stats: models, columns, refs, percent resolved |
| GET | `/api/snapshots/{id}/search?q=` | Matching columns and relations |
| GET | `/api/snapshots/{id}/columns/{column_id}/lineage?direction=down&depth=3` | Nodes and edges for the graph view |
| POST | `/api/snapshots/{id}/impact` | An impact report |
| GET | `/api/benchmarks` | Stored benchmark results |

Shape of an impact request and response (values are placeholders):

```json
{
  "changes": [
    { "kind": "rename_column", "relation": "loans",
      "column": "outstanding_amt", "new_name": "outstanding_amount" }
  ]
}
```

```json
{
  "verdict": "breaking",
  "must_fix": [
    { "model": "stg_loans", "file": "models/stg_loans.sql",
      "line": 7, "col_start": 5, "col_end": 20, "clause": "SELECT",
      "confidence": "CERTAIN",
      "snippet": "outstanding_amt AS balance,",
      "suggestion": "outstanding_amount AS balance," }
  ],
  "pass_through": [ { "model": "loans_snapshot", "column": "outstanding_amt" } ],
  "blocked": [ "loan_exposure", "risk_summary" ],
  "exposures": [ "Regulatory capital report" ],
  "duration_ms": 0.0
}
```

## 8. CLI

| Command | Does |
|---|---|
| `lineage-guard build PATH [--dbt] [--db URL]` | Builds the graph, prints stats, optionally stores a snapshot |
| `lineage-guard impact PATH --drop loans.outstanding_amt` | Prints the impact report |
| `lineage-guard impact PATH --rename loans.outstanding_amt=outstanding_amount` | Same, with suggested edits |
| `lineage-guard check --base REF --head REF [--format github]` | PR check. Exit code 1 if a CERTAIN finding remains |
| `lineage-guard bench CORPUS` | Runs the benchmark and prints the results table |

PR comment format:

```
LineageGuard: 2 places still need fixing

loans.outstanding_amt was removed (looks like a rename to outstanding_amount)

MUST FIX
  models/stg_loans.sql:7            outstanding_amt  ->  outstanding_amount
  models/npa_classification.sql:12  outstanding_amt  ->  outstanding_amount AS outstanding_amt

BLOCKED UNTIL FIXED   loan_exposure, risk_summary
REPORTS AT RISK       Regulatory capital report
```

## 9. Benchmark harness

The flow of the judge is drawn in the [activity diagram](02-UML.md#10-activity-benchmark-judge).

**Setup, once per test project:** build every model in a DuckDB file, parents first. Empty tables are enough, because the judge only needs DuckDB to accept or reject each query. A model DuckDB cannot build even before any mutation is left out and counted.

**Mutations:** for every column of every source table and model, one drop and one rename.

**Judge:** apply the mutation, then rebuild each downstream model from its SQL, parents first.

- If DuckDB accepts the model, its new table stands, with whatever columns it now has.
- If DuckDB rejects the model, it is recorded as BROKEN, and the judge works out what its table would look like after the natural fix (section 4), without using LineageGuard's own analysis:
  1. Rebuild the model against parents that temporarily offer **both** the old column and the new one. For a drop, a marker column stands in for the new one.
  2. If the new name appears in the model's output, a star carried it. The healed table gets the change too.
  3. If it does not appear, or this rebuild also fails, the model keeps its old table.

The truth set is the set of BROKEN models.

**Second truth set, silent schema change:** for every model DuckDB accepted, the judge compares the model's output column names before and after the mutation. A model that still builds but whose columns changed is recorded as CARRIED. LineageGuard's pass-through list is scored against this set with the same metrics. No other strategy makes this prediction, so it has no baseline row.

**What the judge does not see:** values. All tables are empty, so a model that still builds and keeps its column names counts as unaffected, even if a real run would now produce different numbers.

**Strategies under test:**

| Strategy | Predicts as broken |
|---|---|
| Grep | Downstream models whose text contains the column name as a whole word |
| Table-level | Every model downstream of the changed relation |
| sqlglot lineage, out of the box | Downstream models where `sqlglot.lineage()`, given only the source table schemas, traces an output column back to the changed column |
| sqlglot lineage, best case | The same, but given LineageGuard's full parents-first catalog |
| Column graph (ours) | Models with a CERTAIN must-fix site |

The best-case sqlglot row is the baseline that matters. It gets every schema it could ask for, so any remaining gap comes from Refs and break propagation, not from missing input.

**Existing tools as extra rows:** dbt-guard and whatbreaks take a base and a head dbt manifest and report affected models. Phase 0 drove dbt-guard this way on jaffle-shop; whatbreaks could not analyse the project and gets a row only if that is solved. For mutations of a model's own output column in a dbt project, the harness can write the mutated SQL, produce the head manifest, run the tool and read its JSON. Mutations they cannot express (for example a source column with no declared schema) are counted and reported, not scored as misses.

**Metrics**, summed over all mutations, where P is the predicted set and T the true set:

| Metric | Formula |
|---|---|
| Precision | sum of \|P ∩ T\| divided by sum of \|P\| |
| Recall | sum of \|P ∩ T\| divided by sum of \|T\| |
| F1 | 2 × precision × recall ÷ (precision + recall) |
| Exact match | share of mutations where P equals T |
| False alarm rate | share of harmless mutations (T empty) where P is not empty |

Every mutation is scored, including those that touch opaque models. A second line reports the column graph with POSSIBLE findings counted as predictions, to show the trade between recall and false alarms.

**Ablations:** the column graph strategy is also run with one piece switched off at a time (no cross-file star expansion, no WHERE and JOIN refs, no star carrying) to show what each piece contributes.

**Latency:** `analyze` is timed per mutation (p50, p95, p99) on the real projects, and on generated graphs of 1,000 to 100,000 columns. The recursive query is timed on the same generated graphs in Postgres.

## 10. Testing

| Level | What |
|---|---|
| Unit | One small SQL case per binding rule in section 3, and per row of section 5 |
| Unit | Break propagation on hand-built graphs: star chains, diamonds, a model with both a star and a written name, UNION branches, opaque models |
| Cross-check | On the banking demo, `analyze` must equal the DuckDB judge for every column |
| Consistency | Downstream set from the SQL query equals the downstream set from the in-memory graph |
| API | Each endpoint against a seeded test database |
| End to end | The PR check on scripted pull requests in a demo repository |

## 11. Left to the builder

- Exact sqlglot calls for qualifying and scope walking, and how token positions are kept through them.
- How the judge adds the temporary old and new columns to a parent.
- Models whose output has two columns of the same name (for example `SELECT *, amount`): handle or count and exclude.
- React component structure and graph layout library.
