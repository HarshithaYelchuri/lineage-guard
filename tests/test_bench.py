"""The benchmark on the banking demo: our analysis must agree with DuckDB on every column change."""

from pathlib import Path

from lineage_guard.bench import strategies as s
from lineage_guard.bench.oracle import Judge, open_sql_dir
from lineage_guard.bench.runner import OURS, Tally, run
from lineage_guard.graph import build
from lineage_guard.loaders import load_sql_dir

DEMO = Path(__file__).parent.parent / "demo" / "banking"


def test_tally_arithmetic():
    tally = Tally()
    tally.add({"a", "b"}, {"a"})  # one hit, one false alarm
    tally.add(set(), {"c"})  # one miss
    tally.add({"d"}, set())  # harmless change, flagged anyway
    tally.add(set(), set())  # harmless change, left alone
    assert (tally.precision, tally.recall) == (1 / 3, 1 / 2)
    assert tally.f1 == 2 * (1 / 3) * (1 / 2) / (1 / 3 + 1 / 2)
    assert tally.exact_match == 1 / 4
    assert tally.false_alarm_rate == 1 / 2


def test_analysis_agrees_with_duckdb_on_every_column_of_the_demo():
    project = load_sql_dir(DEMO)
    graph = build(project)
    judge = Judge(load_sql_dir(DEMO), open_sql_dir(DEMO))
    results = run("demo", graph, judge, {"Table-level": s.table_level(graph), "Grep": s.grep(graph),
                                         "Re-resolve": s.reresolve(graph)})

    assert judge.unbuildable == {}
    assert results.disagreements == []
    assert results.rows[OURS].exact_match == 1.0
    assert results.rows["Re-resolve"].exact_match == 1.0  # the method behind `check` reaches the same verdicts
    assert results.pass_through.exact_match == 1.0
    assert results.renames_fixed == results.renames_to_fix > 50  # every fix list, applied, makes the project build
    # the baselines must be worse, or the demo is too easy to show anything
    assert results.rows["Table-level"].precision < 0.5
    assert results.rows["Grep"].precision < 1.0
