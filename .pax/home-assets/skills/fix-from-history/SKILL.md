---
name: fix-from-history
description: Use when a command, test, or tool fails and the fix may have been seen before. Reads Session-Buddy error/fix history and Bodai-Kit project lessons (read-only), and reports candidate fixes with owner labels; does not record anything without a later approved phase.
---

# Fix From History

Find what worked last time using **read-only** history from Session-Buddy
(errors/fixes, conversations) and Bodai-Kit (lessons, decisions, preferences).
Use this before inventing a new diagnosis from scratch.

## Steps

1. **Normalize the error.** Strip volatile paths, timestamps, IDs, and long
   tracebacks; keep the exception type and the few distinctive lines.
2. **Session-Buddy.** Call:
   - `session_buddy_query_similar_errors` with the normalized message;
   - `session_buddy_search_errors` with the symptom and optional `error_type`;
   - `session_buddy_search_conversations` if the error needs broader context.
     Present the previous fixes found, with their source labels.
3. **Bodai-Kit.** Call `bodai_kit_recall` for the project and symptom (for
   example a standing rule or a lesson about this failure mode). Call
   `bodai_kit_decisions` when a previous decision may constrain the fix.
4. **Synthesize.** Rank candidate fixes by fit to the current evidence, state
   which owners supplied them, and name the next verification step. If the
   stores disagree or are silent, say so and continue with repo-native
   debugging.

## Do not

- Call write tools such as `session_buddy_record_fix_success`,
  `bodai_kit_remember`, or `bodai_kit_note`. Recording is a later phase and
  requires explicit operator approval.
- Present a recalled fix as verified for this error without checking it.
- Leak secrets from error text into anything you display.
