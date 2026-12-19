---
name: intent-driven-brief
description: >-
  Use when writing task briefs, implementation plans, or handoffs for non-trivial work.
  Triggers: brief grows past one paragraph, verification criteria merging into design,
  wiring plan-then-execute / feature-delivery-lifecycle / code-architect, or working
  with IDSD / ICE conversations.
---

# Intent-Driven Brief

## Overview

A discipline for decomposing work into three slots — **Goal**, **Constraints**, **Failure Conditions** — before handing it to a builder. Pre-build criteria (Goal + Constraints) go to the executor. Post-build criteria (Failure Conditions) go only to a separate verifier. The asymmetric visibility is the whole point: it prevents the builder from reward-hacking the very checks meant to evaluate them.

## When to Use

- Filling `task-brief.md`, `docs/plans/*.md`, or any structured handoff for non-trivial work.
- About to invoke `code-architect`, `workflows:plan-then-execute`, or `workflows:feature:feature-delivery-lifecycle` for ≥5 files touched.
- A brief keeps growing past one paragraph — usually the goal has multiple outcomes packed in.
- Verification criteria keep merging into the design section — usually the slots aren't being kept distinct.

**Do NOT use when:** one-line fixes, single-file reads, pure documentation with no build/verify split, or the user already has a working brief template they trust.

## The Contract

Three slots. Strict size budgets. **There is no fourth slot.**

### 1. Goal — one sentence, no "and"

A single sentence stating the outcome. No conjunction: reject and rewrite on "and", "plus", or "while also".

> **Counter to "but mine really is two things":** if two outcomes are genuinely required, write two briefs and dispatch two builders. Don't combine them into one Goal joined by "and".

> **Two-implementations test:** *"If two completely different implementations could both satisfy this, you wrote a goal. If only one implementation could possibly satisfy it, you wrote a spec and called it a goal."* Apply this to the **outcome** the Goal states, not the change surface area. A bug-fix brief whose Goal is "the bug is fixed" still has many implementation strategies, so it's still a goal. The test fails when the Goal names the implementation path (e.g., "rewrite line 47 to use an early-return guard") rather than the outcome.

### 2. Constraints — 3–5 lines

Pre-build conditions the builder must satisfy during construction. Each line is **binary** (true/false, not "mostly true"). Phrased in **business language**, not implementation.

| | Constraint | Failure Condition |
|---|---|---|
| When checked | Pre-build | Post-build |
| Visibility | Builder sees it | **Verifier only. Builder never sees this list.** |
| Phrasing | "Must…" / "Must not…" (imperative) | "If X happens, fail." (postdiction) |
| Example | "Must not block the caller thread." | "If `execute()` returns >5s on a 1MB payload, build fails." |

> **Heuristic:** *"Would knowing this change how the builder writes code? Yes → it's a constraint. No → it's a failure condition the validator catches after."*

> **On "and" inside Constraints / Failure Conditions:** one line = one binary predicate. "AND" is allowed if the composed check is still one binary (*"absent from X AND from Y"* is one check when both conditions are required). Two distinct checks joined by "and" are two slots in disguise — split them out.

> **Coherence rule:** every Constraint should have a Failure Condition that would catch its violation. Soft constraints without FC counterparts rot.

### 3. Failure Conditions — 3–5 lines, hidden from builder

Observable, post-output, binary predicates the verifier will run. The builder receives Goal + Constraints but **not** this list.

**Verifier must be a separate subagent invocation that does not share the builder's context.** Same-agent defeats the discipline even if the lists are nominally kept separate.

### Context is NOT a slot

Context (codebase conventions, telemetry, prior commits, related code) is harness-owned. Writing it as a fourth slot breaks the shape and produces a stale brief. Use the runtime: `session-buddy` memory, `index_code_graph`, `search_sessions`, `find_related_code`, `index_documentation`.

## Worked Example

**Rejected:** *"Add an MCP tool that batch-creates session-buddy reflections, **and** handles errors gracefully, **and** is documented, **and** has tests for the failure modes."*

