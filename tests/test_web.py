"""The explorer's API, on the banking demo."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lineage_guard.web import create_app

DEMO = Path(__file__).parent.parent / "demo" / "banking"


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(DEMO))


def test_project_lists_tables_models_and_reports(client):
    body = client.get("/api/project").json()
    kinds = [r["kind"] for r in body["relations"]]
    assert kinds.count("table") == 7 and kinds.count("model") == 15
    stg = next(r for r in body["relations"] if r["name"] == "stg_loans")
    assert stg["parents"] == ["loans"] and "balance" in stg["columns"]
    assert set(body["exposures"]) == {"Regulatory capital report", "NPA dashboard", "Large exposure return"}


def test_impact_of_a_rename_comes_with_the_lines_to_edit(client):
    body = client.get("/api/impact", params={"relation": "loans", "column": "status", "rename": "loan_status"}).json()
    assert body["broken"] == ["npa_classification", "stg_loans"]
    edits = {s["model"]: (s["before"], s["after"]) for s in body["must_fix"]}
    assert edits["stg_loans"] == ("status", "loan_status AS status")
    assert edits["npa_classification"] == ("where status <> 'CLOSED'", "where loan_status <> 'CLOSED'")
    assert ["loans_snapshot", "status"] in body["pass_through"]
    assert len(body["blocked"]) == 7 and len(body["exposures"]) == 3


def test_impact_of_a_drop_has_no_suggested_line(client):
    body = client.get("/api/impact", params={"relation": "loans", "column": "status"}).json()
    assert body["change"]["new_name"] is None
    assert all(s["before"] and s["after"] is None for s in body["must_fix"] if s["line"])


def test_unknown_column_is_a_404(client):
    assert client.get("/api/impact", params={"relation": "loans", "column": "nope"}).status_code == 404
    assert client.get("/api/impact", params={"relation": "nope", "column": "status"}).status_code == 404


def test_page_is_served(client):
    response = client.get("/")
    assert response.status_code == 200 and "LineageGuard" in response.text
