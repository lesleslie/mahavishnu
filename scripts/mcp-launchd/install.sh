#!/usr/bin/env bash
# install-mcp-launchd.sh - One-click setup for MCP launchd services

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCHAGENTS_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/.local/state/mcp/logs"
READY_DIR="$HOME/.local/state/mcp/ready"
BIN_DIR="$HOME/.local/bin"
# Canonical runtime home for the launcher scripts. The source of truth is
# this repo's scripts/mcp-launchd/; install copies them here so a launchd
# job or a PATH symlink never points into a git checkout.
INSTALL_DIR="$HOME/.local/state/mcp/scripts/mcp-launchd"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[OK]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Create directories
create_directories() {
    log_info "Creating directories..."
    mkdir -p "$LAUNCHAGENTS_DIR"
    mkdir -p "$LOG_DIR"
    mkdir -p "$READY_DIR"
    mkdir -p "$BIN_DIR"
    mkdir -p "$(dirname "$LOG_DIR")/state"
    log_success "Directories created"
}

# Install the launcher scripts and their PATH symlinks
install_scripts() {
    log_info "Installing MCP launcher scripts..."

    mkdir -p "$INSTALL_DIR"
    cp "$SCRIPT_DIR/mcp-ctl.sh" "$SCRIPT_DIR/mcp-supervisor.sh" "$INSTALL_DIR/"
    chmod +x "$INSTALL_DIR/mcp-ctl.sh" "$INSTALL_DIR/mcp-supervisor.sh"
    ln -sf "$INSTALL_DIR/mcp-ctl.sh" "$BIN_DIR/mcp-ctl"
    ln -sf "$INSTALL_DIR/mcp-supervisor.sh" "$BIN_DIR/mcp-supervisor"

    # The healthcheck wrapper lives one directory up (scripts/) and is
    # deployed beside the launcher scripts where the plists expect it.
    if [[ -f "$SCRIPT_DIR/../launch_with_healthcheck.sh" ]]; then
        mkdir -p "$(dirname "$INSTALL_DIR")"
        cp "$SCRIPT_DIR/../launch_with_healthcheck.sh" "$(dirname "$INSTALL_DIR")/launch_with_healthcheck.sh"
        chmod +x "$(dirname "$INSTALL_DIR")/launch_with_healthcheck.sh"
    fi

    # Add to PATH if needed
    if ! echo "$PATH" | grep -q "$BIN_DIR"; then
        log_warn "Add $BIN_DIR to your PATH for mcp-ctl access"
    fi

    log_success "Launcher scripts installed to $INSTALL_DIR"
    log_success "mcp-ctl -> $BIN_DIR/mcp-ctl"
    log_success "mcp-supervisor -> $BIN_DIR/mcp-supervisor"
}

# Create supervisor launchd plist
# ProcessType is Standard, not Background: the supervisor's startup shells
# out to `mahavishnu mcp launcher --view supervisor`, and a child inherits
# the job's QoS. Under Background macOS deprioritises its file I/O and the
# mahavishnu import took ~2.5 minutes (vs ~8s interactively), leaving the
# fleet unmonitored while the supervisor's health loop waited to start.
create_supervisor_plist() {
    local plist_path="$LAUNCHAGENTS_DIR/com.mcp.supervisor.plist"

    log_info "Creating supervisor launchd plist..."

    cat > "$plist_path" << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.mcp.supervisor</string>

    <key>ProgramArguments</key>
    <array>
        <string>/Users/les/.local/bin/mcp-supervisor</string>
        <string>start</string>
    </array>

    <key>RunAtLoad</key>
    <true/>

    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
        <key>Crashed</key>
        <true/>
    </dict>

    <key>ThrottleInterval</key>
    <integer>30</integer>

    <key>StandardOutPath</key>
    <string>/Users/les/.local/state/mcp/logs/supervisor.log</string>

    <key>StandardErrorPath</key>
    <string>/Users/les/.local/state/mcp/logs/supervisor.err</string>

    <key>ProcessType</key>
    <string>Standard</string>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
</dict>
</plist>
EOF

    log_success "Created: $plist_path"
}

# Generate all MCP server plists
generate_server_plists() {
    log_info "Generating MCP server plists..."

    "$SCRIPT_DIR/mcp-ctl.sh" generate

    log_success "Generated plists for 19 MCP servers"
}

# Load supervisor service
load_supervisor() {
    log_info "Loading MCP supervisor service..."

    launchctl load "$LAUNCHAGENTS_DIR/com.mcp.supervisor.plist" 2>/dev/null || true

    log_success "MCP supervisor loaded"
}

# Show final status
show_status() {
    echo ""
    echo "=========================================="
    echo "MCP launchd Installation Complete!"
    echo "=========================================="
    echo ""
    echo "Commands available:"
    echo "  mcp-ctl status     - Check all servers"
    echo "  mcp-ctl logs NAME  - View server logs"
    echo "  mcp-ctl start NAME - Start a server"
    echo "  mcp-ctl stop NAME  - Stop a server"
    echo ""
    echo "Supervisor commands:"
    echo "  mcp-supervisor status - Check supervisor"
    echo "  mcp-supervisor logs   - View supervisor logs"
    echo ""
    echo "To start all MCP servers on login:"
    echo "  mcp-ctl load"
    echo ""
    echo "Logs location: $LOG_DIR"
    echo ""
}

# Main installation
main() {
    echo ""
    echo "MCP launchd Setup"
    echo "================="
    echo ""

    create_directories
    install_scripts
    create_supervisor_plist
    generate_server_plists
    load_supervisor
    show_status
}

# Run
main "$@"
