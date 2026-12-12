"""Read a project from disk into a Project. Nothing is resolved here."""

from __future__ import annotations

import json
import re
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.errors import SqlglotError

from .model import Project, Relation


def load_sql_dir(root: str | Path, dialect: str = "duckdb") -> Project:
    """A plain SQL project: sources.sql (CREATE TABLE), models/*.sql (one SELECT each), exposures.yml."""
    root = Path(root)
    project = Project(dialect=dialect)

    sources = root / "sources.sql"
    if sources.exists():
        for statement in sqlglot.parse(sources.read_text(encoding="utf-8"), dialect=dialect):
            if isinstance(statement, exp.Create) and isinstance(statement.this, exp.Schema):
                name = statement.this.this.name.lower()
                columns = [c.name.lower() for c in statement.this.expressions if isinstance(c, exp.ColumnDef)]
                project.relations[name] = Relation(name, columns)

    for path in sorted((root / "models").rglob("*.sql")):
        name = path.stem.lower()
        if name in project.relations:
            raise ValueError(f"two relations are named {name!r}")
        project.relations[name] = Relation(name, sql=path.read_text(encoding="utf-8"), path=path.relative_to(root).as_posix())

    for model in project.models:
        model.parents = _tables_named_in(model.sql, model.name, project, dialect)

    exposures = root / "exposures.yml"
    if exposures.exists():
        for entry in (yaml.safe_load(exposures.read_text(encoding="utf-8")) or {}).get("exposures", []):
            project.exposures[entry["name"]] = [d.lower() for d in entry.get("depends_on", [])]
    return project


def load_dbt(manifest: str | Path, built_db: str | Path, dialect: str = "duckdb", built_only: bool = True) -> Project:
    """A dbt project that has been built into a DuckDB file.

    Models come from the manifest's compiled SQL. Seeds, sources and anything else without SQL
    are plain tables, and their columns are read from the database. Line numbers in findings
    refer to the compiled SQL. `built_only=False` also takes models the database does not have
    yet, which is what a pull request adds.
    """
    import duckdb  # only this loader needs it

    nodes = json.loads(Path(manifest).read_text(encoding="utf-8"))
    nodes = {**nodes["nodes"], **nodes["sources"], **{k: v for k, v in nodes.get("exposures", {}).items()}}
    con = duckdb.connect(str(built_db), read_only=True)
    in_db: dict[str, list[str]] = {}
    for catalog, schema, table, column in con.execute(
        "select table_catalog, table_schema, table_name, column_name from information_schema.columns order by ordinal_position"
    ).fetchall():
        in_db.setdefault(f"{catalog}.{schema}.{table}".lower(), []).append(column.lower())
    con.close()

    def key(node: dict) -> str | None:
        name = node.get("relation_name")
        return name.replace('"', "").lower() if name else None

    def relations_behind(unique_id: str) -> list[str]:
        """A parent's relation, or its own parents when it has none (an ephemeral model is inlined as a CTE)."""
        node = nodes.get(unique_id)
        if node is None:
            return []
        if key(node):
            return [key(node)]
        return [k for parent in node["depends_on"]["nodes"] for k in relations_behind(parent)]

    project = Project(dialect=dialect)
    for unique_id, node in nodes.items():
        name = key(node)
        if node["resource_type"] == "exposure":
            project.exposures[node["name"]] = [k for d in node["depends_on"]["nodes"] for k in relations_behind(d)]
        elif name and node["resource_type"] in ("model", "seed", "snapshot", "source"):
            is_sql_model = node["resource_type"] == "model" and node.get("language", "sql") == "sql" and node.get("compiled_code")
            if is_sql_model and (name in in_db or not built_only):
                parents = [k for d in node["depends_on"]["nodes"] for k in relations_behind(d)]
                project.relations[name] = Relation(name, sql=node["compiled_code"], path=node["original_file_path"],
                                                   parents=list(dict.fromkeys(parents)))
            else:
                project.relations[name] = Relation(name, in_db.get(name))
    return project


def _tables_named_in(sql: str, model: str, project: Project, dialect: str) -> list[str]:
    """Parents, found before resolution so models can be resolved parents first."""
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect)
        names = {t.name.lower() for t in tree.find_all(exp.Table)} - {c.alias.lower() for c in tree.find_all(exp.CTE)}
    except SqlglotError:  # unparseable: fall back to whole-word search for known relation names
        text = sql.lower()
        names = {n for n in project.relations if re.search(rf"\b{re.escape(n)}\b", text)}
    return sorted(n for n in names if n in project.relations and n != model)
