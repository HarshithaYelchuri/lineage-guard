"""Compare two versions of a project: what changed, and what the newer version leaves broken.

The findings come from resolving the head version directly, so each one is a name DuckDB would
reject. The base version is only used to say why: which rename or drop caused it, and what the
edit should be.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace

from .graph import LineageGraph, parents_first
from .impact import analyze
from .model import Change, Clause, Confidence, FixSite, Project


@dataclass
class CheckResult:
    changes: list[Change] = field(default_factory=list)
    findings: list[FixSite] = field(default_factory=list)
    # models nobody edited whose output changed anyway, because a star carried a change: (model, lost, gained)
    carried: list[tuple[str, list[str], list[str]]] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(f.confidence is Confidence.CERTAIN for f in self.findings)


def detect_changes(base: Project, head: Project) -> list[Change]:
    """Dropped and renamed columns in relations whose own definition changed.

    A model with identical SQL is skipped even if its columns moved because a star carried an
    upstream change: that is a consequence, not a change someone made.
    """
    changes: list[Change] = []
    renamed: dict[tuple[str, str], tuple[str, str]] = {}  # head column -> the base column it used to be

    tables = [r for r in base.relations.values() if not r.is_model]
    for before in (*tables, *parents_first(base)):  # parents first, so upstream renames are known
        name = before.name
        after = head.relations.get(name)
        if after is None or before.columns is None or after.columns is None:
            continue
        if before.is_model and after.is_model and before.sql == after.sql:
            continue
        added = [c for c in after.columns if c not in before.columns]
        for column in (c for c in before.columns if c not in after.columns):
            new_name = None
            if not before.is_model:  # a table: the column that now sits in its place
                at = before.columns.index(column)
                if at < len(after.columns) and after.columns[at] in added:
                    new_name = after.columns[at]
            else:  # a model: a new output fed by exactly the same upstream columns
                feeds = {(e.relation, e.column) for e in before.edges if e.output == column}
                for candidate in added:
                    now = {renamed.get((e.relation, e.column), (e.relation, e.column)) for e in after.edges if e.output == candidate}
                    if feeds and now == feeds:
                        new_name = candidate
                        break
            if new_name:
                added.remove(new_name)
                renamed[name, new_name] = (name, column)
            changes.append(Change(name, column, new_name))
    return changes


def check(base: LineageGraph, head: LineageGraph) -> CheckResult:
    result = CheckResult(detect_changes(base.project, head.project))
    relations = head.project.relations

    # what the base analysis expects each change to break
    cause: dict[tuple[str, str], Change] = {}  # (model, written name) -> the change behind it
    predicted: dict[str, list[FixSite]] = {}  # model -> sites, worded for this report
    by_hand: list[FixSite] = []
    for change in result.changes:
        for site in analyze(base, change).must_fix:
            if site.confidence is Confidence.POSSIBLE:
                by_hand.append(site)
            elif site.line:
                cause.setdefault((site.model, _written(base, site)), change)
                predicted.setdefault(site.model, []).append(replace(site, reason=_because(change, site.clause)))

    already = Counter((p.model, p.name, p.reason) for m in base.project.models for p in m.unresolved)
    for model in head.project.models:
        before = base.project.relations.get(model.name)
        if before and before.sql == model.sql and before.columns and model.columns:
            lost = [c for c in before.columns if c not in model.columns]
            gained = [c for c in model.columns if c not in before.columns]
            if lost or gained:
                result.carried.append((model.name, lost, gained))
        if model.error and not (before and before.error):  # readable before, not any more
            if before and before.sql == model.sql and model.name in predicted:
                result.findings.extend(predicted[model.name])
            else:
                result.findings.append(FixSite(model.name, model.path, 0, 0, Clause.OTHER, Confidence.POSSIBLE,
                                               f"can no longer be read ({model.error})"))
        for problem in model.unresolved:
            if already[problem.model, problem.name, problem.reason] > 0:
                already[problem.model, problem.name, problem.reason] -= 1  # it was broken before this change
                continue
            reason, suggestion = problem.reason, None
            if change := cause.get((model.name, problem.name)):
                reason = _because(change, problem.clause)
                if change.is_rename:
                    suggestion = f"{change.new_name} AS {problem.name}" if problem.bare else change.new_name
            result.findings.append(FixSite(model.name, model.path, problem.line, problem.col, problem.clause,
                                           Confidence.CERTAIN, reason, suggestion, problem.start, problem.end))
        for parent in model.parents:  # a declared table or model that is simply gone
            gone = relations[parent].columns is None and not relations[parent].is_model
            if gone and parent in base.project.relations and base.project.relations[parent].columns is not None:
                result.findings.append(FixSite(model.name, model.path, 0, 0, Clause.OTHER, Confidence.CERTAIN,
                                               f"reads {parent}, which no longer exists"))

    for site in by_hand:  # behind SQL we could not read: worth a look, not a failure
        if site.model in relations:
            result.findings.append(site)
    result.findings.sort(key=lambda f: (f.confidence is Confidence.POSSIBLE, f.model, f.line, f.col))
    return result


def _because(change: Change, clause: Clause) -> str:
    what = f"renamed to {change.new_name}" if change.is_rename else "dropped"
    advice = "; rewrite this USING join with ON" if clause is Clause.USING and change.is_rename else ""
    return f"{change.relation}.{change.column} was {what}{advice}"


def _written(graph: LineageGraph, site: FixSite) -> str:
    return graph.project.relations[site.model].sql[site.start : site.end + 1].strip('"').lower()
