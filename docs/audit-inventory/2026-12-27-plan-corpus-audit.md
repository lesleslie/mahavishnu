---
status: complete
role: canonical
kind: audit
date: 2026-12-27
last_reviewed: 2026-12-28
superseded_by:
blocks_on: []
topic: plan-corpus-audit
title: "Plan corpus audit — completion, overlap, collision, relevance, consolidation"
---

# Plan corpus audit — 2026-12-27

Audit of the 20 active work plans under `docs/plans/` plus the active
reference registry (`2026-11-07-archived-requirements-registry.md`), run
against the tree at `main` `715606fa4`. Active specs and decisions were
read as context. Four read-only sub-agent passes assembled the per-plan
dossiers; the high-consequence claims were re-checked directly with git,
grep and targeted reads. Actions arising from the audit are recorded in
§Actions taken (2026-12-28).

## Bottom line at audit time

- **5 plans were effectively complete but still labelled `active`**:
  `2026-11-22-pytest-otel-integration` (all phases landed, one live check),
  `2026-12-19-fresh-session-handoff` (Task 1 + 2b/2c landed; 2a is an
  operator push decision), `2026-11-28-native-llm-routing-service-implementation`
  (all 125 task boxes ticked; operator launchd cutover pending),
  `2026-12-18-worktree-cohort-consolidation` (gate fix + branch
  consolidation landed; prune/accounting stale),
  `2026-12-11-pax-main-harness-and-review-economics` (all but the B5 live
  measurement).
- **7 were partly landed**: fleet-standardisation (91/128 boxes),
  fleet-memory-retrieval-quality (Phase 1 of 5), readability-and-depth
  (Phase 2 landed; Phase 1 partial; Phase 3 reverted), pydantic-ai
  component-adoption (Phase 6 landed in crackerjack, Phase 1 partial),
  pydantic-ai surface-completion (only Phase R partial, several phases
  superseded/duplicated), private-product-doc-relocation (Phases A–C
  landed; D/E/F3 open; leak guard failing), host-integration-consolidation
  (Phases 1–4 landed; 5–6 gated).
- **8 had not started**: fleet-python-3.15-rollout, pax-constellation-layout,
  and the six 2026-12-27 plans (kata task leases, mcpsnoop, Session-Buddy
  transcript intelligence, splitrail, SQLCipher, treehouse worktree pool).
  All six lacked `authorization:` (reads as not authorized under
  `docs/decisions/2026-12-18-execution-authorization-metadata.md`).
- **Mechanical checks passed** at audit time: `audit_plan_index.py` (306
  paths), `audit_doc_frontmatter.py`, `regenerate_execution_index.py --check`
  (31 ranked plans). `audit_requirements.py --json` reported 427 declared,
  13 orphans (all attributed to the archived-requirements registry),
  0 phantoms. `tests/unit/test_private_repo_leaks.py` failed on four live
  files.

## Collisions found

1. **Kata task leases vs Session-Buddy's active single-store plan.**
   `2026-12-27-kata-inspired-task-leases.md` required a dual-store CAS over
   DuckDB reflection + SQLite sidecar; `session-buddy/docs/plans/2026-11-07-task-metadata-single-store.md`
   (active; Tasks 1–6 landed) makes the reflection store authoritative and
   leaves only the deferred operator Task 7 to retire the sidecar.
2. **Treehouse worktree pool vs worktree cohort plan and merge gate.**
   Both edited `merge_to_main.py` / `worktree_cli.py` / `prune-merged`; the
   cohort plan's remaining prune work duplicated Treehouse; Treehouse's
   nested `pool/<slot>` layout was not addressed by
   `_list_repo_worktrees` / `_check_sibling_worktree_state`.
3. **Pydantic AI surface plan vs host-integration / pax-main / transcript plan.**
   Phases U/R duplicated `REQ-HOSTINT-003`; Phase O duplicated the landed
   `terminal-pax`; Phase C was superseded by the Pax adoption decision;
   Phase S overlapped the transcript plan; adapter citations pointed at the
   moved `mahavishnu/adapters/ai/pydantic_ai_adapter.py` (now
   `mahavishnu/agents/pydantic_ai.py`).
4. **Shared Session-Buddy tool surface** — kata and transcript plans both
   edit registration/profile fixtures; Mahavishnu's checked-in fixture
   recorded 226 session-buddy tools against session-buddy's golden 227.
