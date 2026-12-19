---
name: run-quality-checks
description: Use when running Crackerjack quality gates or executing Python code quality checks. Use when user asks to check code quality, run tests, lint code, or validate Python projects. Use for AI-assisted issue fixing with Crackerjack agents.
---

# Run Quality Checks

## Available MCP Servers

| Server | Port | Context Mode | Relevant Tools | Default Timeout |
|--------|------|-------------|---------------|----------------|
| crackerjack | 8676 | summary | mcp\_\_crackerjack\_\_crackerjack_execute, mcp\_\_crackerjack\_\_crackerjack_get_comprehensive_status, mcp\_\_crackerjack\_\_crackerjack_analyze_errors | 120s |
| mahavishnu | 8680 | grep | mcp\_\_mahavishnu\_\_get_health | 60s |

Crackerjack provides unified quality enforcement through staged hooks. This skill guides you through running quality gates, interpreting results, and leveraging AI-powered auto-fixing.

**Core principle:** Run quality checks early and often, using AI agents to fix issues automatically before they become technical debt.

## When to Use

**Use when:**

- User asks to "check code quality", "run quality gates", "validate code"
- Before committing code or creating pull requests
- After implementing features or bug fixes
- Setting up quality enforcement for new projects
- Fixing quality issues with AI assistance

**Don't use when:**

- Manual code formatting (use IDE or `ruff format` directly)
- Running specific test suites without quality gates
- Non-Python projects (Crackerjack is Python-specific)

## Crackerjack Architecture

**Staged hooks, run in parallel within a stage:**

| Stage | Hooks | Purpose |
|-------|-------|---------|
| **Fast** | ruff-check, ruff-format, codespell, mdformat, trailing-whitespace, end-of-file-fixer, format-json, check-toml, check-yaml, check-json, check-ast, validate-regex-patterns, uv-lock, check-added-large-files, check-local-links, mcp-surface-guard, osv-scanner, tc-refs, no-conflict-markers | Formatting, lint, hygiene, dependency advisories |
| **Comprehensive** (auto-run) | ty, ty-ignore-syntax, semgrep, pyscn, betterleaks, refurb, creosote, check-jsonschema, linkcheckmd, lychee | Types, security, complexity, dead code, links |
| **Tests** | pytest (via `--run-tests` / `run-tests`), coverage ratchet | Test execution and coverage |

`complexipy` is registered but **disabled** — `pyscn` handles complexity in the
comprehensive stage. `gitleaks` is a disabled fallback for `betterleaks`, and
`pyrefly` is opt-in. pyright, bandit, pip-audit, skylos, zuban, vulture,
autotyping, detect-secrets and safety are not part of the hook set at all.

**Key Advantage:** the hooks in a stage run concurrently, so a full pass is seconds
rather than minutes. The type checker is `ty`; mypy is not part of the gate.

## Quick Reference

```bash
# Run all quality checks
crackerjack run

# Run with tests
crackerjack run --run-tests

# Restrict to one tool
crackerjack run --tool ruff

# Fast hooks only (no slow checks)
crackerjack run --fast

# Coverage
crackerjack run --coverage-status
crackerjack run --coverage-goal 88

# Server and job status
crackerjack mcp status
crackerjack run-state show
```

## Implementation

### Step 1: Run Quality Checks

**Basic execution:**

```bash
crackerjack run
```

**What happens:**

1. Discovers project configuration (pyproject.toml, setup.cfg, .crackerjack.toml)
2. Runs the hooks for the selected stage concurrently
3. Collects and aggregates results
4. Displays summary with pass/fail status
5. Exits with non-zero if any checks fail

**Via MCP:**

```python
# Run quality checks via MCP server
result = await mcp.call_tool("mcp__crackerjack__crackerjack_execute", {})

# Result includes:
# - Overall status (pass/fail)
# - Per-adapter results
# - Issues found
# - Suggestions for fixes
```

### Step 2: Interpret Results

**Result format:**

```
✅ ruff-format - PASSED
✅ ruff-check - PASSED
❌ ty - FAILED
   - module.py:42: invalid-argument-type
   - module.py:55: unresolved-reference
✅ semgrep - PASSED
⚠️  betterleaks - WARNINGS
   - module.py:100: hardcoded secret detected
✅ pytest - PASSED (32/32 tests)
   - Coverage: 87.3%
```

**Status meanings:**

- ✅ **PASSED** - All checks in the stage passed
- ❌ **FAILED** - Critical failures, must fix
- ⚠️ **WARNINGS** - Non-critical issues, should fix
- 🔒 **SKIPPED** - Hook not configured for project

