"""The explorer: a small API over one project, and the page that draws it."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from .graph import build
from .impact import analyze, preview
from .loaders import load_sql_dir
from .model import Change

PAGE = Path(__file__).with_name("explorer.html")


def create_app(project_dir: str | Path) -> FastAPI:
    graph = build(load_sql_dir(project_dir))
    relations = graph.project.relations
    app = FastAPI(title="LineageGuard", docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(PAGE)

    @app.get("/api/project")
    def project() -> dict:
        """Every table and model, with its columns and the relations it reads."""
        return {
            "relations": [
                {"name": r.name, "kind": "model" if r.is_model else "table", "columns": r.columns,
                 "parents": r.parents, "path": r.path}
                for r in relations.values()
            ],
            "exposures": graph.project.exposures,
        }

    @app.get("/api/impact")
    def impact(relation: str, column: str, rename: str | None = None) -> dict:
        """What breaks if the column is dropped, or renamed when `rename` is given."""
        relation, column = relation.lower(), column.lower()
        if relation not in relations or column not in (relations[relation].columns or []):
            raise HTTPException(404, f"{relation}.{column} is not a known column")
        report = analyze(graph, Change(relation, column, rename.lower() if rename else None))
        body = asdict(report) | {"broken": report.broken, "possibly_broken": report.possibly_broken}
        for site, row in zip(report.must_fix, body["must_fix"]):
            row["before"], row["after"] = preview(site, relations[site.model].sql)
        return body

    return app
