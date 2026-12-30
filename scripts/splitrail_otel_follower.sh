#!/usr/bin/env bash
# Purpose: start Splitrail's OTel follower only after checking Akosha's OTLP/HTTP endpoint answers.
# req: REQ-SPLITRAIL-003
#
# Usage: scripts/splitrail_otel_follower.sh [endpoint]
#   endpoint defaults to $SPLITRAIL_OTEL_ENDPOINT or http://127.0.0.1:4318.
# Extra args after the endpoint are passed through to `splitrail otel serve`.

set -euo pipefail

ENDPOINT="${SPLITRAIL_OTEL_ENDPOINT:-http://127.0.0.1:4318}"
if [[ $# -gt 0 && "$1" != --* ]]; then
    ENDPOINT="$1"
    shift
fi

case "$ENDPOINT" in
    http://* | https://*) ;;
    *)
        echo "splitrail_otel_follower: endpoint '$ENDPOINT' must start with http:// or https://" >&2
        exit 1
        ;;
esac

if ! command -v splitrail >/dev/null 2>&1; then
    echo "splitrail_otel_follower: splitrail not found on PATH (need 3.13.3+)" >&2
    exit 1
fi

probe_err="$(curl -sS --max-time 2 -o /dev/null "$ENDPOINT" 2>&1)" || {
    echo "splitrail_otel_follower: OTLP endpoint $ENDPOINT is not reachable: $probe_err" >&2
    echo "start Akosha's OTLP receiver first (127.0.0.1:4318) and retry." >&2
    exit 1
}

if [[ ! -f "$HOME/.splitrail.toml" ]]; then
    echo "splitrail_otel_follower: warning: $HOME/.splitrail.toml is missing;" >&2
    echo "run 'splitrail config init' and configure [otel] (see docs/runbooks/SPLITRAIL_AGENT_COST_TELEMETRY.md)." >&2
fi

exec splitrail otel serve --endpoint "$ENDPOINT" ${1+"$@"}