5. **Shared Akosha OTLP receiver** — pytest-otel, splitrail and mcpsnoop all
   touch or depend on `otlp_receiver.py`. (Splitrail's `cli-tools` namespace
   assumption is fine: `ALLOWED_NAMESPACES` binds the post-flip set including
   `cli-tools`.)
6. **Shared `pyproject.toml`/`uv.lock`** — SQLCipher, 3.15 rollout and
   native routing.

## Relevance and stale claims

- SQLCipher targeted `EncryptedSQLite`, which has zero production callers and
  is recorded as decommissioned in the health path; the honest minimal change
  was the false AES-256-GCM docstring.
- fleet-standardisation still said the embedding backend resolved to `mock`
  at 384 dims; the tree runs `text-embedding-3-large` at 1024 with the mock
  tier removed from the resilient client (a residual mock fallback remains in
  `mahavishnu/core/embeddings.py`).
- native-llm-routing Task 15 still named `MiniMax-M3`; Oneiric's
  `routing/chain.py` now uses `DeepSeek-Flash`.
- Pydantic AI component plan's fastmcp cap cost note was superseded by
  `docs/decisions/2026-12-26-fastmcp-4.2.9-override.md`.
- Archived registry body claimed no entry was an orphan while the audit
  attributed 13 orphans to it; two titles named a proprietary repository.
- fleet-python-3.15 counts had drifted (37→38 path entries; `penny-pax`
  already on 3.15; Python 3.15.3; `msgspec` line moved).
- Private-product doc relocation had an active leak-guard regression on four
  files.

## Actions taken (2026-12-28)

- **Authorization.** All six 2026-12-27 plans now declare
  `authorization: authorized`.
- **Blockers.** Kata task leases now declares
  `blocks_on: session-buddy/docs/plans/2026-11-07-task-metadata-single-store.md`
  with a note that its dual-store CAS is subordinate to the single-store
  authority until Task 7 lands. Session-Buddy transcript intelligence now
  declares `blocks_on: session-buddy/docs/plans/2026-11-06-conversation-transcript-ingestion.md`.
  Pydantic AI component-adoption dropped the active posture decision from
  `blocks_on`.
- **Closures.** `pytest-otel-integration`, `fresh-session-handoff`,
  `native-llm-routing-service-implementation` and
  `worktree-cohort-consolidation` moved to `status: complete` with closing
  notes. `host-integration-consolidation` moved to `status: partial`
  (Phases 1–4 landed; 5–6 gated). `pax-main-harness` stayed `active` with a
  status note limiting it to the B5 live measurement.
- **Surface plan.** `2026-11-28-pydantic-ai-adoption-surface-completion.md`
  was pruned in place: Phases C, N, O, R, S, U were replaced by stubs
  (superseded, not run, landed, or moved to host-integration / the
  transcript plan); moved adapter, test and router path citations were
  fixed (4 + 7 + 4 replacements).
- **SQLCipher.** The plan was narrowed to the docstring truth-fix; the
  companion design spec is `superseded` and the four-phase build-out is
  deferred.
- **Treehouse.** The closed cohort plan's remaining prune/accounting work
  and the nested-slot merge-gate contract were carried into the treehouse
  plan.
- **Partials.** Fleet-standardisation, fleet-memory-retrieval-quality,
  readability-and-depth, pydantic-ai component-adoption, private-product
  doc relocation and pax-main-harness received dated status notes and
  refreshed checkboxes/claims.
- **Registry.** 13 orphan requirement declarations removed; the two titles
  naming a proprietary repository were neutralized; the body count updated
  from 108 to 151 carried-forward requirements.
- **Indexes.** `PLAN_INDEX.md` and `EXECUTION_INDEX.md` regenerated.

## What was verified / not checked

- Commands run: `scripts/audit_plan_index.py`, `scripts/audit_doc_frontmatter.py`,
  `scripts/audit_plan_citations.py`, `scripts/regenerate_execution_index.py --check`,
  `scripts/audit_requirements.py --json`, `pytest tests/unit/test_private_repo_leaks.py`,
  plus targeted git/grep/path checks and git worktree counts.
- Not checked: full test suite; every line-number citation in every plan;
  live Akosha standard-profile surface; `audit_orphans.py` whole-tree scan.

