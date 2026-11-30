---
name: cloud-worker-retirement-decision
status: built
date: 2026-09-25
last_reviewed: 2026-11-29
owner: mahavishnu
role: decision
plan: .claude/plans/nifty-gliding-stallman.md v3 §10 follow-up #3
triggered_by: User direction post §10 follow-up batch ship
related: docs/decisions/2026-09-24-legacy-worker-deprecation.md; docs/feature-tracking/2026-09-06-orphan-sweep.md; docs/feature-tracking/2026-09-25-pool-worker-mcp-audit.md; commit 24ff5f2d (Phase 3b atomic migration)
progress: "Decision recorded: KEEP. No code changes required. Docstring in cloud_worker.py is already accurate (references core.model_routing, not the deleted task_router). Corrected 2026-11-28: the 'no internal callers in tests/' claim was wrong — two test modules import the class. Corrected 2026-11-29: the frontmatter status was the plan-lifecycle value 'complete'; this store's vocabulary is built/wired/adopted/deferred, and the body below says the class is built but has no production caller — so the status is 'built'."
---

# CloudWorker Retirement Decision (Plan §10 #3)

## State — built

- [x] Audit callers complete (**corrected 2026-11-28** — there *are*
  internal callers, in `tests/`; see §Callers below. The KEEP decision is
  unaffected)
- [x] Decision recorded: **KEEP**
- [x] Docstring accuracy verified (already references post-Phase-3b `core.model_routing`)
- [x] No code changes required

## Built (yes/no)

**yes** — `mahavishnu/workers/cloud_worker.py` is merged and exported from
`mahavishnu/workers/__init__.py:33` as `CloudWorker, CloudWorkerConfig`.

## Wired (yes/no)

**no** — the class has no production caller. The 2026-11-28 correction
to the audit found two *test* modules importing it
(`tests/unit/workers/test_cloud_worker.py`,
`tests/integration/test_bifrost_bodai_path_e2e.py`) and no production
import at all outside the package export. Under
`docs/decisions/wire-up-contract.md` a test is not a caller, so the
class is built and exported but not wired to an entry point.

## Blocker

Nothing dispatches a `CloudWorker`. The 2026-09-25 KEEP decision was
about the *file* — keeping the symbol rather than deleting it — and it
stands; it was not a decision that the class is reachable. Reaching it
needs a production entry point: the OpenAI-compatible cloud worker that
`settings/models.yaml`'s provider chain names has no dispatch site in
`mahavishnu/`.

## Next action

Decide the dispatch site, or record the class as deliberately dormant
the way `learning_pipeline_tools.py` is recorded — as built, exported and
served by nobody. `scripts/audit_orphans.py` is the standing evidence
that the second option is the one a reader should expect.

## Audit findings

CloudWorker lives at `mahavishnu/workers/cloud_worker.py` and is exported via
`mahavishnu/workers/__init__.py:33` as `CloudWorker, CloudWorkerConfig`. After
Phase 3b's atomic migration of routing primitives to `core/model_routing.py`
(commit `24ff5f2d`), the worker is a thin wrapper around:

- `mcp_common.llm.FallbackChain` — three-tier provider dispatch
  (MiniMax → llama-server → Ollama)
- `core/model_routing.py::classify_task()` + `TaskCategory` enum +
  `DEFAULT_MINIMAX_ROUTING` / `DEFAULT_OLLAMA_ROUTING` /
  `DEFAULT_LLAMA_SERVER_ROUTING`

### Callers in `mahavishnu/` (verified 2026-09-25)

```
$ git grep -nE "from mahavishnu\.workers\.cloud_worker|import.*cloud_worker|CloudWorker|CloudWorkerConfig" mahavishnu/ tests/
mahavishnu/core/model_routing.py:4:   # doc comment: "so that both OllamaWorker and CloudWorker can share the same routing."
mahavishnu/core/model_routing.py:249: # doc comment: "final fallback in CloudWorkerConfig.model."
mahavishnu/workers/__init__.py:33:    # export statement
mahavishnu/workers/__init__.py:57:    # __all__ listing ("CloudWorker")
mahavishnu/workers/__init__.py:58:    # __all__ listing ("CloudWorkerConfig")
```

**Zero production imports** of CloudWorker outside the file itself and
its package export — that part of the 2026-09-25 audit still holds.

**Corrected 2026-11-28 — the "no test imports" claim was wrong.** Two
test modules import the class today:

