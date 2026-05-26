"""HTTP routes: health + admin endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/admin/registry/orphans")
async def registry_orphans(request: Request) -> dict[str, Any]:
    registry = request.app.state.registry
    items = await registry.list_orphans()
    return {"count": len(items), "items": items}


@router.get("/admin/registry/all")
async def registry_all(request: Request, limit: int = 100) -> dict[str, Any]:
    registry = request.app.state.registry
    items = await registry.list_all(limit=limit)
    return {"count": len(items), "items": items}


@router.post("/admin/discovery/run")
async def discovery_run(request: Request) -> dict[str, Any]:
    metabase = request.app.state.metabase
    if metabase is None:
        raise HTTPException(status_code=503, detail="metabase client not configured")

    from copilot.metabase.discovery import Discovery

    settings = request.app.state.settings
    discovery = Discovery(metabase, settings.metabase)
    summary = await discovery.run()
    return summary


@router.get("/admin/hygiene/audit")
async def hygiene_audit(request: Request) -> dict[str, Any]:
    """Run a one-shot orphan scan against the agent's home collection.

    Returns three lists: `in_place`, `drift`, `missing`. Drift = an artifact
    the bot created that now lives in a non-home collection without going
    through a registered promotion. Missing = artifact deleted out-of-band.
    """
    dashboards = request.app.state.dashboards
    settings = request.app.state.settings
    if dashboards is None:
        raise HTTPException(status_code=503, detail="metabase / dashboards not configured")
    home = settings.metabase.default_collection_id
    if home is None:
        raise HTTPException(
            status_code=503,
            detail="METABASE_DEFAULT_COLLECTION_ID not set — can't audit without a home collection",
        )
    return await dashboards.audit_orphans(expected_collection_id=home)


@router.post("/admin/hygiene/scan")
async def hygiene_scan(request: Request) -> dict[str, Any]:
    """Trigger the periodic hygiene job to run one scan immediately.

    Same output as `/admin/hygiene/audit` but goes through the HygieneJob
    so drift items get the structured warning logs and (if enabled)
    `auto_reclaim` moves them back.
    """
    hygiene = request.app.state.hygiene
    if hygiene is None:
        raise HTTPException(status_code=503, detail="hygiene job not running")
    return await hygiene.scan_once()
