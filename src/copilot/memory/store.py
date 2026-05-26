"""Memory store interface + in-process implementation.

Two scopes:
  - per-thread conversation history (Slack thread → message list)
  - learned semantics (KPI definitions / aliases / product mappings)

KPI knowledge is optionally persisted to a JSON file so runtime learnings
(org schemas, new dispositions, corrected KPI definitions) survive restarts.
Seed data is loaded first; persisted overrides are layered on top.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from copilot.analytics.kpi_library import KPIDefinition, KPILibrary
from copilot.logging_config import get_logger

_log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ThreadKey:
    channel: str
    thread_ts: str


class InMemoryStore:
    def __init__(
        self,
        *,
        seed_fn: Callable[[KPILibrary], None] | None = None,
        persist_path: Path | None = None,
    ) -> None:
        """Thread + KPI store.

        `seed_fn`: pre-populates the KPI library at startup.
        `persist_path`: if set, KPI knowledge is saved to this JSON file on
        every `save_kpi` call and loaded back on startup. Runtime learnings
        (org schemas, corrected definitions) therefore survive restarts.
        Persisted entries override seed entries with the same name.
        """
        self._persist_path = persist_path
        self._lock = asyncio.Lock()
        self._threads: dict[ThreadKey, Any] = {}
        self._kpi = KPILibrary()
        if seed_fn is not None:
            seed_fn(self._kpi)
        # Layer persisted overrides on top of seed — so runtime learnings win.
        if persist_path is not None and persist_path.exists():
            self._load_persisted(persist_path)

    # ── persistence helpers ──────────────────────────────────────────

    def _load_persisted(self, path: Path) -> None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for entry in data.get("kpis", []):
                self._kpi.upsert_kpi(
                    KPIDefinition(
                        name=entry["name"],
                        definition=entry["definition"],
                        aliases=entry.get("aliases", []),
                        tags=entry.get("tags", []),
                    )
                )
            _log.info("kpi_store.loaded", path=str(path), count=len(data.get("kpis", [])))
        except Exception as exc:
            _log.warning("kpi_store.load_failed", path=str(path), error=str(exc))

    def _save_persisted(self) -> None:
        if self._persist_path is None:
            return
        try:
            self._persist_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "kpis": [
                    {
                        "name": kpi.name,
                        "definition": kpi.definition,
                        "aliases": kpi.aliases,
                        "tags": kpi.tags,
                    }
                    for kpi in self._kpi.all_kpis()
                ]
            }
            self._persist_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
        except Exception as exc:
            _log.warning("kpi_store.save_failed", path=str(self._persist_path), error=str(exc))

    # ── conversation ─────────────────────────────────────────────────

    async def has_thread(self, key: ThreadKey) -> bool:
        async with self._lock:
            return key in self._threads

    async def get_snapshot(self, key: ThreadKey) -> Any:
        async with self._lock:
            return self._threads.get(key)

    async def set_snapshot(self, key: ThreadKey, snapshot: Any) -> None:
        async with self._lock:
            self._threads[key] = snapshot

    async def clear_thread(self, key: ThreadKey) -> None:
        async with self._lock:
            self._threads.pop(key, None)

    # ── KPI library ──────────────────────────────────────────────────

    async def save_kpi(
        self,
        *,
        name: str,
        definition: str,
        aliases: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> None:
        self._kpi.upsert_kpi(
            KPIDefinition(
                name=name,
                definition=definition,
                aliases=list(aliases or []),
                tags=list(tags or []),
            )
        )
        self._save_persisted()

    async def recall_kpi(self, name_or_alias: str) -> dict[str, Any] | None:
        # 1) Direct KPI lookup
        defn = self._kpi.lookup_kpi(name_or_alias)
        if defn:
            return {
                "kind": "kpi",
                "name": defn.name,
                "definition": defn.definition,
                "aliases": defn.aliases,
                "tags": defn.tags,
            }
        # 2) Try product/lender canonicalisation
        canonical = self._kpi.canonical_product(name_or_alias)
        if canonical:
            return {
                "kind": "product",
                "canonical": canonical,
                "input": name_or_alias,
            }
        # 3) Try disposition lookup using the default vocabulary
        meaning = self._kpi.lookup_disposition("default", name_or_alias.upper())
        if meaning:
            return {
                "kind": "disposition",
                "code": name_or_alias.upper(),
                "meaning": meaning,
            }
        return None

    @property
    def kpi_library(self) -> KPILibrary:
        return self._kpi
