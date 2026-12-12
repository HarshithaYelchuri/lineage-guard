# LineageGuard — UML diagrams

Each diagram comes first, with one line under it saying what to notice.

| # | Diagram | UML type |
|---|---|---|
| 1 | [Who uses it, and for what](#1-use-case-diagram) | Use case |
| 2 | [The parts](#2-component-diagram) | Component |
| 3 | [Where each part runs](#3-deployment-diagram) | Deployment |
| 4 | [The data the engine holds](#4-class-diagram-domain-model) | Class |
| 5 | [The services that work on it](#5-class-diagram-engine-and-benchmark) | Class |
| 6 | [Building a snapshot](#6-sequence-building-a-snapshot) | Sequence |
| 7 | [Asking "what breaks?"](#7-sequence-what-if-analysis) | Sequence |
| 8 | [Checking a pull request](#8-sequence-pull-request-check) | Sequence |
| 9 | [How a change spreads](#9-activity-break-propagation) | Activity |
| 10 | [How the benchmark finds the truth](#10-activity-benchmark-judge) | Activity |
| 11 | [Life of a snapshot](#11-state-snapshot-lifecycle) | State |

The database diagram is in the [LLD](04-LLD.md#6-database-schema).

---

## 1. Use case diagram

```mermaid
flowchart LR
  dev["Data engineer"]
  rev["PR reviewer"]
  own["Report owner"]
  ci["CI pipeline"]

  subgraph LG["LineageGuard"]
    direction TB
    u1(["Build the lineage graph of a SQL project"])
    u2(["Explore upstream and downstream of a column"])
    u3(["Ask what breaks if a column changes"])
    u4(["Get the list of lines to fix"])
    u5(["Check a pull request for breaking changes"])
    u6(["See which reports depend on a column"])
    u7(["Run the accuracy benchmark"])
  end

  dev --- u1
  dev --- u2
  dev --- u3
  dev --- u7
  rev --- u5
  ci --- u5
  own --- u6
  u3 -.->|includes| u4
  u5 -.->|includes| u3
```

The pull request check reuses the same "what breaks?" analysis a person runs by hand.

---

## 2. Component diagram

```mermaid
flowchart TB
  subgraph shells["Entry points"]
    cli["CLI"]
    bot["PR check<br/>GitHub Action"]
    api["REST API<br/>FastAPI"]
  end

  subgraph engine["Core engine: a pure Python library"]
    loader["Loaders<br/>SQL directory, dbt manifest"]
    resolver["Resolver<br/>parse, qualify, bind columns"]
    builder["Graph builder"]
    lgraph["Lineage graph"]
    differ["Schema differ"]
    analyzer["Impact analyzer"]
  end

  subgraph bench["Benchmark harness"]
    strategies["Strategies under test"]
    oracle["DuckDB judge"]
    metrics["Metrics"]
  end

  ui["Web UI<br/>React"]
  store["Snapshot store"]
  pg[("PostgreSQL")]
  sqlglot["sqlglot<br/>SQL parser"]
  duck[("DuckDB")]

  ui --> api
  cli --> engine
  bot --> cli
  api --> analyzer
  api --> store
  store --> pg
  loader --> resolver
  resolver --> sqlglot
  resolver --> builder
  builder --> lgraph
  lgraph --> analyzer
  differ --> analyzer
  cli --> bench
  strategies --> metrics
  oracle --> metrics
  oracle --> duck
  strategies --> lgraph

  classDef core fill:#e6f4ff,stroke:#0958d9,color:#000
  class loader,resolver,builder,lgraph,differ,analyzer core
```

The engine knows nothing about HTTP, Postgres or GitHub. Every entry point calls the same library.

---

## 3. Deployment diagram

```mermaid
flowchart LR
  subgraph laptop["Developer laptop"]
    cliL["lineage-guard CLI"]
    duckL[("DuckDB file<br/>benchmark only")]
  end

  subgraph gh["GitHub"]
    repo["SQL repository"]
    runner["Actions runner<br/>runs the CLI on each PR"]
    pr["Pull request comment"]
  end

  subgraph vercel["Vercel"]
    web["React app<br/>static files"]
  end

  subgraph render["Render"]
    apiD["FastAPI container"]
  end

  subgraph supa["Supabase"]
    pgD[("PostgreSQL")]
  end

  browser["Browser"]

  browser -->|HTTPS| web
  browser -->|HTTPS, JSON| apiD
  apiD -->|SQL over TLS| pgD
  cliL -->|ingest a snapshot| pgD
  cliL --- duckL
  repo --> runner
  runner --> pr
```

The PR check needs no server: it runs the engine inside the CI runner. The server exists for the web explorer.

---

## 4. Class diagram: domain model

```mermaid
classDiagram
  class Project {
    +name: str
    +dialect: str
    +relations: List~Relation~
    +exposures: List~Exposure~
  }
  class Relation {
    +name: str
    +kind: RelationKind
    +file_path: str
    +sql: str
    +parse_status: ParseStatus
    +columns: List~Column~
  }
  class Column {
    +name: str
    +ordinal: int
    +data_type: str
  }
  class Ref {
    +model: Relation
    +source: Column
    +clause: Clause
    +span: Span
    +confidence: Confidence
  }
  class Edge {
    +src: Column
    +dst: Column
    +star: StarRole
    +star_span: Span
  }
  class Span {
    +line: int
    +col_start: int
    +col_end: int
  }
  class Exposure {
    +name: str
    +depends_on: List~Relation~
  }
  class LineageGraph {
    +refs_to(column) List~Ref~
    +star_edges_from(column) List~Edge~
    +opaque_readers(relation) List~Relation~
    +downstream_columns(column) Set~Column~
    +downstream_models(models) Set~Relation~
    +unresolved_refs() List~Ref~
  }
  class RelationKind {
    <<enumeration>>
    SOURCE
    MODEL
  }
  class Clause {
    <<enumeration>>
    SELECT
    WHERE
    JOIN
    GROUP_BY
    ORDER_BY
    WINDOW
  }
  class StarRole {
    <<enumeration>>
    NONE
    PLAIN
    UNION_FIRST
    UNION_OTHER
  }
  class Confidence {
    <<enumeration>>
    CERTAIN
    POSSIBLE
  }

  Project "1" *-- "many" Relation
  Project "1" *-- "many" Exposure
  Relation "1" *-- "many" Column
  Ref "many" --> "1" Column : reads
  Ref "many" --> "1" Relation : written in
  Ref "1" *-- "1" Span
  Edge "many" --> "1" Column : from
  Edge "many" --> "1" Column : to
  Exposure "many" --> "many" Relation
  LineageGraph "1" o-- "many" Ref
  LineageGraph "1" o-- "many" Edge
```

A **Ref** is one place in a file where a column name is literally written: a line that may need fixing. An **Edge** says one column feeds another, and its `star` field says whether a `SELECT *` carried it there unchanged. Refs give the fix list. Star Edges carry a change on to the next model.

---

## 5. Class diagram: engine and benchmark

```mermaid
classDiagram
  class Loader {
    <<interface>>
    +load(path) Project
  }
  class SqlDirLoader
  class DbtManifestLoader
  class SchemaCatalog {
    +columns_of(relation) List~Column~
    +register(relation, columns)
  }
  class Resolver {
    +resolve(model, catalog) ResolvedModel
  }
  class ResolvedModel {
    +output_columns: List~Column~
    +refs: List~Ref~
    +edges: List~Edge~
    +parse_status: ParseStatus
  }
  class GraphBuilder {
    +build(project) LineageGraph
  }
  class Change {
    <<abstract>>
    +relation: str
    +column: str
  }
  class DropColumn
  class RenameColumn {
    +new_name: str
  }
  class SchemaDiffer {
    +diff(base, head) List~Change~
  }
  class ImpactAnalyzer {
    +analyze(graph, changes) ImpactReport
  }
  class ImpactReport {
    +must_fix: List~FixSite~
    +pass_through: List~Column~
    +blocked: List~Relation~
    +exposures: List~Exposure~
    +duration_ms: float
  }
  class FixSite {
    +model: Relation
    +span: Span
    +clause: Clause
    +confidence: Confidence
    +suggestion: str
  }
  class ImpactStrategy {
    <<interface>>
    +predict(project, change) Set~Relation~
  }
  class GrepStrategy
  class TableLevelStrategy
  class SqlglotLineageStrategy {
    +full_catalog: bool
  }
  class ColumnGraphStrategy
  class DuckDbOracle {
    +truth(project, change) Set~Relation~
  }
  class BenchmarkRunner {
    +run(corpus, strategies) BenchmarkResult
  }

  Loader <|.. SqlDirLoader
  Loader <|.. DbtManifestLoader
  GraphBuilder --> Resolver
  GraphBuilder --> SchemaCatalog
  Resolver --> ResolvedModel
  Change <|-- DropColumn
  Change <|-- RenameColumn
  SchemaDiffer --> Change
  ImpactAnalyzer --> ImpactReport
  ImpactReport *-- FixSite
  ImpactStrategy <|.. GrepStrategy
  ImpactStrategy <|.. TableLevelStrategy
  ImpactStrategy <|.. SqlglotLineageStrategy
  ImpactStrategy <|.. ColumnGraphStrategy
  ColumnGraphStrategy --> ImpactAnalyzer
  BenchmarkRunner --> ImpactStrategy
  BenchmarkRunner --> DuckDbOracle
```

The benchmark treats our analyzer as one strategy among several, behind the same interface. The sqlglot strategy runs twice: once with only the source table schemas, and once with our full catalog, so it is compared at its best.

---

## 6. Sequence: building a snapshot

```mermaid
sequenceDiagram
  autonumber
  actor Dev as Data engineer
  participant CLI
  participant L as Loader
  participant GB as GraphBuilder
  participant R as Resolver
  participant SG as sqlglot
  participant S as Snapshot store
  participant PG as PostgreSQL

  Dev->>CLI: lineage-guard build ./warehouse
  CLI->>L: load(path)
  L-->>CLI: Project with models and source schemas
  CLI->>GB: build(project)
  GB->>GB: sort models so parents come first
  loop each model, parents first
    GB->>R: resolve(model, catalog)
    R->>SG: parse SQL
    alt parse succeeds
      SG-->>R: syntax tree with token positions
      R->>R: expand SELECT *, bind each column name to its source
      R-->>GB: output columns, refs, edges
      GB->>GB: register output columns in the catalog
    else parse fails
      SG-->>R: error
      R-->>GB: model marked opaque
    end
  end
  GB-->>CLI: LineageGraph and coverage stats
  CLI->>S: save(snapshot)
  S->>PG: bulk insert relations, columns, refs, edges
  CLI-->>Dev: summary: models, columns, refs, percent resolved
```

Models are resolved parents first, so each model sees the real column list of everything it reads. That is how `SELECT *` gets expanded correctly across files.

---

## 7. Sequence: what-if analysis

```mermaid
sequenceDiagram
  autonumber
  actor U as Data engineer
  participant UI as Web UI
  participant API as REST API
  participant C as Graph cache
  participant S as Snapshot store
  participant A as ImpactAnalyzer

  U->>UI: choose loans.outstanding_amt, choose Rename
  UI->>API: POST /snapshots/42/impact
  API->>C: get graph for snapshot 42
  alt graph not in memory
    C->>S: load refs and edges
    S-->>C: rows
  end
  C-->>API: LineageGraph
  API->>A: analyze(graph, changes)
  A->>A: walk refs to the column, follow SELECT * carriers
  A->>A: collect blocked models and reports at risk
  A-->>API: ImpactReport
  API-->>UI: JSON report
  UI-->>U: fix list, highlighted graph
```

No SQL is parsed at question time. All parsing happened once, when the snapshot was built.

---

## 8. Sequence: pull request check

```mermaid
sequenceDiagram
  autonumber
  actor Dev as Data engineer
  participant GH as GitHub
  participant ACT as Actions runner
  participant CLI
  participant E as Engine

  Dev->>GH: open pull request
  GH->>ACT: start workflow
  ACT->>CLI: lineage-guard check --base main --head HEAD
  CLI->>E: build graph of base
  CLI->>E: build graph of head
  CLI->>E: diff schemas of base and head
  E-->>CLI: changes: dropped and renamed columns
  CLI->>E: analyze(base graph, changes)
  E-->>CLI: candidate fix sites
  CLI->>CLI: keep the sites head still contains
  CLI->>CLI: add column names that are newly unresolved in head
  alt findings remain
    CLI-->>ACT: exit code 1 and a Markdown report
    ACT->>GH: post comment, mark check failed
  else nothing remains
    CLI-->>ACT: exit code 0
    ACT->>GH: mark check passed
  end
  GH-->>Dev: result on the pull request
```

The check fails only for places the pull request left broken. A site the developer already fixed in the same PR is not reported. A model added by the PR that reads a removed column is caught by the unresolved-name step.

---

## 9. Activity: break propagation

```mermaid
flowchart TD
  s(["Change: column c of relation R is dropped or renamed"])
  q["Put (R, c) in the queue"]
  more{"Queue empty?"}
  take["Take the next (relation, column)"]
  refs["For every Ref to it: the name is written there"]
  fix["Add a MUST FIX site<br/>file, line, suggested edit"]
  stars["For every star Edge from it: a SELECT * carried it onward"]
  union{"Is the star inside a UNION?"}
  ufix["Drop: MUST FIX, the branches no longer line up<br/>Rename in a later branch: no effect"]
  carry["Mark the reader PASS-THROUGH<br/>and put its copy of the column in the queue"]
  opq["For every reader that could not be parsed:<br/>add a POSSIBLE site and put it in the queue"]
  blocked["BLOCKED = models downstream of must-fix models"]
  expo["REPORTS AT RISK = reports that read R or any affected model"]
  done(["ImpactReport"])

  s --> q --> more
  more -->|no| take --> refs --> fix --> stars --> union
  union -->|no| carry --> opq
  union -->|yes| ufix --> opq
  opq --> more
  more -->|yes| blocked --> expo --> done

  classDef bad fill:#fff1f0,stroke:#cf1322,color:#000
  class fix,ufix bad
```

Written names give the fix list. Stars give the path onward. A model can do both: `SELECT * FROM loans WHERE amt > 0` must be fixed in its WHERE, and it still hands the renamed column to its readers.

---

## 10. Activity: benchmark judge

```mermaid
flowchart TD
  a(["One mutation: drop or rename column c of relation R"])
  b["Copy the built DuckDB database"]
  c["Apply the mutation to R"]
  d["Take the next downstream model, parents first"]
  e["Rebuild it from its SQL"]
  f{"Did DuckDB raise an error?"}
  g["Record the model as BROKEN"]
  h["Rebuild it against parents that offer<br/>both the old column and the new one"]
  p{"Does the new name appear in its output?"}
  h1["A star carried it:<br/>the healed table gets the change too"]
  h2["Keep the model's old table"]
  i["Model is fine: its new shape is now in place"]
  j{"More models?"}
  k(["Truth = set of BROKEN models"])

  a --> b --> c --> d --> e --> f
  f -->|yes| g --> h --> p
  p -->|yes| h1 --> j
  p -->|no, or the rebuild failed| h2 --> j
  f -->|no| i --> j
  j -->|yes| d
  j -->|no| k
```

Healing a broken model is the important step. Without it, one failure would hide every failure behind it. The judge heals a model the way a developer's fix would leave it, using only DuckDB's behaviour and none of LineageGuard's own analysis, so the judge stays independent of the tool it is judging.

---

## 11. State: snapshot lifecycle

```mermaid
stateDiagram-v2
  [*] --> Loading
  Loading --> Resolving: project files read
  Loading --> Failed: path or manifest invalid
  Resolving --> Storing: all models visited
  Storing --> Ready: rows committed
  Storing --> Failed: database error
  Ready --> Archived: newer snapshot of the same branch
  Failed --> [*]
  Archived --> [*]

  note right of Resolving
    A model that fails to parse does not
    fail the snapshot. It is stored as
    opaque and lowers the coverage figure.
  end note
```

A snapshot never changes after it is Ready. A new commit makes a new snapshot.
