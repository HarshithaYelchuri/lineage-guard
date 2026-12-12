"""The banking demo: it must build in DuckDB, and the CLI answer must match one worked out by hand."""

from pathlib import Path

import duckdb

from lineage_guard.cli import main
from lineage_guard.graph import _parents_first, build
from lineage_guard.loaders import load_sql_dir

DEMO = Path(__file__).parent.parent / "demo" / "banking"


def test_every_model_builds_in_duckdb_with_the_columns_we_predict():
    project = load_sql_dir(DEMO)
    build(project)
    con = duckdb.connect()
    con.execute((DEMO / "sources.sql").read_text())
    for model in _parents_first(project):
        con.execute(f"create table {model.name} as {model.sql}")
        actual = [row[0].lower() for row in con.execute(f"describe {model.name}").fetchall()]
        assert model.columns == actual, model.name
        assert not model.unresolved, model.name


def test_rename_outstanding_amt(capsys):
    assert main(["impact", str(DEMO), "loans.outstanding_amt", "--rename", "outstanding_amount"]) == 0
    assert capsys.readouterr().out.strip() == """
Rename loans.outstanding_amt to outstanding_amount

MUST FIX (2)
  models/npa_classification.sql:9:5  reads loans_snapshot.outstanding_amt in select
      - outstanding_amt,
      + outstanding_amount AS outstanding_amt,
  models/stg_loans.sql:7:5  reads loans.outstanding_amt in select
      - outstanding_amt as balance,
      + outstanding_amount as balance,

PASSES THROUGH (2)
  all_loans_history.outstanding_amt  (its star now emits the new name)
  loans_snapshot.outstanding_amt  (its star now emits the new name)

BLOCKED UNTIL FIXED (7)
  active_loans
  branch_exposure
  customer_exposure
  large_exposures
  loan_exposure
  provisions
  risk_summary

REPORTS AT RISK (3)
  Large exposure return
  NPA dashboard
  Regulatory capital report
""".strip()


def test_column_nobody_reads(capsys):
    assert main(["impact", str(DEMO), "customers.onboarded_on"]) == 0
    out = capsys.readouterr().out
    assert "MUST FIX (1)" in out and "models/stg_customers.sql:7:5" in out


def test_unknown_column_exits_with_an_error(capsys):
    assert main(["impact", str(DEMO), "loans.nope"]) == 2
    assert "no column" in capsys.readouterr().err
