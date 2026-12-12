"""The judge: apply a column change in DuckDB and let the database say which models break.

It never calls LineageGuard's analysis. It rebuilds each downstream model from its own SQL
on empty tables, so the only question DuckDB answers is "does this query still bind?".
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from ..graph import _parents_first
from ..model import Change, Project

_BASE = '"memory"."lg_base"'  # pristine copies of every table, to undo a change


def _q(key: str) -> str:
    return ".".join(f'"{part}"' for part in key.split("."))


def open_sql_dir(root: str | Path) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute((Path(root) / "sources.sql").read_text(encoding="utf-8"))
    return con


def open_dbt(project: Project, built_db: str | Path) -> duckdb.DuckDBPyConnection:
    """Recreate the dbt project's seeds and sources as empty tables, under the same catalog and schema names."""
    con = duckdb.connect()
    con.execute(f"attach '{Path(built_db).as_posix()}' as lg_built (read_only)")
    for relation in project.relations.values():
        catalog, schema, table = relation.name.split(".")
        if catalog not in {row[0] for row in con.execute("select database_name from duckdb_databases()").fetchall()}:
            con.execute(f"attach ':memory:' as \"{catalog}\"")
        con.execute(f'create schema if not exists "{catalog}"."{schema}"')
        if not relation.is_model and relation.columns is not None:
            con.execute(f'create table {_q(relation.name)} as select * from lg_built."{schema}"."{table}" limit 0')
    con.execute("detach lg_built")
    return con


@dataclass
class Verdict:
    broken: set[str]  # models DuckDB refused to rebuild
    carried: set[str]  # models that still build, or build once fixed, but whose output columns changed


class Judge:
    def __init__(self, project: Project, con: duckdb.DuckDBPyConnection) -> None:
        """`project` should be freshly loaded, not resolved, so that nothing here depends on the analysis."""
        self.con = con
        self.sql = {m.name: m.sql for m in project.models}
        self.parents = {m.name: list(m.parents) for m in project.models}
        self.order: list[str] = []  # models DuckDB can build before any change, parents first
        self.unbuildable: dict[str, str] = {}
        for model in _parents_first(project):
            try:
                con.execute(f"create or replace table {_q(model.name)} as {model.sql}")
                self.order.append(model.name)
            except duckdb.Error as error:
                self.unbuildable[model.name] = str(error).splitlines()[0]

        tables = [r.name for r in project.relations.values() if not r.is_model and r.columns is not None] + self.order
        con.execute('create schema if not exists "memory"."lg_base"')
        self.columns: dict[str, list[str]] = {}
        self.types: dict[tuple[str, str], str] = {}
        for name in tables:
            con.execute(f'create table {_BASE}."{name}" as select * from {_q(name)}')
            described = con.execute(f"describe {_q(name)}").fetchall()
            self.columns[name] = [row[0].lower() for row in described]
            self.types.update({(name, row[0].lower()): row[1] for row in described})

    def _columns(self, table: str) -> list[str]:
        return [row[0].lower() for row in self.con.execute(f"describe {table}").fetchall()]

    def _downstream(self, relation: str) -> list[str]:
        found: set[str] = {relation}
        for model in self.order:  # parents first, so one pass is enough
            if found.intersection(self.parents[model]):
                found.add(model)
        return [m for m in self.order if m in found and m != relation]

    def verdict(self, change: Change) -> Verdict:
        con, target, column = self.con, change.relation, change.column
        marker = change.new_name or f"{column}__lg_dropped"  # stands in for "the change" while healing a drop
        kind = self.types[target, column]
        if change.is_rename:
            con.execute(f'alter table {_q(target)} rename column "{column}" to "{change.new_name}"')
        else:
            con.execute(f'alter table {_q(target)} drop column "{column}"')

        changed = {target}  # relations whose table now shows the change
        broken: set[str] = set()
        carried: set[str] = set()
        rebuilt: list[str] = []
        for model in self._downstream(target):
            if not changed.intersection(self.parents[model]):
                continue  # every parent's table is as it was, so this model builds exactly as before
            rebuilt.append(model)
            try:
                con.execute(f"create or replace table {_q(model)} as {self.sql[model]}")
            except duckdb.Error:
                broken.add(model)
                if self._heal(model, column, marker, kind, changed, drop_marker=not change.is_rename):
                    changed.add(model)
                    carried.add(model)
                continue
            after = self._columns(_q(model))
            if after != self.columns[model]:
                carried.add(model)
                if column not in after:
                    changed.add(model)

        self._restore(target, *rebuilt)
        return Verdict(broken, carried)

    def _restore(self, *names: str) -> None:
        for name in names:
            self.con.execute(f'create or replace table {_q(name)} as select * from {_BASE}."{name}"')

    def still_failing(self, change: Change, edited_sql: dict[str, str]) -> set[str]:
        """Apply a rename, rebuild downstream models with the given edits, and return those that still fail.

        This checks a fix list end to end: if it is complete and each edit is right, nothing fails.
        """
        con = self.con
        con.execute(f'alter table {_q(change.relation)} rename column "{change.column}" to "{change.new_name}"')
        changed = {change.relation}
        failing: set[str] = set()
        rebuilt: list[str] = []
        for model in self._downstream(change.relation):
            if not changed.intersection(self.parents[model]):
                continue
            rebuilt.append(model)
            try:
                con.execute(f"create or replace table {_q(model)} as {edited_sql.get(model, self.sql[model])}")
            except duckdb.Error:
                failing.add(model)
                continue
            if self._columns(_q(model)) != self.columns[model]:
                changed.add(model)
        self._restore(change.relation, *rebuilt)
        return failing

    def _heal(self, model: str, column: str, marker: str, kind: str, changed: set[str], drop_marker: bool) -> bool:
        """What would this broken model's table look like once its written names are fixed?

        Rebuild it against parents that offer both the old column and the new one. If the new
        one shows up in the output, a star carried it, and the fixed model passes the change on.
        Otherwise the model keeps its old table.
        """
        con = self.con
        added: list[tuple[str, str]] = []
        for parent in self.parents[model]:
            if parent in changed:
                have = self._columns(_q(parent))
                for name in (column, marker):
                    if name not in have:
                        con.execute(f'alter table {_q(parent)} add column "{name}" {kind}')
                        added.append((parent, name))
        healed = _q(model + "__lg_heal")
        star_carried_it = False
        try:
            con.execute(f"create or replace table {healed} as {self.sql[model]}")
            if marker in self._columns(healed):
                con.execute(f'alter table {healed} drop column "{column}"')
                if drop_marker:
                    con.execute(f'alter table {healed} drop column "{marker}"')
                con.execute(f"create or replace table {_q(model)} as select * from {healed}")
                star_carried_it = True
        except duckdb.Error:
            pass
        con.execute(f"drop table if exists {healed}")
        for parent, name in added:
            con.execute(f'alter table {_q(parent)} drop column "{name}"')
        return star_carried_it
