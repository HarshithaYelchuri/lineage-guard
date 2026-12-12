"""Mutate every column, ask the judge what broke, and score each strategy against it."""

from __future__ import annotations

import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..graph import LineageGraph
from ..impact import analyze, apply_fixes
from ..model import Change
from .oracle import Judge
from .strategies import Strategy


@dataclass
class Tally:
    mutations: int = 0
    predicted: int = 0
    true: int = 0
    hits: int = 0
    exact: int = 0
    harmless: int = 0
    false_alarms: int = 0

    def add(self, predicted: set[str], truth: set[str]) -> None:
        self.mutations += 1
        self.predicted += len(predicted)
        self.true += len(truth)
        self.hits += len(predicted & truth)
        self.exact += predicted == truth
        if not truth:
            self.harmless += 1
            self.false_alarms += bool(predicted)

    @property
    def precision(self) -> float | None:
        return self.hits / self.predicted if self.predicted else None

    @property
    def recall(self) -> float | None:
        return self.hits / self.true if self.true else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p and r else (0.0 if self.true or self.predicted else None)

    @property
    def exact_match(self) -> float | None:
        return self.exact / self.mutations if self.mutations else None

    @property
    def false_alarm_rate(self) -> float | None:
        return self.false_alarms / self.harmless if self.harmless else None


@dataclass
class Results:
    project: str
    models: int
    unbuildable: int
    mutations: int
    breaking_mutations: int = 0
    breaks: Tally = field(default_factory=Tally)  # ours, repeated here for convenience
    rows: dict[str, Tally] = field(default_factory=dict)
    pass_through: Tally = field(default_factory=Tally)  # ours against "still builds, columns changed"
    renames_fixed: int = 0  # renames where applying every suggested edit made everything build
    renames_to_fix: int = 0  # renames whose must-fix sites all come with a suggested edit
    renames_by_hand: int = 0  # renames with a site we do not offer an edit for
    latency_ms: list[float] = field(default_factory=list)
    disagreements: list[dict] = field(default_factory=list)  # where ours and the judge differ

    def percentile(self, p: int) -> float:
        return statistics.quantiles(self.latency_ms, n=100, method="inclusive")[p - 1]

    def table(self) -> str:
        def pct(value: float | None) -> str:
            return "-" if value is None else f"{value:.3f}"

        lines = [
            f"### {self.project}",
            "",
            f"{self.models} models ({self.unbuildable} left out: DuckDB could not build them before any change), "
            f"{self.mutations} column changes, {self.breaking_mutations} of which break at least one model.",
            "",
            "| Strategy | Precision | Recall | F1 | Exact match | False alarms |",
            "|---|---|---|---|---|---|",
        ]
        for name, t in self.rows.items():
            lines.append(f"| {name} | {pct(t.precision)} | {pct(t.recall)} | {pct(t.f1)} | {pct(t.exact_match)} | {pct(t.false_alarm_rate)} |")
        t = self.pass_through
        lines += [
            "",
            f"Pass-through list against models that still build with changed columns: "
            f"precision {pct(t.precision)}, recall {pct(t.recall)}, F1 {pct(t.f1)}.",
            f"Fix list applied: {self.renames_fixed} of {self.renames_to_fix} renames build cleanly once every suggested edit is made "
            f"({self.renames_by_hand} more have a site that needs a hand edit).",
            f"What-if latency: p50 {self.percentile(50):.2f} ms, p95 {self.percentile(95):.2f} ms, p99 {self.percentile(99):.2f} ms.",
        ]
        return "\n".join(lines)


OURS = "Column graph (ours)"


def mutations(judge: Judge) -> list[Change]:
    """One drop and one rename for every column of every table the judge could build."""
    changes = []
    for relation, columns in judge.columns.items():
        for column in columns:
            if len(columns) > 1:  # DuckDB will not drop a table's only column
                changes.append(Change(relation, column))
            changes.append(Change(relation, column, f"{column}__renamed"))
    return changes


def run(name: str, graph: LineageGraph, judge: Judge, strategies: dict[str, Strategy],
        limit: int | None = None, progress: Callable[[int, int], None] | None = None) -> Results:
    changes = mutations(judge)[:limit]
    universe = set(judge.order)  # models the judge can score
    results = Results(name, len(judge.order), len(judge.unbuildable), len(changes))
    results.rows = {OURS: results.breaks, **{label: Tally() for label in strategies}}

    for done, change in enumerate(changes):
        if progress and done % 100 == 0:
            progress(done, len(changes))
        verdict = judge.verdict(change)
        results.breaking_mutations += bool(verdict.broken)

        started = time.perf_counter()
        report = analyze(graph, change)
        results.latency_ms.append((time.perf_counter() - started) * 1000)

        ours = set(report.broken) & universe
        results.breaks.add(ours, verdict.broken)
        results.pass_through.add({model for model, _ in report.pass_through} & universe, verdict.carried)
        if ours != verdict.broken:
            results.disagreements.append({
                "change": f"{'rename' if change.is_rename else 'drop'} {change.relation}.{change.column}",
                "missed": sorted(verdict.broken - ours),
                "false_alarm": sorted(ours - verdict.broken),
            })
        if change.is_rename and report.must_fix and not all(site.suggestion for site in report.must_fix):
            results.renames_by_hand += 1
        elif change.is_rename and report.must_fix:
            results.renames_to_fix += 1
            failing = judge.still_failing(change, apply_fixes(report, judge.sql))
            results.renames_fixed += not failing
            if failing:
                results.disagreements.append({"change": f"fix for rename {change.relation}.{change.column}", "still_failing": sorted(failing)})
        for label, strategy in strategies.items():
            results.rows[label].add(strategy(change) & universe, verdict.broken)
    return results
