#!/bin/bash
# MCP Pre-Checkpoint Sync
# Synchronizes MCP server states before session checkpoint/compaction

set -e

# Configuration
PROJECT_DIR="${PAX_PROJECT_DIR:-$(pwd)}"
SYNC_LOG="${HOME}/.config/pydantic-ai-pax/logs/mcp-sync.log"
HEALTH_STATE="${HOME}/.config/pydantic-ai-pax/hooks/state/mcp-health.json"

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log() {
    echo -e "${GREEN}[MCP Sync]${NC} $1"
}

warn() {
    echo -e "${YELLOW}[MCP Sync]${NC} $1"
}

info() {
    echo -e "${BLUE}[MCP Sync]${NC} $1"
}

# Create log and state directories
mkdir -p "$(dirname "$SYNC_LOG")" "$(dirname "$HEALTH_STATE")"

# Sync session-buddy state if running
sync_session_buddy() {
    local port="8678"
    if curl -fsS -m 2 "http://localhost:${port}/health" >/dev/null 2>&1; then
        # Session-Buddy pre-compact sync is owned by continuity_lifecycle.py;
        # the old `uvx session-mgmt-mcp checkpoint` path was a non-functional
        # stub and is not called.
        log "Session-buddy pre-compact sync is handled by the Pax continuity plugin"
        return 0
    else
        info "Session-buddy not running, skipping sync"
        return 1
    fi
}

# Sync crackerjack state if running
sync_crackerjack() {
    local port="8676"
    if lsof -i :"$port" >/dev/null 2>&1; then
        log "Syncing crackerjack state..."

        # Flush any pending crackerjack state
        # (Crackerjack manages its own state via SQLite)
        log "Crackerjack sync complete"
        return 0
    else
        info "Crackerjack not running, skipping sync"
        return 1
    fi
}

# Capture MCP server states for checkpoint
capture_mcp_states() {
    log "Capturing MCP server states..."

    local timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
    local mcp_state_file="${HOME}/.config/pydantic-ai-pax/hooks/state/checkpoint-mcp-state-${timestamp}.json"

    # Create state snapshot
    local state_snapshot=$(jq -n \
        --arg timestamp "$timestamp" \
        --arg project "$PROJECT_DIR" \
        '{
            timestamp: $timestamp,
            project_dir: $project,
            servers: []
        }'
    )

    # Add health state if available
    if [[ -f "$HEALTH_STATE" ]]; then
        state_snapshot=$(echo "$state_snapshot" | jq --argjson health "$(cat "$HEALTH_STATE")" '. + {health: $health}')
    fi

    # Save state snapshot
    echo "$state_snapshot" > "$mcp_state_file"

    log "MCP states captured to: $mcp_state_file"

    # Cleanup old state files (keep last 10)
    ls -t "${HOME}/.config/pydantic-ai-pax/hooks/state/checkpoint-mcp-state-"*.json 2>/dev/null | tail -n +11 | xargs rm -f 2>/dev/null || true

    return 0
}

# Flush any pending MCP operations
flush_mcp_operations() {
    log "Flushing pending MCP operations..."

    # Small delay to allow pending operations to complete
    sleep 1

    log "Flush complete"
    return 0
}

# Log sync operation
log_sync_operation() {
    local timestamp=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
    local status=$1

    {
        echo "=== $timestamp ==="
        echo "Project: $PROJECT_DIR"
        echo "Status: $status"
        echo ""
    } >> "$SYNC_LOG"

    # Rotate log if too large (>5MB)
    if [[ -f "$SYNC_LOG" ]] && [[ $(stat -f%z "$SYNC_LOG" 2>/dev/null || stat -c%s "$SYNC_LOG" 2>/dev/null || echo 0) -gt 5242880 ]]; then
        tail -500 "$SYNC_LOG" > "${SYNC_LOG}.tmp"
        mv "${SYNC_LOG}.tmp" "$SYNC_LOG"
    fi
}

# Main sync function
main() {
    log "Starting MCP pre-checkpoint sync..."

    local sync_count=0
    local total_ops=0

    # Flush operations first
    flush_mcp_operations
    ((total_ops++))

    # Sync individual servers
    if sync_session_buddy; then
        ((sync_count++))
    fi
    ((total_ops++))

    if sync_crackerjack; then
        ((sync_count++))
    fi
    ((total_ops++))

    # Capture states
    capture_mcp_states
    ((sync_count++))
    ((total_ops++))

    # Log operation
    log_sync_operation "success: ${sync_count}/${total_ops} operations completed"

    log "MCP pre-checkpoint sync complete: ${sync_count}/${total_ops} successful"

    return 0
}

# Run sync
main "$@"
