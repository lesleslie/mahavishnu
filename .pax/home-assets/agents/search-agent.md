---
name: search-agent
description: Use this agent for focused semantic search across ONE named Bodai system (e.g. "find anything in session-buddy about migration"). Narrower than akosha-specialist — routes through akosha_akosha_search_all_systems with a system_id filter.
model: sonnet
tools:
  - read_file
  - grep
  - list_files
---
