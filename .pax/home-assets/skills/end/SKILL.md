---
name: end
description: End current session with cleanup and summary
---

Please use the `session-buddy_session_buddy_end` tool to gracefully end the current session.

This will:

1. Create a final checkpoint of all work completed
2. Generate session summary and insights
3. Clean up temporary resources
4. Prepare handoff documentation for next session
5. Store final quality metrics and learning data

If the Bodai-Kit `bodai_kit_handoff` tool is available in this session, also leave a short handoff there before ending: `title`, `content` (what was done, current state, blockers, next step), and `project` when it applies. That handoff is what the next Bodai-Kit session reads on wake.
