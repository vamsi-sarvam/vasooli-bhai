"""Tests for the collections-domain KPI library seed + memory recall paths."""

from __future__ import annotations

import pytest

from copilot.analytics.kpi_library import KPILibrary
from copilot.analytics.seed import seed_collections, seed_library, seed_sales
from copilot.memory.store import InMemoryStore


def test_seed_loads_lenders():
    lib = KPILibrary()
    seed_library(lib)
    assert lib.canonical_product("IDFC") == "IDFC First Bank"
    assert lib.canonical_product("Axis") == "Axis Bank"
    assert lib.canonical_product("Chola") == "Cholamandalam"
    assert lib.canonical_product("MMFSL") == "Mahindra Finance"


def test_seed_loads_products():
    lib = KPILibrary()
    seed_library(lib)
    assert lib.canonical_product("PL") == "Personal Loan"
    assert lib.canonical_product("LAP") == "Loan Against Property"
    assert lib.canonical_product("HL") == "Home Loan"


def test_seed_loads_dispositions():
    lib = KPILibrary()
    seed_library(lib)
    assert "Promise" in (lib.lookup_disposition("default", "PTP") or "")
    assert "Refused" in (lib.lookup_disposition("default", "RTP") or "")
    assert lib.lookup_disposition("default", "UNKNOWN_XYZ") is None


def test_seed_loads_kpis():
    lib = KPILibrary()
    seed_library(lib)
    ptp = lib.lookup_kpi("PTP Rate")
    assert ptp is not None
    assert "collections" in ptp.tags
    # alias lookup
    assert lib.lookup_kpi("ptp rate") is not None
    assert lib.lookup_kpi("right party contact") is not None
    assert lib.lookup_kpi("connect rate") is not None


async def test_in_memory_store_with_collections_seed():
    store = InMemoryStore(seed_fn=seed_collections)
    recall = await store.recall_kpi("PTP Rate")
    assert recall is not None
    assert recall["kind"] == "kpi"
    assert recall["name"] == "PTP Rate"


async def test_recall_canonicalises_lender_aliases():
    store = InMemoryStore(seed_fn=seed_collections)
    recall = await store.recall_kpi("IDFC")
    assert recall is not None
    assert recall["kind"] == "product"
    assert recall["canonical"] == "IDFC First Bank"


async def test_recall_resolves_disposition_code():
    store = InMemoryStore(seed_fn=seed_collections)
    recall = await store.recall_kpi("BTP")
    assert recall is not None
    assert recall["kind"] == "disposition"
    assert "Broken Promise" in recall["meaning"]


async def test_recall_returns_none_for_unknown():
    store = InMemoryStore(seed_fn=seed_collections)
    assert await store.recall_kpi("totally_made_up_term_xyz") is None


async def test_no_seed_when_seed_fn_is_none():
    store = InMemoryStore(seed_fn=None)
    assert await store.recall_kpi("PTP Rate") is None


async def test_sales_seed_recognises_org_aliases():
    store = InMemoryStore(seed_fn=seed_sales)
    recall = await store.recall_kpi("indiamart.com")
    assert recall is not None
    assert recall["kind"] == "product"
    assert recall["canonical"] == "IndiaMART"


async def test_sales_seed_loads_meeting_set_kpi():
    store = InMemoryStore(seed_fn=seed_sales)
    recall = await store.recall_kpi("Meeting Set Rate")
    assert recall is not None
    assert recall["kind"] == "kpi"


async def test_seeds_are_isolated_per_agent():
    """Vasooli's seed knows lenders; Rocket's doesn't (and vice versa)."""
    vasooli = InMemoryStore(seed_fn=seed_collections)
    rocket = InMemoryStore(seed_fn=seed_sales)
    # Vasooli knows IDFC (collections lender)
    assert (await vasooli.recall_kpi("IDFC"))["canonical"] == "IDFC First Bank"
    # Rocket knows idfcsales.com (sales customer)
    assert (await rocket.recall_kpi("idfcsales.com"))["canonical"] == "IDFC Sales"
    # Rocket does NOT pre-load Mahindra Finance (it's collections)
    assert await rocket.recall_kpi("Mahindra Finance") is None
    # Vasooli does NOT pre-load IndiaMART (it's sales)
    assert await vasooli.recall_kpi("IndiaMART") is None
