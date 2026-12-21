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

The ranking is a *read*, so it mutates nothing. **Neither entry point
writes the tracked document.** `docs/plans/EXECUTION_INDEX.md` is
written by the generator — `scripts/regenerate_execution_index.py` —
and kept current by a freshness check that runs on every commit. The
two surfaces above only answer.

They share the ranking *call*, which is why they agree: one
implementation, three callers — the generator, the tool, the CLI. What
that does **not** make true is that the document cannot drift from the
tool. The document is a rendering of the corpus at one moment, and the
corpus grows under it: on 2026-12-05 the tracked index named 134 corpus
documents where the corpus held 137, and two open plans were missing
from it. The check runs on every commit rather than on the merge path
alone because the merge path did not cover the commits that landed
directly — and the document stayed stale on `main` until it was
caught.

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

**Where the credential lives.** It is installed in both places the
design names: `~/.config/secrets.env` for the server (mcp-common's
launcher injects that file into the server's environment) and
`~/.zshenv` for the fleet's shell. The same 43-character value is in
both; rotating it means changing both.

**Where the header lives — and why not in the repo.** The
`Authorization` header is in the **local** MCP scope
(`~/.claude.json`, project `mahavishnu`), not in the tracked
`.mcp.json`. The repository's remote is public, and a tracked file
would publish the credential-bearing rule to it. The local scope
carries the same value — `Bearer ${MAHAVISHNU_FLEET_CREDENTIAL}`, an
environment reference rather than a literal — and stays on the
machine.

**Verified over the wire on 2026-12-03**, against a restarted server
whose health check answered 200: a plan-index call with no credential
was refused; the same call with the credential answered `status: ok`
with three ranked rows and `corpus.available: true`; and
`discover_tools` — which needs no credential — still answered without
one, so the requirement has no blast radius beyond the plan-index
surfaces.

**The refusal code moved on 2026-12-05.** The identity channel is now
verified, so a request that presents no credential is refused with
`AUTH_IDENTITY_UNVERIFIED` — the identity could not be verified — and
never reaches the fleet-credential check that answers
`AUTH_CREDENTIAL_REQUIRED`. The observation above is dated, so it
records what the server answered that day.

**Still open:** a Claude Code restart is needed for the fleet's MCP
client to pick up the local-scope entry and start sending the header.
Until then the client connects without it and the plan-index surfaces
refuse. The CLI entry point needs no credential and is unaffected.

Operator: decide whether the fleet should read the ranking through the
MCP tool or the tracked document, and adopt it.

## Related

- Plan: `docs/plans/.archive/2026-11-30-execution-index-consumable-surface.md`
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
