---
status: active
role: canonical
kind: decision
date: 2026-12-11
last_reviewed: 2026-12-11
superseded_by:
blocks_on: []
topic: pax-harness
title: "No Oneiric-Pax bridge now; the gateway and MCP carry the reach"
related:
  - docs/decisions/2026-12-11-pax-main-harness-adoption.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
  - docs/plans/2026-12-11-pax-main-harness-and-review-economics.md
---

# No Oneiric-Pax bridge now; the gateway and MCP carry the reach

## Context

With Pax adopted as the main harness
(`docs/decisions/2026-12-11-pax-main-harness-adoption.md`), the question
is whether Oneiric's adapters should be exposed to Pax. **Phase A4 of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` asks
this question, and this record is its answer.** No other plan, spec or
decision in mahavishnu or oneiric proposes or rules on it. The research
that exists (2026-12-06, from the installed Pax source and a file:line
read of both repos) is the whole record, and its conclusion is that a
bridge is a **package**, not a wrapper, with eleven named hard parts.

## The three shapes

| Shape | What it is | Cost |
|---|---|---|
| **A. Aggregating plugin** | one process-scoped `Plugin[Settings]` that exposes Oneiric's registry to Pax | the full mismatch list below |
| **B. Per-adapter capabilities** | capability classes mounted by import path through `/plugins add` | same mismatches, per adapter, plus a mount step per adapter |
| **C. MCP tools** | Oneiric's adapters behind an MCP server | zero Pax coupling, but tool-level only: no model provider, and the live Oneiric MCP adapter registry returned 0 adapters |

## The mismatches that are the work

From the 2026-12-06 research, against pax 0.79.0 and oneiric 0.39.2:

01. Pax's `ModelProvider.resolve` is **synchronous** and runs in a worker
    thread before every run; Oneiric's `AdapterBridge.use` is **async**.
02. Oneiric's `LifecycleManager` never calls `init()`; adapters must work
    straight after construction.
03. Pax has `scope = 'process'` for process-wide resources, and `pax --web`
    runs several sessions per process; Oneiric caches an instance per
    category with no session concept.
04. Two settings systems, and secrets live in different places: Pax's
    `PluginLogin` keeps them in the keyring, never in plugin settings.
05. Oneiric refuses a string factory outside `ONEIRIC_FACTORY_ALLOWLIST`;
    a callable factory bypasses that check.
06. `builtin_adapter_metadata()` eagerly imports about twenty families
    (about 2.3 s), so a plugin must not enumerate it at load.
07. Pax has **no entry-point discovery** — a drop-in file, `/plugins add`,
    a Git clone, or a `.pax/settings.json` list — so Oneiric's five
    `oneiric.*` entry-point groups cannot map one-to-one onto plugins.
08. `get_status_segments` is called about ten times a second and must be
    cheap and synchronous.
09. Version pins: the harness pins its matching `pydantic-ai-slim`
    exactly.
10. Health and telemetry: Oneiric has OTel metrics and no SLI
    abstraction; mcp-common owns feed state.
11. LLM translation from Oneiric's chat/tool-use surface to Pydantic AI's
    `Model.request` / `request_stream`, or the cheaper route of
    configuring an OpenAI-compatible model from Oneiric settings.

## Decision

**No bridge is built now.** Oneiric's value reaches a Pax session through
two paths that already exist or are already planned:

1. **Models, through the native routing gateway.** The settled
   architecture is that the gateway is itself a Pydantic AI provider and
   Pydantic AI sits above Oneiric. A Pax session's model is the gateway,
   not an Oneiric adapter.
2. **Tools, through MCP.** The fleet's MCP servers are the tool surface a
   Pax session uses. That is shape C's reach without its cost, and it
   needs no Pax coupling.

The settled boundary stands: Oneiric takes no new dependency, and a
bridge would live outside Oneiric.

## Why not now

The eleven mismatches are real engineering, and nothing in the fleet's
current work needs them. A coding agent in Pax needs a model, tools,
files and memory; it does not need Oneiric's cache, queue, storage or
vector adapters, which the fleet's services use directly. Building shape
A or B before a concrete need exists spends the work twice: once to
build it, and again when the first real consumer reveals that the shape
is wrong.

Shape C's registry being empty is a fact about the live Oneiric MCP
adapter registry on 2026-12-06, not an argument for A or B: an empty
registry is a wiring task inside Oneiric, and it is not this decision's
work.

## Revisit trigger

Reopen this when any of these becomes true:

- a Pax session needs an Oneiric capability that is not a model and not
  an MCP tool, and that MCP cannot carry;
- the live Oneiric MCP adapter registry is populated and a consumer
  wants it from Pax;
- the native routing gateway is live and a second model path is needed
  that the gateway cannot serve.

## Consequences

- Oneiric's dependency footprint is unchanged.
- No `oneiric.*` entry-point group is mapped onto Pax plugins.
- The gateway's implementation plan
  (`docs/plans/2026-11-28-native-llm-routing-service-implementation.md`)
  becomes the load-bearing path for Pax's model access, and its Phase 4
  ("the library path and the harness workers") is where that lands.
