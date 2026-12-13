---
status: active
role: canonical
kind: decision
date: 2026-11-28
last_reviewed: 2026-12-11
superseded_by:
blocks_on: []
topic: pax-harness
title: "Bodai Kit memory under the Pax harness — reach it over MCP, never over the database"
related:
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md
  - docs/plans/2026-11-28-native-llm-routing-service-implementation.md
  - docs/decisions/2026-11-27-native-llm-routing-service.md
---

# 2026-11-28-pax-and-bodai-memory.md

## Context

Pax is Pydantic AI's terminal coding agent (beta, released 2026-11-25). The
fleet-adoption assessment puts it forward as a candidate primary harness in
§4.9 of `docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md`,
with a two-day paired pilot as its Phase C.

The question asked on 2026-11-28 was whether a plan exists to set up
Bodai Kit memory with the Pax harness. **No plan does.** The reason is
worth recording precisely, because the answer splits into a half that is
already settled and a half that is genuinely unaddressed.

**The substrate half is settled, and settled against adoption.** The same
assessment reached it in §4.4: *"Verdict — memory: `bodai-is-stronger`."*
Pydantic's harness `Memory` capability is a namespaced Markdown notebook
(`MEMORY.md` plus focused files) with four model tools, compare-and-swap
idempotent writes, and a bounded excerpt auto-injected each run as an
explicitly *untrusted, agent-written* snapshot. It has **literal** search —
"semantic ranking is not built in"; `ConversationSearch` is BM25. It has no
tiers, no promotion or demotion, no review gate on writes, no knowledge
graph, no cross-agent sharing, no deletion propagation and no durable
provenance, and its namespace *"is a tenant partition and is not an
authorisation mechanism"*. Standing it up as the fleet's memory layer would
collapse a governed multi-owner design — operator-cleared core promotion,
per-category decay, a correction receipt chain with no automatic apply —
into a single writer with unilateral writes and no review.

**The reachability half is not addressed anywhere.** The `bodai` MCP server
is the Kit's live memory surface. It appears **nowhere** in either
pydantic-ai plan: the only `bodai` those documents discuss is the lowercase
*meta-repo*, which §4.16 of the surface-completion plan rules out of scope
("it is a process manager, a health model and a TUI"). The Pax pilot's four
paired task cases are instruction and agent routing, a single-repo code
change, MCP/profile integration, and quality-gated delivery; case 3
exercises "3–5 calls across Mahavishnu and Session-Buddy/Akosha" and the
`bodai` server is **not** in that set. So the pilot as written would never
put the fleet's memory in front of Pax, and the decision would be taken
blind.

Two facts constrain the answer:

- **ADR 020** rejects direct cross-repository database access. The Kit's
  PostgreSQL lives on a dedicated instance at `127.0.0.1:5441`; a Pax agent
  cannot and should not address it.
- The `bodai` MCP server is a **stdio** server
  (`~/Library/Application Support/Kit Personal/bin/bodai-mcp.sh`) configured
  at **user scope** in `~/.claude.json` with `alwaysLoad: true`. It is not in
  any repo's `.mcp.json`. Pax does not read `.mcp.json` or Claude's
  marketplace manifests — §4.7.1 already records that MCP servers must be
  "redeclared outside `.mcp.json`" — so the server has to be mounted
  explicitly for a Pax run.

## Decision rule

1. **Bodai Kit memory reaches a Pax agent over MCP, never over the
   database.** A Pax agent's memory tools are the Kit's own — `recall`,
   `remember`, `commit`, `trace`, `about` — mounted as the `bodai` MCP
   server. Nothing is re-implemented against the Kit's schema, and the
   Kit's promotion, decay, correction and sharing semantics apply unchanged,
   because the calls *are* the Kit's calls. A Pax agent with the server
   mounted has the same memory authority as a Claude Code agent with the
   same server mounted; a Pax agent without it has none.

2. **Pydantic's `Memory` capability is adopted only as a per-agent scratch
   notebook.** The fleet-adoption assessment names this as *"the one
   legitimate use … a per-agent scratch notebook for Pydantic-hosted runs,
   which the fleet's stateless adapter currently lacks entirely"* and calls
   it *"a small, additive capability — not a substrate"*. That is the
   boundary: a session's own working notes, bounded to the session, never a
   second store the fleet must reconcile with the Kit's. It is named in
   prose in §4.4 and appears in **no phase's task list** — that gap is
   real, and rule 4 closes it.

