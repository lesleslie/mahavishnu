#!/usr/bin/env bash
# mcp-supervisor.sh - Background health monitor for MCP servers
# Monitors MCP servers and auto-restarts on failure

set -euo pipefail

# Configuration
LOG_DIR="$HOME/.local/state/mcp/logs"
READY_DIR="$HOME/.local/state/mcp/ready"
STATE_FILE="$HOME/.local/state/mcp/mcp-state.json"
PID_FILE="$HOME/.local/state/mcp/mcp-supervisor.pid"
CHECK_INTERVAL=60
MAX_RESTARTS=3
RESTART_BACKOFF=30
# How long a server may hold a live process without answering before it is
# treated as wedged. A server that is still booting is NOT wedged, and
# restarting one is what killed a boot in progress: the process was
# SIGTERMed before it finished registering its tools, so it exited
# cleanly (no traceback) and launchd had to start it again from scratch.
# The mahavishnu server needs ~50s to import and register its tools before
# it binds its port, so this window has to be comfortably longer than the
# slowest boot in the fleet.
START_GRACE=180
# Bound both the TCP connect and the HTTP request, so one unresponsive
# service cannot stall the whole loop (and therefore delay every other
# server's check).
HEALTH_CONNECT_TIMEOUT=1
HEALTH_REQUEST_TIMEOUT=3
# Cap on a launchd log file before the supervisor truncates it in place.
# launchd holds StandardOutPath / StandardErrorPath open for the service's
# lifetime, so the file must be truncated in place (`: > file`); replacing
# it with mv would leave launchd writing to the unlinked old inode. OTLP
# export retries once grew these past 100 MB with no rotation at all.
LOG_MAX_BYTES=10485760

# MCP servers are NOT hand-maintained here. The authoritative registry is
# mahavishnu's config/mcp/servers.yaml, projected as one row per launcher
# service by `mahavishnu mcp launcher --view supervisor`:
#   service:port:priority:tool_profile
# (tool_profile is `-` when none). Bash 3.2 compatible: indexed array only.
MCP_SERVERS=()
MAHAVISHNU_CLI_PATH=""

# Resolve the mahavishnu CLI into MAHAVISHNU_CLI_PATH.
# Order: $MAHAVISHNU_CLI (if executable), PATH, ~/.local/bin, then the
# project venv. Fails loudly with a clear message when none resolves.
_resolve_mahavishnu_cli() {
    if [[ -n "${MAHAVISHNU_CLI:-}" && -x "${MAHAVISHNU_CLI}" ]]; then
        MAHAVISHNU_CLI_PATH="$MAHAVISHNU_CLI"
        return 0
    fi
    local candidate
    if candidate=$(command -v mahavishnu 2>/dev/null) && [[ -n "$candidate" ]]; then
        MAHAVISHNU_CLI_PATH="$candidate"
        return 0
    fi
    for candidate in "$HOME/.local/bin/mahavishnu" "$HOME/Projects/mahavishnu/.venv/bin/mahavishnu"; do
        if [[ -x "$candidate" ]]; then
            MAHAVISHNU_CLI_PATH="$candidate"
            return 0
        fi
    done
    echo "ERROR: mahavishnu CLI not found; set MAHAVISHNU_CLI or install mahavishnu" >&2
    return 1
}

# Load the registry-derived launcher rows into MCP_SERVERS.
_load_mcp_servers() {
    _resolve_mahavishnu_cli || return 1
    local output
    output=$("$MAHAVISHNU_CLI_PATH" mcp launcher --view supervisor) || {
        echo "ERROR: failed to read launcher projection: $MAHAVISHNU_CLI_PATH mcp launcher --view supervisor" >&2
        return 1
    }
    MCP_SERVERS=()
    local line
    local count=0
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then
            MCP_SERVERS+=("$line")
            count=$((count + 1))
        fi
    done <<< "$output"
    if [[ "$count" -eq 0 ]]; then
        echo "ERROR: launcher projection returned no MCP servers" >&2
        return 1
    fi
}

LOG_FILE="$LOG_DIR/mcp-supervisor.log"

# Logging
log() {
    local level=$1
    local msg=$2
    local timestamp
    timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
    echo "[$timestamp] [$level] $msg" >> "$LOG_FILE"
    if [[ "$level" == "ERROR" ]] || [[ "$level" == "WARN" ]]; then
        echo "[$level] $msg" >&2
    fi
}

