"""Break propagation: given a dropped or renamed column, which lines must change.

The developer is assumed to make the natural fix: edit each place the name is written and
leave everything else alone. A written name is therefore a must-fix site and stops the
change there, while a star silently hands the change to the model's readers.
"""

from __future__ import annotations

from .graph import LineageGraph
from .model import Change, Clause, Confidence, FixSite, ImpactReport, Ref, StarRole

_UNION = (StarRole.UNION_FIRST, StarRole.UNION_OTHER)


def analyze(graph: LineageGraph, change: Change) -> ImpactReport:
    relations = graph.project.relations
    target = relations.get(change.relation)
    if target is None:
        raise ValueError(f"unknown relation {change.relation!r}")
    if target.columns is not None and change.column not in target.columns:
        raise ValueError(f"{change.relation} has no column {change.column!r}")

    report = ImpactReport(change)
    queue = [(change.relation, change.column, Confidence.CERTAIN)]
    seen = {(change.relation, change.column)}

    unions: list[tuple[Ref, Confidence]] = []  # stars under a set operation that lose the column

    def follow(model: str, column: str, certainty: Confidence) -> None:
        report.pass_through.append((model, column))
        if (model, column) not in seen:
            seen.add((model, column))
            queue.append((model, column, certainty))

    while queue:
        while queue:
            relation, column, certainty = queue.pop()

            for ref in graph.refs_to(relation, column):
                confidence = certainty if ref.confidence is Confidence.CERTAIN else Confidence.POSSIBLE
                if ref.clause is not Clause.SET_OP:
                    report.must_fix.append(_site(ref, change, confidence, relations[ref.model].path))
                elif not change.is_rename:  # a new name changes nothing: branches line up by position
                    unions.append((ref, confidence))

            for edge in graph.star_edges_from(relation, column):
                if not change.is_rename and edge.star in _UNION:
                    continue  # settled below, once we know what the other branches lose
                if change.is_rename and edge.star is StarRole.UNION_OTHER:
                    continue  # the first branch names the output
                follow(edge.model, edge.output, certainty)

            for model in graph.blind_readers(relation):
                if (model, column) in seen:
                    continue
                if relations[model].opaque:  # assume it reads the column and hands it on
                    report.must_fix.append(
                        FixSite(model, relations[model].path, 0, 0, Clause.OTHER, Confidence.POSSIBLE,
                                f"could not be parsed and reads {relation}; check it for {column}")
                    )
                follow(model, column, Confidence.POSSIBLE)

        # A set operation survives a drop when every branch loses its column. It then has one column fewer.
        for ref, confidence in [u for u in unions if all(seen.intersection(branch) for branch in u[0].peers)]:
            unions.remove((ref, confidence))
            for edge in graph.star_edges_from(ref.relation, ref.column):
                if edge.model == ref.model and edge.star in _UNION:
                    follow(edge.model, edge.output, confidence)

    report.must_fix.extend(_site(ref, change, confidence, relations[ref.model].path) for ref, confidence in unions)

    report.must_fix.sort(key=lambda s: (s.model, s.line, s.col))
    report.pass_through = sorted(set(report.pass_through))
    broken = {site.model for site in report.must_fix}
    report.blocked = sorted(graph.downstream_models(broken) - broken)
    touched = {change.relation, *broken, *report.blocked, *(model for model, _ in report.pass_through)}
    report.exposures = graph.exposures_reading(touched)
    return report


def apply_fixes(report: ImpactReport, sql_of: dict[str, str]) -> dict[str, str]:
    """The SQL of each must-fix model with every suggested edit applied."""
    edited: dict[str, str] = {}
    for site in sorted(report.must_fix, key=lambda s: s.start, reverse=True):  # back to front keeps offsets valid
        if site.suggestion is not None:
            sql = edited.get(site.model, sql_of[site.model])
            edited[site.model] = sql[: site.start] + site.suggestion + sql[site.end + 1 :]
    return edited


def preview(site: FixSite, sql: str) -> tuple[str | None, str | None]:
    """The line a site points at, and the same line with the suggested edit made."""
    if not site.line:
        return None, None
    line = lambda text: text.splitlines()[site.line - 1].strip()  # noqa: E731
    return line(sql), line(sql[: site.start] + site.suggestion + sql[site.end + 1 :]) if site.suggestion else None


def _site(ref: Ref, change: Change, confidence: Confidence, path: str | None) -> FixSite:
    if ref.clause is Clause.SET_OP:
        return FixSite(ref.model, path, ref.line, ref.col, ref.clause, confidence,
                       f"this star loses {ref.relation}.{ref.column}, so the UNION branches no longer line up",
                       start=ref.start, end=ref.end)
    if ref.clause is Clause.USING:  # swapping the name would demand it on the other table too
        return FixSite(ref.model, path, ref.line, ref.col, ref.clause, confidence,
                       f"joins on {ref.relation}.{ref.column} with USING; rewrite the join with ON",
                       start=ref.start, end=ref.end)
    suggestion = None
    if change.is_rename:
        suggestion = f"{change.new_name} AS {ref.column}" if ref.bare else change.new_name
    return FixSite(ref.model, path, ref.line, ref.col, ref.clause, confidence,
                   f"reads {ref.relation}.{ref.column} in {ref.clause}", suggestion, ref.start, ref.end)
