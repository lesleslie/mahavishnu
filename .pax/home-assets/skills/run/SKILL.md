---
name: run
description: Run the Crackerjack AI auto-fix workflow with tests, using the best available execution path
---

# /run

**Smart Crackerjack Execution with Intelligent Fallback**

Executes Crackerjack's AI-powered auto-fix workflow with session management and an automatic fallback strategy.

## Usage

```
/run [--debug]
```

### Arguments

- `--debug`: Run in the foreground with debug output visible (for troubleshooting)

## Description

Runs the Crackerjack quality pipeline with `--run-tests`, so formatters, tests, type checks, security and complexity analysis all run, and the detected issues are fixed by the AI agent. Auto-fix is on by default; `--ai-fix` is deprecated and no longer a flag. The run repeats until the quality gate is clean or the iteration limit is reached.

## Execution Strategy

Try these in order and stop at the first that succeeds.

### Phase 1: Session-Buddy path (preferred)

```python
session-buddy_session_buddy_crackerjack_run(
    command="all",          # semantic: test, lint, check, format, security, all
    args="--run-tests",     # extra flags; do NOT pass --ai-fix here
    ai_agent_mode=True,     # enables auto-fix (do not pass --ai-fix)
)
```

- **Benefits**: adds analytics, the learning system, progress tracking and session continuity
- **Fallback**: the direct Crackerjack path below

### Phase 2: Direct Crackerjack MCP

```python
crackerjack_crackerjack_execute(
    args="--run-tests",     # auto-fix is the default; do not pass --ai-fix
    kwargs="{}",          # execution_timeout defaults to 1200s when tests are requested
)
```

This returns a `job_id` immediately and runs in the background. Follow it with:

```python
crackerjack_crackerjack_get_job_progress(job_id="<job_id>")
```

- **Benefits**: reliable core functionality, full quality checks
- **Fallback**: the bash path below

### Phase 3: Bash fallback (emergency)

```bash
python -m crackerjack run --run-tests
```

- **Benefits**: always available, bypasses MCP issues entirely

## What It Does

**Iterative AI-Powered Auto-Fixing Process:**

1. **Fast Hooks**: formatting, basic checks, retry logic
1. **Test Suite**: comprehensive test execution and failure collection
1. **Quality Checks**: type checking, security, complexity analysis
1. **AI Fixing**: intelligent batch resolution of all detected issues
1. **Iteration**: repeat until the quality gate passes or max iterations are reached

## Notes

- Always include `--run-tests`; the quality gate is not meaningful without it.
- Crackerjack's AI auto-fix is enabled by default; `--ai-fix` is deprecated and must not be passed.
- Prefer the background MCP path for long runs and poll `crackerjack_get_job_progress`; use the bash path with `--debug` only when you need to see output inline.
- The merge gate for this repo is `crackerjack run -v -f` — never `-p`.
