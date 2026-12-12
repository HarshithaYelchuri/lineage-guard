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

    def follow(model: str, column: str, certainty: Confidence) -> None:
        report.pass_through.append((model, column))
        if (model, column) not in seen:
            seen.add((model, column))
            queue.append((model, column, certainty))

    while queue:
        relation, column, certainty = queue.pop()

        for ref in graph.refs_to(relation, column):
            if ref.clause is Clause.SET_OP and change.is_rename:
                continue  # branches line up by position, so a new name changes nothing here
            confidence = certainty if ref.confidence is Confidence.CERTAIN else Confidence.POSSIBLE
            report.must_fix.append(_site(ref, change, confidence, relations[ref.model].path))

        for edge in graph.star_edges_from(relation, column):
            if not change.is_rename and edge.star in _UNION:
                continue  # the model breaks at the star (reported above), so it carries nothing on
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

    report.must_fix.sort(key=lambda s: (s.model, s.line, s.col))
    report.pass_through = sorted(set(report.pass_through))
    broken = {site.model for site in report.must_fix}
    report.blocked = sorted(graph.downstream_models(broken) - broken)
    touched = {change.relation, *broken, *report.blocked, *(model for model, _ in report.pass_through)}
    report.exposures = graph.exposures_reading(touched)
    return report


def _site(ref: Ref, change: Change, confidence: Confidence, path: str | None) -> FixSite:
    if ref.clause is Clause.SET_OP:
        return FixSite(ref.model, path, ref.line, ref.col, ref.clause, confidence,
                       f"this star loses {ref.relation}.{ref.column}, so the UNION branches no longer line up",
                       start=ref.start, end=ref.end)
    suggestion = None
    if change.is_rename:
        suggestion = f"{change.new_name} AS {ref.column}" if ref.bare else change.new_name
    return FixSite(ref.model, path, ref.line, ref.col, ref.clause, confidence,
                   f"reads {ref.relation}.{ref.column} in {ref.clause}", suggestion, ref.start, ref.end)