3. **The hook bridge takes `pax` as a harness value.**
   `mahavishnu/bodai_hook_bridge.py:651` already exposes
   `handle(event_name, *, harness: str, payload) -> int` over 19 event
   types, and `_normalize` passes the value through without validating it.
   The docstring names `"claude" | "qwen" | "git" | "codex"`; adding `pax`
   is a docstring change plus the event-map entry for whichever events Pax
   emits. Without it, a Pax run's events are **published but ungated** —
   the bridge's event map has no entry for Pax's event names, so they
   fall to the unknown fallback and the pre-tool guard never runs for a
   Pax tool call; and the envelope carries a harness value no consumer
   recognises, so the fleet reads no session from the bus. This is the
   seam §4.7.1 names as the place to extend, and it is the *only* thing
   that has to be extended: not a port of every Claude-specific hook.

4. **The Pax pilot must exercise the fleet's memory.** The `bodai` server
   joins case 3's MCP/profile set, with a case that requires a `recall`
   before a `commit` and asserts the committed memory is returned by a
   later `recall` **from the Kit, not from a local cache**. Without that,
   the pilot's "MCP/profile integration" result says nothing about the one
   capability Pax is being evaluated on beyond tool-calling.

5. **The lowercase `bodai` meta-repo stays out of pydantic-ai adoption.**
   It is a process manager, a health model and a TUI; its
   `bodai/admin/shell.py` IPython console is a *human* operating console,
   not an agent driving a kernel. Its dependency footprint stays as it is
   (§4.16).

6. **No new plan is created for this.** The work is three bounded edits —
   the hook bridge's harness set, the pilot's MCP case, and the scratch
   notebook's place in the phase list — each of which belongs inside a
   plan that already exists. A standalone plan would be a document about
   three tasks.

## Consequences

- The pilot's MCP case gains a server and a success criterion, and its
  result now covers memory rather than only tool-calling.
- `mahavishnu/bodai_hook_bridge.py` gains a harness value. Because
  `handle()` does not validate the string, this cannot break an existing
  caller; the risk is the opposite one — a Pax run that publishes through
  the bridge with the docstring not updated, which is why the value is
  recorded in the docstring rather than left implicit.
- The scratch notebook is a **new** capability in a repo that currently has
  none: a Pydantic-hosted run that loses its scratch notes at the end of a
  session. It is additive and self-contained, and it is bounded so it
  cannot be mistaken for a second memory substrate — a scratch note is
  never promoted, never decayed, never shared, and never survives the
  session.
- The Kit's storage, lifecycle and authorisation are **untouched**. This
  decision adds a client, not a store.

## Status

Active — recorded 2026-11-28. Rule 1 is the standing answer to "how does a
Pax agent reach Bodai memory"; rules 3 and 4 are edits owed to plans that
another session owns, and they should be applied there rather than forked
into a new document. Rule 2's gap — the scratch notebook named in prose and
scheduled nowhere — was to be closed by the same edit that schedules it;
that edit does not exist now, and the gap is recorded as deferred, with its
reason, in §3 of
`docs/plans/2026-12-11-pax-main-harness-and-review-economics.md`.

**Updated 2026-12-11: the candidate was adopted, and this record is
preempted.** Pax was adopted as the main harness without the Phase C paired
pilot — `docs/decisions/2026-12-11-pax-main-harness-adoption.md` — so the
go/no-go rule Phase C carried decides nothing, and Phase C is superseded.
Nothing here preempted it at the time; the operator's decision of
2026-12-11 did.

What that changes for these rules:

- **Rules 1, 2 and 5 stand on their own**, because they are statements
  about where the fleet's memory lives rather than about which harness
  fronts it. Rule 1 is now the standing answer rather than a candidate's
  premise, and it has a carrier: Phase A3 of
  `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` mounts
  the `bodai` server for a Pax run, because Pax reads neither `.mcp.json`
  nor Claude Code's manifests.
- **Rule 3 is owed by a named phase**, not by a pilot: Phase A2 of
  `docs/plans/2026-12-11-pax-main-harness-and-review-economics.md` adds
  `pax` to the hook bridge's harness vocabulary, which is the same edit
  this record asked for.
- **Rule 4 has no remaining edit site.** It asked the pilot's MCP case to
  exercise the `bodai` server, and the pilot is not run; the coverage it
  wanted now comes from ordinary use of the mounted server under rule 1.
