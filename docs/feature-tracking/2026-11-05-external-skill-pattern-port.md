---
name: external-skill-pattern-port
status: wired
date: 2026-11-05
last_reviewed: 2026-12-23
owner: maintainer
role: canonical
plan: docs/plans/2026-11-05-external-skill-pattern-port.md
scope: "Phases 1-5 — the doc-drift gate, the security-finding gate, and the Phase 3-5 review/design/security patterns on repo-owned instruction surfaces (`.agents/`, `.claude/`, `.pax/home-assets/`, `docs/`), pinned by tests/unit/test_external_skill_patterns.py."
---

# Feature: external-skill-pattern-port

**Owner:** maintainer
**Created:** 2026-11-05
**Last updated:** 2026-12-23
**Repo(s):** ~/Projects/mahavishnu

## State — pick one

- [ ] **built** (code merged, no callers wired)
- [x] **wired** (entry-point exists; integration contract executed end-to-end)
- [ ] **adopted** (in active use by ≥1 user/workflow/agent)

**Corrected 2026-11-29 — the frontmatter carries this store's own
vocabulary.** On 2026-11-28 this entry's frontmatter was changed from
`status: wired` to `status: partial` because two generated indexes
disagreed: the feature-tracking row in `docs/plans/PLAN_INDEX.md`
rendered `wired` while the plan row in `docs/plans/EXECUTION_INDEX.md`
rendered the plan's own `status: partial` (ranked #8 open work,
priority high). That was the wrong fix. `partial` is a **plan-lifecycle**
value, not one of this store's four (`built | wired | adopted | deferred` — see `docs/schemas/document-frontmatter-v1.md` § "The
`docs/feature-tracking/` store"), so the change made the entry illegal
and put the frontmatter at odds with the State block above, which ticks
`**wired**`.

The two indexes never disagreed about a fact — they answered two
different questions with two different vocabularies. The plan's
`partial` says *the plan is not finished*; this entry's `wired` says
*the scope this entry covers is reachable*. Both are true. The entry's
`scope:` key names the slice it covers. On 2026-12-23 the scope was widened
from Phases 1-2 to Phases 1-5 when the plan closed; the entry stays `wired`
because reachable is what this store's vocabulary measures (adoption is not
claimed).

## Wiring checklist

- [x] Entry point registered (CLI command / MCP tool / FastAPI route / handler)
- [x] Trigger path identified (who calls this, and from where)
- [x] Returns / state updates land in expected destination
- [x] End-to-end smoke check documented (one command that proves it works)
- [x] Observability hook in place (log/metric/trace)
- [x] Rollback signal defined

## Built (yes/no)

yes — `scripts/audit_doc_drift.py`,
`.agents/skills/security-finding-gate/SKILL.md` (+ `.claude/` mirror), and
the Phase 3-5 patterns on `.agents/` and `.claude/` skills and agents,
`docs/plans/TEMPLATE.md`, `docs/specs/TEMPLATE.md`, and
`.pax/home-assets/skills/frontend-design/SKILL.md`, with their tests, are
merged.

## Wired (yes/no)

yes — the drift gate is invoked by
`tests/integration/test_ci_gates.py::TestCIGates::test_audit_doc_drift_gate`
against the live tree; the security finding gate is referenced by
`.agents/agents/api-security-specialist.md` and
`.agents/skills/multi-stage-code-review/SKILL.md` (with `.claude/` mirrors);
and each Phase 3-5 pattern is pinned by
`tests/unit/test_external_skill_patterns.py` on both copies of its surface.

## Trigger path

- Drift gate: `tests/integration/test_ci_gates.py::TestCIGates::test_audit_doc_drift_gate`
  invokes `scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json`
  as a subprocess with `cwd=REPO_ROOT`. Operators run the same command directly.
- Security finding gate: any agent whose task matches the skill description
  loads `.agents/skills/security-finding-gate/SKILL.md` (and its `.claude/`
  mirror); the `api-security-specialist` agent and the
  `multi-stage-code-review` workflow name it explicitly.
- Phase 3-5 patterns: `multi-stage-code-review`, `crackerjack-compliant-code`,
  `quality-strategist`, `security-auditor`, `api-security-specialist`,
  `authentication-specialist`, `frontend-design`, and the plan/spec templates
  are loaded by their owning harness or read from `docs/`; the unit test
  checks both `.agents/` and `.claude/` copies.

## Integration point

- Drift gate → writes `docs/audit-inventory/doc-drift-baseline.json` (the
  ratchet baseline) and, on demand, a markdown report via `--out`.
- Security finding gate → the reviewer's written finding list. No persistent
  state; the counts requirement makes the reviewer's output self-reporting.
- Phase 3-5 patterns → the instruction bodies under `.agents/`, `.claude/`,
  `.pax/home-assets/` and `docs/`; no persistent state.

## End-to-end check

```
python scripts/audit_doc_drift.py --baseline docs/audit-inventory/doc-drift-baseline.json --json
pytest tests/unit/test_security_finding_gate.py tests/unit/test_external_skill_patterns.py
```

The drift command currently exits 1 with 5 pre-existing errors on the main
checkout (2026-12-23 review) — and more in a fresh worktree because gitignored
files (`settings/local.yaml`, `docs/plans/.archive/`) exist only in the main
checkout. It is not a clean exit today; the baseline is unchanged by the
Phase 3-5 closeout. The two unit suites pass.

## Blocker

None. Phases 1-5 are implemented and pinned by tests. Publishing the
repo-tracked `.pax/home-assets` frontend-design change to the operator's
home directory is a separate, operator-visible step that was not performed.

The pre-existing drift findings are baselined rather than fixed; the baseline
gate exits 1 with 5 pre-existing errors on main today (and more in a fresh
worktree because gitignored local files are absent), so the command is not
currently green. The baseline is unchanged by this closeout.

## Next action

None — the plan is `complete` as of 2026-12-23. Optional operator follow-up:
publish `.pax/home-assets` when ready (`publish_home_assets.py --check` may
show unrelated drift that this entry does not fix).

## Related

- Plan: `docs/plans/2026-11-05-external-skill-pattern-port.md`
- Decision: `docs/decisions/2026-11-05-external-skill-pattern-port.md`
- Integration contract: `docs/plans/2026-11-05-external-skill-pattern-port.md`
  § 5, Phases 1-5
- Audit evidence: `docs/audit-inventory/doc-drift-baseline.json`

## How to save to Session-Buddy

After completing this file, persist a one-line summary to Session-Buddy
for cross-session retrieval by calling the Session-Buddy MCP tool
`store_reflection` with the following shape (replace the `<…>` values
from the fields above):

```python
mcp__session - buddy__store_reflection(
    content=(
        "Feature external-skill-pattern-port: state=wired, "
        "built=yes, wired=yes, "
        "blocker=none; Phases 1-5 closed 2026-12-23, "
        "next=none (optional: publish .pax/home-assets)"
    ),
    tags=["feature-tracking", "external-skill-pattern-port", "wire-up-state"],
)
```

That call returns a reflection ID; paste that ID into the section below
so the long-form record and the searchable reflection stay linked.

## Session-Buddy

- Reflection ID: `01a1aec6f3f17440868af32b6a8d1801`
- Saved at: 2026-11-06T02:54:08Z
