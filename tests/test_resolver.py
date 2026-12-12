"""One small SQL case per binding rule in docs/04-LLD.md section 3."""

import pytest
from sqlglot.errors import SqlglotError

from lineage_guard.model import Clause, Confidence, StarRole
from lineage_guard.resolver import Catalog, resolve


@pytest.fixture
def catalog() -> Catalog:
    c = Catalog()
    c.add("loans", ["id", "amount", "rate", "status", "cust_id"])
    c.add("old_loans", ["id", "amount", "rate", "status", "cust_id"])
    c.add("customers", ["id", "name"])
    return c


def refs(res):
    return {(r.relation, r.column, r.clause) for r in res.refs}


def edges(res):
    return {(e.relation, e.column, e.output, e.star) for e in res.edges}


def test_written_column_is_a_ref_and_an_edge(catalog):
    res = resolve("m", "select amount from loans", catalog)
    assert res.columns == ["amount"]
    assert refs(res) == {("loans", "amount", Clause.SELECT)}
    assert edges(res) == {("loans", "amount", "amount", StarRole.NONE)}
    assert res.refs[0].bare and (res.refs[0].line, res.refs[0].col) == (1, 8)


def test_expression_feeds_one_output_from_two_columns(catalog):
    res = resolve("m", "select amount * rate as interest from loans", catalog)
    assert refs(res) == {("loans", "amount", Clause.SELECT), ("loans", "rate", Clause.SELECT)}
    assert edges(res) == {
        ("loans", "amount", "interest", StarRole.NONE),
        ("loans", "rate", "interest", StarRole.NONE),
    }
    assert not any(r.bare for r in res.refs)


def test_where_and_join_columns_are_refs_without_edges(catalog):
    sql = "select l.id from loans l join customers c on l.cust_id = c.id where l.status = 'ACTIVE'"
    res = resolve("m", sql, catalog)
    assert refs(res) == {
        ("loans", "id", Clause.SELECT),
        ("loans", "cust_id", Clause.JOIN),
        ("customers", "id", Clause.JOIN),
        ("loans", "status", Clause.WHERE),
    }
    assert edges(res) == {("loans", "id", "id", StarRole.NONE)}


def test_star_writes_no_name_and_carries_every_column(catalog):
    res = resolve("m", "select * from customers", catalog)
    assert res.columns == ["id", "name"]
    assert res.refs == []
    assert edges(res) == {("customers", "id", "id", StarRole.PLAIN), ("customers", "name", "name", StarRole.PLAIN)}


def test_star_exclude_writes_the_excluded_name(catalog):
    res = resolve("m", "select * exclude (name) from customers", catalog)
    assert res.columns == ["id"]
    assert refs(res) == {("customers", "name", Clause.SELECT)}
    assert edges(res) == {("customers", "id", "id", StarRole.PLAIN)}


def test_inner_star_that_never_reaches_the_output_leaves_nothing(catalog):
    res = resolve("m", "select count(*) as n from (select * from loans) t", catalog)
    assert res.columns == ["n"]
    assert res.refs == [] and res.edges == []
    assert res.parents == ["loans"]


def test_name_binds_through_a_cte_star(catalog):
    res = resolve("m", "with x as (select * from loans) select amount from x", catalog)
    assert refs(res) == {("loans", "amount", Clause.SELECT)}
    assert edges(res) == {("loans", "amount", "amount", StarRole.NONE)}


def test_name_defined_inside_the_model_is_not_a_ref(catalog):
    sql = "with x as (select amount as amt from loans) select amt from x where amt > 0"
    res = resolve("m", sql, catalog)
    assert refs(res) == {("loans", "amount", Clause.SELECT)}
    assert edges(res) == {("loans", "amount", "amt", StarRole.NONE)}


def test_star_chain_through_ctes_stays_a_star_edge(catalog):
    sql = "with a as (select * from customers), b as (select * from a) select * from b"
    res = resolve("m", sql, catalog)
    assert res.refs == []
    assert ("customers", "name", "name", StarRole.PLAIN) in edges(res)


def test_star_next_to_written_names(catalog):
    sql = "select c.*, l.amount, l.amount > 100 as is_big from customers c join loans l on l.cust_id = c.id"
    res = resolve("m", sql, catalog)
    assert res.columns == ["id", "name", "amount", "is_big"]
    assert ("customers", "id", "id", StarRole.PLAIN) in edges(res)
    assert ("loans", "amount", "amount", StarRole.NONE) in edges(res)


def test_union_of_stars_keeps_branch_roles(catalog):
    res = resolve("m", "select * from loans union all select * from old_loans", catalog)
    assert ("loans", "amount", "amount", StarRole.UNION_FIRST) in edges(res)
    assert ("old_loans", "amount", "amount", StarRole.UNION_OTHER) in edges(res)
    assert ("loans", "amount", Clause.SET_OP) in refs(res)
    assert ("old_loans", "amount", Clause.SET_OP) in refs(res)


def test_name_read_from_a_union_binds_to_the_branch_that_names_it(catalog):
    sql = "with u as (select * from loans union all select * from old_loans) select amount from u"
    res = resolve("m", sql, catalog)
    assert ("loans", "amount", Clause.SELECT) in refs(res)
    assert ("old_loans", "amount", Clause.SELECT) not in refs(res)


