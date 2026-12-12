"""The judge must agree with answers worked out by hand, without help from the analyzer."""

from pathlib import Path

from lineage_guard.bench.oracle import Judge, open_sql_dir
from lineage_guard.graph import build
from lineage_guard.loaders import load_sql_dir
from lineage_guard.model import Change

MODELS = {
    "stg": "select id, amount as amt, status from loans",
    "snapshot": "select * from loans",
    "positive": "select * from loans where amount > 0",
    "report": "select id, amount from positive",
    "by_status": "select status, count(*) as n from snapshot group by status",
    "unioned": "select * from loans union all select * from snapshot",
}


def judge_of(tmp_path: Path) -> Judge:
    (tmp_path / "models").mkdir()
    (tmp_path / "sources.sql").write_text("create table loans (id int, amount decimal, status varchar);")
    for name, sql in MODELS.items():
        (tmp_path / "models" / f"{name}.sql").write_text(sql)
    project = load_sql_dir(tmp_path)
    build(project)
    return Judge(project, open_sql_dir(tmp_path))


def test_rename_breaks_the_models_that_write_the_name(tmp_path):
    verdict = judge_of(tmp_path).verdict(Change("loans", "amount", "amount_new"))
    # `positive` is healed first: its star then hands the new name to `report`, which breaks too.
    assert verdict.broken == {"stg", "positive", "report"}
    assert verdict.carried == {"snapshot", "positive", "unioned"}


def test_drop_breaks_readers_of_a_star_and_the_union(tmp_path):
    verdict = judge_of(tmp_path).verdict(Change("loans", "status"))
    assert verdict.broken == {"stg", "by_status"}
    assert verdict.carried == {"snapshot", "positive", "unioned"}


def test_each_verdict_starts_from_the_same_baseline(tmp_path):
    judge = judge_of(tmp_path)
    first = judge.verdict(Change("loans", "amount", "amount_new"))
    judge.verdict(Change("loans", "status"))
    assert judge.verdict(Change("loans", "amount", "amount_new")) == first
    assert judge.unbuildable == {}


def test_change_to_a_model_column(tmp_path):
    verdict = judge_of(tmp_path).verdict(Change("snapshot", "status", "state"))
    assert verdict.broken == {"by_status"}
    assert verdict.carried == set()
