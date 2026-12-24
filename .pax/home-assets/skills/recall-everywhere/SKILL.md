---
name: recall-everywhere
description: Use when the answer may live in more than one memory store — "what do we know about X", "have we hit this before", "recall everything on X". Federates read-only recall across Bodai-Kit and Session-Buddy, labels the owner of every result, and never writes.
---

# Recall Everywhere

Federated, **read-only** recall across Bodai-Kit (operator continuity) and
Session-Buddy (session evidence, conversations, errors, code graph). The goal
is one answer that keeps provenance visible, not a merged truth store.

## Steps

1. **Scope the query.** Keep the operator's project/workspace in mind. Default
   to work scope; do not request `personal` scope unless the operator explicitly
   asks for it. If the question names a repository/project, pass it to
   Session-Buddy tools that accept `project`.
2. **Bodai-Kit first for continuity.** Call `bodai_kit_recall` with the query
   (optionally `bodai_kit_decisions` for "what did we decide about X"). Use
   `bodai_kit_trace` only when a chain of related decisions matters. Keep Kit
   refs (`m#...`) for citation.
3. **Session-Buddy for evidence.** Call the read-only tools that fit:
   - `session_buddy_search_conversations` for general project history;
   - `session_buddy_search_errors` when the query describes a failure;
   - `session_buddy_search_by_file` when a file path is named;
   - `session_buddy_search_code_graph` when a symbol is named and the project
     is known.
     Use `session_buddy_quick_search` only as a cheap pre-check; call the fuller
     tool if it suggests a hit.
4. **Merge, label, and link.** Group results under `Kit` and `Session-Buddy`
   headings. Keep the owner visible on every item, cite IDs/refs where
   available, and put the strongest, freshest hits first. Do not invent a
   confidence score that the source did not give.
   - When a Kit memory or draft names a `source_session`, `author_session_id`,
     `source_paths`, or `source_commit`, follow that link into Session-Buddy
     or the referenced file and show the link with both owners
     (`Kit m#12 ↔ Session-Buddy <id>`), rather than copying the record.
   - Use `bodai_kit_sources` / `bodai_kit_sources_search` for Kit provenance
     and `bodai_kit_trace` for related-decision chains when they add context.
   - If Session-Buddy evidence is worth preserving as continuity, point the
     operator to the existing `/candidate` flow. Do not submit a candidate
     yourself from this read-only skill, and never mirror the reflection into
     Kit.
5. **Handle gaps honestly.** If a store times out or is unavailable, say which
   one and show the other's results. If two sources conflict, show both with
   their owners rather than picking one. If nothing is found, say so briefly
   and name what was searched.

## Do not

- Call write/mutation tools (`bodai_kit_remember`, `bodai_kit_note`,
  `session_buddy_store_reflection`, task mutations, etc.).
- Merge or delete records from either store.
- Request or display `personal` memories in a work/project session.
