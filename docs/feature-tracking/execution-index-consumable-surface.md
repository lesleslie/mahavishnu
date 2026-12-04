---
name: execution-index-consumable-surface
status: wired
date: 2026-11-30
last_reviewed: 2026-11-30
owner: mahavishnu core
role: canonical
---

# Feature: execution-index-consumable-surface

**Owner:** mahavishnu core
**Created:** 2026-11-30
**Last updated:** 2026-11-30
**Repo(s):** ~/Projects/mahavishnu

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — the ranking is one implementation
(`mahavishnu/plan_execution_index/api.py::build_execution_index`), and the
generator, the MCP tool and the CLI all call it.

## Wired (yes/no)

yes — two entry points are registered and both answer:

- `mcp__mahavishnu__mahavishnu_plan_execution`, gated by
  `Permission.READ_PLAN_INDEX` **and** the fleet credential;
- `mahavishnu plan execution`, a thin wrapper over the same call.

## Trigger path

- `mahavishnu.cli.plan_cli.execution_cmd` — `mahavishnu plan execution`.
- `mahavishnu.mcp.tools.plan_tools.register_plan_tools` registers the
  `mahavishnu_plan_execution` tool, which calls the same
  `build_execution_index`.

## Integration point

The ranking is a *read*, so it mutates nothing. What it updates is
`docs/plans/EXECUTION_INDEX.md` — the tracked document is a rendering of
the same call, which is why the document and the tool cannot drift.

The payload's `corpus` block is the state that matters: `available`,
`root` and `reason` travel with every answer, so an empty ranking and
"there is no corpus here" never look alike.

## End-to-end check

```bash
mahavishnu plan execution --limit 3
```

prints three ranked rows, each with a Surface and a Needs. The same
ranking, as JSON, is `mahavishnu plan execution --limit 3 --json`.

## Blocker

Adoption is the operator's call, not the implementer's. The branch
changes the tracked document's generator, so the merge pipeline refuses
to referee it by design
(`docs/decisions/2026-11-29-execution-index-gate-enforcement.md` §1b) and
the operator lands it on `main` directly.

**Landed on 2026-12-01** as `644a04f61` on `main`. Both entry points
answer: `mahavishnu plan execution` from the CLI, and
`mahavishnu_plan_execution` from the server bootstrap. The live MCP
server was restarted the same day and serves the tool.

## Next action

The MCP server has been restarted, and the live server advertises the
new tool.

**The MCP entry point's gate is credential-verified (REQ-EXECIDX-014,
2026-12-03).** `read_plan_index` is not satisfied by naming a principal:
the request must also present the fleet credential
(`MAHAVISHNU_FLEET_CREDENTIAL`) in the `Authorization` header. The
credential is shared by the server (from `~/.config/secrets.env`) and the
fleet's MCP client (from the shell environment, via the `Authorization`
header in `.mcp.json`). A new `plan_reader` role carries exactly that
one permission, and its principal is registered at startup so it
survives a restart.

**Not yet in place:** the credential has not been written into
`~/.config/secrets.env` or the shell environment, and the
`Authorization` header is not yet in `.mcp.json` — both were declined by
the session's auto-mode classifier as credential-bearing changes to the
agent's own configuration. Until they land, the plan-index surfaces
answer `AUTH_CREDENTIAL_REQUIRED` over MCP. They denied before this
change too, so nothing regressed; the refusal is simply more precise
now. The CLI entry point needs no credential and is unaffected.

Operator: install the credential, land the `.mcp.json` header, restart
the server, then decide whether the fleet should read the ranking
through the MCP tool or the tracked document, and adopt it.

## Related

- Plan: `docs/plans/2026-11-30-execution-index-consumable-surface.md`
- Design spec: `docs/specs/2026-11-30-execution-index-consumable-surface-design.md`
- Audit evidence: `scripts/audit_orphans.py` (exit 0 against
  `docs/audit-inventory/orphan-baseline.json`);
  `scripts/audit_mcp_tool_e2e.py` (exit 0 against
  `docs/audit-inventory/mcp-tool-e2e-baseline.json`)

## How to save to Session-Buddy

After completing this file, persist a one-line summary to Session-Buddy
for cross-session retrieval by calling the Session-Buddy MCP tool
`store_reflection` with the following shape (replace the `<…>` values
from the fields above):

```python
mcp__session - buddy__store_reflection(
    content=(
        "Feature execution-index-consumable-surface: state=wired, "
        "built=yes, wired=yes, "
        "blocker=the operator must land the branch, because the merge "
        "pipeline refuses to referee a branch that changes the generator's inputs, "
        "next=operator lands the branch on main and confirms the execution index is current"
    ),
    tags=["feature-tracking", "execution-index-consumable-surface", "wire-up-state"],
)
```

That call returns a reflection ID; paste that ID into the section below
so the long-form record and the searchable reflection stay linked.

## Session-Buddy

- Reflection ID: **not written** — the reflection is a write outside this
  repository, so it needs the operator's authorisation first.
- Saved at: —
