#!/usr/bin/env python3
"""Replay the captured LLM routing corpus against the native gateway.

Usage:
    python scripts/replay_corpus.py \\
        --corpus docs/fixtures/llm-routing-corpus/wire-format \\
        --gateway http://127.0.0.1:8473

The comparison is owned by ``oneiric.gateway.replay`` so the shared
semantic rules live with the gateway that produces the responses.
"""

from __future__ import annotations

from oneiric.gateway.replay import (
    ReplayResult,
    compare_responses,
    load_exchanges,
    main,
    normalize_response,
    replay_corpus,
)

__all__ = [
    "ReplayResult",
    "compare_responses",
    "load_exchanges",
    "main",
    "normalize_response",
    "replay_corpus",
]

if __name__ == "__main__":
    raise SystemExit(main())