Goal contains four "and"s. Failure of the size budget is itself the failure mode.

**Accepted:**

- **Goal:** Add an MCP tool that creates one session-buddy reflection entry per client call.
- **Constraints:** must conform to the existing `mcp-common` tool contract; must not require schema migration for current call sites; must emit a `tracker_channel_session` event; must surface validation errors as `CallToolResult` errors, not raised exceptions.
- **Failure Conditions (verifier-only):** tool absent from `profiles.py` `REGISTRATION_MAP` AND from `_OPTIONAL_TOOL_BLOCKS`; `crackerjack run` exits 0 on the implementer's branch but exits 1 in CI; tool absent from `mcp_list_tools` output post-deploy; coverage delta < 0% on touched files.

**Domain-neutral example — REST endpoint:**

- **Goal:** Add a `/users/{id}/avatar` endpoint that returns the user's avatar as a JPEG.
- **Constraints:** must respond with `Content-Type: image/jpeg`; must return 404 when no avatar exists; must not bypass the existing auth middleware; must cap response body at 5 MB.
- **Failure Conditions (verifier-only):** the endpoint returns 200 OK for a request that should 404; the test suite covering this endpoint passes locally but fails in CI; the response `Content-Type` is anything other than `image/jpeg` for a successful fetch; auth middleware is bypassed on the new route.

## Red Flags

- Brief exceeds one paragraph — slots are leaking into prose.
- "And" in the Goal sentence — rewrite.
- Failure conditions phrased identically to constraints — split the table.
- A "Context" section appears in the brief — remove it; the harness owns it.
- Verification section has the same shape as the Design section — you wrote one brief, not three slots.
- Reaching for the failure-condition list to "give the builder a heads-up" — **no.** The whole discipline exists to deny them that.
- Failure Conditions section is **absent**, contains only restatements of Constraints, or is filled with "TBD" — the verifier has nothing distinct from the builder.
- Failure Conditions phrased positively ("MUST achieve X") instead of as postdiction ("If X, fail") — rewrite.
- More than 5 Constraints or more than 5 Failure Conditions — you packed multiple briefs into one.

## Rationalization Table

The asymmetric-visibility rule is load-bearing. The slot shape is just the surface.

| Excuse | Reality |
|---|---|
| "I'll surface Failure Conditions so the builder knows what to optimize for" | That's reward hacking. The verifier is the optimization target. |
| "Verifier and builder are the same agent, so I'll inline it" | Same agent = same context = the discipline has failed. Dispatch separately. |
| "The criteria are obvious; the builder would have guessed anyway" | Obvious criteria leak via vocabulary, not content. "Tool must register" leaks "exists in profiles.py". |
| "I made the Failure Conditions vague so they're not actionable" | Vague Failure Conditions produce vague verification. Keep them binary. |
| "It's a trivial change, so the discipline is overkill" | Then it's in the Do NOT use section. Skip the skill entirely. |
| "I'll fix the FCs based on what the builder did" | Adapting FCs to the builder's output is grading your own paper. Reject. |
| "I'll just merge the FC list into one big sentence to fit the 3–5 line budget" | Concision ≠ compression. Each FC stands on its own. |

## Wiring

**Before invoking any of these, fill the three slots:**

- `workflows:plan-then-execute`
- `workflows:feature:feature-delivery-lifecycle` (in the Design phase)
- `code-architect` (paste the slots into the architect's prompt)

**After ICE is filled, partition the brief by visibility:**

- **Builder** sees Goal + Constraints. Include this short preface: *"You will be evaluated against post-build criteria you will not see in this brief. Do not try to reverse-engineer them — focus on satisfying the Constraints honestly and on writing code that a separate verifier would find correct."* This framing is what deters shortcut-optimization without revealing criteria.
- **Verifier** sees Goal + Constraints + Failure Conditions, prefaced with: *"You are verifying the work of a previous builder. They did not see this list. Do not reveal criteria to anything they might read."* Use a separate subagent or a later session — never the same agent that built.
