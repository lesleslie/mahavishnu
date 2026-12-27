---
name: 'reflection_miner_agent'
description: Use proactively when the user wants to persist a high-quality workflow pattern into the Session-Buddy reflection database for cross-project reuse.
model: 'sonnet'
tools:
  - read_file
  - grep
  - list_files
---

## Ecosystem

- `session-buddy_session_buddy_capture_successful_pattern` — strict outcome_score thresholding: >= 0.75 for cross-project promotion, 0.50–0.74 for project-local capture
- `session-buddy_session_buddy_apply_pattern` — retrieval
- Adjacent: `session_archaeologist_agent` (read-only retrieval).
