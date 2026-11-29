---
status: complete
role: superseded
kind: spec
date: 2026-11-25
last_reviewed: 2026-11-28
superseded_by: docs/plans/2026-11-28-native-llm-routing-service-implementation.md
topic: gpt-6-luna-model-id-update
revision: v0.4
title: "Bifrost GPT-6 Luna and fallback alignment"
---

# Bifrost GPT-6 Luna and fallback alignment

> **Superseded 2026-11-28.** The Bifrost gateway this spec configures was
> shut down on 2026-11-27 and is being deleted —
> `docs/decisions/2026-11-27-native-llm-routing-service.md` §10 removes
> Bifrost "outright, with no compatibility window". The design's intent
> survives as one line of the YAML-configured provider catalogue: `gpt-6-luna`
> is the OpenAI fallback leg, owned by
> `docs/plans/2026-11-28-native-llm-routing-service-implementation.md`.
> Oneiric's half landed (`oneiric/adapters/llm/config.py:163-164`); the
> mahavishnu half did not, and is not implemented by this document.

## Intent

Keep the active Bifrost and Mahavishnu model configuration aligned with the
operator's current policy: MiniMax is primary, Bifrost owns the OpenAI
`gpt-6-luna` outage/quota fallback, and Mahavishnu does not silently bypass
that gateway fallback with local Qwen. Preserve accurate historical records.

## Approaches

1. **Align current configuration and defaults, preserve history (selected).**
   Update Bifrost's checked-in template and local first-run seed, then align
   Oneiric and Mahavishnu defaults with the gateway policy. Keep explicit
   provider overrides available and retain dated measurements under their
   actual model IDs.
2. **Change only the GPT-5.6-to-GPT-6 model ID.** Rejected because active
   Bifrost lists would still advertise retired embedding/Qwen models, and
   Mahavishnu's default local fallback could still circumvent Bifrost.
3. **Edit the live Bifrost SQLite store.** Rejected for this change: live state
   remains read-only and is managed through the Bifrost admin surface.

## Goals

- Use `gpt-6-luna` in active Bifrost fallback configuration and OpenAI model
  allowlists.
- Remove `text-embedding-3-small` and `llama-server/qwen3-8b-q4_k_m` from
  active Bifrost model lists, allowlists, and fallback chains. Keep
  `text-embedding-3-large` and the semantic-cache width of 3072 unchanged.
- Make Oneiric's default `LLMSettings.fallback_chain` MiniMax-only, including
  YAML loads that omit a chain; preserve explicitly configured chains.
- Make Mahavishnu's default Agno fallback list empty, the generic OpenAI model
  default `gpt-6-luna`, and the top-level LLM default MiniMax through Bifrost.
- Make Agno team-member and goal-team skill model defaults `MiniMax-M3` so
  default team requests use the configured MiniMax/Bifrost provider. Preserve
  explicit provider-specific model IDs.
- Make CloudWorker's default chain MiniMax-only, with Bifrost owning OpenAI
  failover. Preserve an explicitly configured RunPod tier and explicit local
  provider selection outside that default chain.
- Retain GPT-5.6 Luna measurements and dated `text-embedding-3-small` records
  only as clearly identified historical evidence.

## Non-goals and constraints

- Do not write to or restart the live Bifrost SQLite store.
- Do not alter the live Bifrost rules. The read-only check found all eight
  rules using GPT-6 Luna for their OpenAI fallback; the separate local
  `llama-server` key still lists Qwen but no live route uses it. Leave that
  admin-side allowlist entry untouched.
- Do not remove explicit local-provider capability from Mahavishnu or Oneiric;
  only their defaults and active Bifrost entries change.
- Do not change Session-Buddy or Crackerjack's explicit fallback chains.
- Leave the separate LlamaIndex local-server adapter as a component-specific
  local integration; it is disabled in the shipped adapter settings and is not
  part of the shared fallback chain.
- Do not change `text-embedding-3-large`, its 3072-dimensional semantic-cache
  setting, or unrelated working-tree changes.
- Do not rewrite historical traffic, costs, error rates, or dated config
  snapshots as GPT-6 Luna measurements.

## Surfaces

- Bifrost template, first-run seed, current README and Bifrost contract tests.
- Mahavishnu's `AgnoLLMConfig`, generic `LLMConfig`, CloudWorker chain,
  `MemberConfig`/`SkillConfig` team defaults, and related tests/examples.
- Oneiric's `LLMSettings` defaults and LLM adapter tests in its external
  worktree.
- Current operator documentation and this plan/spec; historical records stay
  model-attributed and dated.

## Verification

- Parse the checked-in template and local seed as JSON; assert GPT-6 Luna is
  active and the retired small-embedding/Qwen entries are absent from active
  Bifrost model/fallback lists.
- Read the live store only; confirm the eight route fallbacks and note the
  unrouted Qwen allowlist entry without changing it.
- Run the focused Mahavishnu Bifrost/LLM tests and Oneiric LLMSettings tests.
- Lint changed Python files, review any baseline diagnostic separately, run
  `git diff --check`, and search remaining GPT-5.6/small-embedding/Qwen
  references to distinguish historical evidence and explicit local-provider
  support from active defaults.
