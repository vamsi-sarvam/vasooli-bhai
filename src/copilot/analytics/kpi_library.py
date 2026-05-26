"""KPI library — learned KPI definitions, aliases, product taxonomy.

Bootstrapped empty. Populated by:
  1. `metabase/discovery.py` — KPICandidate extraction from existing cards.
  2. The orchestrator via `memory_save_kpi` when the user defines / confirms one.

This module exposes lookup helpers used by the orchestrator and RCA engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class KPIDefinition:
    name: str
    definition: str
    aliases: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    metabase_source_cards: list[int] = field(default_factory=list)


@dataclass(slots=True)
class ProductMapping:
    canonical: str
    aliases: list[str]


@dataclass(slots=True)
class DispositionVocabulary:
    """Disposition codes and their semantics, scoped by product."""

    product: str
    code_to_meaning: dict[str, str] = field(default_factory=dict)


class KPILibrary:
    """In-process cache. Persistence belongs in `memory.store`."""

    def __init__(self) -> None:
        self._kpis: dict[str, KPIDefinition] = {}
        self._alias_to_kpi: dict[str, str] = {}
        self._products: dict[str, ProductMapping] = {}
        self._dispositions: dict[str, DispositionVocabulary] = {}

    # ── KPIs ──────────────────────────────────────────────────────────

    def upsert_kpi(self, defn: KPIDefinition) -> None:
        self._kpis[defn.name.lower()] = defn
        for alias in defn.aliases:
            self._alias_to_kpi[alias.lower()] = defn.name.lower()

    def lookup_kpi(self, name_or_alias: str) -> KPIDefinition | None:
        key = name_or_alias.lower()
        if key in self._kpis:
            return self._kpis[key]
        if key in self._alias_to_kpi:
            return self._kpis.get(self._alias_to_kpi[key])
        return None

    def all_kpis(self) -> list[KPIDefinition]:
        return list(self._kpis.values())

    # ── Products ──────────────────────────────────────────────────────

    def upsert_product(self, p: ProductMapping) -> None:
        self._products[p.canonical.lower()] = p

    def canonical_product(self, name: str) -> str | None:
        lo = name.lower()
        if lo in self._products:
            return self._products[lo].canonical
        for p in self._products.values():
            if any(lo == a.lower() for a in p.aliases):
                return p.canonical
        return None

    # ── Dispositions ──────────────────────────────────────────────────

    def upsert_dispositions(self, vocab: DispositionVocabulary) -> None:
        self._dispositions[vocab.product.lower()] = vocab

    def lookup_disposition(self, product: str, code: str) -> str | None:
        v = self._dispositions.get(product.lower())
        if not v:
            return None
        return v.code_to_meaning.get(code)
