---
status: active
role: canonical
kind: decision
date: 2026-12-24
last_reviewed: 2026-12-24
topic: continuity-contract
title: "Continuity action bridges: explicit Kit loop and Session-Buddy task actions"
related:
  - docs/decisions/2026-12-23-continuity-ownership-map.md
  - docs/specs/2026-12-23-penny-sb-kit-continuity-contract-design.md
  - docs/specs/2026-10-30-task-workflow-backlink-design.md
  - docs/plans/2026-12-24-continuity-action-bridges.md
---

# Continuity action bridges: explicit Kit loop and Session-Buddy task actions

## Context

The continuity ownership map deferred continuity-side action bridges for Kit
loops/reminders and Session-Buddy tasks, and required a later decision before
any bridge could be added. This record authorizes a narrow first slice and
keeps the remaining deferrals intact.

## Decision

Ownership is unchanged: Kit owns open loops and Session-Buddy owns Bodai task
records. The first bridge slice is explicit operator-invoked commands in the
self-contained continuity knowledge plugin:

- `/loop <id> <close|doing|drop|keep|reopen> [note]` calls Kit's scoped
  open-loop action endpoints after a read-only preflight confirms the loop is
  not personal. Closing requires an evidence note. `/loop add <title>
  [:: <content>]` creates a work-scope Kit open loop with Pax provenance in
  `external_ref`.
- `/task add <content>` creates a Session-Buddy task with `pax` tags and
  provenance metadata (`conversation_id`, `project`); `/task done <id>
  [result notes]` completes a task through Session-Buddy.
- `/remind <when> :: <title> [:: <description>]` creates a Session-Buddy
  scheduled reminder; `/unremind <id>` cancels one. These remain Session-Buddy
  scheduler records and never create or alter Kit due-dated loops.

The bridge keeps the existing guard rules (length, secret rejection) and the
content-addressed idempotency ledger with distinct event names. A failed call
releases its ledger key so a retry is not reported as deduped. Every command
is operator-explicit; nothing is mirrored or synchronized automatically, and
no action is taken from recall or lifecycle hooks.

## Consequences

- The operator can act on a Kit loop or Session-Buddy task from an explicit
  command without turning either store into a mirror of the other.
- Bidirectional sync is closed and removed from further implementation;
  reminder-to-loop mirroring and automatic Session-Buddy→Kit mirroring remain
  rejected; Kit as a model/credential broker remains deferred; unified recall
  is the read-only `/recall-all` command; a composite policy gate remains not
  authorized — see `docs/decisions/2026-12-24-continuity-scope-closure.md` and
  the ownership map.
- The shipped task→workflow backlink contract is unchanged.
