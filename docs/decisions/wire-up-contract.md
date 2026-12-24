---
status: active
role: canonical
kind: decision
date: 2026-07-16
last_reviewed: 2026-11-22
topic: wire-up-contract
---

# Wire-up contract

## Context

Mahavishnu has shipped features whose code merged but whose entry points
were never registered: no CLI command, no MCP tool, no workflow handler,
no FastAPI route. The implementation was correct and tested, but no
production path called it — a "built but not wired" failure mode.

The gap was structural: existing plan templates (`docs/plans/`) do not
require an integration section, the feature delivery workflow
(`.claude/skills/feature-delivery-lifecycle/SKILL.md`) had
no Wiring phase, and CLAUDE.md contained no rule tying plan completion
to wiring evidence.

## Decision rule

1. **Every plan uses `docs/plans/TEMPLATE.md`.** No plan is "done" if
   any phase deliverable lacks an Integration Contract block.
2. **Every Integration Contract specifies**:
   - **Triggered from** — the exact entry point (CLI command path, MCP
     tool name, HTTP route, scheduler, or upstream caller).
   - **Returns to / updates** — the destination state, store, or
     downstream artifact that the wired code mutates.
   - **Demonstrable by** — one concrete check (CLI command, HTTP
     request, log line, or test name) that proves the wiring works
     end-to-end. If you cannot name the check, the wiring does not
     exist.
   - **Rollback signal** — a log line, metric threshold, or alert that
     tells the operator to revert.
   - **Observability added** — the OTel span, metric, or log line that
     makes this wiring visible in production.
3. **Run `python scripts/audit_orphans.py` before declaring a feature
   complete.** Treat zero-caller symbols reported within the lookback
   window as either (a) wires that need connecting, or (b) code that
   should be removed. Both are acceptable; silent orphans are not.
4. **Track `{built, wired, adopted}` state** for every feature in
   `docs/feature-tracking/<slug>.md` (template at
   `docs/feature-tracking/TEMPLATE.md`). Persist a one-line state
   summary to Session-Buddy via `mcp__session-buddy__session_buddy_store_reflection`
   with tags `["feature-tracking", "<slug>", "wire-up-state"]`.
5. **Follow the `feature-delivery-lifecycle` workflow** which now
   includes a Wiring phase between Design and Validate. The
   phase-boundary review gate is
   `task-orchestration-review` — a separate
   workflow invoked *at* a phase boundary, not a sub-step inside the
   Wiring phase. At Wiring → Validate it runs the full reviewer
   roster; at Design → Wiring it runs the security review.
6. **The contract block's linkage line has one canonical form:**
   `- **Fulfils**: REQ-...`, as `docs/plans/TEMPLATE.md` mandates it.
   Any other spelling of the label — `**Fulfills:**`, `**REQ:**`, or a
   requirement ID mentioned in prose — is label drift, and
   `scripts/audit_contract_requirements.py` reports it as such. A phase
   in a plan that declares no requirements says `n/a` with a rationale
   instead.

## Integration contract — additional requirements (added 2026-09-14)

