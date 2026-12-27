---
name: bump-strategist
description: Use proactively when the user asks "should this be a patch or a minor?", "is this a breaking change?", or "what's the right bump level for this PR?". Picks the semver bump level and the right PyPI publish path for Crackerjack.
model: sonnet
tools:
  - read_file
  - grep
  - list_files
---
