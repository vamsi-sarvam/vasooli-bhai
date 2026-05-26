"""Tests for the SQL safety guard."""

from __future__ import annotations

import pytest

from copilot.databases.safety import SqlGuard, UnsafeSqlError


def test_allows_simple_select(safety_default):
    g = SqlGuard(safety_default)
    out = g.validate("SELECT 1")
    assert "LIMIT 1000" in out


def test_keeps_existing_limit(safety_default):
    g = SqlGuard(safety_default)
    out = g.validate("SELECT id FROM t LIMIT 10")
    assert "LIMIT 10" in out
    assert "LIMIT 1000" not in out


def test_rejects_insert(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("INSERT INTO t VALUES (1)")


def test_rejects_update(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("UPDATE t SET x = 1 WHERE id = 2")


def test_rejects_delete(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("DELETE FROM t WHERE 1=1")


def test_rejects_drop(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("DROP TABLE t")


def test_rejects_truncate(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("TRUNCATE TABLE t")


def test_rejects_multiple_statements(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("SELECT 1; SELECT 2;")


def test_allows_with_cte(safety_default):
    g = SqlGuard(safety_default)
    out = g.validate("WITH x AS (SELECT 1) SELECT * FROM x")
    assert "LIMIT 1000" in out


def test_rejects_with_write_cte(safety_default):
    g = SqlGuard(safety_default)
    with pytest.raises(UnsafeSqlError):
        g.validate("WITH x AS (SELECT 1) DELETE FROM t WHERE id IN (SELECT 1)")
