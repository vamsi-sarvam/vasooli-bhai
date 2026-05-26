"""Metabase discovery + KPI extraction.

Given a Metabase instance, crawls referenced collections and dashboards,
pulls every card, and extracts:
- native SQL
- inferred dimensions / measures / filters (lightweight heuristic over SQL)
- product tags from collection / card names

Output is written to the KPI library so downstream tools can recognise
the organisation's vocabulary.

Designed to be re-run idempotently — every run upserts.
"""

from __future__ import annotations

import asyncio
import re
from typing import Iterable

from copilot.config import MetabaseSettings
from copilot.logging_config import get_logger
from copilot.metabase.client import MetabaseClient, MetabaseError
from copilot.metabase.models import Card, DiscoverySummary, KPICandidate

log = get_logger(__name__)


# Light heuristics. The real semantic learning will come from the KPI library
# once we have ground-truth examples from the org.

_DIMENSION_HINT = re.compile(
    r"\b(GROUP\s+BY|PARTITION\s+BY)\b\s+([^\n;]+)",
    re.IGNORECASE,
)
_MEASURE_HINT = re.compile(
    r"\b(COUNT|COUNTIF|SUM|AVG|MIN|MAX|MEDIAN|QUANTILE|UNIQ|UNIQ_EXACT)\s*\(",
    re.IGNORECASE,
)
_FILTER_HINT = re.compile(r"\bWHERE\b\s+([^\n;]+)", re.IGNORECASE)


class Discovery:
    def __init__(self, client: MetabaseClient, settings: MetabaseSettings) -> None:
        self._client = client
        self._settings = settings

    async def run(self) -> dict[str, object]:
        summary = DiscoverySummary()
        candidates: list[KPICandidate] = []

        collection_ids = self._settings.discovery_collection_ids()
        dashboard_ids = self._settings.discovery_dashboard_ids()

        # 1) Collections → cards
        for cid in collection_ids:
            try:
                items = await self._client.collection_items(cid)
                summary.collections_seen += 1
                card_ids = [it["id"] for it in items if it.get("model") == "card"]
                summary.cards_seen += len(card_ids)
                cards = await _gather_cards(self._client, card_ids)
                for card in cards:
                    cand = _card_to_candidate(card)
                    if cand:
                        candidates.append(cand)
                        summary.native_sql_cards += 1
            except MetabaseError as e:
                summary.errors.append(f"collection {cid}: {e}")
                log.warning("discovery.collection.error", collection_id=cid, error=str(e))

        # 2) Dashboards → dashcards → cards
        for did in dashboard_ids:
            try:
                dash = await self._client.get_dashboard(did)
                summary.dashboards_seen += 1
                card_ids = [dc.card_id for dc in dash.dashcards if dc.card_id is not None]
                summary.cards_seen += len(card_ids)
                cards = await _gather_cards(self._client, card_ids)
                for card in cards:
                    cand = _card_to_candidate(card)
                    if cand:
                        candidates.append(cand)
                        summary.native_sql_cards += 1
            except MetabaseError as e:
                summary.errors.append(f"dashboard {did}: {e}")
                log.warning("discovery.dashboard.error", dashboard_id=did, error=str(e))

        summary.kpi_candidates = len(candidates)
        log.info("discovery.complete", **summary.model_dump(exclude={"errors"}))

        return {
            "summary": summary.model_dump(),
            "kpi_candidates": [c.model_dump() for c in candidates],
        }


async def _gather_cards(client: MetabaseClient, card_ids: Iterable[int]) -> list[Card]:
    """Fetch cards concurrently, ignoring individual failures."""
    tasks = [client.get_card(cid) for cid in card_ids]
    out: list[Card] = []
    for result in await asyncio.gather(*tasks, return_exceptions=True):
        if isinstance(result, Exception):
            log.warning("discovery.card.error", error=str(result))
            continue
        out.append(result)
    return out


def _card_to_candidate(card: Card) -> KPICandidate | None:
    sql = card.native_sql
    if not sql:
        return None

    dims = _extract_dimensions(sql)
    measures = sorted({m.upper() for m in _MEASURE_HINT.findall(sql)})
    filters = [f.strip() for f in _FILTER_HINT.findall(sql)]

    return KPICandidate(
        name=card.name,
        source_card_id=card.id,
        source_card_name=card.name,
        database_id=card.database_id,
        sql=sql,
        inferred_dimensions=dims,
        inferred_measures=measures,
        inferred_filters=filters,
    )


def _extract_dimensions(sql: str) -> list[str]:
    out: list[str] = []
    for _, group in _DIMENSION_HINT.findall(sql):
        for piece in group.split(","):
            cleaned = piece.strip().split()[0]
            if cleaned and cleaned not in out:
                out.append(cleaned)
    return out