def test_using_names_the_column_on_both_sides(catalog):
    res = resolve("m", "select name from loans join customers using (id)", catalog)
    assert ("loans", "id", Clause.USING) in refs(res)
    assert ("customers", "id", Clause.USING) in refs(res)


def test_group_by_position_and_alias_do_not_duplicate_refs(catalog):
    sql = "select status, sum(amount) as total from loans group by 1 order by total"
    res = resolve("m", sql, catalog)
    assert sorted((r.column, r.clause) for r in res.refs) == [("amount", Clause.SELECT), ("status", Clause.SELECT)]


def test_window_and_qualify_columns_are_refs(catalog):
    sql = "select id from loans qualify row_number() over (partition by cust_id order by amount) = 1"
    res = resolve("m", sql, catalog)
    assert ("loans", "cust_id", Clause.QUALIFY) in refs(res)
    assert ("loans", "amount", Clause.QUALIFY) in refs(res)


def test_correlated_subquery_reads_the_outer_table(catalog):
    sql = "select name from customers c where exists (select 1 from loans l where l.cust_id = c.id)"
    res = resolve("m", sql, catalog)
    assert ("customers", "id", Clause.WHERE) in refs(res)
    assert ("loans", "cust_id", Clause.WHERE) in refs(res)


def test_parent_with_unknown_columns_gives_possible_refs(catalog):
    catalog.add("mystery", None)
    res = resolve("m", "select amount from mystery where flag", catalog)
    assert {(r.column, r.confidence) for r in res.refs} == {("amount", Confidence.POSSIBLE), ("flag", Confidence.POSSIBLE)}
    assert res.columns == ["amount"]


def test_star_over_unknown_columns_leaves_the_model_columns_unknown(catalog):
    catalog.add("mystery", None)
    res = resolve("m", "select * from mystery", catalog)
    assert res.columns is None
    assert res.blind_stars == ["mystery"]


def test_ambiguous_name_with_unknown_schema_binds_to_each_candidate(catalog):
    catalog.add("a", None)
    catalog.add("b", None)
    res = resolve("m", "select flag from a join b on a.k = b.k", catalog)
    assert {(r.relation, r.confidence) for r in res.refs if r.column == "flag"} == {
        ("a", Confidence.POSSIBLE),
        ("b", Confidence.POSSIBLE),
    }


def test_name_that_binds_to_nothing_is_unresolved(catalog):
    res = resolve("m", "select l.no_such_column from loans l", catalog)
    assert [(p.name, p.line, p.col) for p in res.unresolved] == [("no_such_column", 1, 10)]
    assert res.refs == []


def test_relation_names_match_however_they_are_qualified():
    c = Catalog()
    c.add("bank.main.loans", ["id", "amount"])
    res = resolve("m", 'select amount from "bank"."main"."loans"', c)
    assert refs(res) == {("bank.main.loans", "amount", Clause.SELECT)}
    assert resolve("m", "select amount from main.loans", c).parents == ["bank.main.loans"]


def test_unparseable_sql_raises(catalog):
    with pytest.raises(SqlglotError):
        resolve("m", "select from where (", catalog)


def test_unknown_names_in_having_qualify_and_order_by_are_problems_unless_they_are_aliases():
    catalog = Catalog("duckdb")
    catalog.add("t", ["id", "amount"])

    fine = resolve("m", """
        select id, sum(amount) as total, row_number() over (order by id) as rn
        from t group by id having total > 5 qualify rn = 1 order by total
    """, catalog)
    assert fine.unresolved == []

    for clause in ("having max(gone) > 5", "qualify row_number() over (partition by gone order by id) = 1", "order by gone"):
        stale = resolve("m", f"select id from t group by id {clause}", catalog)
        assert [p.name for p in stale.unresolved] == ["gone"], clause

    catalog.add("limits", ["ceiling"])
    correlated = "select ceiling from limits where exists (select 1 from t group by id having max(amount) > ceiling)"
    assert resolve("m", correlated, catalog).unresolved == []


def test_names_listed_under_a_star_must_be_carried_by_it():
    catalog = Catalog("duckdb")
    catalog.add("a", ["id", "x"])
    catalog.add("b", ["id", "y"])

    fine = resolve("m", "select a.* exclude (x), b.* replace (y + 1 as y) from a join b on a.id = b.id", catalog)
    assert fine.unresolved == []
    assert {(r.relation, r.column) for r in fine.refs} >= {("a", "x"), ("b", "y")}

    stale = resolve("m", "select a.* exclude (y), b.* replace (1 as x) from a join b on a.id = b.id", catalog)
    assert [(p.name, p.reason) for p in stale.unresolved] == [
        ("y", "y is not a column of the star it is listed under"),
        ("x", "x is not a column of the star it is listed under"),
    ]


def test_set_operation_with_uneven_branches_is_a_problem(catalog):
    res = resolve("m", "select * from loans union all select * from customers", catalog)
    assert [p.reason for p in res.unresolved] == ["set operation branches have 5 and 2 columns"]