### Step 3: AI Auto-Fix (Recommended)

**Enable AI fixing:**

```bash
crackerjack run --ai-debug
```

**How it works:**

1. Run quality checks normally
2. Identify fixable issues
3. Dispatch to specialized AI agents:
   - **RefactoringAgent** - Code structure and modernization
   - **SecurityAgent** - Security vulnerabilities
   - **PerformanceAgent** - Performance optimization
   - **TestAgent** - Test generation and improvement
   - **DocumentationAgent** - Documentation enhancement
4. Apply fixes automatically
5. Re-run checks to verify

**AI Agent Capabilities:**

| Agent | Fixes | Example |
|-------|-------|---------|
| RefactoringAgent | Code structure, modernization | Convert to f-strings, use dataclasses |
| SecurityAgent | Security vulnerabilities | SQL injection, XSS, hardcoded secrets |
| PerformanceAgent | Performance issues | Inefficient loops, missing caching |
| TestAgent | Test coverage | Generate missing tests, improve assertions |
| DocumentationAgent | Documentation | Add docstrings, improve comments |

### Step 4: Specific Check Execution

**Run only specific hooks:**

```bash
# Linting only
crackerjack run --tool ruff

# Type checking only
crackerjack run --tool ty

# Security scanning only
crackerjack run --tool semgrep

# Testing only
crackerjack run --run-tests
```

### Step 5: Coverage Management

**Run with coverage:**

```bash
crackerjack run --run-tests --coverage-status
```

**Coverage ratchet:** a CLI flag, not a pyproject key — `crackerjack run --coverage-ratchet`,
with `--coverage-goal <pct>` and `--coverage-status`. `[tool.crackerjack]` in `pyproject.toml`
holds namespaced sub-tables (`[tool.crackerjack.testing]`, `[tool.crackerjack.hooks]`, …);
a flat `coverage_ratchet` or `min_coverage` key there is not read.

**Result:**

```
✅ Test (pytest) - PASSED (32/32 tests)
   - Coverage: 87.3% (↑ from 85.1%)
   - Ratchet: ✅ Above minimum (80%)
```

## Quality Gates

**Pre-commit gate:**

```bash
# Runs fast checks only (no slow tests)
crackerjack run --fast
```

**CI/CD gate:**

```bash
# Full quality suite
crackerjack run --all
```

**Release gate:**

```bash
# Complete validation including packaging
crackerjack run --all patch
```

## Common Mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| **Running checks manually** | Slow, inconsistent execution | Use `crackerjack run` for unified execution |
| **Not using AI auto-fix** | Manual fixing takes hours | Enable `--ai-debug` for automatic fixes |
| **Ignoring coverage ratchet** | Coverage regresses over time | Enable `--coverage-ratchet` on the run |
| **Running hooks sequentially** | 5-10 minute execution time | The hooks in a stage run concurrently |
| **Fixing symptoms not root causes** | Same issues recur | Use AI agents to identify and fix root causes |

## Example Workflows

**Before Commit:**

```bash
# 1. Run quality checks
crackerjack run

# 2. If failed, fix the reported issues, then re-run
crackerjack run

# 3. Commit only when passing
git commit -m "feat: add feature"
```

**CI/CD Pipeline:**

```yaml
# .github/workflows/quality.yml
- name: Run Crackerjack
  run: crackerjack run --all
```

**New Project Setup:**

```bash
# 1. Create the project, then initialise crackerjack's own config
crackerjack docs init

# 2. Run quality checks
crackerjack run

# 3. Fix any issues with AI
crackerjack run --ai-debug
```

## Quality Metrics

**Crackerjack enforces these standards:**

| Metric | Threshold | Enforced By |
|--------|-----------|-------------|
| Test Coverage | ≥88% (`--cov-fail-under=88` in mahavishnu) | pytest-cov |
| Cyclomatic Complexity | ≤15 per function | pyscn (`complexipy` is registered but disabled) |
| Line Length | ≤88 characters | ruff |
| Type Safety | zero new diagnostics (`ty_max_errors_prod`) | ty |
| Security | zero high-severity issues | semgrep, osv-scanner, betterleaks |

## Related Skills

- **REQUIRED:** `test-driven-development` - Write tests before code
- **REQUIRED:** `verification-before-completion` - Validate before claiming work done
- `persistent-state` — Durable storage for quality metrics and adapter performance data (time-series tracking)
- `learn-from-errors` - Error learning after fixes (quality checks often surface errors that trigger this skill)

## Related Documentation

- [Crackerjack README](https://github.com/lesleslie/crackerjack) - Complete documentation
