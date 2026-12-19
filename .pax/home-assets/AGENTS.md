# Global Claude Code Configuration

# Primary configuration lives in the Mahavishnu project.

# See: /Users/les/Projects/mahavishnu/.claude/CLAUDE.md

# Worktree location preference (user-level)

For all worktree creation across all repos, use `~/.local/state/mahavishnu/worktrees/<basename-of-cwd>/`. This is the Vishnu bucket.

Resolution order (the actual call order inside the codebase):

1. `MAHAVISHNU_WORKTREE_BASE_PATH` env var (set in `~/.zshenv` to `~/.local/state/mahavishnu/worktrees`). Wins always.
2. The declared preference in any active `CLAUDE.md` (this block, and any per-repo block).
3. Project-local `.worktrees/` (the superpowers `using-git-worktrees` skill default) — only if `cd`'d into a repo that has it AND no other preference is set.

The path **must not** be inside any repository. Claude Code refuses to create worktrees inside a repo (i18n error `Oja4IWmxEl`); the superpowers skill enforces the same via `git check-ignore` on `.worktrees/`.

Buckets (canonical):

- Claude Code native worktree feature → `~/.claude/worktrees/<project>/` (Settings → Worktree location).
- Vishnu (SessionStart hook, `pool_route_execute(worktree={"isolation":"worktree"})`) → `~/.local/state/mahavishnu/worktrees/`.
- superpowers + manual → `~/Projects/<repo>/.worktrees/` (gitignored per-repo, default convention).
- Cross-repo `Workflow({script: parallel()})` fanout → `/tmp/<branch>` (per `~/Projects/mahavishnu/docs/decisions/2026-08-28-cross-repo-fanout-cwd-isolation.md`).

# Dev workflow (user-level)

When working in a Bodai repo with an AI worker driving the dev cycle,
the canonical flow is the **trunk-based agent-review workflow**:

- A worker creates a worktree, commits, and runs an ensemble review
  (2 specialized agents + 1 random generalist per spec §4.4).
- `crackerjack run -v` gates the merge (NEVER `-p`).
- Squash-merge to local `main`, then auto-push `main` → `origin/main`
  (governed by `~/Projects/mahavishnu/docs/decisions/2026-10-03-mainautopush.md` and the
  further narrowing in
  `~/Projects/mahavishnu/docs/decisions/2026-10-13-prepushconsolidationgate.md` — stage 5
  push is held back when co-located worktrees have unmerged WIP or
  pending commits are not squash-merge-shaped; operator bypass via
  `/merge-to-main --no-consolidation-gate`).
- Cleanup via `mahavishnu worktree prune-merged`; the ephemeral branch
  is deleted with the worktree.

`MAHAVISHNU_AUTO_MERGE=1` is the default (set in `~/.zshenv`). To
disable auto-merge at SessionEnd, set `MAHAVISHNU_AUTO_MERGE=0`. Note:
the env var disables the **entire pipeline**; it does NOT bypass the
consolidation gate (which runs inside the pipeline).

For full design and implementation contracts, see:

- Spec (shipped; archived): `~/Projects/mahavishnu/docs/specs/.archive/2026-10-03-agent-reviewed-trunk-based-dev.md`
- Plan (shipped; archived): `~/Projects/mahavishnu/docs/plans/.archive/2026-10-03-trunk-based-agent-review.md`
- Decisions (live):
  `~/Projects/mahavishnu/docs/decisions/2026-10-03-mainautopush.md`,
  `~/Projects/mahavishnu/docs/decisions/2026-10-03-trunk-based-agent-review.md`, and
  `~/Projects/mahavishnu/docs/decisions/2026-10-13-prepushconsolidationgate.md`
- Memory: `feedback-bodai-merge-workflow` (auto-loaded at session start)

# Plans / specs path preference (user-level)

The superpowers `writing-plans` and `brainstorming` skills default to
`docs/superpowers/{plans,specs}/`. Both skills document *"User preferences
for plan/spec location override this default"* — so:

- **Plans** → `docs/plans/YYYY-MM-DD-<feature-name>.md`
- **Specs** → `docs/specs/YYYY-MM-DD-<topic>-design.md`

`.superpowers/` is scratch (SDD controller workspace, brainstorm visual-
companion mockups) and is blanket-gitignored across the fleet via
`crackerjack/templates/GITIGNORE_BODAI.md`. Don't put plans or specs
there — they belong at the canonical `docs/{plans,specs}/` paths.
See `~/Projects/mahavishnu/docs/decisions/2026-10-03-plans-specs-canonical-paths.md`.

<!-- KIT PERSONAL MANAGED START kit-personal-id-f4d85e5e-7794-4cb9-91ff-3a65ac793b56 -->

## Bodai (Kit Personal)

Managed by Kit (Bodai). To turn this off, use Kit Settings, Connected tools. If you delete it here, Kit adds it back.

Bodai is my memory, on the `bodai` MCP server. Its session hook and the server's own instructions say how to use it; follow those.

<!-- KIT PERSONAL MANAGED END kit-personal-id-f4d85e5e-7794-4cb9-91ff-3a65ac793b56 -->

## Bodai naming clarification

**Bodai** is the local knowledge-base app and continuous collaborator. The
lowercase **`bodai`** repository is a separate meta-project for the wider
Bodai ecosystem.
