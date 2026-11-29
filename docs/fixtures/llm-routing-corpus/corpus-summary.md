# Routing-decision corpus

Extracted from `/Users/les/.config/bifrost/logs.db` at 2026-11-29T14:54:50.295867+00:00.

- Window: the last 7 day(s), relative to extraction time.
- Requests in window: 42033
- Distinct routing decisions: 306
- Corpus: `routing-decisions.jsonl` (one object per distinct decision)
- Raw capture: `routing-decisions-full.jsonl.gz` (one object per request)

## Rule and tier

| Rule | Tier | Count |
|---|---|---|
| `route-anthropic-native` | COMPLEX | 30237 |
| `(no rule id)` | — | 4682 |
| `route-anthropic-native` | MEDIUM | 3180 |
| `route-complexity-simple` | SIMPLE | 2247 |
| `route-anthropic-native` | — | 1311 |
| `(no rule id)` | SIMPLE | 376 |

## Rule totals

| Rule | Count |
|---|---|
| `route-anthropic-native` | 34728 |
| `(no rule id)` | 5058 |
| `route-complexity-simple` | 2247 |

## Outcome

| Status | Count |
|---|---|
| success | 38348 |
| error | 3123 |
| cancelled | 562 |