- `tests/unit/workers/test_cloud_worker.py:26-30` —
  `from mahavishnu.workers.cloud_worker import (CloudWorkerConfig, _build_fallback_chain, _resolve_minimax_endpoint)`
- `tests/integration/test_bifrost_bodai_path_e2e.py:89,151` —
  `from mahavishnu.workers.cloud_worker import CloudWorker, CloudWorkerConfig`

(A third test module, `tests/unit/test_task_router.py:527`, names
`CloudWorker` in a comment but does not import it.)

The KEEP decision is unaffected — if anything the test coverage is an
additional reason to keep the symbol — but the "no internal callers in
`mahavishnu/` or `tests/`" line in §State above was incorrect and is
now corrected.

### Doc references (live)

- `docs/VISUAL_GUIDE.md` — architecture diagram
- `docs/feature-tracking/2026-09-06-orphan-sweep.md` — wiring tracker
- `docs/plans/2026-09-12-finish-partial-implementations.md` — partial-implementations tracker
- `docs/plans/PLAN_INDEX.md` — plan registry

Plus 3 archived (`docs/plans/.archive/...` and `docs/specs/.archive/...`).

## Decision: **KEEP**

The cost of retiring CloudWorker exceeds the benefit, on five counts:

1. **External API surface**: exported via `workers/__init__.py` — external
   consumers (downstream Bodai repos, Akosha/Crackerjack MCP integrations,
   in-house tooling that imports `from mahavishnu.workers import CloudWorker`)
   may depend on the symbol. Removing the export breaks them silently with
   no compile-time signal at the package boundary.

2. **Documentation contract**: `CLAUDE.md` documents CloudWorker as "the
   OpenAI-compatible cloud worker with MiniMax primary defaults." Retiring
   requires CLAUDE.md update plus the 4 live doc references above.

3. **It's not broken**: the code works today. Phase 3b moved routing
   primitives, but the worker still serves as the wrapper that turns
   `core.model_routing.TaskCategory` into a `mcp_common.llm.LLMSettings` +
   `FallbackChain` call.

4. **Retirement cost > benefit** (concrete list):

   - Find external callers (out-of-repo audit needed — unverifiable
     from this codebase)
   - Update 4 live doc references + `CLAUDE.md`
   - Risk breaking external integrations with no compile-time error
   - Risk losing the wrapper contract — every consumer would need to
     reimplement the `TaskCategory → LLMSettings → FallbackChain` glue

5. **The wrapper has value**: it provides the integration point between
   `core.model_routing.TaskCategory` enum values and
   `mcp_common.llm.LLMSettings` + `FallbackChain` calls. The wrapper
   centralizes retry, circuit-breaking, and fail-closed auth in one place.
   Removing it means every consumer has to write that glue code themselves.

## Docstring verification

The `cloud_worker.py` module docstring (lines 1-7) is already accurate
post-Phase-3b:

```python
"""Cloud AI worker — three-tier FallbackChain (MiniMax → llama-server → Ollama).

Delegates all LLM dispatch to mcp_common.llm.FallbackChain, which handles
per-provider retry, circuit breaking, and fail-closed auth checks.
Intelligent task classification via classify_task() feeds the task_type
field so each provider selects the right model from its routing table.
"""
```

Imports at lines 26-34 confirm the docstring's claim — they pull
`classify_task`, `routing_to_task_map`, `DEFAULT_*_ROUTING` from
`..core.model_routing`, not from the deleted `..workers.task_router`.
No docstring update needed.

## Open work (not pursued)

- **Out-of-repo caller audit**: before any future retirement, audit
  downstream Bodai repos (Akosha, Crackerjack, Session-Buddy,
  bodai-crow) for `from mahavishnu.workers import CloudWorker` usage.
  Not blocking; revisit if user signals retirement interest.
- **Deprecation shim**: not added. Adding `DeprecationWarning` on a
  public symbol whose only in-repo callers are tests is premature —
  external impact unverifiable, and no consumer has asked for the
  migration. (Corrected 2026-11-28: the class does have in-repo test
  callers — see §Callers.)
- **`workers/cloud_worker.py` thin-wrapper doc update**: not needed;
  the existing docstring is accurate.

## References

- `commit 24ff5f2d` — Phase 3b atomic migration of routing primitives
  to `core/model_routing.py`
- `docs/feature-tracking/2026-09-06-orphan-sweep.md` — CloudWorker wired
  status (line 37)
- `commit ca1cad18` — §10 audit batch, lists this as parked open work
- `CLAUDE.md:726` — documents CloudWorker in the workers section
- `mahavishnu/workers/__init__.py:33` — public export
