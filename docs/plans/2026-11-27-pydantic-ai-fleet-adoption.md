---
status: complete
role: superseded
kind: audit
date: 2026-11-27
last_reviewed: 2026-11-29
superseded_by: docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
blocks_on: []
topic: pydantic-ai-adoption
title: "Pydantic AI adoption across the fleet — the surfaces the routing plan does not cover"
related:
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/analysis/2026-11-27-native-llm-routing-evaluation.md
  - docs/specs/2026-11-27-native-llm-routing-service-design.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
  - docs/plans/2026-11-19-fleet-standardisation.md
  - docs/plans/2026-11-05-config-that-nobody-reads.md
---

# Pydantic AI adoption across the fleet

**Date:** 2026-11-27
**Status:** active. This is a research record: every surface carries a verdict
and the phases below are sequenced and ready, but **no phase is authorised for
implementation yet**. The operator's outstanding decisions are consolidated
in §6.3.
**Companion:** the routing surface is already resolved in
`docs/analysis/2026-11-27-native-llm-routing-evaluation.md` (§12, "Resolved
2026-11-27: Option D"). This document covers the surfaces that plan does not.

## 1. Outcome

A decision, per fleet surface, on whether Pydantic AI **replaces**, **wraps**,
or is **rejected** — with the settled decisions that already exist marked as
settled so this document cannot reopen them.

## 2. Goals

1. Record the per-surface verdict with evidence, so adoption decisions are not
   re-litigated per repo.
2. Identify the one surface where Pydantic AI is strictly ahead of a
   fleet-owned system, and scope it.
3. Correct the proposal set against decisions already taken.
4. Leave the harness question — Claude Code, Pax, or both — answerable.

## 3. Non-Goals

- **Not a routing decision.** Option D is resolved. See the companion plan.
- **Not an embeddings decision.** `docs/plans/2026-11-19-fleet-standardisation.md`
  §1 settles fleet width **1024** and model **`text-embedding-3-large`**, with
  **Oneiric** as the single client, under a `(model, dimensions, space_version)`
  contract with a frozen index space and a separately configurable ranker.
  Those are operator decisions marked "do not reopen". Pydantic AI's `Embedder`
  is **not** a candidate for that seat.
- **Not a memory-migration plan.** The verdict below is that no migration
  should happen.
- **Not a spec.** Implementation, if authorised, gets its own spec.

## 4. Current Findings

### 4.1 Mahavishnu already ships a Pydantic-AI adapter

`mahavishnu/adapters/ai/pydantic_ai_adapter.py` is a complete ~1,095-line
`OrchestratorAdapter`: `initialize`, `execute`, `get_health`, `create_agent`,
`execute_agent`, `chain_agents`, `_execute_with_fallback`, and MCP wiring via
`pydantic_ai.mcp.MCPToolset` over `StdioTransport`.

It is registered as an engine (`mahavishnu/engines/__init__.py:114`) and
dispatchable through `emit_pydanticai_node`
(`mahavishnu/engines/emit_node_dispatch.py:270`).

Two facts make this worth attention rather than a greenfield proposal:

- **The flag gates the wrong thing.** `IntegrationConfig.pydantic_ai_enabled`
  (`mahavishnu/core/config.py:2652`, default `False`) gates **only**
  `cli/demo_cli.py:1309`. Neither the adapter nor the emitter consults it. The
  capability is reachable in production while appearing disabled.
- **Coverage is 30.68%** — 235 of 339 statements unexercised.

The adapter calls `agent.run(prompt)` with **no** `message_history`, **no**
conversation, **no** session and **no** Logfire instrumentation
(`pydantic_ai_adapter.py:750`, `:1029`). Every Pydantic-AI run the fleet
performs today is stateless.

### 4.1.1 Version baseline and the maturity split that matters

As of 2026-11-27: `pydantic-ai` **2.76.0**, `pydantic-ai-slim` **2.76.0**,
`pydantic-ai-harness` **0.76.0**, `pydantic-graph` **2.76.0**,
`pydantic-evals` **2.76.0**. All require Python ≥ 3.11, so the fleet's 3.14
target is supported.

The maturity split matters more than the version numbers:

- **Core is post-1.0 and stable.** Pydantic AI V1 shipped in September 2025;
  the stable V2.0 shipped on 23 June 2026. Core is a dependency this fleet
  could reasonably take.
- **Harness and Pax are 0.x beta**, and the Harness policy permits API changes
  between minor releases. Pydantic's 25 November announcement said 1.0 was
  expected "in about a month"; the public milestone showed a week-of-Dec-7
  plan and Dec-14 latest. **This is a moving target, not a committed release
  date.** The harness pins `pydantic-ai-slim==2.76.0` **exactly**, so adopting
  it drags the core version with it. **Treat the harness as a moving dependency
  and pin exactly.**

The harness index lists **92 subpages** and PyPI carries **55 extras** — which
doubles as a useful map of what "the layer around the loop" is expected to
contain.

### 4.2 Corrections to a naive "what can Pydantic replace" slate

Three candidate absorptions do not survive contact with the repo:

| Naive proposal | Why it fails |
|---|---|
| Pydantic's `Embedder` becomes the fleet embedding client | The fleet standardisation plan settles Oneiric as the client, 1024 width, `text-embedding-3-large`. Pydantic would be a second client. **But** `Embedder` may legitimately replace the *provider fan-out inside* Oneiric's chain — see §4.9. |
| Pydantic's `SelectModel` replaces `TASK_PATTERNS` | Already resolved — the companion routing plan adopts `SelectModel` with `typesafe:jev-latest` as the classifier (Option D). |
| Pydantic's `Memory` becomes the fleet memory layer | §4.4 — a governance regression, not a simplification. |

Two further items are **already planned elsewhere** and must not be duplicated
as new work:

- `settings/embeddings.yaml` and the `embeddings:` block in
  `settings/mahavishnu.yaml` — `docs/plans/2026-11-05-config-that-nobody-reads.md`
  (status `active`) already records `settings/embeddings.yaml` as never opened
  by any code, with all 16 keys functionally dead.
- The `EMBEDDING` task category pointing at `MiniMax-M3` — covered by
  `docs/plans/.archive/2026-10-14-decision-adapter-category.md` (archived
  2026-11-29, superseded, never built).

### 4.3 The fleet's memory surface

**Pydantic AI's memory is thinner than it looks, and thinner than advertised.**

- `pydantic_ai.messages.MessageHistory` **does not exist** — not in the current
  release, and not in any published tag from v0.0.1 to v2.76.0. The only
  `MessageHistory`-named symbol in pydantic-ai 2.x is
  `MessageHistoryMutatedWarning`, a `Warning`. `message_history` is a plain
  `list[ModelMessage]` parameter.
- There is no `pydantic_ai.memory` module. Agent memory lives in the separate
  `pydantic-ai-harness` distribution.
- The session analogue is `Conversation` / `ConversationStore` /
  `conversation_id`, and **core ships only `InMemoryConversationStore`**. The
  docs tell you to implement `ConversationStore` on your own database.
- The Harness `Memory` capability is a **namespaced Markdown notebook**
  (`MEMORY.md` plus focused files), with four model tools, compare-and-swap
  idempotent writes, and a bounded excerpt auto-injected each run as an
  explicitly *untrusted, agent-written* snapshot that "may contain stale or
  false claims". The namespace is a tenant partition and is **not** an
  authorisation mechanism. Stores: in-memory, file, SQLite, Postgres,
  Pixeltable.
- Search is **literal**: "Semantic ranking is not built in."
  `ConversationSearch` is **BM25**.
- Durable execution **does not store the transcript**. It journals model
  requests and wrapped function-tool calls and replays them; `StepPersistence`
  or a `ConversationStore` must be added on top.

What Pydantic's memory does **not** have: tiers, promotion or demotion, a
review gate on writes, a knowledge graph, cross-agent/cross-project sharing,
deletion propagation, or durable provenance.

### 4.4 What the fleet has instead — corrected

The earlier framing of this comparison understated the Bodai Kit. It is a full
memory lifecycle, not a flat store, and the lowercase `bodai` meta-repo is
blind to the app it fronts.

**Bodai Kit** (proprietary; facts from published vendor documentation, the
meta-repo, ADR 020 and the live public MCP contract — no decompilation):

| Capability | Detail |
|---|---|
| Storage | Bundled **PostgreSQL 16 + pgvector**, **384-dim**, local ONNX via fastembed — on a dedicated instance (`127.0.0.1:5441`), distinct from the fleet's other Postgres |
| Retrieval | **RRF-fused hybrid** — FTS `ts_rank_cd` + vector cosine, k=60 — then agent-side similarity filtering with bounded bonuses for exact words, titles and named entities; **plus graph-BFS subgraph recall**; plus importance×decay boosting from `access_count` and `search_hit_count`; plus an explicit lexical-miss probe (`ranking missed these`) |
| Lifecycle | **Nightly dream cycle**, 36 stages in four chapters (tidying, settling, dreaming, checking) |
| Decay | **Per-category half-life** — sessions 5d, decisions 90d, preferences 365d |
| Promotion | `deepen` recall→archival→core; promotion to **core requires operator clearance** |
| Demotion | **Never deletion** — `forget` preserves the row, content and embedding; `weight: less`/`again` evicts from core without leaving the store |
| Graph | kNN edge promotion at cosine ≥ 0.55; dedup on write at 0.92 |
| Corrections | Receipt chain — discover → propose → staged selection → **explicit Apply confirmation** → digest, with undo and `request_key` idempotency. "No automatic apply." |
| Destructive ops | `dry_run=true` on **every** one, dream cycle included; plus a Tier-3 ingest exclusion gate |
| Sharing | Signed, scoped, **expiring** cross-Kit grants; disagreement preserved rather than resolved |
| Validity | Real windows (`at`/`until`/`true_until`/`current`/`ended`), with explicit gap reporting |

**Session-Buddy** (v0.39.1) holds session evidence in **DuckDB** (`vss` + HNSW),
768-dim, with tiers `working`/`short_term`/`long_term`, a 7-day demotion, tiered
`progressive_search` with early stopping, entity/relationship graph traversal
via DuckPGQ, causal chains with time-decayed evidence, provenance lineage, and
179 MCP tools.

**Akosha** holds searchable embeddings in pgvector hot (0–7d) / warm (7–90d)
and S3 cold (90d+).

Three physically separate stores. Per **ADR 020**, direct cross-repository
database access is explicitly rejected; components integrate over MCP/HTTP,
shared contracts, the event spine, or Oneiric adapters.

**Verdict — memory: `bodai-is-stronger`.** Pydantic's memory is not a
migration candidate for any part of the fleet. Standing it up as the fleet
layer would collapse a governed multi-owner design — with a reviewable
promotion lifecycle, per-category decay, operator-cleared core promotion, and
a correction receipt chain — into a single writer with unilateral writes and no
review. That is a governance regression dressed as a simplification.

**The one legitimate use** is a per-agent scratch notebook for Pydantic-hosted
runs, which the fleet's stateless adapter currently lacks entirely. That is a
small, additive capability — not a substrate.

### 4.5 Compaction — the one surface where Pydantic is strictly ahead

**Neither Kit nor Session-Buddy has context compaction.**

- `session_buddy_auto_compact` (`session_buddy/server_optimized.py:1130`)
  calls `_execute_auto_compact()` (`:1117`), whose body is a comment plus
  `return "✅ Context automatically optimized via intelligent memory management"`
  — no compaction, no summarisation, no database write.
- `pre_compact_sync` stores *metadata about* the compaction, not a summary.
- The real summariser exists but is unwired: `session_buddy/memory_optimizer.py`
  provides `ConversationSummarizer` with extractive, template-based and
  keyword-based strategies and `summarize_conversation` (`:316`), but its only
  outside reference is a `find_spec` probe with **no caller**.

Pydantic AI ships a specified, tested, provider-aware answer:

- `TieredCompaction` — escalates cleanup → trim → summarise until the context
  target is met; the recommended default.
- `SummarizingCompaction` — LLM summarisation, optionally on a cheaper model.
- Provider-native `AnthropicCompaction` and `OpenAICompaction`.
- `CompactionPart` as an explicit visibility boundary.
- `ConversationSearch` can retrieve turns that compaction dropped.

**This is the highest-confidence adoption in the whole assessment.** Every
other row in the comparison table, Pydantic loses. This one, it wins and the
fleet loses.

### 4.6 Code mode against the 178-tool MCP surface

`mahavishnu_get_tool_versions` advertises 178 tools. `discover_tools` already
exists as the always-registered meta-tool that lets a client find unloaded
tools, and `MAHAVISHNU_TOOL_PROFILE` gates 39 profile groups.

Pydantic AI's **Code Mode** replaces per-tool calls with a single `run_code`
tool: the model writes Python that calls your tools **as functions**, with
loops, conditionals and `asyncio.gather`. The model never sees the tools as
separate schemas — it sees typed Python signatures in the `run_code`
description.

Three consequences for this fleet:

1. **The 178-tool context problem is real and code mode addresses it.** One
   `run_code` schema plus function signatures, instead of 178 JSON schemas.
   Two mechanisms already bound it: Pydantic's **Tool Search** ("load tool
   definitions on demand instead of carrying hundreds in every prompt") and
   Mahavishnu's own `discover_tools`. Profile gating determines which tools are
   eligible to become functions, so **profile gating survives unchanged** and
   code mode layers on top.
2. **Observability survives.** Logfire records each underlying tool call as a
   separate trace span, so the `mcp-backend-wiring-discipline` requirement
   that every registered tool has a visible feed state is preserved under code
   mode rather than flattened into one opaque `run_code` call.
3. **Two code modes, different postures.** `CodeMode` runs in the **Monty**
   sandbox — a restricted Python subset with time and memory limits, safe in a
   webserver, filesystem and network reachable only through `mount`,
   `os_access` and tools. `IPythonCodeMode` gives full CPython with any
   installed package and **unrestricted** filesystem and network under the
   agent process's permissions — explicitly *not* a sandbox. IPython Code Mode
   is the answer to the "Python replacement for the Bash tool" question; Code
   Mode is the answer to "run untrusted agents".

`IPythonCodeMode` additionally persists state: create an `IPythonKernel` and
pass it in, and variables survive across runs; you own its lifecycle (async
context manager, or `shutdown()`).

### 4.6.1 The operational contract, and three findings that bite

The `run_code` tool takes `{code: str, restart?: bool}` and returns a
structured shape: the result alone, `{}`, `{'output': ...}`,
`{'output': ..., 'result': ...}`, or a list when images are displayed. Output
includes stdout, stderr and textual displays in encounter order, and is
**capped at 10 MiB per call** with the truncation amount reported.

Agent tools are injected into the kernel as **synchronous, keyword-only**
Python functions and execute **sequentially** — the kernel waits for each
result. Their signatures are listed in the `run_code` description.
Non-Python identifiers are adapted (`get-weather` → `get_weather()`), though
that conversion is documented only here. A selected tool that shadows a
builtin raises `UserError`.

Failure handling: an exception returns a **model retry** carrying the
traceback, consuming one of `max_retries` (default **3**); state produced
before the exception normally survives. `timeout` defaults to **60 s per
`run_code` call**, excluding time inside tool calls; on timeout the running
code receives `KeyboardInterrupt`, the model gets a retry, and state is
normally preserved. Code that ignores the interrupt for 5 s causes the
kernel to be **shut down**. A process crash (`os._exit()`) costs the kernel
and the next attempt restarts it. `restart: true` resets the namespace
deliberately. `max_tool_calls` defaults to **100** per `run_code`, and nested
calls also count against the run's `tool_calls_limit`.

Three findings that bear directly on this fleet:

1. **Python 3.14 has an upstream defect that can wedge the kernel.** CPython
   issue #148874: an interrupted print can hold the kernel's output stream.
   3.11–3.13 are unaffected; 3.15 fixes it; roughly **3% of interrupts in
   tight printing loops** trigger it on 3.14 — and it then kills the kernel
   and loses state. **This fleet targets Python 3.14.**
   `IPythonKernel` takes a `kernel_name`, so a pinned 3.13 interpreter is
   the mitigation; the default `python3` kernelspec is the risk.
2. **IPython Code Mode does not support durable execution.** A Temporal, DBOS
   or Prefect run fails with `UserError` *before* any code executes. Code Mode
   (Monty) does support it, with the REPL rebuilt by replaying recorded
   snippets. If a fleet agent must be resumable, that is the Monty path.
3. **The two modes differ in concurrency, not only in safety.** IPython's
   injected functions are synchronous and sequential; Monty's are **async and
   potentially concurrent** via `asyncio.gather`. A fleet whose tools are
   network-bound wants Monty's shape.

Two operational numbers worth internalising for any Pydantic-AI adoption:
retries multiply — the docs' own example is **18 wire requests per logical
call**, doubling with a fallback chain — and `cost_limit` is explicitly
**not** a billing guarantee. With a custom OpenAI-compatible endpoint, which
is exactly this fleet's MiniMax / llama.cpp shape, the cost is
`None` and the limit is **unenforceable**. *(2026-11-29: this sentence
listed "MiniMax / Bifrost / llama.cpp". The Bifrost gateway was retired on
2026-11-27; the fleet's OpenAI-compatible shape is MiniMax / llama.cpp, and
the native routing service that replaces the gateway is
OpenAI-compatible too.)*

### 4.7 Pax as a candidate primary harness

Pax is Pydantic AI's terminal coding agent, released 2026-11-25 in beta. It
replaces the `clai` chat CLI. `uvx pydantic-ai-pax`, or
`uv tool install --compile-bytecode pydantic-ai-pax`.

Facts that bear on the harness question:

- **`--agent` replaces Pax's default agent** with an imported Pydantic AI
  `AbstractAgent`. Pax keeps its terminal UI, session database and core
  commands, but loads **none of its plugins** in this mode. Code mode and
  speculative code mode are disabled; MCP, Coder, RepoContext, compaction,
  sandbox, skills and plugin-provided login/status features do not magically
  attach. The imported agent retains its model/tools/capabilities, but the
  default dependency value is `None`. This is not "Pax with a different named
  Markdown agent".
- **Stock Pax uses the Coder stack**; that is the path to test the whole
  harness. Custom `--agent` is a separate path for testing a fleet Pydantic
  agent inside Pax. The default Coder's code mode is Monty; adding full-CPython
  `IPythonCodeMode` requires a custom agent, and `--agent` disables stock
  plugins. A combined Coder + IPython agent therefore has to be composed
  deliberately, not assumed from a flag.
- **Code mode is on by default** in stock Pax. Completed statements execute
  eagerly; Ctrl+X Ctrl+S enables speculation for eligible read-only operations
  while the model is still generating. The `early starts` row counts hits,
  misses and wasted starts; its `saved ≥` value is a lower-bound overlap
  estimate, **not an end-to-end wall-clock benchmark**. Eager side effects are
  not transactional and cannot be undone automatically.
- **Subscription auth is first-class.** The docs' default model
  `openai-codex:gpt-6-astra` uses a ChatGPT subscription; `/login` also
  supports GitHub Copilot subscription sign-in. API-key providers are
  supported; `/model` switches mid-conversation and `/accounts` sets fallback
  order.
- **Claude Code/Codex pickup is import-and-copy, not shared state.** `/resume claude` and `/resume codex` parse local JSONL transcripts, translate
  recognized records into `ModelMessage`s, then save a Pax copy in SQLite.
  The importer follows the active message chain and needed tool results; it
  can omit unrecognized/transient blocks and abandoned branches. It does not
  rerun old tools. Once Pax continues the copy, it is authoritative and no
  longer refreshes from the source. This is useful continuity but **lossy
  translation**, not a shared live session.
- **Plugins are trusted Python code**, loadable from Git or the XDG plugin
  directory; drop-in Python executes at startup. Plugins can provide slash
  commands, status segments, lifecycle callbacks, tools/capabilities, model
  providers and logins. `/plugins` lists and toggles them.
- **Computer use already exists** in the inspected Pax source, behind a
  compatible sandbox/display and `/permissions full`; it is not merely a
  future item.
- **Default permission mode is `full`**: calls run without asking. Pax's
  default `LocalWorkspace` is host access, not isolation. `/permissions auto`
  asks on configured risky shell patterns; `/permissions read-only` asks before
  writes and commands. Neither imports Claude's `settings.json` allow/deny
  rules. Select a sandbox provider and an explicit permission mode before any
  pilot that executes tools.
- **Pax's `--worktree` uses `<repo>/.worktrees/NAME`**, not the fleet's
  canonical XDG worktree root, and may remove a clean worktree on exit. For a
  faithful pilot, create the XDG worktree externally and launch Pax in it;
  do not use Pax's `--worktree` until its lifecycle is reconciled.
- **Rewind is conversation-only.** It does not undo file changes; Git remains
  the recovery/checkpoint mechanism.

**Do not use the public SWE81 claim as the pilot's decision evidence.** The
Pydantic Coder README reports one run each on GPT-6.2 Sol at `max`: 53.2 with
three instruction snippets versus 51.0 without. The difference (2.2) is within
the stated single-run noise of about 5.6, and the repository does not define
the SWE81 dataset or scoring scale. Treat the benchmark as model/prompt-specific
and weak evidence, not a Pax-versus-Claude-Code result.

**Source snapshot:** PAX and Harness implementation details were checked
against `pydantic/pydantic-ai` commit
[`fc9eb310e03ff569708f9e8c64f04e6da7b8ef4c`](https://github.com/pydantic/pydantic-ai/commit/fc9eb310e03ff569708f9e8c64f04e6da7b8ef4c)
on 2026-11-27. Official docs: [Pax](https://pydantic.dev/docs/ai/pax/),
[Coder](https://pydantic.dev/docs/ai/harness/coder/),
[Skills](https://pydantic.dev/docs/ai/harness/skills/),
[SubAgents](https://pydantic.dev/docs/ai/harness/subagents/),
[RepoContext](https://pydantic.dev/docs/ai/harness/repo-context/),
[Permissions](https://pydantic.dev/docs/ai/harness/permissions/),
[Compaction](https://pydantic.dev/docs/ai/harness/compaction/),
[Computer Use](https://pydantic.dev/docs/ai/harness/computer-use/), and
[ACP](https://pydantic.dev/docs/ai/harness/acp/). No live PAX session,
model provider, sandbox, or computer-use run was exercised in that audit.

**Pax does not replace Claude Code by config conversion.** It has its own
hooks, Skills, SubAgents, permissions and plugins, and partially reads Claude
agent/skill files — but does not preserve Claude Code's configuration or
behavior by importing it. The fleet's command catalog, agent frontmatter,
`allowed-tools`, skill-signature checks, hook wiring and permission rules need
explicit compatibility work. Pax adds a second agnosticism axis — **agent- and
model-agnostic** — alongside the existing **harness-agnostic** stance. The two
are compatible, not competing.

### 4.7.1 Migration inventory: what ports, what does not

This fleet has **48 project agent definitions** in `.claude/agents/` with a
de facto frontmatter schema of `name`, `description`, `model`; **21 command
files** in `.claude/commands/`; **9 project skills** plus **49 user-level
skills**; **17 MCP servers** in `.mcp.json` (14 HTTP, 3 stdio); **178
Mahavishnu tools** behind profile-gated registration; and **52 plugin entries
(48 enabled, 4 disabled)** carrying their own agent/skill/command/hook estate.

**Ports readily:** MCP servers (redeclared outside `.mcp.json`); tool
capabilities as Pydantic tools/toolsets; Ed25519 skill signing (harness-
neutral — only the installer that writes into `~/.claude/skills/` needs
replacing); agent *intent*, converted into `Agent` definitions.

**Partially portable, not behavior-preserving by default:**

- **Markdown agents:** stock Pax Coder loads disk agent Markdown from
  configured agent folders; `--agent` is a different path that imports a
  Python Pydantic `Agent` and disables Pax plugins. The disk parser recognizes
  only `name`, `description`, `tools`/`allowed-tools`; it ignores `model` and
  `color`. More importantly, **46 of 48 Mahavishnu descriptions use YAML
  folded-block syntax `description: >-`, which the parser does not implement**;
  it reads the literal `>-`. The stock Coder also supplies no `tool_resolver`,
  so disk agents do not receive their declared tools. This is a blocker for
  unchanged agent-routing behavior, not a reason to rewrite every Markdown
  file as Python. The separate Mycelium cache contains another **120
  Claude-style agent files**; Pax does not scan Claude marketplace/cache
  manifests, so that root must be explicitly configured and mapped. Load only
  explicit agent directories: stale worktrees inside `.claude/` contain three
  more 48-agent copies, which a recursive discovery walk could turn into 144
  entries.
- **Skills:** Pax's Skills capability can load from `.agents/skills`,
  `.claude/skills`, `~/.agents/skills`, and `~/.claude/skills`; the body and
  basic name/description are portable. But `allowed-tools` is parsed and
  behaviorally ignored, and Pax does not call the fleet's `SkillsSigner`
  verifier. Preserve signature verification in an installer/preflight if it
  is a trust requirement.
- **Commands:** the 21 Claude Code command files do not auto-load as Pax
  commands. Pax plugins can add slash commands, but each requires an explicit
  Python command/plugin mapping; the 18 workflow Markdown files need an
  external caller or conversion into supported skills.
- **Harness policy/config:** Claude Code's 700+ permission allow entries,
  hook configuration, `CLAUDE_CODE_*` environment variables, status-line
  script, and plugin marketplace do not import as Pax configuration. Pax has
  equivalents for some needs, but they require explicit policy/plugin work.

**The migration seam already exists.**
`mahavishnu/bodai_hook_bridge.py:648` exposes
`handle(event_name, *, harness: str, payload) -> int` over **19 event types**
(SessionStart/End, UserPromptSubmit, PreToolUse, SubagentStop, Stop,
UserPromptExpansion, PostToolUseFailure, SessionDelete, MessageDisplay,
StopFailure, SubagentStart, Pre/PostCompact, PermissionRequest/Denied,
TodoCreated/Completed). It already accepts
`harness ∈ {claude, qwen, git, codex}` and publishes canonical events to the
Bodai bus. That is the seam to extend for Pax — not a port of every
Claude-specific hook.

**Resolved (2026-11-30): the agent bodies' `../../AGENTS.md#...` anchors all
resolve.** The root `AGENTS.md` exists and now carries the seven sections those
links named — Databases & Storage, Observability & Operations, DevOps &
Infrastructure, Backend & API, Testing & Quality, Security & Compliance and
Programming Languages — plus the eighteen sub-headings the compound
`#section#sub` form needs, since a browser reads everything after the first
`#` as a single fragment. All 23 agent files that carry an anchor reference
now resolve; the check reports **0 dangling fragment components** against 36
before the repair. Sections describing a technology this repository does not
use (Helm, Terraform, container images, a Rust tree, a gRPC server) say so
with the verification method rather than inventing content. The project's
"bare routing language" rule still lives only in Claude Code memory, with no
repo-level guard — a harness migration must promote it into checked-in policy
for it to survive.

**Two more things a pilot would trip over.** Three stale worktrees sit
*inside* `.claude/`, each carrying a full 48-agent copy, so any harness that
discovers agents by walking `.claude/agents/` would load **144 agents, not
48** — and `scripts/agent_metadata_audit.py` does not catch it. And
`mahavishnu/terminal/manager.py:59-94` injects the Bifrost base URL only for
`RouteKind.CLAUDE_ROUTE`, so a Pax harness needs its own branch and its own
model-id routing (currently pinned to MiniMax through
`ANTHROPIC_DEFAULT_*_MODEL`).

*(Updated 2026-11-28: the Bifrost gateway was retired on 2026-11-27, so that
per-route base-URL injection goes with it — a Pax harness no longer needs a
"branch" for the gateway, only its own model-id routing.)*

### 4.7.2 Empirical comparison: the two cloned MCP Python REPLs

Both candidates were cloned from GitHub and run locally, driven through a raw
JSON-RPC 2.0 stdio client.

| Behaviour | `hdresearch/mcp-python` v0.1.3 | `ConorForgie/ipython-mcp` v0.1.0 |
|---|---|---|
| State across calls | Yes | Yes |
| Bare expression result | Source-line `eval()` fallback | Correctly captured (`2 + 2` → `4`) |
| Assignment result | **Invisible** (`x = 42` → no output) | No output for assignment; next call inspects state |
| Side effect exactly once | **No** — `bump()` returned `2`; the actual list was `[1, 1]` | Yes, ordinary IPython cell execution |
| Exceptions | Traceback text, but no MCP `isError` bit | Proper MCP error with ANSI IPython traceback |
| Timeout | **None** — `sleep(8)` took 8.01 s | Working: 8 s sleep with `timeout_s=3` timed out in 3.38 s, returned partial stdout, and kernel state survived |
| Env selection | None — host `HOME`, cwd and uid visible | Per-session env selection, but default `env=None` is broken in a venv |
| Session lifecycle | `reset` only | `interrupt`, `reset`, `shutdown`, `list_sessions` all exposed and verified |
| Sandbox | None | None — full user privileges; kernel warns local TCP transport is unencrypted |
| MCP SDK resolution | `uv.lock` pins `mcp==1.1.2`; console-script launch works | `uv.lock` pins `mcp==2.3.0`, incompatible with its `FastMCP` import; overlay `mcp<2` (tested with 1.30.0) is required to start |

**`hdresearch/mcp-python` verdict: don't adopt.** The last-line `eval()`
executes side effects twice, assignments are invisible, there is no timeout,
and `list_variables` rejects an empty arguments object because `if not arguments` is true for `{}`. Its documented Claude Desktop command
`uv run mcp_python` also fails (`mcp_python` is not the installed console
script name); however **the actual `[project.scripts]` entry `mcp-python = mcp_python:main` works**. `src/mcp_python/__init__.py` defines a synchronous
`main()` wrapper that calls `asyncio.run(server.main())`. A live JSON-RPC
session through `uv run --project <dir> mcp-python` initialized correctly and
served all three tools. The earlier claim that the console-script entry point
was broken was an incorrect inference from an empty-stdin launch; a stdio
server given EOF exits, so that test proved nothing about the entry point.

An outbound HTTPS probe failed at TLS certificate validation in the
uv-managed interpreter, so this evaluation **does not establish whether
network egress succeeds**. The source provides no sandbox or network policy.

**`ConorForgie/ipython-mcp` verdict: best of the two, but not ready as-is.**
REPL behaviour is strong: state survives, bare expressions return values, a
3-second timeout returned partial output and preserved state, errors are
structured, and session reset/shutdown worked. Three deployment defects need
fixing before a fleet trial: pin `mcp<2`; resolve `sys.executable` without
following the venv symlink for the default environment; and use IPC or
CurveZMQ instead of the observed unencrypted local TCP kernel transport. It
must be started as a module (`python -m ipython_mcp.server`) because executing
the file path directly fails its relative imports. Sessions have no TTL or
maximum count.

**Decision implication for Pax:** IPython Code Mode remains strictly better
for a Pydantic agent because it injects the agent's own tools as Python
functions and returns structured values/images; these MCP servers know
nothing about the agent's toolset. `ipython-mcp` remains a real option if the
REPL must be callable from a non-Pydantic harness. That is now a harness-
strategy decision, not a Python execution feature-gap decision.

### 4.8 ACP

**ACP** is the **Agent Client Protocol** (Zed Industries + Google, Apache-2.0),
explicitly modelled on the LSP — the editor↔agent sibling to MCP. Stable
protocol version is **1**; v2 is in Preview. Official SDKs for Python,
TypeScript, Rust, Java and Kotlin.

Pydantic's support lives in `pydantic_ai_harness.experimental.acp`
(`pydantic-ai-harness[acp]`), exposing `run_acp_stdio`, `run_acp_stdio_sync`
and `PydanticAIACPAgent`, with MCP-server bridging into
`ACPSessionConfig.toolsets` and `session/request_permission` mapping for
`requires_approval` tools.

**Verdict — defer.** Importing it raises `HarnessExperimentalWarning`, and the
harness's own `AGENTS.md` records that the experimental tier is retired and
ACP is the sole remaining experimental capability — documented as possibly
being *removed*, not merely changed, without a deprecation period.

Two protocol notes that matter for fleet planning:

- **Claude Code is not native ACP.** It reaches ACP through Zed's
  `claude-agent-acp` adapter. Gemini CLI is the reference implementation. VS
  Code has no native support.
- **A2A was donated out of Pydantic AI.** `agent.to_a2a()` was removed in
  Pydantic AI 2; the replacement is the separate `fasta2a` package, donated to
  Datalayer. If protocol maturity is the deciding factor, **ACP is the
  stronger story** — first-party-if-experimental against a stable open
  protocol, versus A2A as an external third-party dependency.

### 4.9 What Pydantic AI cannot absorb

| Fleet surface | Why not |
|---|---|
| Oneiric layered config, structlog | Pydantic sits **above** Oneiric; it does not replace it |
| mcp-common health feed, auth, producer telemetry | Not Pydantic's business |
| Mahavishnu's `OrchestratorAdapter` / engine registry | Pydantic is a library, not an orchestrator; Pydantic has **no server mode** |
| Fleet orchestration events (WebSocket 8690, Oneiric EventBridge) | Pydantic's AG-UI stream is an *agent-run-event* surface, a different concern |
| Model-id aliasing and `/anthropic` passthrough | The Logfire gateway passes requests through in native format; aliasing is the fleet's to build |
| The self-hosted gateway process | Logfire gateway self-hosting is **Enterprise-plan only**; the SDK is MIT, the gateway is not |
| An MCP **server** | Pydantic ships an MCP client, not a server. FastMCP and `mcp-common` stay as they are |
| The embedding **vector-store half** and dimension migration | Pydantic has no vector store, no dimension check, no pooling or re-embed helper. The guide puts the re-embed obligation on the app |
| A distributed cross-repo orchestrator | Mahavishnu and Prefect territory, not `pydantic-graph` |
| A multi-agent "team" abstraction | Pydantic has no team primitive; the harness offers delegation, sub-agents, peers and a dynamic workflow, which is a different shape from `TeamMode` |

### 4.9.1 Four surfaces this research closed, which the routing plan did not cover

| Surface | Finding |
|---|---|
| **Durable execution** | **Nine engines** — three in core, four in the harness, two external. **Prefect and Temporal are in-tree**, which is a direct hit against Mahavishnu's Prefect adapter. A tenth durable-shaped integration (Render) explicitly does not checkpoint. The engine journals model requests and wrapped tool calls and replays them; it does **not** store the transcript, so `StepPersistence` or a `ConversationStore` still has to be added on top |
| **The model layer** | `OpenAICompatibleProvider` makes this fleet's MiniMax / llama.cpp shape a **first-class supported provider**, not a workaround. `model_settings` carries `first_event_timeout` and `request_timeout` *(2026-11-29: the shape listed "MiniMax / Bifrost / llama.cpp"; the Bifrost gateway was retired on 2026-11-27, and the native routing service that replaces it is OpenAI-compatible as well.)* |
| **Conversation state** | The `Conversation` / `ConversationStore` pair is a genuine gap-filler for Session-Buddy's conversation store — and it is a *different* surface from the memory verdict in §4.4, so it does not reopen that |
| **Observability** | OTel instrumentation is a **base dependency**, not an extra. The fleet's Akosha OTel ingestion and Logfire MCP already exist, so the tracing side is largely a wiring job |

### 4.9.2 The embedding verdict, narrowed

`pydantic_ai.embeddings.Embedder` is a small, honest abstraction: an
`EmbeddingModel` ABC with `embed` / `embed_query` / `embed_documents` and
`_sync` mirrors, per-provider `EmbeddingSettings` (a `TypedDict`), a
`merge_embedding_settings` precedence helper, free cost accounting via
`result.cost()`, and OTel instrumentation.

What it can replace: **provider fan-out code** — the switch over provider SDKs.

What it must not replace: **the vector store, the index lifecycle, the hybrid
search, the HNSW tuning, and above all the dimension contract.** There is no
pgvector, Qdrant, Milvus, LanceDB, FAISS or Chroma implementation anywhere in
the Pydantic AI repository. And `EmbeddingSettings.dimensions` is a purely
**request-side** knob: there is no dimension check, no pooling helper, no
re-embed helper and no re-index helper. The guide states the obligation
explicitly — *"matching dimensions alone do not make vectors compatible. If you
change the embedding configuration, re-embed the documents and update or
rebuild the index."*

That maps directly onto the fleet's `feedback-embedding-dimension-single-source`
rule, and **Pydantic AI conflicts with that rule if adopted naively**, because
it offers a place to change `dimensions` at the call site with no signal that
the index has gone stale.

**So the narrow, defensible shape** is: keep `settings/embeddings.yaml` as the
single source of truth; add a loader that turns it into an `Embedder` plus
`EmbeddingSettings`; replace the provider-specific SDK calls inside Oneiric's
chain; leave the pgvector adapter alone; and wrap `Embedder` in a
fleet-owned type that **owns the dimension and refuses to construct against a
mismatched store**. Net effect: provider fan-out code is deleted, `cost()`
and usage tokens and OTel spans are gained, and the dimension migration is
gained no help at all.

One alternative to weigh: `FileSearchTool` (`pydantic_ai.native_tools`)
delegates storage, chunking, embedding and context injection to the provider
(OpenAI Responses, Google Gemini API, Google Interactions, xAI). If a managed
store is acceptable, that removes the whole vector-store layer — and hands
you their pricing and their retrieval quality.

### 4.10 The extraction bottleneck — the number that reframes the whole question

Kit's **capture** surface is very broad: 11+ live coding tools (Claude Code,
Codex, Cursor, VS Code, Gemini CLI, Qwen Code, Ollama Code, CodeWhale,
Antigravity, OpenCode, and more), chat exports, live IMAP mail, documents
(PDF/DOCX/PPTX/XLSX/EPUB/RTF/HTML), calendars, Obsidian, and a
`POST /ingest/session` endpoint that accepts any transcript, structured event
or custom record.

And yet the ArtifactMemoryLink layer holds **1 linked file and 0 linked
transcripts out of 323,416 artifacts**.

**The bottleneck is not capture. It is extraction and linkage.** The corpus
arrives and never becomes memory.

This is the sharpest answer to "where would Pydantic AI help here": it has
nothing to say about turning an un-extracted corpus into memories. The
highest-leverage work on the Bodai side is a **Bodai extraction and link
pipeline**, not a framework swap — and that work is unchanged by anything in
this document.

Two consequences worth acting on separately:

- Kit ships an **MCP client** (`mcp>=1.2.0` in its runtime requirements, with
  an `mcp_connections` route). It is a live but unused option for pulling
  Session-Buddy and Akosha content in as artifacts — which would feed the
  extraction pipeline a corpus it does not already have.
- ADR 020's designed promotion path — evidence → Session-Buddy capture →
  Akosha indexing → outcome validation → **reviewed** promotion → Kit durable
  continuity — remains **proposed, not implemented**, and the live state
  reflects it: 0 connected business systems, 0 linked Kits, and the designed
  contract's review gate never fires. The federation is designed; the
  federation is not built.

### 4.11 Could Pydantic AI replace the Prefect and Agno engines?

Two questions, two answers, and one asymmetry that decides both.

**The asymmetry.** Every Pydantic AI durable engine is a *capability*, not an
orchestrator. It does not create the durable container — the application
writes it. Prefect: *"call `agent.run()` inside your own `@flow`."* Temporal:
*"the application defines the workflow, starts it through a Temporal client,
and runs it on a worker."* DBOS: *"you must call `agent.run()` inside your own
`@DBOS.workflow()`."* Azure Durable Task: *"You write the orchestrator."*
Airflow: the durable unit is an Airflow task inside your DAG.

So they compose **beneath** Mahavishnu's adapters. They never supply the
container, the topology, or the control plane — which is exactly what those
adapters *are*.

**Prefect — no, and it does not need to.** `PrefectDurability`
(`pydantic-ai-slim[prefect]`) is a capability that makes one agent run
durable: it journals model requests, tool calls and MCP communication through
Prefect tasks inside a flow the application already owns. It creates no
deployment, no schedule, no work pool, no flow-run record, no health surface.
`PrefectAdapter` (`mahavishnu/engines/prefect_adapter_impl.py`, 2309 lines) is
exactly the control-plane half, and Pydantic ships **no** equivalent of that
surface.

The composition is the designed usage: *"To make a run durable, call
`agent.run()` inside a `@flow`."* Mahavishnu's adapter keeps owning
deployments, schedules and work pools; a Pydantic agent running inside a
fleet-owned flow gains **crash-resume for the agent run itself** — which the
adapter, which orchestrates flows rather than journalling agent-internal
steps, does not have — plus approval/deferred-tool resumption with
checkpointed argument validation.

What `PrefectDurability` does **not** add: durable *parking* awaiting a human
decision (only Temporal and AWS Lambda durable functions record that wait),
durable sleeps (Prefect has none), and exactly-once side effects (explicitly
not provided on any engine).

Operational caveats: result storage must be shared across workers;
`durable=False` and tool-placement changes invalidate in-flight flow caches;
`agent.override(capabilities=...)` **silently drops `PrefectDurability`** and
Prefect then raises `UserError`; the default cache scope includes the
flow-run ID, so a new deployment run does not reuse prior results. And the
deprecated `PrefectAgent` wrapper keys its recorded results on the task's
**source code**, so a flow run that retries after the migration re-executes
its model requests live instead of replaying them.

**Agno — no, and it would be a rewrite.** There is **no Agno integration** in
Pydantic AI: zero `import agno` in the repository, no `agno` extra on either
distribution, no Agno capability, toolset or durability adapter. What exists
is a **migration skill**
(`pydantic_ai_slim/pydantic_ai/.agents/skills/migrating-agno-to-pydantic-ai/`)
— Pydantic's own tooling for porting *off* Agno, one path at a time. The two
frameworks' session and state schemas are incompatible, and Pydantic's own
mapping warns against emulating Agno's storage.

| Agno capability | Pydantic counterpart | Verdict |
|---|---|---|
| `TeamMode` coordinate / route / broadcast | `SubAgents` (one delegate per call, isolated history); `DynamicWorkflow` (a Monty-sandbox script for fan-out/chain/vote/retry) | **Partial** — different mechanisms, not different spellings |
| `TeamMode` collaborate | `Peers` — but it **raises `UserError` when combined with any durable execution capability** | **Partial, and incompatible with durability** |
| Per-member role / model / instructions / tools / tokens / temperature | `Agent(instructions=..., model=..., tools=[...])`, `ModelSettings` | **Equivalent** |
| `GoalDrivenTeamFactory` — goal → intent → skills → members → mode | **None.** Harness `Goal` is a completion verifier for an unattended agent; `Planning` is task decomposition | **No counterpart** |
| `MCPToolsRegistry` / Agno file+code tools | `MCPToolset`, `FunctionToolset`; Harness `FileSystem`, `Shell` | **Equivalent** |
| `LLMProviderFactory` + `FallbackModel` | `FallbackModel`, `ModelFallback`, `SelectModel`, `ModelRouter` | **Pydantic stronger** |
| AgentOS — hosted control plane (API routes, auth, session APIs, telemetry, DB selection, deployment) | **None** — Pydantic's own mapping puts this in the application/infrastructure layer | **No counterpart** |

Two findings that reframe the trade:

- **Pydantic says so itself.** Its migration guide: *"Keep routing, broadcast,
  deterministic fan-out, shared-context collaboration, aggregation, and
  retries in application or graph code unless parity is proved."* Pydantic is
  not claiming the team-mode surface.
- **Mahavishnu already *is* the control plane Agno would give you.** Agno's
  AgentOS provides API routes, auth, session APIs, telemetry, database
  selection and deployment. Mahavishnu provides all of those. So the Agno
  engine is arguably the smaller half of the problem — and the half Pydantic
  explicitly declines to replace.

One precision correction on the circuit-breaker claim: **neither** side has
circuit breaking in the LLM layer. Pydantic's `retries.md` (in the
`pydantic_ai_slim` package) only
*recommends* implementing the pattern — there is no circuit-breaker class in
`pydantic_ai_slim/`. Mahavishnu's hand-rolled LLM factory has none either,
only a `tenacity` retry decorator on one call path. The fleet's actual
circuit breakers sit elsewhere and are unrelated to LLM routing. The
six-implementation duplication is real, but it is not something Pydantic AI
would absorb.

### 4.12 One gotcha that lands on this fleet's primary provider

The Pydantic docs name MiniMax directly: *"MiniMax documents no
`response_format` on its OpenAI-compatible API, so `NativeOutput` raises a
`UserError` for the MiniMax models the family profile describes, under
`minimax/` and `MiniMaxAI/` names, here and on LiteLLM. Use tool output or
prompted output instead."*

Mahavishnu's routing is MiniMax-primary. Any Pydantic-AI agent pointed at
MiniMax must use `ToolOutput` or `PromptedOutput`, **not** `NativeOutput` —
which also means the `output_type=` structured-output path has to be chosen
deliberately per provider rather than defaulted.

### 4.13 What Pydantic's model layer would replace, precisely

`LLMProviderFactory` (`mahavishnu/engines/agno_adapter_impl.py:195`) plus
`FallbackModel` (`agno_fallback_model.py`) map onto core `FallbackModel`,
`ModelFallback`, `SelectModel` and the Harness `ModelRouter`. Pydantic's
version is stronger on `ModelProfile` (per provider *and* per model family —
the request shape, which a hand-rolled factory hand-codes and drifts),
`fallback_on` as a predicate surface (response-level rejection of
`content_filter` and token-limit cut-offs, not merely "it raised"), settings
translation across ~14 provider families, `UsageLimits`
(`cost_limit`/`request_limit`/`total_tokens_limit`/`tool_calls_limit`), a typed
seam (`output_type`, `deps_type`, `RunContext`), routing telemetry
(`model_router.select` span with `choice`, `probability`, `fallback_reason`),
and durable replay that restores the *recorded* model choice rather than
re-asking the router.

Four things the fleet has that Pydantic does not, and would keep:

1. **Gateway integration** — the oneiric router as
   single source of truth, per-route gateway URL resolution, and the
   observability counters. The gateway would be an
   `OpenAICompatibleProvider(base_url=...)`; the *routing* stays in oneiric.

   *(Updated 2026-11-28: the Bifrost gateway was retired on 2026-11-27 and
   is no longer used by the fleet. The native routing service takes this
   seat — the oneiric routing library is still the single source of truth,
   the gateway is still an `OpenAICompatibleProvider(base_url=...)`, and the
   per-route URL resolution and the observability counters carry over. What
   changes is the auth: the virtual key is replaced by a static token in
   `~/.config/secrets.env`. See
   `docs/decisions/2026-11-27-native-llm-routing-service.md`.)*
   *(2026-11-29: the item's heading and its first phrase still named
   Bifrost and "virtual-key auth" — the auth the retired gateway used.
   The heading is now "Gateway integration" and the virtual key is dropped
   from the list of what the fleet keeps.)*

2. **The file-backed routing table.** `settings/models.yaml` is an operator
   file edited without a redeploy, with a `MAHAVISHNU_MODELS_PATH` override.
   Pydantic's `ModelRouter` is configured in Python and does not publish an
   `AgentSpec` entry; core `SelectModel` is code, not config. This is the
   single strongest reason the fleet keeps its own routing content.

3. **An explicit `adaptive` thinking level** meaning "send no effort field" —
   Pydantic's equivalent is omission, which is less self-documenting.

4. **Per-worker snapshot semantics** — a running cloud worker keeps its
   pre-edit routing until it restarts. That is a documented operational
   property, and Pydantic has no equivalent.

## 5. Requirements

None declared. This document is a research record and authorises no
implementation; declaring requirement IDs here would make
`scripts/audit_requirements.py` expect code markers for work that has not been
authorised. Requirements belong with the spec that follows an authorisation.

## 6. Candidate phases

Not authorised. Each carries the Integration Contract it would need, so the
shape is reviewable before anyone commits to it.

### Phase A: Fix the Pydantic adapter's wiring before extending it

> **SUPERSEDED — carried by the completion plan.** This phase is implemented
> by `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
> **Phase J**, task 10 (the `pydantic_ai_enabled` gate) plus tasks 1, 2 and
> 11 (the two live adapter bugs and the real-`Agent.run()` test). See that
> plan's §6.1.

**Goal:** the capability is either correctly gated and exercised, or not
offered.

**Tasks:** make `pydantic_ai_enabled` gate the adapter and the emitter, not
only the demo CLI; raise coverage off 30.68%; decide whether
`emit_pydanticai_node` is a live path.

**Integration Contract (proposed)**

- **Triggered from**: `mahavishnu/engines/emit_node_dispatch.py:270`
  `emit_pydanticai_node()`, guarded by `IntegrationConfig.pydantic_ai_enabled`
  (`mahavishnu/core/config.py:2652`).
- **Returns to / updates**: the DAG node envelope — `status="failed"` today at
  `:284-300` when the `ai` dependency group is absent.
- **Demonstrable by**: `pytest tests/unit/ -k pydantic_ai` passing with the
  flag both on and off, and the flag-off run asserting the emitter declines.
- **Rollback signal**: `engine:pydantic-ai-agent` capability absent from
  `mahavishnu_list_capabilities` while `pydantic_ai_enabled` is true.
- **Observability added**: an OTel span per Pydantic-AI node dispatch, tagged
  with the resolved model id and the flag state.

### Phase B: Compaction (the one strictly-ahead surface)

> **SUPERSEDED — carried by the completion plan, with one change of
> destination.** This phase is implemented by
> `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`
> **Phase S**. The change: this plan writes the summary to `reflections_v2`;
> Phase S writes it to the stored conversation in `conversations_v2`, because
> `auto_compact` operates on the conversation text
> (`session_buddy/core/conversation_storage.py:175-219`). Phase S also
> corrects the trigger from a file-count heuristic to a token measurement.
> See that plan's §4.19.5 and §6.1.

**Goal:** long-running agents stop losing context, and the fleet stops
advertising a compaction tool that does not compact.

**Tasks:** wire `session_buddy/memory_optimizer.py`'s
`ConversationSummarizer` into `auto_compact`; then evaluate Pydantic's
`TieredCompaction` and provider-native compaction against it before adopting
either.

**Integration Contract (proposed)**

- **Triggered from**: `session_buddy_auto_compact`
  (`session_buddy/server_optimized.py:1130`) and `pre_compact_sync`
  (`session_buddy/mcp/tools/session/session_tools.py:1257`).
- **Returns to / updates**: a stored summary in `reflections_v2`
  (`session_buddy/memory/schema_v2.py:86`) with a `source_session_id` and
  `source_artifact_uri` (`schema_v2.py:124-125`), replacing the current
  metadata-only write.
- **Demonstrable by**: a compaction of a session with N turns produces a
  summary row whose length is bounded and whose content is a summary, asserted
  by a test that fails against today's stub.
- **Rollback signal**: `session_buddy_reflection_stats` reporting zero
  compaction-derived reflections after a compaction was requested.
- **Observability added**: a log key `compaction.summary_chars` and a
  `session_buddy_auto_compact` tool-result field carrying the summary id.

### Phase C: Harness decision

**Goal:** decide whether Pax becomes a primary harness candidate. Claude Code
and Codex are incumbent comparison points only; this pilot assumes neither is
retained.

**Time box:** two days, **eight person-hours maximum**, plus one separate
45-minute session-import probe. Do not mass-convert assets during the pilot.

**Setup gates:** pin the Pax package/source version; use identical disposable
repo snapshots; no pushes, merges or production data. Use the XDG worktree
location created externally and launch Pax in it; do **not** use Pax's native
`--worktree` until its `.worktrees` path/cleanup behavior matches the fleet.
Set `/permissions auto` or stricter and record the policy. First run an
OpenAI-compatible model smoke test; use the same backend/model on both sides
if it works. If providers differ, label that as a confound, not a harness
result.

**Four paired task cases, eight runs (Pax + current-harness reference):**

1. **Instruction and agent routing:** invoke one named Mahavishnu agent with
   repo instructions; verify the role, description and declared tools actually
   reach the run. Include a folded `description: >-` agent, because 46/48 use
   that syntax, and test a disk subagent that declares tools.
2. **Single-repo code change:** make a bounded Mahavishnu configuration or
   model-routing regression fix in the disposable worktree; run its focused
   unit test and report the exact diff.
3. **MCP/profile integration:** perform a task requiring 3–5 calls across
   Mahavishnu and Session-Buddy/Akosha; verify the `standard` profile and use
   `full` only as a separate context-size probe. Check the actual `tools/list`
   surface, not an assumed tool catalog.
4. **Quality-gated delivery:** resolve a small existing Python failure under a
   specified pytest + Ruff/ty contract. Do not merge or push; verify the
   externally located worktree remained isolated.

Repeat the two most variable/high-risk paired tasks once (four more runs).
Capture a **separate 45-minute import probe**: import one Claude Code session
with a tool call, attachment and subagent result using `/resume claude`, then
ask a factual follow-up and compare fidelity. This tests lossy content import,
not shared live-session resumption. Optionally repeat with Codex if it matters
as a target.

**Metrics:** task requirements met; focused tests pass; independent diff
acceptance; wall-clock and time-to-first-useful-output; input/output/cached
tokens and provider-reported cost; top-level and *inner* tool calls separately
(Code Mode can package many inner calls in one `run_code`); retries/fallbacks;
approval/deny events; shell commands; recovery behavior; and setup/maintenance
hours. Record model/provider differences explicitly.

**Decision rule:** only consider Pax primary if all required safety,
worktree-isolation and MCP-profile checks pass; at least 3/4 task cases meet
the same independent acceptance rubric with no MCP-task regression; and it
shows a measurable benefit (suggested bar: ≥15% median cost or wall-clock
improvement, or a required model/sandbox capability) without >10% worsening
of the other metric. This small pilot is a practical go/no-go, not statistical
proof. If agent routing, hooks or worktree controls fail, keep the architecture
harness-agnostic and scope Pax to tasks where its gains are real. A missing
Claude-specific feature is not itself failure; a missing *required operator
control* is.

**Integration Contract (proposed)**

- **Triggered from**: stock `pax` (Coder stack) and separately
  `pax --agent <module>:<factory>` for the imported fleet `Agent` path.
- **Returns to / updates**: the Pax SQLite session store; the fleet's own
  conversation and step records stay in Session-Buddy unless Phase B lands.
- **Demonstrable by**: the paired pilot matrix above, including the folded-YAML
  agent case, tool-routing check, MCP profile check, test-backed worktree task,
  and session-import fidelity probe; record all stated metrics.
- **Rollback signal**: any required operator boundary (approval, external
  worktree isolation, or MCP profile scoping) cannot be reproduced, Pax fails
  the predeclared task-success floor, or any file change escapes the disposable
  worktree.
- **Observability added**: the existing Logfire spans for the agent, plus a
  `harness` dimension on the run records.

### Phase D: Code mode for the tool surface

**Goal:** decide whether the 178-tool surface is served better by code mode
than by `discover_tools` plus profile gating.

**Tasks:** stand up a `CodeMode` capability with the fleet's MCP tools
mounted as functions; measure context cost and tool-call count against the
current `discover_tools` path.

**Integration Contract (proposed)**

- **Triggered from**: the Pydantic AI agent's `run_code` tool, with
  `MCPToolset` mounted per the active `MAHAVISHNU_TOOL_PROFILE`.
- **Returns to / updates**: per-tool trace spans, so the code-mode call does
  not collapse tool visibility.
- **Demonstrable by**: a task that currently costs N tool-call round trips
  costing 1 `run_code` call, with the same N tools appearing as separate
  trace spans.
- **Rollback signal**: tool-call count or context tokens rising under code
  mode against the `discover_tools` baseline.
- **Observability added**: a `code_mode` span attribute carrying the number
  of tools called inside the script.

### Phase E: Consolidate the durable and state layer beneath the engines

**Goal:** the adapters keep their control-plane surfaces; the *state* layer
underneath them stops being hand-rolled.

**Tasks:** inventory the homegrown state layer — `StateManager`
(`mahavishnu/core/task_router.py:185`, an in-memory dict plus a JSON file at
`data/workflow_state/workflows.json`), `SettleState` / `SettleAction` /
`_TRANSITIONS` (`mahavishnu/settle/state_machine.py:29`), `BudgetStateMachine`
(`mahavishnu/core/budget.py:292`), `WorkflowExecutionStore`
(`oneiric/runtime/durable.py:24`, a SQLite run/node store) and
`oneiric/runtime/checkpoints.py` — and decide per surface whether it stays or
moves under `PrefectDurability` / `TemporalDurability` / `DBOSDurability` plus
`StepPersistence`.

**Note before starting:** the durable engines **do not store the transcript**.
They journal model requests and the tool calls they wrap; `StepPersistence`
or a `ConversationStore` still has to be added on top. A migration that
assumes otherwise loses the conversation.

**Integration Contract (proposed)**

- **Triggered from**: `StateManager.create()`
  (`mahavishnu/core/task_router.py:283`), wired at
  `mahavishnu/core/bootstrap.py:642`; and the settle transition table
  (`mahavishnu/settle/state_machine.py:72`).
- **Returns to / updates**: today an in-memory dict plus
  `data/workflow_state/workflows.json`; after, the engine's own store —
  `StepPersistence`'s `SqliteStepStore` / `PostgresStepStore` for run records
  and the append-only step-event log, with continuable snapshots and a
  tool-effect ledger (`started`/`returned`/`raised`, `unknown_after_crash`).
- **Demonstrable by**: a run killed mid-flight and resumed from the engine's
  store, asserting the resumed run replays the recorded model request instead
  of issuing a second one.
- **Rollback signal**: `mahavishnu/core/monitoring.py:520` reporting workflow
  state absent or the state file no longer being written, while a
  `workflow.state` span count drops to zero.
- **Observability added**: an OTel span per journaled model request and per
  wrapped tool call, so the durability layer is visible rather than inferred.

**Risks specific to this phase:** the durable engines are *capabilities*, so
the durable container has to be written by the application; `agent.override( capabilities=...)` silently drops `PrefectDurability`; `durable=False` and
tool-placement changes invalidate in-flight flow caches; and result storage
must be shared across workers or a resumed run sees nothing.

## 7. Required Code Changes

None yet. Sections 6 describes candidate phases, not committed work.

## 8. Validation Matrix

| Tool / command | Expected outcome | Evidence location |
|---|---|---|
| `pytest tests/unit/ -k pydantic_ai` | Passes with the flag on and off | Phase A exit criteria |
| `python scripts/audit_orphans.py` | No newly orphaned symbols | Phase A exit criteria |
| `python scripts/regenerate_plan_index.py` | This plan indexed | Repo hygiene |
| `pytest tests/ -k compaction` | A compaction produces a summary row, not a metadata row | Phase B exit criteria |

## 9. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Harness 1.0 lands and the 0.x API moves under us | Medium | Harness SDK targets 1.0 in about a month; pin a version and re-verify before adoption |
| Code mode hides per-tool failures from the model's context | Medium | Logfire keeps per-tool spans; assert span count equals tool count |
| Adopting Pydantic memory erodes the review gate | Low (rejected) | §4.4 records the verdict; any proposal to migrate must answer it explicitly |
| The ACP capability is removed upstream | Medium | Deferred; no dependency on it |
| A fleet agent adopted into Pax runs unsandboxed | Medium | Pax runs as you with no approval step; scope trials to trusted projects |
| **Python 3.14 kernel wedge (CPython #148874)** | Medium | ~3% of interrupts in tight printing loops can wedge the IPython kernel's output stream on 3.14, killing it and losing state. The fleet targets 3.14. Pin `IPythonKernel(kernel_name=...)` to a 3.13 interpreter, or use Code Mode (Monty) |
| IPython Code Mode cannot run under a durable-execution engine | High, if a resumable agent is wanted | Temporal/DBOS/Prefect runs fail with `UserError` before any code executes. Use Code Mode (Monty), which supports all three and rebuilds the REPL by replaying recorded snippets |
| Retry multiplication and an unenforceable `cost_limit` | Medium | The docs' own example is 18 wire requests per logical call, doubling with a fallback chain. With a custom OpenAI-compatible endpoint — this fleet's shape — cost is `None` and the limit cannot be enforced. Budget for it explicitly rather than relying on `cost_limit` |
| `Embedder` adopted without a dimension-owning wrapper | Medium | `EmbeddingSettings.dimensions` is a request-side knob with no check, no pooling and no re-embed helper. Adopting it naively conflicts with `feedback-embedding-dimension-single-source`. Wrap it in a fleet type that refuses to construct against a mismatched store |

## 10. Decision Rule

This document is complete when every Pydantic AI adoption surface has a
recorded verdict — replace, wrap, or reject — and the one strictly-ahead
surface has either been scoped or been explicitly deferred with a reason.
Reopening a settled decision requires an operator decision, not a new
argument.

## 11. Related documents

- `docs/analysis/2026-11-27-native-llm-routing-evaluation.md` — the routing
  surface, resolved to Option D.
- `docs/plans/2026-11-19-fleet-standardisation.md` — the settled embedding
  contract this document must not reopen.
- `docs/plans/2026-11-05-config-that-nobody-reads.md` — the dead-config
  cleanup this document must not duplicate.
- `docs/adr/020-bodai-ecosystem-memory-architecture.md` — the memory
  ownership model behind §4.4.
- Bodai memory `m#11537` (routing and Pax prior art), `m#11539` (fleet
  inventory), `m#11543` (memory and ACP verdict), `m#11544` (corrected Kit
  basis).

______________________________________________________________________

## 12. Superseded — folded into the completion plan

**2026-11-29.** This audit was merged into
`docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`, which
is now `status: active` / `role: implementation`. It is `status: complete`
/ `role: superseded` here.

**What moved.** The findings only this audit had are now that plan's
sections 4.22 to 4.26 — the fleet's memory surface, the memory verdict,
the code-mode operational contract, the two cloned MCP Python REPLs, and
the extraction bottleneck. Its Phases C, D and E are now Phases C, D and E
there, with their letters unchanged, because they were never superseded:
only relocated.

**What did not move.** Phases A and B are carried by that plan's Phase J
and Phase S. The ten-member verdict vocabulary, the decision register
(D1–D14), and the seventeen phases F to V are that plan's own.

**No requirement ids were re-stamped.** Neither this audit nor the
completion plan declares any: both are research records that authorise no
implementation, and declaring ids here would make
`scripts/audit_requirements.py` expect code markers for work nobody has
authorised. The three `REQ-COMP-*` ids this plan cites belong to
`docs/plans/2026-11-02-worker-tool-output-compaction.md` and are unchanged.

**Why this document is not archived.** The archive gate
(`docs/decisions/2026-10-18-archive-completed-plans.md` rule 2) requires
`status: shipped` first, and no phase of either audit has been
implemented — let alone verified in production. The file stays tracked so
`git log` and this note are the history.
