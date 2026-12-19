#!/bin/bash
# Run the ported MCP health monitor detached so session_start never waits on port probes.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
nohup /bin/bash "$DIR/mcp-health-monitor.sh" >/dev/null 2>&1 &
disown 2>/dev/null || true
exit 0