# Truncate any launchd log larger than LOG_MAX_BYTES, in place so launchd's
# open descriptor keeps working.
rotate_logs() {
    local f size
    for f in "$LOG_DIR"/*.err "$LOG_DIR"/*.log; do
        [[ -f "$f" ]] || continue
        size=$(wc -c < "$f" 2>/dev/null | tr -d '[:space:]') || continue
        [[ -n "$size" ]] || continue
        if (( size > LOG_MAX_BYTES )); then
            : > "$f"
            log "INFO" "$(basename "$f"): truncated (${size} bytes > ${LOG_MAX_BYTES})"
        fi
    done
}

# Initialize state file
init_state() {
    if [[ ! -f "$STATE_FILE" ]]; then
        echo '{"servers":{}}' > "$STATE_FILE"
    fi
}

# Drop state entries for servers no longer present in the registry projection.
# The registry is authoritative, so a removed server must not linger in the
# supervisor's health state file after a supervisor restart.
prune_state() {
    init_state
    local known_json tmp_file
    known_json=$(printf '%s\n' "${MCP_SERVERS[@]}" | cut -d: -f1 | jq -R . | jq -s .)
    tmp_file="$STATE_FILE.tmp.$$"
    rm -f "$tmp_file"
    if jq --argjson known "$known_json" \
       '.servers |= with_entries(select(.key as $k | ($known | index($k)) != null))' \
       "$STATE_FILE" > "$tmp_file"; then
        mv "$tmp_file" "$STATE_FILE"
    else
        rm -f "$tmp_file"
    fi
}

# Update server state
update_state() {
    local name=$1
    local status=$2
    local port=$3
    local restart_count=${4:-0}
    local tool_profile=${5:--}

    # The temp file must live on the SAME filesystem as the state file:
    # `mktemp` writes to $TMPDIR, and a `mv` from there crosses devices,
    # which falls back to copy+delete and is NOT atomic. A reader could
    # then see a half-written state file. The supervisor is the only
    # writer, so a per-process suffix is unique enough.
    local tmp_file="$STATE_FILE.tmp.$$"
    rm -f "$tmp_file"

    jq --arg name "$name" \
       --arg status "$status" \
       --arg port "$port" \
       --argjson restart_count "$restart_count" \
       --arg tool_profile "$tool_profile" \
       --arg timestamp "$(date -u +"%Y-%m-%dT%H:%M:%SZ")" \
       '.servers[$name] = {
           "status": $status,
           "port": $port,
           "restart_count": $restart_count,
           "tool_profile": $tool_profile,
           "last_check": $timestamp
       }' "$STATE_FILE" > "$tmp_file"

    mv "$tmp_file" "$STATE_FILE"
}

# Get restart count from state
get_restart_count() {
    local name=$1
    jq -r --arg name "$name" '.servers[$name].restart_count // 0' "$STATE_FILE"
}

# Check if port is responding
check_port() {
    local port=$1
    nc -z -G "$HEALTH_CONNECT_TIMEOUT" localhost "$port" 2>/dev/null
}

# Check server health
check_server_health() {
    local name=$1
    local port=$2

    if check_port "$port"; then
        # Try HTTP health check if available. Bound both connection and total
        # request time so one unresponsive service cannot stall the supervisor.
        if curl --connect-timeout "$HEALTH_CONNECT_TIMEOUT" \
            --max-time "$HEALTH_REQUEST_TIMEOUT" \
            -s -o /dev/null -w "%{http_code}" \
            "http://localhost:$port/health" 2>/dev/null | grep -q "200"; then
            return 0
        fi
        # Fallback to TCP check
        return 0
    fi
    return 1
}

# The launchd job's PID, empty when the job is not running or not loaded.
#
# "Running" means the launchd job is up, which for a healthcheck-wrapped
# server covers the whole lifetime of the launch -- including the import
# phase, before the port is bound. That is exactly the window the restart
# below used to kill.
launchd_job_pid() {
    local name=$1
    local label="com.mcp.${name}"
    local out=""
    out=$(launchctl print "gui/$(id -u)/${label}" 2>/dev/null) || return 0
    printf '%s' "$(printf '%s\n' "$out" | grep -m1 $'\t'"pid = " | awk '{print $3}')"
}

# How long the given process has been running, in seconds. 0 when the
# process is gone or its start time cannot be read.
process_age_seconds() {
    local pid=$1
    local lstart="" epoch=""
    lstart=$(ps -o lstart= -p "$pid" 2>/dev/null | tr -s ' ') || lstart=""
    if [[ -z "$lstart" ]]; then
        echo 0
        return 0
    fi
    epoch=$(date -j -f "%a %b %e %H:%M:%S %Y" "$lstart" +%s 2>/dev/null) || epoch=""
    if [[ -z "$epoch" ]]; then
        echo 0
        return 0
    fi
    echo $(( $(date +%s) - epoch ))
}

# Restart a failed server
restart_server() {
    local name=$1
    local tool_profile=${2:--}
    local restart_count
    restart_count=$(get_restart_count "$name")

    if [[ $restart_count -ge $MAX_RESTARTS ]]; then
        log "ERROR" "$name: Max restarts ($MAX_RESTARTS) reached, giving up"
        return 1
    fi

    log "INFO" "$name: Attempting restart ($((restart_count + 1))/$MAX_RESTARTS)"

    # Use mcp-ctl to restart
    if command -v mcp-ctl &>/dev/null; then
        if mcp-ctl restart "$name" 2>/dev/null; then
            ((restart_count++))
            update_state "$name" "restarting" "" "$restart_count" "$tool_profile"
            log "INFO" "$name: Restart initiated"
            return 0
        fi
    fi

    # Fallback: use launchctl directly
    local label="com.mcp.${name}"
    if launchctl print "gui/$(id -u)/${label}" &>/dev/null; then
        launchctl kickstart -k "gui/$(id -u)/${label}" 2>/dev/null || true
        ((restart_count++))
        update_state "$name" "restarting" "" "$restart_count" "$tool_profile"
        log "INFO" "$name: Restart via launchctl initiated"
        return 0
    fi

    log "ERROR" "$name: Could not restart - service not loaded"
    return 1
}

# Health check loop
health_check_loop() {
    _load_mcp_servers || exit 1
    prune_state
    log "INFO" "MCP Supervisor started (PID: $$)"
    echo $$ > "$PID_FILE"
    rotate_logs

    while true; do
        rotate_logs
        for entry in "${MCP_SERVERS[@]}"; do
            IFS=':' read -r name port priority tool_profile <<< "$entry"
            # Contract: tool_profile is `-` when the registry declares none.
            if [[ -z "$tool_profile" ]]; then
                tool_profile="-"
            fi

            if check_server_health "$name" "$port"; then
                # Server is healthy - reset restart count
                local current_count
                current_count=$(get_restart_count "$name")
                if [[ $current_count -gt 0 ]]; then
                    update_state "$name" "healthy" "$port" 0 "$tool_profile"
                    log "INFO" "$name: Recovered, reset restart count"
                else
                    update_state "$name" "healthy" "$port" 0 "$tool_profile"
                fi
            else
                # Server is unhealthy
                local status
                status=$(jq -r --arg name "$name" '.servers[$name].status // "unknown"' "$STATE_FILE")

                # A live process whose port is still closed is a server that
                # is BOOTING, not one that failed. Restarting it here is
                # what killed a boot in progress: the process was SIGTERMed
                # before it finished registering its tools, so it exited
                # cleanly with no traceback and launchd had to start it
                # again from scratch. Give a young process its grace period
                # before deciding it is wedged.
                local job_pid=""
                local age=0
                job_pid=$(launchd_job_pid "$name") || job_pid=""
                if [[ -n "$job_pid" ]]; then
                    age=$(process_age_seconds "$job_pid")
                    if (( age < START_GRACE )); then
                        log "INFO" "$name: pid $job_pid is ${age}s old and port $port has no answer yet — starting, not restarting (grace ${START_GRACE}s)"
                        update_state "$name" "starting" "$port" "$(get_restart_count "$name")" "$tool_profile"
                        continue
                    fi
                    log "WARN" "$name: pid $job_pid is ${age}s old and port $port still has no answer — treating as wedged"
                fi

                if [[ "$status" == "healthy" ]] || [[ "$status" == "unknown" ]] || [[ "$status" == "starting" ]]; then
                    log "WARN" "$name: Health check failed on port $port"
                    update_state "$name" "unhealthy" "$port" 0 "$tool_profile"

                    # Attempt restart for critical servers (priority 1-2)
                    if [[ $priority -le 2 ]]; then
                        restart_server "$name" "$tool_profile"
                    fi
                fi
            fi
        done

        sleep "$CHECK_INTERVAL"
    done
}

# Cleanup on exit
cleanup() {
    log "INFO" "MCP Supervisor shutting down"
    rm -f "$PID_FILE"
    exit 0
}

# Check if already running
check_running() {
    if [[ -f "$PID_FILE" ]]; then
        local pid
        pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            echo "MCP Supervisor already running (PID: $pid)"
            exit 1
        fi
        rm -f "$PID_FILE"
    fi
}

# Commands
case "${1:-}" in
    start)
        check_running
        mkdir -p "$LOG_DIR" "$READY_DIR" "$(dirname "$STATE_FILE")"
        init_state
        trap cleanup SIGINT SIGTERM
        health_check_loop
        ;;
    stop)
        if [[ -f "$PID_FILE" ]]; then
            kill "$(cat "$PID_FILE")" 2>/dev/null || true
            rm -f "$PID_FILE"
            echo "MCP Supervisor stopped"
        else
            echo "MCP Supervisor not running"
        fi
        ;;
    status)
        if [[ -f "$PID_FILE" ]]; then
            local pid
            pid=$(cat "$PID_FILE")
            if kill -0 "$pid" 2>/dev/null; then
                echo "MCP Supervisor running (PID: $pid)"
                if [[ -f "$STATE_FILE" ]]; then
                    echo ""
                    echo "Server State:"
                    jq -r '.servers | to_entries[] | "\(.key): \(.value.status) (restarts: \(.value.restart_count))"' "$STATE_FILE" 2>/dev/null || echo "No state data"
                fi
            else
                echo "MCP Supervisor not running (stale PID file)"
            fi
        else
            echo "MCP Supervisor not running"
        fi
        ;;
    logs)
        tail -f "$LOG_FILE"
        ;;
    *)
        cat << EOF
MCP Supervisor - Background health monitor

Usage: $0 <command>

Commands:
    start   Start the supervisor daemon
    stop    Stop the supervisor daemon
    status  Check supervisor status
    logs    Tail supervisor logs

The supervisor monitors all MCP servers and auto-restarts
critical servers (priority 1-2) on failure.
EOF
        ;;
esac
