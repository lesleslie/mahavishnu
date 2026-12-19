#!/bin/bash
# Block Claude Code tool calls that would delete tracked LICENSE/COPYING/NOTICE files.
# Implements Plan 4 §6 safeguard against false-intent patterns.
# Layer: AI-tool (this script) vs commit-layer (pre-commit hook).

set -euo pipefail

# Read JSON from stdin
INPUT=$(cat)

# Extract fields using python (most reliable for JSON parsing)
TOOL_NAME=$(echo "$INPUT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('tool_name',''))" 2>/dev/null || echo "")
COMMAND=$(echo "$INPUT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('tool_input',{}).get('command',''))" 2>/dev/null || echo "")
CWD=$(echo "$INPUT" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('cwd',''))" 2>/dev/null || echo "")

# Only check Bash commands (Edit/Write aren't direct file deletion tools)
if [ "$TOOL_NAME" != "Bash" ]; then
  exit 0
fi

# Skip if no command or cwd
if [ -z "$COMMAND" ] || [ -z "$CWD" ]; then
  exit 0
fi

# Skip if cwd is not a directory
if [ ! -d "$CWD" ]; then
  exit 0
fi

# Check if cwd has tracked protected files
PROTECTED_PATTERN='^(LICENSE|COPYING|NOTICE|README\.md|CLAUDE\.md|AGENTS\.md)$'
TRACKED_PROTECTED=$(cd "$CWD" 2>/dev/null && git ls-files 2>/dev/null | grep -E "$PROTECTED_PATTERN" || true)

if [ -z "$TRACKED_PROTECTED" ]; then
  # No tracked protected files - safe to proceed
  exit 0
fi

# Patterns that delete tracked files.
#
# Each `rm`/`git rm` pattern requires the protected filename to be the END of an
# argument (followed by whitespace, end-of-line, or shell metacharacter). This
# prevents false positives on filenames that *contain* the protected name as a
# substring but are not the canonical protected file (e.g.
# `rm -- CLAUDE.md.backup.json`). The prefix `rm .*PROTECTED` keeps the original
# broad-pre-match semantics; the end-anchor ($|[[:space:];&|]) is the actual fix.
#
# The previous unanchored patterns matched those long filenames as substrings,
# forcing subagents to bypass via `python3 -c "import os; os.remove(...)"` or
# `unlink`. Fixed 2026-08-17 — see memory note
# `license-guard-over-triggers-on-backup-filenames.md`.
DESTRUCTIVE_PATTERNS=(
  "rm .*LICENSE(\$|[[:space:];&|])"
  "rm .*COPYING(\$|[[:space:];&|])"
  "rm .*NOTICE(\$|[[:space:];&|])"
  "rm .*README\\.md(\$|[[:space:];&|])"
  "rm .*CLAUDE\\.md(\$|[[:space:];&|])"
  "rm .*AGENTS\\.md(\$|[[:space:];&|])"
  "git rm .*LICENSE(\$|[[:space:];&|])"
  "git rm .*COPYING(\$|[[:space:];&|])"
  "git rm .*NOTICE(\$|[[:space:];&|])"
)

# Bulk-delete guard.
#
# `find ... -delete`, `find ... -exec rm` and `xargs rm` used to be blocked
# wholesale, which stopped every scoped cleanup in any repo that tracks a
# README.md (all of them). They are only dangerous when the deletion can
# actually reach a protected file, so block when:
#
#   1. the command names a protected file, or
#   2. the find has no name/path filter (it matches every file), or
#   3. the filter matches everything ('*'), or
#   4. `xargs rm` is not fed by a scoped find.
#
# A scoped `find . -name '*.pyc' -delete` cannot reach LICENSE or README.md
# and is allowed through.
PROTECTED_ALT="(^|[^A-Za-z0-9_])(LICENSE|COPYING|NOTICE|README\.md|CLAUDE\.md|AGENTS\.md)([^A-Za-z0-9_]|\$)"
FIND_FILTER="-(name|iname|path|regex|iregex)[[:space:]]+[^[:space:]]+"
MATCHES_ALL="-name[[:space:]]+['\"]?\\*['\"]?([[:space:]]|\$)"

is_bulk_delete() {
  local cmd="$1"

  # Not a delete at all.
  if ! echo "$cmd" | grep -qE -- '(-delete|-exec[[:space:]]+(rm|unlink)|xargs[[:space:]]+(rm|unlink))'; then
    return 1
  fi

  # A protected file is named: always refuse.
  if echo "$cmd" | grep -qE -- "$PROTECTED_ALT"; then
    return 0
  fi

  # A filter that matches everything is still a bulk delete.
  if echo "$cmd" | grep -qE -- "$MATCHES_ALL"; then
    return 0
  fi

  # No name/path filter at all: the find matches every file.
  if echo "$cmd" | grep -qE 'find ' && ! echo "$cmd" | grep -qE -- "$FIND_FILTER"; then
    return 0
  fi

  # `xargs rm` with no scoped find feeding it: unknown scope, refuse.
  if echo "$cmd" | grep -qE 'xargs[[:space:]]+(rm|unlink)' && ! echo "$cmd" | grep -qE -- "$FIND_FILTER"; then
    return 0
  fi

  return 1
}

for pattern in "${DESTRUCTIVE_PATTERNS[@]}"; do
  if echo "$COMMAND" | grep -qE "$pattern"; then
    echo "BLOCKED: PreToolUse hook refuses commands that may delete tracked LICENSE/COPYING/NOTICE files" >&2
    echo "" >&2
    echo "Command: $COMMAND" >&2
    echo "" >&2
    echo "This is the AI-tool-layer safeguard from Plan 4 (license-false-intent-postmortem)." >&2
    echo "If the deletion is intentional, run with explicit user confirmation." >&2
    exit 2
  fi
done

if is_bulk_delete "$COMMAND"; then
  echo "BLOCKED: PreToolUse hook refuses bulk deletes that may remove tracked LICENSE/COPYING/NOTICE files" >&2
  echo "" >&2
  echo "Command: $COMMAND" >&2
  echo "" >&2
  echo "This is the AI-tool-layer safeguard from Plan 4 (license-false-intent-postmortem)." >&2
  echo "A scoped deletion (for example: find . -name '*.pyc' -delete) is allowed." >&2
  echo "If the deletion is intentional, run with explicit user confirmation." >&2
  exit 2
fi

exit 0
