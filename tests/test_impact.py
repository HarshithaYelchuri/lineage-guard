"""Break propagation on small hand-built projects."""

from pathlib import Path

import pytest

from lineage_guard.graph import build
from lineage_guard.impact import analyze
from lineage_guard.loaders import load_sql_dir
from lineage_guard.model import Change, Clause, Confidence

SOURCES = """
create table loans (loan_id int, outstanding_amt decimal, status varchar, branch varchar);
create table old_loans (loan_id int, outstanding_amt decimal, status varchar, branch varchar);
"""


def graph_of(tmp_path: Path, models: dict[str, str], exposures: str = ""):
    (tmp_path / "models").mkdir()
    (tmp_path / "sources.sql").write_text(SOURCES)
    for name, sql in models.items():
        (tmp_path / "models" / f"{name}.sql").write_text(sql)
    if exposures:
        (tmp_path / "exposures.yml").write_text(exposures)
    return build(load_sql_dir(tmp_path))


RENAME = Change("loans", "outstanding_amt", "outstanding_amount")
DROP = Change("loans", "outstanding_amt")


def test_worked_example_from_the_design(tmp_path):
    graph = graph_of(
        tmp_path,
        {
            "loans_snapshot": "select * from loans",
            "stg_loans": "select loan_id,\n       outstanding_amt as balance\nfrom loans",
            "npa_classification": "select outstanding_amt from loans_snapshot",
            "loan_exposure": "select balance from stg_loans",
        },
        "exposures:\n  - name: Regulatory capital report\n    depends_on: [loan_exposure]\n",
    )
    report = analyze(graph, RENAME)

    assert [(s.model, s.line, s.suggestion) for s in report.must_fix] == [
        ("npa_classification", 1, "outstanding_amount AS outstanding_amt"),
        ("stg_loans", 2, "outstanding_amount"),
    ]
    assert report.must_fix[1].path == "models/stg_loans.sql"
    assert report.pass_through == [("loans_snapshot", "outstanding_amt")]
    assert report.blocked == ["loan_exposure"]
    assert report.exposures == ["Regulatory capital report"]


def test_model_that_only_filters_on_the_column_must_be_fixed(tmp_path):
    graph = graph_of(tmp_path, {"big_loans": "select loan_id from loans where outstanding_amt > 1000"})
    report = analyze(graph, RENAME)
    assert [(s.model, s.clause) for s in report.must_fix] == [("big_loans", Clause.WHERE)]


def test_model_that_does_not_touch_the_column_is_left_alone(tmp_path):
    graph = graph_of(tmp_path, {"by_branch": "select branch, count(*) as n from loans group by branch"})
    report = analyze(graph, RENAME)
    assert report.must_fix == [] and report.pass_through == [] and report.blocked == []


def test_change_travels_down_a_chain_of_stars(tmp_path):
    graph = graph_of(
        tmp_path,
        {"a": "select * from loans", "b": "select * from a", "c": "select outstanding_amt from b"},
    )
    report = analyze(graph, DROP)
    assert report.broken == ["c"]
    assert report.pass_through == [("a", "outstanding_amt"), ("b", "outstanding_amt")]
    assert report.must_fix[0].suggestion is None  # a drop has no mechanical fix


def test_star_with_a_written_name_is_fixed_and_still_carries(tmp_path):
    graph = graph_of(
        tmp_path,
        {
            "positive": "select * from loans where outstanding_amt > 0",
            "report": "select loan_id, outstanding_amt from positive",
        },
    )
    report = analyze(graph, RENAME)
    assert report.broken == ["positive", "report"]
    assert report.pass_through == [("positive", "outstanding_amt")]


def test_diamond_reports_each_site_once(tmp_path):
    graph = graph_of(
        tmp_path,
        {
            "left_side": "select * from loans",
            "right_side": "select * from loans",
            "joined": "select l.outstanding_amt from left_side l join right_side r on l.loan_id = r.loan_id",
        },
    )
    report = analyze(graph, RENAME)
    assert [(s.model, s.clause) for s in report.must_fix] == [("joined", Clause.SELECT)]


def test_rename_in_a_later_union_branch_changes_nothing(tmp_path):
    models = {"all_loans": "select * from old_loans union all select * from loans", "reader": "select outstanding_amt from all_loans"}
    report = analyze(graph_of(tmp_path, models), RENAME)
    assert report.must_fix == [] and report.pass_through == []


def test_rename_in_the_first_union_branch_renames_the_output(tmp_path):
    models = {"all_loans": "select * from loans union all select * from old_loans", "reader": "select outstanding_amt from all_loans"}
    report = analyze(graph_of(tmp_path, models), RENAME)
    assert report.broken == ["reader"]
    assert report.pass_through == [("all_loans", "outstanding_amt")]


def test_drop_under_a_union_star_breaks_the_union(tmp_path):
    models = {"all_loans": "select * from old_loans union all select * from loans", "reader": "select outstanding_amt from all_loans"}
    report = analyze(graph_of(tmp_path, models), DROP)
    assert [(s.model, s.clause) for s in report.must_fix] == [("all_loans", Clause.SET_OP)]
    assert report.blocked == ["reader"]


def test_unparseable_model_is_a_possible_finding_and_so_are_its_readers(tmp_path):
    graph = graph_of(
        tmp_path,
        {"weird": "select from loans where (", "after_weird": "select outstanding_amt from weird"},
    )
    assert graph.project.relations["weird"].opaque
    report = analyze(graph, RENAME)
    assert report.broken == []
    assert report.possibly_broken == ["after_weird", "weird"]
    assert all(s.confidence is Confidence.POSSIBLE for s in report.must_fix)


def test_exposure_that_reads_the_changed_table_directly_is_at_risk(tmp_path):
    graph = graph_of(tmp_path, {}, "exposures:\n  - name: Loan tape\n    depends_on: [loans]\n")
    assert analyze(graph, DROP).exposures == ["Loan tape"]


def test_unknown_column_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="no column"):
        analyze(graph_of(tmp_path, {}), Change("loans", "nope"))


def test_cycle_is_reported(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "a.sql").write_text("select * from b")
    (tmp_path / "models" / "b.sql").write_text("select * from a")
    with pytest.raises(ValueError, match="cycle"):
        build(load_sql_dir(tmp_path))


def test_union_survives_a_drop_when_every_branch_loses_the_column(tmp_path):
    graph = graph_of(
        tmp_path,
        {
            "snapshot": "select * from loans",
            "both": "select * from loans union all select * from snapshot",
            "reader": "select outstanding_amt from both",
        },
    )
    report = analyze(graph, DROP)
    assert report.broken == ["reader"]
    assert ("both", "outstanding_amt") in report.pass_through


def test_using_column_gets_no_mechanical_fix(tmp_path):
    graph = graph_of(tmp_path, {"both": "select l.status from loans l join old_loans o using (loan_id)"})
    site = analyze(graph, Change("loans", "loan_id", "id")).must_fix[0]
    assert site.clause is Clause.USING and site.suggestion is None
