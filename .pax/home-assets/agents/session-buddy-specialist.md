---
name: 'session-buddy-specialist'
description: Use proactively for anything touching the Session-Buddy MCP server — its tools, signer feed, agent catalog, reflection database, and SkillsSigner.
model: 'sonnet'
tools:
  - read_file
  - grep
  - list_files
---

## Ecosystem

- Skill discovery: `session-buddy_session_buddy_list_skills`, `session-buddy_session_buddy_get_skill`
- Agent catalog: `session-buddy_session_buddy_list_agents`, `session-buddy_session_buddy_get_agent`
- Server surface: the signer feed, the agent catalog, the reflection database, and the lifespan-owned SkillsSigner.
