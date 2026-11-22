import pytest

from yoraito_core.sqlguard import (
    SqlNotAllowed,
    ensure_read_only,
    is_period_bound,
    is_select_only,
    is_single_statement,
    period_literals,
)


def test_single_statement():
    assert is_single_statement("select 1")
    assert is_single_statement("select 1;")
    assert not is_single_statement("select 1; select 2;")
    assert not is_single_statement("")


def test_select_only():
    assert is_select_only("select * from t")
    assert is_select_only("WITH x AS (select 1) select * from x")
    assert is_select_only("-- note\nselect 1")
    assert not is_select_only("insert into t values (1)")
    assert not is_select_only("select 1; drop table t")
    assert not is_select_only("attach 'x.duckdb' as x")


def test_ensure_read_only():
    assert ensure_read_only("select 1")
    with pytest.raises(SqlNotAllowed):
        ensure_read_only("delete from t")


def test_period():
    sql = "select * from gl where date between '2026-10-01' and '2026-10-31'"
    assert period_literals(sql) == ["2026-10-01", "2026-10-31"]
    assert is_period_bound(sql, "2026-10-01", "2026-10-31")
    assert not is_period_bound("select 1", "2026-10-01", "2026-10-31")


def test_optional_ast_parser():
    pytest.importorskip("sqlglot")
    from yoraito_core.sqlguard import ensure_read_only

    assert ensure_read_only("WITH x AS (SELECT 1) SELECT * FROM x", use_parser=True)
    with pytest.raises(SqlNotAllowed):
        ensure_read_only("SELECT 1; SELECT 2", use_parser=True)
    with pytest.raises(SqlNotAllowed):
        ensure_read_only("WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x", use_parser=True)
    with pytest.raises(SqlNotAllowed):
        ensure_read_only("DROP TABLE t", use_parser=True)
