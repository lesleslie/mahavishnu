# Pax tools

On Pax (pydantic-ai-pax):

- **Loading a skill:** use the `load_capability` tool with the skill's bare name (for example
  `systematic-debugging`). Skill names have no `superpowers:` namespace prefix here.
  Read `~/.agents/skills/<name>/SKILL.md` directly for the full text and any `references/` files.
- **Subagents:** use `delegate_task` with the agent name (agents live in `~/.agents/agents`).
  Dispatch independent work in parallel; pass complete, self-contained instructions because
  subagents start with a fresh context.
- **Planning / todos:** use `write_plan`, `update_task_status`, and `read_plan`.
- **Tools:** `shell` runs commands, `read_file` / `write_file` / `edit_file` handle files,
  `grep` / `list_files` / `smart_search` find code, and `load_capability` loads deferred tools.
- **Instructions:** user and project instructions live in `~/.agents/AGENTS.md` and the
  project's `AGENTS.md` (plus repo `CLAUDE.md` if present). They take precedence over skills.
