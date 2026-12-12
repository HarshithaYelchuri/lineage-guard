"""Read a project from disk into a Project. Nothing is resolved here."""

from __future__ import annotations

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


def _tables_named_in(sql: str, model: str, project: Project, dialect: str) -> list[str]:
    """Parents, found before resolution so models can be resolved parents first."""
    try:
        tree = sqlglot.parse_one(sql, dialect=dialect)
        names = {t.name.lower() for t in tree.find_all(exp.Table)} - {c.alias.lower() for c in tree.find_all(exp.CTE)}
    except SqlglotError:  # unparseable: fall back to whole-word search for known relation names
        text = sql.lower()
        names = {n for n in project.relations if re.search(rf"\b{re.escape(n)}\b", text)}
    return sorted(n for n in names if n in project.relations and n != model)
