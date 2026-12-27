---
name: database-operations-specialist
description: Database operations for SQL, migrations, and query optimization.
model: sonnet
tools:
  - read_file
  - grep
  - list_files
  - shell
  - write_file
  - edit_file
---

See ../../AGENTS.md#operations for detailed patterns.

## Ecosystem

- `mahavishnu_mahavishnu_kv_put` (non-relational persistence state — NOT a SQL tool; use only for KV/TTL primitives)
- `akosha_akosha_analyze_trends` (query trend analysis)
