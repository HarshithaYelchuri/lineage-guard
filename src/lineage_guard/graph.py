"""Resolve every model, parents first, and index the result for impact questions."""

from __future__ import annotations

from collections import defaultdict

from sqlglot.errors import SqlglotError

from .model import Edge, Project, Ref, Relation, StarRole
from .resolver import Catalog, resolve


def build(project: Project, share_model_columns: bool = True) -> LineageGraph:
    """Fill in each model's columns, refs and edges, then index them.

    `share_model_columns=False` hides each model's columns from its readers, so stars cannot be
    expanded across files. The benchmark uses it to measure what that expansion is worth.
    """
    catalog = Catalog(project.dialect)
    for relation in project.relations.values():
        if not relation.is_model:
            catalog.add(relation.name, relation.columns)

    for model in _parents_first(project):
        try:
            found = resolve(model.name, model.sql, catalog)
        except (SqlglotError, RecursionError) as error:
            # Keep the parents the loader found. Readers will treat this model as opaque.
            model.error = str(error).strip().splitlines()[0] if str(error).strip() else type(error).__name__
            catalog.add(model.name, None)
            continue
        model.columns, model.refs, model.edges = found.columns, found.refs, found.edges
        model.parents, model.blind_stars, model.unresolved = found.parents, found.blind_stars, found.unresolved
        catalog.add(model.name, found.columns if share_model_columns else None)

    for name, columns in catalog.columns.items():  # tables that models read but nobody declared
        project.relations.setdefault(name, Relation(name, columns))
    return LineageGraph(project)


def _parents_first(project: Project) -> list[Relation]:
    order: list[Relation] = []
    state: dict[str, int] = {}  # 1 = on the current path, 2 = done

    def visit(model: Relation, path: tuple[str, ...]) -> None:
        if state.get(model.name) == 2:
            return
        if state.get(model.name) == 1:
            raise ValueError("models form a cycle: " + " -> ".join((*path, model.name)))
        state[model.name] = 1
        for parent in model.parents:
            relation = project.relations.get(parent)
            if relation is not None and relation.is_model:
                visit(relation, (*path, model.name))
        state[model.name] = 2
        order.append(model)

    for model in project.models:
        visit(model, ())
    return order


class LineageGraph:
    def __init__(self, project: Project) -> None:
        self.project = project
        self._refs: dict[tuple[str, str], list[Ref]] = defaultdict(list)
        self._stars: dict[tuple[str, str], list[Edge]] = defaultdict(list)
        self._readers: dict[str, set[str]] = defaultdict(set)
        self._blind: dict[str, list[str]] = defaultdict(list)
        for model in project.models:
            for parent in model.parents:
                self._readers[parent].add(model.name)
            for ref in model.refs:
                self._refs[ref.relation, ref.column].append(ref)
            for edge in model.edges:
                if edge.star is not StarRole.NONE:
                    self._stars[edge.relation, edge.column].append(edge)
            for parent in model.parents if model.opaque else model.blind_stars:
                self._blind[parent].append(model.name)

    def refs_to(self, relation: str, column: str) -> list[Ref]:
        """Every place the column's name is written."""
        return self._refs.get((relation, column), [])

    def star_edges_from(self, relation: str, column: str) -> list[Edge]:
        """Models whose output carries the column because of a star."""
        return self._stars.get((relation, column), [])

    def blind_readers(self, relation: str) -> list[str]:
        """Models that read the relation in a way we cannot see into: unparsed, or through an unexpandable star."""
        return self._blind.get(relation, [])

    def downstream_models(self, relations: set[str]) -> set[str]:
        """Every model that reads any of the relations, directly or through other models."""
        found: set[str] = set()
        todo = list(relations)
        while todo:
            for reader in self._readers.get(todo.pop(), ()):
                if reader not in found:
                    found.add(reader)
                    todo.append(reader)
        return found

    def exposures_reading(self, relations: set[str]) -> list[str]:
        return sorted(name for name, reads in self.project.exposures.items() if relations.intersection(reads))