These requirements are co-delivered with every active plan's REQ
entries. They were added in response to the convergent pattern
("file:line citation drift + governance doc gaps + wire-up-vs-prod
drift") surfaced during the
`2026-09-14-bodai-serverless-readiness-and-component-substitution`
reviewer fanout. Reviewers flagged these as structural, not cosmetic.

1. **Exact file:line citations are verified at plan-promotion time.**
   Every `REQ-XXX-NNN` entry that references code must cite a path
   and line number. The audit invariant is: "the file path resolves
   AND the cited symbol is within 2 lines of the cited position
   (for surgical citations of inline references), or within 5 lines
   only at class/function boundaries where 2 lines is impractical."
   Drift past the applicable bound is a plan-doc bug; fix the plan,
   not the code (unless the cited code has legitimately moved, in
   which case update both atomically).

   **CI guard test** (added Phase 9 of the serverless-readiness
   plan): `pytest tests/test_plan_citations.py` greps every active
   plan's REQ citations, asserts the file exists, and asserts the
   symbol is near the cited line. Failure on promotion gates the
   `status: draft → active` transition.

2. **Cross-component imports must show direction of dependency.**
   Every REQ that touches state shared between Bodai components
   (Mahavishnu, Akosha, Session-Buddy, Crackerjack, Oneiric) must
   include a one-line dependency diagram (`A → B (MCP)` or
   `A → B (Oneiric adapter)`). Akosha → Mahavishnu imports (the
   inverted case) are forbidden except via MCP/HTTP. Phase 6 of
   the serverless-readiness plan verifies this for every remaining
   cross-component import.

3. **Governance doc amendments are co-delivered, not follow-up.**
   If a REQ changes a decision in `docs/decisions/` or
   `docs/adr/`, the amendment is part of the REQ's exit criteria.
   The plan must include the inline diff for the amendment and the
   amendment lands in the same commit as the REQ implementation.

4. **Audit scripts are runnable end-to-end.** Every audit script
   in `scripts/audit_*.py` must (a) run in \<60s on the Mahavishnu
   repo, (b) exit non-zero on violations, (c) emit structured
   output with `file:line + description`. Disabled or stub audit
   scripts are treated as missing audit posture.

5. **A requirement implemented in a sibling repo carries a marker
   there** (added 2026-11-22).

   A REQ entry may declare `implementation_repo: <name>` to say the
   implementation lives in another Bodai repository. The declaration
   is an assertion, and `scripts/audit_requirements.py` confirms it
   by finding the requirement id in that repo's source.

   **The marker.** A comment, docstring or pytest marker carrying the
   id, in the shape the fleet already uses:

   ```python
   # req: REQ-GREENBASE-004 — the deprecation sentinel and the
   mcp_common/config/base.py:25
   ```

   **Where it goes.** On the **test** where one exists, because the
   test is the evidence and the source comment is the claim. On the
   source site when no test covers the requirement.

   **A requirement with no code site must not declare
   `implementation_repo` at all.** A pure process rule — "the suites run
   one repo at a time" with no enforcing code — has no line of code to
   point at. Stamping it anyway would make the audit green and the
   requirement unverifiable, which is worse than the gap it fixes. Such
   a requirement names the document that *is* its evidence (a runbook, a
   decision) in its `anchor`, and a test pins that anchor document and
   its id — the audit does not parse `anchor` itself.

   **A process rule enforced by executable code may declare
   `implementation_repo` and anchor to that code.** The fleet baseline
   gate (`scripts/fleet_baseline_verify.py`) is the canonical example:
   it is a `.py` source file in `mahavishnu`, it carries the marker, so
   the existing audit confirms it, and the `anchor` field records the
   exact script the tests load and check.

   **Two failure modes, two buckets.** The audit reports a missing
   clone and a missing marker separately, because the fixes differ: a
   missing clone is the operator's environment; a missing marker is a
   gap in the repo.

## Examples

**Bad** (built but not wired):

```python
# mahavishnu/cli/experiments_cli.py
def run_experiment(config: ExperimentConfig) -> Result:
    """Execute an A/B experiment configuration."""
    ...
```

- No `@app.command(...)` registration → not exposed via the CLI.
- No call site in `mahavishnu/_main_cli.py` or any workflow orchestrator.
- `scripts/audit_orphans.py` reports `run_experiment` as a recent
  zero-caller symbol.

**Good** (built AND wired):

```python
# mahavishnu/cli/experiments_cli.py
@app.command("run")
def run_experiment(config_path: Path) -> None:
    """Execute an A/B experiment configuration."""
    config = ExperimentConfig.load(config_path)
    result = asyncio.run(experiment_runtime.run(config))
    typer.echo(result.summary())
```

- Registered as `mahavishnu experiment run <config>` (Triggered from).
- Result lands in `mahavishnu/state/experiments.db` (Returns to).
- Demonstrable by: `mahavishnu experiment run configs/demo.yaml`
  (Demonstrable by).
- Rollback signal: `experiments.run.duration.p99 > 30s` alert
  (Rollback signal).
- Observability added: OTel span `experiment.run` with attribute
  `experiment.id` (Observability added).

## References

- `docs/plans/TEMPLATE.md` — required template
- `docs/feature-tracking/TEMPLATE.md` — feature-state template
- `scripts/audit_orphans.py` — orphan-detection script
- `.claude/skills/feature-delivery-lifecycle/SKILL.md` —
  workflow with Wiring phase
- `CLAUDE.md` § Process Discipline — user-facing summary

## Status <!-- legacy status: Active — see YAML frontmatter -->

Established 2026-07-07. Supersedes the absence of any prior rule on
this topic.
