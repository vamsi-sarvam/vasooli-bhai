"""Slack file uploader — thin wrapper that posts a binary blob as a thread reply.

The orchestrator's chart-attachment tool routes through this. We use the v2
upload API (`files_upload_v2`) because the v1 path is deprecated.
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from copilot.logging_config import get_logger

if TYPE_CHECKING:
    from slack_sdk.web.async_client import AsyncWebClient

log = get_logger(__name__)


class SlackUploader:
    def __init__(self, client: "AsyncWebClient | None") -> None:
        self._client = client

    @property
    def available(self) -> bool:
        return self._client is not None

    async def upload_image(
        self,
        *,
        channel: str,
        thread_ts: str | None,
        filename: str,
        title: str,
        content: bytes,
        initial_comment: str | None = None,
    ) -> dict[str, Any]:
        if self._client is None:
            raise RuntimeError("Slack client not configured")
        resp = await self._client.files_upload_v2(
            channel=channel,
            thread_ts=thread_ts or None,
            filename=filename,
            title=title,
            content=content,
            initial_comment=initial_comment,
        )
        log.info(
            "slack.upload.ok",
            channel=channel,
            thread_ts=thread_ts,
            filename=filename,
            bytes=len(content),
        )
        return dict(resp.data) if hasattr(resp, "data") else dict(resp)
