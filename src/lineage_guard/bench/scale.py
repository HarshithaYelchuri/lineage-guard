"""Latency on generated projects, to see how build time and what-if time grow with size."""

from __future__ import annotations

import random
import statistics
import time

from ..graph import build
from ..impact import analyze
from ..model import Change, Project, Relation

WIDTH = 50  # columns per relation


def generate(relations: int, seed: int = 7) -> Project:
    """A layered project where every relation has columns c0..c49.

    A third of the models pass their parent on with a star, the rest name columns explicitly
    or join two parents, so a change both travels and gets stopped, as in a real project.
    """
    rng = random.Random(seed)
    columns = [f"c{i}" for i in range(WIDTH)]
    project = Project()
    names: list[str] = []
    for i in range(relations):
        name = f"r{i}"
        if i < max(2, relations // 10):
            project.relations[name] = Relation(name, list(columns))
        else:
            recent = names[-40:]
            a, b = rng.choice(recent), rng.choice(recent)
            kind = rng.random()
            if kind < 0.33:
                sql = f"select * from {a} where c{rng.randrange(WIDTH)} is not null"
            elif kind < 0.75 or a == b:
                picks = [f"c{j}" if rng.random() < 0.8 else f"c{j} + c{rng.randrange(WIDTH)} as c{j}" for j in range(WIDTH)]
                sql = f"select {', '.join(picks)} from {a}"
            else:
                picks = [f"{rng.choice('ab')}.c{j}" for j in range(WIDTH)]
                sql = f"select {', '.join(picks)} from {a} a join {b} b on a.c0 = b.c0"
            project.relations[name] = Relation(name, sql=sql, parents=sorted({a, b} if "join" in sql else {a}))
        names.append(name)
    return project


def measure(relations: int, samples: int = 500) -> dict:
    project = generate(relations)
    started = time.perf_counter()
    graph = build(project)
    build_seconds = time.perf_counter() - started

    rng = random.Random(11)
    names = list(project.relations)
    timings = []
    for _ in range(samples):
        relation = rng.choice(names[: max(2, relations // 4)])  # early relations have the most downstream
        column = f"c{rng.randrange(WIDTH)}"
        change = Change(relation, column, None if rng.random() < 0.5 else column + "_new")
        started = time.perf_counter()
        analyze(graph, change)
        timings.append((time.perf_counter() - started) * 1000)
    cuts = statistics.quantiles(timings, n=100, method="inclusive")
    return {
        "columns": relations * WIDTH,
        "models": len(project.models),
        "refs": sum(len(m.refs) for m in project.models),
        "build_s": build_seconds,
        "p50_ms": cuts[49],
        "p95_ms": cuts[94],
        "p99_ms": cuts[98],
    }
