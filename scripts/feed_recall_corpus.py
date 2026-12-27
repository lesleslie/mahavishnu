#!/usr/bin/env python3
"""Feed a raw recall benchmark corpus into Akosha or Session-Buddy."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from mahavishnu.benchmarks.recall.corpus import CorpusLoadError, load_corpus
from mahavishnu.benchmarks.recall.feeder import (
    CallTool,
    feed_akosha,
    feed_session_buddy,
)


def _resolve_url(target: str, override: str | None) -> str:
    if override:
        return override
    from mahavishnu.core.config import get_settings

    settings = get_settings()
    if target == "akosha":
        return str(settings.pools.akosha_url)
    return str(settings.pools.session_buddy_url)


async def _unused_call_tool(tool: str, arguments: dict[str, Any]) -> Any:
    raise RuntimeError(f"dry run invoked tool {tool}: {arguments}")


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    documents = load_corpus(Path(args.dataset))
    if args.dry_run:
        if args.target == "akosha":
            return await feed_akosha(
                documents,
                _unused_call_tool,
                dry_run=True,
                limit=args.limit,
            )
        return await feed_session_buddy(
            documents,
            _unused_call_tool,
            dry_run=True,
            limit=args.limit,
            project=args.project,
        )

    from mcp_common.clients.common_mcp_client import CommonMCPClient

    url = _resolve_url(args.target, args.url)
    client = CommonMCPClient(base_url=url, timeout=args.timeout)
    try:

        async def call_tool(tool: str, arguments: dict[str, Any]) -> Any:
            return await client.call_tool(tool, arguments, timeout=args.timeout)

        call: CallTool = call_tool
        if args.target == "akosha":
            return await feed_akosha(documents, call, dry_run=False, limit=args.limit)
        return await feed_session_buddy(
            documents,
            call,
            dry_run=False,
            limit=args.limit,
            project=args.project,
        )
    finally:
        aclose = getattr(client, "aclose", None)
        if callable(aclose):
            await aclose()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, help="raw dataset JSON/JSONL")
    parser.add_argument("--target", required=True, choices=("akosha", "session-buddy"))
    parser.add_argument("--url", default=None, help="MCP URL override")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--project", default="recall-benchmark")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        result = asyncio.run(_run(args))
    except CorpusLoadError as exc:
        print(f"error: {exc}")
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("failed", 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
