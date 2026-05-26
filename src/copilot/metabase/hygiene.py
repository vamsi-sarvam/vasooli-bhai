"""Periodic Metabase hygiene worker.

What it enforces:
  - Every card/dashboard registered as bot-created should live in the agent's
    "home" collection (Vasooli → 418, Rocket → TBD), OR be a registered
    `duplicated_from` artifact (intentional promotion) sitting elsewhere.
  - Anything that drifted (was moved out of home without going through
    `metabase_duplicate_dashboard`) is flagged.
  - Anything missing (deleted by a human out-of-band) is flagged.

What it does NOT do by default:
  - Move drifted artifacts back to home. That's risky — a human may have
    moved it on purpose. Set `HYGIENE_AUTO_RECLAIM=true` to opt-in;
    otherwise drift is only logged + recorded.

Design:
  - Single async task. Sleeps `HYGIENE_INTERVAL_SECONDS` between scans
    (default 1 hour).
  - First scan runs at startup (after a short grace period so the orchestrator
    can finish init).
  - Each scan emits one structured log entry per category so it's queryable
    in any log aggregator.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from copilot.logging_config import get_logger

if TYPE_CHECKING:
    from copilot.metabase.dashboards import DashboardManager

log = get_logger(__name__)


class HygieneJob:
    def __init__(
        self,
        dashboards: "DashboardManager",
        *,
        home_collection_id: int,
        interval_seconds: float = 3600.0,
        auto_reclaim: bool = False,
        startup_grace_seconds: float = 30.0,
    ) -> None:
        self._dashboards = dashboards
        self._home = home_collection_id
        self._interval = interval_seconds
        self._auto_reclaim = auto_reclaim
        self._grace = startup_grace_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="copilot-hygiene")
        log.info(
            "hygiene.started",
            home_collection_id=self._home,
            interval_seconds=self._interval,
            auto_reclaim=self._auto_reclaim,
        )

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        # Grace period so other subsystems finish their boot logs.
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=self._grace)
            return  # stop fired during grace
        except asyncio.TimeoutError:
            pass

        while not self._stop.is_set():
            try:
                await self.scan_once()
            except Exception as e:  # pragma: no cover — defensive
                log.exception("hygiene.scan.error", error=str(e))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)
            except asyncio.TimeoutError:
                pass

    async def scan_once(self) -> dict[str, list[dict]]:
        """One scan. Returns the audit result (same shape as audit_orphans).
        Drift items are logged; if `auto_reclaim` is on, the move is attempted.
        """
        result = await self._dashboards.audit_orphans(
            expected_collection_id=self._home
        )
        drift = result["drift"]
        missing = result["missing"]
        in_place = result["in_place"]

        log.info(
            "hygiene.scan.complete",
            home_collection_id=self._home,
            in_place=len(in_place),
            drift=len(drift),
            missing=len(missing),
        )

        for item in drift:
            log.warning(
                "hygiene.drift",
                kind=item["kind"],
                metabase_id=item["metabase_id"],
                expected_collection_id=item["expected_collection_id"],
                actual_collection_id=item["actual_collection_id"],
            )
            if self._auto_reclaim:
                try:
                    if item["kind"] == "card":
                        await self._dashboards.move_card(
                            card_id=int(item["metabase_id"]),
                            target_collection_id=self._home,
                        )
                    elif item["kind"] == "dashboard":
                        await self._dashboards.move_dashboard(
                            dashboard_id=int(item["metabase_id"]),
                            target_collection_id=self._home,
                        )
                    log.info(
                        "hygiene.reclaimed",
                        kind=item["kind"],
                        metabase_id=item["metabase_id"],
                    )
                except Exception as e:
                    log.warning(
                        "hygiene.reclaim_failed",
                        kind=item["kind"],
                        metabase_id=item["metabase_id"],
                        error=str(e),
                    )

        for item in missing:
            log.warning(
                "hygiene.missing",
                kind=item["kind"],
                metabase_id=item["metabase_id"],
            )

        return result
