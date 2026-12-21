#!/bin/sh
# Create/update the isolated venv used by the iTerm2 helper.
set -eu
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if ! command -v uv >/dev/null 2>&1; then
  echo "setup.sh: uv is required to create the helper environment" >&2
  exit 1
fi
uv venv --clear --python 3.14 "$dir/venv"
uv pip install --python "$dir/venv/bin/python" "iterm2>=2.33"
echo "iTerm2 helper environment ready: $dir/venv"
