---
name: delegate-brief
description: Use before spawning a subagent or delegating a task. Pulls read-only project context from Bodai-Kit and Session-Buddy (decisions, recent insights, code-graph hotspots, open tasks) into a brief with owner labels; never writes.
---

# Delegate Brief

Build the evidence pack a fresh subagent needs, using **read-only** calls to
Bodai-Kit (operator continuity) and Session-Buddy (session evidence and code
graph). Give the child facts and provenance, not your conclusions.

## Steps

1. **Bodai-Kit.** Call `bodai_kit_recall` for the task topic and project
   constraints; call `bodai_kit_decisions` for the subject when a previous
   decision could bind the work. Keep the `m#...` refs.
2. **Session-Buddy.** Call:
   - `session_buddy_get_context_insights` for recent project activity/errors;
   - `session_buddy_search_errors` when the task is a bug fix;
   - `session_buddy_search_code_graph` for the key symbols/files (project
     required) to identify hotspots;
   - `session_buddy_tasks_list` (`status="open"`) for related open tasks.
3. **Assemble the brief.** Include only what changes the work: stakes, goal,
   constraints (with Kit refs), relevant evidence/insights (with Session-Buddy
   labels), hotspots, and how the child should verify the result. Separate
   facts from your own hypothesis. Say what `verified` will mean.
4. **Label provenance and gaps.** Mark each fact `Kit` or `Session-Buddy` (or
   the repository/file path for code results). If a source is unavailable,
   say so; do not pad the brief.

## Do not

- Write memories, notes, tasks, or reflections to either store.
- Paste raw personal memory or secrets into the child brief.
- Treat Session-Buddy evidence as a standing decision when Kit owns the
  continuity decision; show both owners if they differ.
