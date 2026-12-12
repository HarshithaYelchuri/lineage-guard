"""Command line: lineage-guard build | impact | check | serve | bench | scale."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from .diff import CheckResult, check
from .graph import LineageGraph, build
from .impact import analyze, preview
from .loaders import load_dbt, load_sql_dir
from .model import Change, Confidence, FixSite, ImpactReport, Project


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lineage-guard", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    p = commands.add_parser("build", help="resolve a project and summarise what was found")
    p.add_argument("project", help="directory with sources.sql and models/")

    p = commands.add_parser("impact", help="what breaks if a column is dropped or renamed")
    p.add_argument("project")
    p.add_argument("column", help="relation.column, for example loans.outstanding_amt")
    p.add_argument("--rename", metavar="NEW_NAME", help="rename the column instead of dropping it")
    p.add_argument("--json", action="store_true", help="print the report as JSON")

    p = commands.add_parser("check", help="compare two versions of a project; exit 1 if the newer one leaves something broken")
    p.add_argument("base", help="the project as it is on the main branch")
    p.add_argument("head", help="the project with the proposed change")
    p.add_argument("--dbt", metavar="DUCKDB_FILE",
                   help="BASE and HEAD are dbt manifests (target/manifest.json after `dbt compile`) of a project built into this DuckDB file")
    p.add_argument("--github", action="store_true", help="also print GitHub Actions annotations")

    p = commands.add_parser("serve", help="open the explorer: the graph, and what a change would break")
    p.add_argument("project")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)

    p = commands.add_parser("bench", help="score every strategy against DuckDB on every column change")
    p.add_argument("project", nargs="?", help="a plain SQL project directory")
    p.add_argument("--dbt", nargs=2, metavar=("MANIFEST", "DUCKDB_FILE"), help="a dbt project built into DuckDB")
    p.add_argument("--name", help="title for the results table")
    p.add_argument("--limit", type=int, help="score only the first N column changes")
    p.add_argument("--json", metavar="FILE", help="also write the raw counts here")

    p = commands.add_parser("scale", help="time build and what-if on generated projects of growing size")
    p.add_argument("relations", nargs="*", type=int, default=[20, 200, 2000], help="relations per project, 50 columns each")

    args = parser.parse_args(argv)
    try:
        if args.command == "bench":
            return _bench(args)
        if args.command == "scale":
            from .bench.scale import measure

            print("| Columns | Models | Column references | Build | What-if p50 | p95 | p99 |")
            print("|---|---|---|---|---|---|---|")
            for size in args.relations:
                m = measure(size)
                print(f"| {m['columns']:,} | {m['models']:,} | {m['refs']:,} | {m['build_s']:.1f} s "
                      f"| {m['p50_ms']:.2f} ms | {m['p95_ms']:.2f} ms | {m['p99_ms']:.2f} ms |", flush=True)
            return 0
        if args.command == "serve":
            import uvicorn  # the web extra; the rest of the tool does not need it

            from .web import create_app

            uvicorn.run(create_app(args.project), host=args.host, port=args.port)
            return 0
        if args.command == "check":
            load = (lambda manifest: load_dbt(manifest, args.dbt, built_only=False)) if args.dbt else load_sql_dir
            head = build(load(args.head))
            result = check(build(load(args.base)), head)
            print(_render_check(result, head))
            if args.github:
                root = "" if args.dbt else args.head.rstrip("/") + "/"  # dbt paths already start at the project root

                def file(path: str | None) -> str:
                    return f"file={root}{path}".replace("\\", "/")  # a manifest written on Windows

                for finding in result.findings:
                    level = "error" if finding.confidence is Confidence.CERTAIN else "warning"
                    where = file(finding.path) + (f",line={finding.line},col={finding.col}" if finding.line else "")
                    print(f"::{level} {where}::{finding.reason}")
                for model, lost, gained in result.carried:
                    print(f"::notice {file(head.project.relations[model].path)}::a star carried a change into this model: {_moved(lost, gained)}")
            return 1 if result.failed else 0
        graph = build(load_sql_dir(args.project))
        if args.command == "build":
            print(_summary(graph))
        else:
            relation, _, column = args.column.lower().rpartition(".")
            report = analyze(graph, Change(relation, column, args.rename))
            print(json.dumps(asdict(report), indent=2) if args.json else _render(report, graph))
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


def _bench(args: argparse.Namespace) -> int:
    from .bench import strategies as s  # needs duckdb, which the rest of the tool does not
    from .bench.oracle import Judge, open_dbt, open_sql_dir
    from .bench.runner import run

    if bool(args.project) == bool(args.dbt):
        raise ValueError("give either a project directory or --dbt MANIFEST DUCKDB_FILE")

    def load() -> Project:
        return load_dbt(*args.dbt) if args.dbt else load_sql_dir(args.project)

    project = load()
    graph = build(project)
    blind = build(load(), share_model_columns=False)
    # The judge gets its own, unresolved copy: its idea of who reads whom comes from the dbt manifest
    # or a plain scan for table names, never from our resolver.
    judge = Judge(load(), open_dbt(project, args.dbt[1]) if args.dbt else open_sql_dir(args.project))
    best_case = s.SqlglotLineage(project, full_catalog=True)
    strategies = {
        "Re-resolve after the change (what `check` does)": s.reresolve(graph),
        "Grep": s.grep(graph),
        "Table-level": s.table_level(graph),
        "sqlglot lineage, out of the box": s.SqlglotLineage(project, full_catalog=False),
        "sqlglot lineage, best case": best_case,
        "sqlglot lineage, best case, direct readers only": best_case.direct_readers,
        "Column graph, counting POSSIBLE": s.column_graph(graph, count_possible=True),
        "Column graph, no cross-file stars": s.column_graph(blind),
        "Column graph, no WHERE and JOIN refs": s.ablated(graph, s.select_refs_only),
        "Column graph, no star carrying": s.ablated(graph, stars=False),
    }
    print(f"{len(strategies) + 1} strategies ready, judging...", file=sys.stderr)
    results = run(args.name or (args.project or args.dbt[0]), graph, judge, strategies, args.limit,
                  progress=lambda done, total: print(f"  {done} of {total} column changes", file=sys.stderr, flush=True))
    print(_summary(graph), "", results.table(), sep="\n")
    if judge.unbuildable:
        print("\nLeft out:", ", ".join(sorted(judge.unbuildable)))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as out:
            json.dump(asdict(results) | {"latency_ms": None, "p50_ms": results.percentile(50),
                                         "p95_ms": results.percentile(95), "p99_ms": results.percentile(99)}, out, indent=2)
    return 0


def _summary(graph: LineageGraph) -> str:
    project = graph.project
    models = project.models
    opaque = [m.name for m in models if m.opaque]
    unresolved = sum(len(m.unresolved) for m in models)
    lines = [
        f"{len(project.relations) - len(models)} source tables, {len(models)} models, {len(project.exposures)} reports",
        f"{sum(len(m.refs) for m in models)} column references, {sum(len(m.edges) for m in models)} lineage edges",
        f"{len(models) - len(opaque)} of {len(models)} models parsed, {unresolved} names bound to nothing",
    ]
    lines += [f"  could not parse {name}: {project.relations[name].error}" for name in opaque]
    return "\n".join(lines)


def _render(report: ImpactReport, graph: LineageGraph) -> str:
    change = report.change
    target = f"{change.relation}.{change.column}"
    out = [f"Rename {target} to {change.new_name}" if change.is_rename else f"Drop {target}", ""]

    def section(title: str, rows: list[str], count: int | None = None) -> None:
        if rows:
            out.extend([f"{title} ({len(rows) if count is None else count})", *("  " + row for row in rows), ""])

    for confidence, title in ((Confidence.CERTAIN, "MUST FIX"), (Confidence.POSSIBLE, "CHECK BY HAND")):
        sites = [s for s in report.must_fix if s.confidence is confidence]
        section(title, _site_rows(sites, graph), len(sites))
    carried = "the new name" if change.is_rename else "one column fewer"
    section("PASSES THROUGH", [f"{model}.{column}  (its star now emits {carried})" for model, column in report.pass_through])
    section("BLOCKED UNTIL FIXED", report.blocked)
    section("REPORTS AT RISK", report.exposures)
    if len(out) == 2:
        out.append("Nothing reads this column. Safe to change.")
    return "\n".join(out).rstrip()


def _site_rows(sites: list[FixSite], graph: LineageGraph) -> list[str]:
    rows = []
    for site in sites:
        where = f"{site.path or site.model}:{site.line}:{site.col}" if site.line else (site.path or site.model)
        rows.append(f"{where}  {site.reason}")
        before, after = preview(site, graph.project.relations[site.model].sql)
        rows.extend(f"    {sign} {line}" for sign, line in (("-", before), ("+", after)) if line is not None)
    return rows


def _render_check(result: CheckResult, head: LineageGraph) -> str:
    out = [f"{len(result.changes)} column change{'s' if len(result.changes) != 1 else ''} detected"]
    for change in result.changes:
        what = f"renamed to {change.new_name}" if change.is_rename else "dropped"
        out.append(f"  {change.relation}.{change.column} {what}")
    for confidence, title in ((Confidence.CERTAIN, "STILL BROKEN"), (Confidence.POSSIBLE, "CHECK BY HAND")):
        sites = [f for f in result.findings if f.confidence is confidence]
        if sites:
            out.extend(["", f"{title} ({len(sites)})", *("  " + row for row in _site_rows(sites, head))])
    if result.carried:
        out.extend(["", f"OUTPUT CHANGED WITHOUT AN EDIT ({len(result.carried)})"])
        out.extend(f"  {model}: {_moved(lost, gained)}" for model, lost, gained in result.carried)
    if not result.findings:
        out.extend(["", "Nothing is left broken."])
    return "\n".join(out)


def _moved(lost: list[str], gained: list[str]) -> str:
    return "; ".join(f"{verb} {', '.join(columns)}" for verb, columns in (("lost", lost), ("gained", gained)) if columns)


if __name__ == "__main__":
    sys.exit(main())
