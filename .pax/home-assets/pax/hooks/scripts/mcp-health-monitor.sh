#!/usr/bin/env bash
# MCP Server Health Monitor
# Monitors health of all running MCP servers and logs status

# Ensure we're using bash
if [ -z "$BASH_VERSION" ]; then
    exec /usr/bin/env bash "$0" "$@"
fi

set -e

# Configuration
PROJECT_DIR="${PAX_PROJECT_DIR:-$(pwd)}"
HEALTH_LOG="${HOME}/.config/pydantic-ai-pax/logs/mcp-health.log"
HEALTH_STATE="${HOME}/.config/pydantic-ai-pax/hooks/state/mcp-health.json"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log() {
    echo -e "${GREEN}[MCP Health]${NC} $1"
}

warn() {
    echo -e "${YELLOW}[MCP Health]${NC} $1"
}

error() {
    echo -e "${RED}[MCP Health]${NC} $1"
}

# Create directories
mkdir -p "$(dirname "$HEALTH_LOG")" "$(dirname "$HEALTH_STATE")"

# MCP servers to monitor (name:port pairs)
# Using bash associative array
MCP_SERVERS=(
    "crackerjack:8676"
    "session-buddy:8678"
    "akosha:8682"
    "dhara:8683"
    "mahavishnu:8680"
    "excalidraw:3032"
    "mermaid:3033"
    "chart-antv:3036"
    "grafana:3035"
    "raindropio:3034"
    "unifi:3038"
    "mailgun-mcp:3039"
    "opera-cloud:3037"
    "graphics:3040"
    "porkbun-dns:3042"
    "porkbun-domain:3043"
    "n8n:3044"
    "neo4j:3045"
    "synxis-crs:3046"
    "synxis-pms:3047"
)

# Check if a port is responsive
check_port() {
    local port=$1
    local timeout=${2:-2}

    # Try to connect to the port
    if command -v nc >/dev/null 2>&1; then
        nc -z -w "$timeout" 127.0.0.1 "$port" 2>/dev/null
        return $?
    elif command -v lsof >/dev/null 2>&1; then
        lsof -i :"$port" >/dev/null 2>&1
        return $?
    else
        # Fallback to /dev/tcp probe
        (echo >/dev/tcp/127.0.0.1/"$port") 2>/dev/null
        return $?
    fi
}

# Get process info for a port
get_process_info() {
    local port=$1
    lsof -i :"$port" -P -n 2>/dev/null | tail -n +2 | awk '{print $1, $2, $9}' | head -1
}

# Check server health
check_server_health() {
    local name=$1
    local port=$2
    local status="unknown"
    local pid=""
    local command=""
    local cpu=""
    local memory=""

    # Check if port is responsive
    if check_port "$port"; then
        status="healthy"

        # Get process info
        local proc_info=$(get_process_info "$port")
        if [[ -n "$proc_info" ]]; then
            pid=$(echo "$proc_info" | awk '{print $2}')
            command=$(echo "$proc_info" | awk '{print $3}')

            # Get CPU and memory usage
            if [[ -n "$pid" ]]; then
                local stats=$(ps -p "$pid" -o %cpu,rss 2>/dev/null | tail -1)
                cpu=$(echo "$stats" | awk '{print $1}')
                memory=$(echo "$stats" | awk '{print $2 / 1024}')  # Convert to MB
            fi
        fi
    else
        status="unhealthy"
    fi

    # Output as JSON
    jq -n \
        --arg name "$name" \
        --arg port "$port" \
        --arg status "$status" \
        --arg pid "$pid" \
        --arg command "$command" \
        --arg cpu "${cpu:-0}" \
        --arg memory "${memory:-0}" \
        '{
            name: $name,
            port: $port,
            status: $status,
            pid: $pid,
            command: $command,
            cpu: ($cpu | tonumber),
            memory_mb: ($memory | tonumber),
            timestamp: (now | todate)
        }'
}

# Main health check
main() {
    local timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
    local overall_status="healthy"
    local health_report=()

    log "Starting MCP server health check..."

    # Check each server
    for server_spec in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r server port <<< "$server_spec"
        local health=$(check_server_health "$server" "$port")
        health_report+=("$health")

        local server_status=$(echo "$health" | jq -r '.status')
        if [[ "$server_status" != "healthy" ]]; then
            overall_status="degraded"
            warn "$server is $server_status (port $port)"
        else
            log "$server is healthy (port $port)"
        fi
    done

    # Build JSON report
    local report_json=$(jq -n \
        --arg timestamp "$timestamp" \
        --arg status "$overall_status" \
        --argjson servers "$(echo "${health_report[@]}" | jq -s '.')" \
        '{
            timestamp: $timestamp,
            overall_status: $status,
            servers: $servers
        }'
    )

    # Save health state
    echo "$report_json" > "$HEALTH_STATE"

    # Log to file
    {
        echo "=== $timestamp ==="
        echo "$report_json"
        echo ""
    } >> "$HEALTH_LOG"

    # Rotate log if too large (>10MB)
    if [[ -f "$HEALTH_LOG" ]] && [[ $(stat -f%z "$HEALTH_LOG" 2>/dev/null || stat -c%s "$HEALTH_LOG" 2>/dev/null || echo 0) -gt 10485760 ]]; then
        tail -1000 "$HEALTH_LOG" > "${HEALTH_LOG}.tmp"
        mv "${HEALTH_LOG}.tmp" "$HEALTH_LOG"
    fi

    # Output summary
    local healthy_count=$(echo "$report_json" | jq '[.servers[] | select(.status == "healthy")] | length')
    local total_count=$(echo "$report_json" | jq '.servers | length')

    log "Health check complete: $healthy_count/$total_count servers healthy"

    # Return exit code based on overall status
    if [[ "$overall_status" == "healthy" ]]; then
        return 0
    else
        return 1
    fi
}

# Run health check
main "$@"
