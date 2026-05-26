"""One-off discovery CLI.

Usage:
    python -m scripts.discover_metabase                 # uses .env
    python -m scripts.discover_metabase --out out.json

Writes a JSON summary + KPI candidates so the team can inspect what was
extracted before the copilot incorporates it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from copilot.config import get_settings
from copilot.logging_config import configure_logging, get_logger
from copilot.metabase.client import MetabaseClient
from copilot.metabase.discovery import Discovery


log = get_logger(__name__)


async def _run(out_path: Path) -> int:
    settings = get_settings()
    configure_logging(settings.app.log_level, settings.app.log_json)

    if not settings.metabase.enabled:
        log.error("discover.missing_metabase_credentials")
        return 2

    client = MetabaseClient(settings.metabase)
    await client.start()
    try:
        result = await Discovery(client, settings.metabase).run()
    finally:
        await client.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, default=str))
    log.info("discover.written", path=str(out_path))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Crawl Metabase and extract KPI candidates")
    parser.add_argument("--out", type=Path, default=Path("./var/discovery.json"))
    args = parser.parse_args()
    return asyncio.run(_run(args.out))


if __name__ == "__main__":
    sys.exit(main())
