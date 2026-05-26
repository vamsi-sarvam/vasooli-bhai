"""Tests for the Metabase scope guard."""

from __future__ import annotations

import pytest

from copilot.config import MetabaseSettings
from copilot.metabase.scope import OutOfScopeError, ScopeGuard


def _make(scope_collections: str = "", default: int | None = None, dbs: str = "") -> ScopeGuard:
    return ScopeGuard(
        MetabaseSettings(
            METABASE_BASE_URL="https://example.com",
            METABASE_API_KEY="k",
            METABASE_DEFAULT_COLLECTION_ID=default if default is not None else "",
            METABASE_SCOPE_WRITE_COLLECTIONS=scope_collections,
            METABASE_SCOPE_DATABASE_IDS=dbs,
        )
    )


def test_resolve_passes_through_allowlisted_collection():
    g = _make(scope_collections="214,193")
    assert g.resolve_write_collection(214) == 214
    assert g.resolve_write_collection(193) == 193


def test_resolve_rejects_out_of_scope():
    g = _make(scope_collections="214,193")
    with pytest.raises(OutOfScopeError):
        g.resolve_write_collection(999)


def test_resolve_uses_default_when_unset():
    g = _make(scope_collections="214,193", default=214)
    assert g.resolve_write_collection(None) == 214


def test_resolve_rejects_default_outside_allowlist():
    g = _make(scope_collections="193", default=999)
    with pytest.raises(OutOfScopeError):
        g.resolve_write_collection(None)


def test_resolve_rejects_when_both_unset():
    g = _make(scope_collections="214")
    with pytest.raises(OutOfScopeError):
        g.resolve_write_collection(None)


def test_empty_allowlist_allows_any_with_default():
    # No allowlist + default set → resolves to default
    g = _make(scope_collections="", default=42)
    assert g.resolve_write_collection(None) == 42
    # Explicit collection still allowed when no allowlist
    assert g.resolve_write_collection(7) == 7


def test_database_scope_allows_when_listed():
    g = _make(dbs="3,7")
    g.assert_queryable_database(3)
    g.assert_queryable_database(7)


def test_database_scope_rejects_when_not_listed():
    g = _make(dbs="3,7")
    with pytest.raises(OutOfScopeError):
        g.assert_queryable_database(99)


def test_database_scope_open_when_empty_list():
    g = _make(dbs="")
    g.assert_queryable_database(99)  # no allowlist → all allowed
