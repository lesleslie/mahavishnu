#!/usr/bin/env bash
# SessionStart hook for the ported superpowers skills: injects using-superpowers directions.
set -euo pipefail
skill="$HOME/.agents/skills/using-superpowers/SKILL.md"
[ -r "$skill" ] || exit 0
python3 - "$skill" <<'PY'
import json, pathlib, sys
text = pathlib.Path(sys.argv[1]).read_text()
context = (
    "<EXTREMELY_IMPORTANT>\n"
    "You have superpowers.\n\n"
    "Below is the content of your `using-superpowers` skill. Load any other skill by its bare name "
    "with `load_capability` (no namespace prefix); see references/pax-tools.md for Pax equivalents.\n\n"
    + text
    + "\n</EXTREMELY_IMPORTANT>"
)
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}))
PY
