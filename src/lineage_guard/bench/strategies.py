"""The strategies under test. Each one maps a change to the models it predicts will stop building."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify

from ..graph import LineageGraph, parents_first
from ..impact import analyze
from ..model import Change, Clause, Project, Ref
from ..resolver import Catalog, resolve

Strategy = Callable[[Change], set[str]]


def grep(graph: LineageGraph) -> Strategy:
    """Downstream models whose SQL contains the column name as a whole word."""
    sql = {m.name: m.sql.lower() for m in graph.project.models}

    def predict(change: Change) -> set[str]:
        word = re.compile(rf"\b{re.escape(change.column)}\b")
        return {m for m in graph.downstream_models({change.relation}) if word.search(sql[m])}

    return predict


def table_level(graph: LineageGraph) -> Strategy:
    """Every model downstream of the changed relation."""
    return lambda change: graph.downstream_models({change.relation})


def column_graph(graph: LineageGraph, count_possible: bool = False) -> Strategy:
    """Ours: models with a must-fix site."""

    def predict(change: Change) -> set[str]:
        report = analyze(graph, change)
        return set(report.broken) | (set(report.possibly_broken) if count_possible else set())

    return predict


def reresolve(graph: LineageGraph) -> Strategy:
    """What `check` relies on: make the change in the catalog, resolve the readers again, and
    report the models where a name stops binding. The refs and edges `impact` walks play no part."""
    project = graph.project
    order = [m for m in parents_first(project) if not m.opaque]

    def predict(change: Change) -> set[str]:
        catalog = Catalog(project.dialect)
        for relation in project.relations.values():
            catalog.add(relation.name, relation.columns)
        kept = [c for c in catalog.columns[change.relation] or [] if change.is_rename or c != change.column]
        catalog.add(change.relation, [change.new_name if c == change.column else c for c in kept])

        changed = {change.relation}
        broken: set[str] = set()
        for model in order:
            if changed.isdisjoint(model.parents):
                continue  # every parent looks as it did, so this model resolves as it did
            try:
                found = resolve(model.name, model.sql, catalog)
            except (SqlglotError, RecursionError):
                broken.add(model.name)  # readable before the change, not after; its readers see it as it was
                continue
            if len(found.unresolved) > len(model.unresolved):
                broken.add(model.name)
            if found.columns != model.columns:  # a star passed the change on
                catalog.add(model.name, found.columns)
                changed.add(model.name)
        return broken

    return predict


def ablated(graph: LineageGraph, keep_ref: Callable[[Ref], bool] = lambda ref: True, stars: bool = True) -> Strategy:
    """Ours with one piece switched off, to measure what that piece contributes."""
    cut = LineageGraph.__new__(LineageGraph)
    cut.__dict__.update(graph.__dict__)
    cut._refs = {key: [r for r in refs if keep_ref(r)] for key, refs in graph._refs.items()}
    if not stars:
        cut._stars = {}
    return column_graph(cut)


def select_refs_only(ref: Ref) -> bool:
    return ref.clause is Clause.SELECT


class SqlglotLineage:
    """sqlglot.lineage() used the way impact tools use it: trace each output column back to
    its sources, then flag every model with an output that reaches the changed column.

    With `full_catalog` it is told every model's columns, which is the most it could ask for.
    Without, it knows only the source tables, as it would out of the box.
    """

    def __init__(self, project: Project, full_catalog: bool) -> None:
        names = Catalog(project.dialect)
        schema: dict = {}
        for relation in project.relations.values():
            names.add(relation.name, relation.columns)
            if relation.columns is not None and (full_catalog or not relation.is_model):
                level = schema
                for part in relation.name.split(".")[:-1]:
                    level = level.setdefault(part, {})
                level[relation.name.split(".")[-1]] = dict.fromkeys(relation.columns, "text")

        self.readers: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
        for model in project.models:
            if model.opaque:
                continue
            columns = model.columns if full_catalog else self._selects(model.sql, schema, project.dialect)
            for column in columns or []:
                try:
                    root = lineage(column, model.sql, schema=schema, dialect=project.dialect)
                except Exception:  # noqa: BLE001 - whatever the library cannot trace, it does not predict
                    continue
                for node in root.walk():
                    if not node.downstream and isinstance(node.source, exp.Table):
                        if key := names.key_of(node.source):
                            self.readers[key, node.name.split(".")[-1].lower()].add((model.name, column))

    @staticmethod
    def _selects(sql: str, schema: dict, dialect: str) -> list[str]:
        try:
            tree = qualify(sqlglot.parse_one(sql, dialect=dialect), schema=schema, dialect=dialect,
                           validate_qualify_columns=False, quote_identifiers=False, identify=False)
        except Exception:  # noqa: BLE001
            return []
        return [name for name in tree.named_selects if name != "*"]

    def __call__(self, change: Change) -> set[str]:
        models: set[str] = set()
        seen = {(change.relation, change.column)}
        todo = list(seen)
        while todo:
            for model, column in self.readers.get(todo.pop(), ()):
                models.add(model)
                if (model, column) not in seen:
                    seen.add((model, column))
                    todo.append((model, column))
        return models

    def direct_readers(self, change: Change) -> set[str]:
        """A kinder reading of the same lineage: only models that read the changed column itself."""
        return {model for model, _ in self.readers.get((change.relation, change.column), ())}
