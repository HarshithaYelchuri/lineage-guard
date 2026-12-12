"""The pull request check: compare a base and a head copy of a project."""

import shutil
from pathlib import Path

import pytest

from lineage_guard.cli import main
from lineage_guard.diff import check, detect_changes
from lineage_guard.graph import build
from lineage_guard.loaders import load_sql_dir
from lineage_guard.model import Change

DEMO = Path(__file__).parent.parent / "demo" / "banking"


@pytest.fixture
def versions(tmp_path):
    base, head = tmp_path / "base", tmp_path / "head"
    shutil.copytree(DEMO, base)
    shutil.copytree(DEMO, head)
    return base, head


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


def run(base: Path, head: Path):
    return check(build(load_sql_dir(base)), build(load_sql_dir(head)))


def test_no_change_passes(versions):
    result = run(*versions)
    assert result.changes == [] and result.findings == [] and not result.failed


def test_source_rename_with_readers_left_behind_fails_with_the_edits(versions):
    base, head = versions
    edit(head / "sources.sql", "outstanding_amt ", "outstanding_amount ")  # in loans and in loans_archive
    result = run(base, head)

    assert result.changes == [Change(t, "outstanding_amt", "outstanding_amount") for t in ("loans", "loans_archive")]
    assert result.failed
    assert {f.model for f in result.findings} == {"stg_loans", "npa_classification"}
    by_model = {f.model: f for f in result.findings}
    assert by_model["stg_loans"].suggestion == "outstanding_amount"
    assert by_model["stg_loans"].line == 7
    assert by_model["npa_classification"].suggestion == "outstanding_amount AS outstanding_amt"
    assert "renamed to outstanding_amount" in by_model["stg_loans"].reason


def test_rename_with_every_reader_fixed_passes(versions):
    base, head = versions
    edit(head / "sources.sql", "outstanding_amt ", "outstanding_amount ")
    edit(head / "models" / "stg_loans.sql", "outstanding_amt as balance", "outstanding_amount as balance")
    edit(head / "models" / "npa_classification.sql", "    outstanding_amt,", "    outstanding_amount as outstanding_amt,")
    result = run(base, head)
    assert len(result.changes) == 2 and result.findings == [] and not result.failed


def test_model_column_renamed_and_reader_not_updated(versions):
    base, head = versions
    edit(head / "models" / "stg_loans.sql", "outstanding_amt as balance", "outstanding_amt as current_balance")
    result = run(base, head)
    assert result.changes == [Change("stg_loans", "balance", "current_balance")]
    assert [(f.model, f.line, f.suggestion) for f in result.findings] == [
        ("loan_exposure", 6, "current_balance AS balance"),  # l.balance, alone in the select list
        ("loan_exposure", 7, "current_balance"),
        ("loan_exposure", 8, "current_balance"),
    ]


def test_dropped_model_column_is_reported_without_a_suggestion(versions):
    base, head = versions
    edit(head / "models" / "collateral_cover.sql", "    sum(market_value) as cover_value,\n", "")
    result = run(base, head)
    assert result.changes == [Change("collateral_cover", "cover_value")]
    assert [(f.model, f.suggestion) for f in result.findings] == [("loan_exposure", None)]


def test_new_model_with_a_wrong_name_fails(versions):
    base, head = versions
    (head / "models" / "new_report.sql").write_text("select region, balanse from branch_exposure")
    result = run(base, head)
    assert result.changes == []
    assert [(f.model, f.line) for f in result.findings] == [("new_report", 1)]
    assert result.failed


def test_drop_that_misaligns_a_union_fails(versions):
    base, head = versions
    edit(head / "sources.sql", "    status           varchar   -- ACTIVE, CLOSED, WRITTEN_OFF\n", "")
    edit(head / "sources.sql", "    maturity_on      date,\n    status", "    maturity_on      date,\n    status")
    result = run(base, head)
    assert "set operation branches have 9 and 10 columns" in [f.reason for f in result.findings]


def test_renamed_using_column_fails_and_asks_for_an_on_join(versions):
    base, head = versions
    edit(head / "sources.sql", "    product_code  varchar,", "    product_id  varchar,")
    result = run(base, head)
    assert result.changes == [Change("products", "product_code", "product_id")]
    assert [(f.model, f.line, f.suggestion) for f in result.findings] == [("loan_exposure", 10, None)]
    assert result.findings[0].reason == "products.product_code was renamed to product_id; rewrite this USING join with ON"
    assert result.failed


def test_model_that_can_no_longer_be_read_is_flagged_for_a_look(versions):
    base, head = versions
    (head / "models" / "risk_summary.sql").write_text("select from where")
    result = run(base, head)
    assert [(f.model, f.confidence.name) for f in result.findings] == [("risk_summary", "POSSIBLE")]
    assert not result.failed


def test_removed_table_is_reported(versions):
    base, head = versions
    text = (head / "sources.sql").read_text()
    start = text.index("create table branches")
    end = text.index(");", start) + 2
    (head / "sources.sql").write_text(text[:start] + text[end:])
    result = run(base, head)
    assert {(f.model, f.reason) for f in result.findings} >= {("branch_exposure", "reads branches, which no longer exists")}


def test_trouble_that_was_already_there_is_not_blamed_on_the_change(versions):
    base, head = versions
    for side in (base, head):
        (side / "models" / "old_mess.sql").write_text("select nope from loans")
    assert run(base, head).findings == []


def test_cli_exit_code_and_annotations(versions, capsys):
    base, head = versions
    assert main(["check", str(base), str(head)]) == 0
    edit(head / "models" / "stg_loans.sql", "outstanding_amt as balance", "outstanding_amt as current_balance")
    assert main(["check", str(base), str(head), "--github"]) == 1
    out = capsys.readouterr().out
    assert "stg_loans.balance renamed to current_balance" in out
    assert "::error file=" in out and "models/loan_exposure.sql,line=" in out
