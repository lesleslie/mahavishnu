---
name: resume-work
description: Use at the start of a session or when the operator says "where were we", "what's next", or "resume". Builds one read-only brief from Bodai-Kit handoffs/loops and Session-Buddy session context, labels each owner, and never writes.
---

# Resume Work

Assemble a short **read-only** continuation brief from the two stores that own
the pieces: Bodai-Kit for operator continuity and Session-Buddy for session
evidence.

## Steps

1. **Bodai-Kit continuity.** Call:
   - `bodai_kit_recall` with the query `handoff` and the current project name
     when known;
   - `bodai_kit_loops` with `action="list"` (open/doing, limit 10) to see
     open loops;
   - `bodai_kit_decisions` for the project if the brief needs standing rules.
     Keep `m#...` refs. Do not request personal scope.
2. **Session-Buddy evidence.** Call the read-only tools:
   - `session_buddy_session_welcome` for the previous-session summary;
   - `session_buddy_get_context_insights` (hours 24) for recent activity;
   - `session_buddy_tasks_list` with `status="open"` for open work tasks;
   - `session_buddy_list_due_reminders` for due reminders.
3. **Write the brief.** Return four short blocks, omitting any that have
   nothing useful:
   - `Kit · handoff / decision` — the last stated state or standing rule;
   - `Kit · open loops` — top items with refs;
   - `Session-Buddy · recent context` — what the last session was doing;
   - `Session-Buddy · tasks/reminders` — open tasks and due reminders.
     Put owner labels on every block and cite source refs where available.
4. **Unavailable sources.** If one service times out or returns an error,
   state which one is unavailable and still present the other's facts. Do not
   fill gaps with guesses.

## Do not

- Write, close, complete, create, or mirror anything in either store.
- Present Kit loops and Session-Buddy tasks as one merged list; keep them
  separate and owner-labelled.
- Include personal-scope memories in a work/project brief.
