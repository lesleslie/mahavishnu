---
status: active
role: implementation
kind: followup
date: 2026-12-28
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
topic: otel-substrate-corrections-residual
title: "OTel substrate receiver — residual observation and R-6 wiring"
---

# OTel substrate receiver — residual observation and R-6 wiring

**Date:** 2026-12-28
**Origin:** `docs/decisions/2026-10-23-otel-substrate-spec-corrections.md` "Still to do"
**Status:** Open — two residual items. The spec amendments from the decision completed 2026-12-28.

## 1. Observe `bifrost-http` spans over a flush interval

`bifrost-http` is listening on `:8471`; whether its spans land in
`spans_substrate` is unconfirmed. The spec warns that a point-in-time `lsof`
census is not a valid producer census. After at least one exporter flush
interval, query `spans_substrate` for `service_name = 'bifrost-http'` (and
check `_dlq_rows` for rejected rows); record the result here. If no spans
land, check the producer's OTLP endpoint configuration and record the finding.

## 2. R-6 wiring — construct `FitnessAnalyzer` with `SpanQuery` and the declared pairs in the lifespan

The read-path spec (`docs/specs/2026-10-20-bodai-otel-substrate-read-path.md`
R-6) and the pair-inventory decision
(`docs/decisions/2026-10-21-fitness-analyzer-pair-inventory.md`) define the
work; PR-A3 removed the blocker. Current tree: `FitnessAnalyzer` is referenced
only from comments/docstrings in `mahavishnu/mcp/tools/otel_tools.py`, and
Akosha constructs `FitnessAnalyzer()` with no arguments in
`akosha/mcp/tools/__init__.py` (line 165). Construct it with `SpanQuery` plus
the declared pair inventory in the lifespan as those documents specify, then
verify the analyzer reads real spans, not only canary rows.

## How to attack these

- Item 1 is an observation: run the query after a flush window against the
  live substrate and record the result in this note.
- Item 2 is the code change; follow the R-6 task and the pair-inventory
  decision rather than re-deriving the list.
