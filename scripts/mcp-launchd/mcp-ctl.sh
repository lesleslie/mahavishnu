#!/usr/bin/env bash
# mcp-ctl.sh - MCP Server Control via launchd
# Manages all MCP servers as macOS launchd agents

set -euo pipefail

# Configuration
LAUNCHAGENTS_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/.local/state/mcp/logs"
READY_DIR="$HOME/.local/state/mcp/ready"
STATE_FILE="$HOME/.local/state/mcp/mcp-state.json"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# MCP Server definitions are NOT hand-maintained here. The authoritative
# registry is mahavishnu's config/mcp/servers.yaml, projected as one row
# per launcher service by `mahavishnu mcp launcher --view ctl`:
#   service:module:port:priority:process_type:checkout
# (checkout may be empty; priority 1=critical, 2=important, 3=optional).
# Bash 3.2 compatible: plain indexed array only.
MCP_SERVERS=()
MAHAVISHNU_CLI_PATH=""
REGISTRY_ENV_ALL=""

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
    output=$("$MAHAVISHNU_CLI_PATH" mcp launcher --view ctl) || {
        echo "ERROR: failed to read launcher projection: $MAHAVISHNU_CLI_PATH mcp launcher --view ctl" >&2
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

# Load the registry-declared env for every launcher service once. Lines are
# `service:KEY=VALUE`; _registry_env_lines slices this cache so
# `mcp-ctl generate` pays the CLI cold start once, not once per server.
_load_registry_envs() {
    if [[ -z "${MAHAVISHNU_CLI_PATH:-}" ]]; then
        _resolve_mahavishnu_cli || return 1
    fi
    REGISTRY_ENV_ALL=$("$MAHAVISHNU_CLI_PATH" mcp launcher --view env 2>/dev/null) || {
        echo "ERROR: failed to read launcher env projection" >&2
        return 1
    }
    return 0
}

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

log_info() { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[OK]${NC} $1"; }
log_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# Escape a value for a plist XML string element.
_xml_escape() {
    local s=$1
    s=${s//&/&amp;}
    s=${s//</&lt;}
    s=${s//>/&gt;}
    s=${s//\"/&quot;}
    s=${s//\'/&apos;}
    printf '%s' "$s"
}

# The PATH every MCP service runs with.
#
# launchd gives a service ONLY the EnvironmentVariables declared in its
# plist -- it never sources ~/.zshenv, ~/.zshrc or ~/.profile. The
# previously hardcoded value (/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin)
# therefore omitted ~/.local/bin, where the user-level CLIs live (claude,
# codex, deepagents, clai, crow-mcp). A worker that shells out to one of
# those tools could not resolve it: the MCP server's shutil.which()
# check failed, and the spawned `sh -lc` login shell -- which reads
# ~/.profile but NOT ~/.zshenv -- had no path to the binary either.
#
# The order mirrors the operator's own login shell: system and Homebrew
# prefixes first, then ~/.local/bin LAST. Putting it last means a
# Homebrew-installed binary of the same name (uv, uvx, docker) still
# wins -- matching what the interactive shell resolves.
_mcp_service_path() {
    printf '%s' "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$HOME/.local/bin"
}

# Durable environment declarations, one KEY=VALUE per line.
#
# launchd gives a service ONLY the EnvironmentVariables declared in its
# plist -- it never sources ~/.zshenv, ~/.zshrc or ~/.profile. A setting
# that lives only in a shell rc file is therefore silently absent from
# the long-running daemon while present in your interactive shell.
# These declarations are the generator's own copy of that configuration,
# so `mcp-ctl generate` re-emits them instead of dropping them.
#
# Non-secret configuration only. Credentials belong in
# ~/.config/secrets.env, which mcp_common.server.launcher.load_secrets
# reads at process start.
# Retired configuration keys, dropped from every generated plist.
#
# The Bifrost gateway was shut down on 2026-11-27 and is no longer used by
# the fleet. The `ONEIRIC_BIFROST_*` keys pointed a service's LLM traffic at
# that gateway, and they have to be REMOVED rather than set to false: the
# `BifrostLLMSettings` class defaults `enabled` to False, so a key that is
# absent resolves to "no gateway" and every call site falls back to a direct
# provider -- while a key that is present and true resolves to a dead port,
# because `resolve()` keys off the flag and not off liveness.
#
# Removing them here matters more than it looks. `_plist_env_lines` preserves
# whatever an existing plist already declares, so an old plist carrying
# `ONEIRIC_BIFROST_ENABLED=true` would keep it across every regeneration
# unless something actively drops it. The filter below is that something.
_RETIRED_ENV_KEYS="ONEIRIC_BIFROST_ENABLED ONEIRIC_BIFROST_ROUTES ONEIRIC_BIFROST_BASE_URL ONEIRIC_BIFROST_ANTHROPIC_BASE_URL ONEIRIC_BIFROST_AUTH_TOKEN ONEIRIC_BIFROST_CACHE_MODE"

# Per-service non-secret settings that are not in the MCP registry.
# Tool-profile variables (MAHAVISHNU_TOOL_PROFILE, AKOSHA_TOOL_PROFILE,
# SESSION_BUDDY_TOOL_PROFILE, CRACKERJACK_TOOL_PROFILE) are NOT hardcoded
# here: the registry declares them and `_registry_env_lines` supplies
# them, appended after this function so the registry value wins.
_server_env_lines() {
    local name=$1
    case "$name" in
        mahavishnu)
            printf '%s\n' \
                "MAHAVISHNU_OTEL_METRICS_ENABLED=true" \
                "OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318" \
                "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf"
            ;;
        akosha)
            printf '%s\n' \
                "AKOSHA_OTLP_ENDPOINT=http://127.0.0.1:4318/v1/traces" \
                "OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318" \
                "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf" \
                "PYTHONUNBUFFERED=1"
            ;;
        session-buddy)
            printf '%s\n' \
                "OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318" \
                "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf" \
                "PYTHONUNBUFFERED=1"
            ;;
        crackerjack)
            printf '%s\n' \
                "OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318" \
                "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf"
            ;;
    esac
    return 0
}

# Registry-declared environment for one launcher service, one KEY=VALUE
# per line, sliced from the once-loaded registry env projection.
_registry_env_lines() {
    local name=$1
    if [[ -z "${REGISTRY_ENV_ALL:-}" ]]; then
        _load_registry_envs || return 1
    fi
    printf '%s\n' "$REGISTRY_ENV_ALL" | awk -v prefix="${name}:" 'index($0, prefix) == 1 { print substr($0, length(prefix) + 1) }'
    return 0
}

# Read a plist's EnvironmentVariables as KEY=VALUE lines.
_plist_env_lines() {
    local plist=$1
    if [[ ! -f "$plist" ]]; then
        return 0
    fi
    local json
    json=$(plutil -extract EnvironmentVariables json -o - "$plist" 2>/dev/null) || return 0
    printf '%s' "$json" | jq -r 'to_entries[] | "\(.key)=\(.value)"' 2>/dev/null || true
    return 0
}

# Read a plist's ProgramArguments, one argument per line.
_plist_program_args() {
    local plist=$1
    if [[ ! -f "$plist" ]]; then
        return 0
    fi
    local json
    json=$(plutil -extract ProgramArguments json -o - "$plist" 2>/dev/null) || return 0
    printf '%s' "$json" | jq -r '.[]' 2>/dev/null || true
    return 0
}

# Generate a launchd plist for a server
generate_plist() {
    local name=$1
    local module=$2
    local port=$3
    # Priority is accepted for call-site compatibility but no longer
    # derives anything: StartInterval is preserved from the live plist
    # (the live values were tuned per service, not derived).
    local priority=$4
    # ProcessType (the launchd QoS class). Optional 5th field in the
    # launcher row (`mcp launcher --view ctl`); defaults to Background
    # like every other server.
    #
    # 2026-11-06: mahavishnu needs Standard. Under Background QoS macOS
    # deprioritises the process's file I/O, and the MCP server's import
    # phase (which stats thousands of package files) took 10.2 MINUTES
    # under launchd versus 43 seconds in a plain shell. The launchd
    # healthcheck budget expired first, so the server never bound port
    # 8680 and the whole control plane stayed down. Same code, same env,
    # same rlimits -- only the QoS class differed.
    local process_type=${5:-Background}
    # Optional 6th field: the server's checkout path from the registry
    # projection. A launcher service name need not match its directory
    # (mailgun -> ~/Projects/mailgun-mcp), so fall back to
    # $HOME/Projects/$name only when the registry leaves it empty.
    local checkout=${6:-}

    local plist_path="$LAUNCHAGENTS_DIR/com.mcp.${name}.plist"
    local venv_path="$HOME/.local/pipx/venvs/${name}"
    local checkout_name="${checkout:-$name}"
    local project_path
    if [[ "$checkout_name" = /* ]]; then
        project_path="$checkout_name"
    else
        project_path="$HOME/Projects/$checkout_name"
    fi

    # Check if venv exists, fallback to project path
    local python_path
    if [[ -d "$venv_path" ]]; then
        python_path="$venv_path/bin/python"
    else
        # Try project path
        if [[ -d "$project_path/.venv" ]]; then
            python_path="$project_path/.venv/bin/python"
        else
            python_path="/opt/homebrew/bin/python3"
        fi
    fi

    # Preserve the launch spec of an existing plist.
    #
    # Most MCP servers were migrated to the healthcheck wrapper
    # (launch_with_healthcheck.sh) with a per-repo WorkingDirectory; the
    # generic `-m <module> mcp start` form below is NOT what production
    # runs. Regenerating from the generic form would silently downgrade
    # the service, so an existing plist's ProgramArguments and
    # WorkingDirectory are carried over verbatim.
    local program_args
    local working_dir=""
    program_args=$(_plist_program_args "$plist_path")
    if [[ -z "$program_args" ]]; then
        # No plist to preserve: rebuild the migrated launch shape when the
        # repo provides the wrapper entry point. Without the healthcheck
        # poll, launchd's KeepAlive restarts the process during the
        # server's heavy init. See
        # docs/decisions/2026-09-26-mcp-launcher-migration.md.
        local wrapper="$HOME/.local/state/mcp/scripts/launch_with_healthcheck.sh"
        if [[ -f "$project_path/scripts/launch_mcp.py" && -f "$wrapper" ]]; then
            program_args=$(printf '%s\n' \
                "$wrapper" "http://127.0.0.1:${port}/health" "--timeout" "600" "--" \
                "$python_path" "$project_path/scripts/launch_mcp.py")
            working_dir="$project_path"
        else
            program_args=$(printf '%s\n' "$python_path" "-m" "$module" "mcp" "start")
        fi
    fi

    local program_xml=""
    while IFS= read -r arg; do
        if [[ -n "$arg" ]]; then
            program_xml+=$'        <string>'"$(_xml_escape "$arg")"$'</string>\n'
        fi
    done <<< "$program_args"

    if [[ -f "$plist_path" ]]; then
        # Only override the derived value when the plist actually declares
        # one -- a plist without a WorkingDirectory (akosha) must not erase
        # the directory the launch form implies.
        local plist_working_dir
        plist_working_dir=$(plutil -extract WorkingDirectory raw -o - "$plist_path" 2>/dev/null) || plist_working_dir=""
        if [[ -n "$plist_working_dir" ]]; then
            working_dir="$plist_working_dir"
        fi
    fi
    local working_dir_xml=""
    if [[ -n "$working_dir" ]]; then
        working_dir_xml=$'    <key>WorkingDirectory</key>\n    <string>'"$(_xml_escape "$working_dir")"$'</string>\n'
    fi

    # Preserve the periodic-run interval. The live values were tuned per
    # service (akosha runs at 60s, not the priority-derived 10s), so
    # regenerating from the priority default would silently change the
    # schedule of every service.
    local start_interval_xml=""
    if [[ -f "$plist_path" ]]; then
        local start_interval
        start_interval=$(plutil -extract StartInterval raw -o - "$plist_path" 2>/dev/null) || start_interval=""
        if [[ -n "$start_interval" ]]; then
            start_interval_xml=$'    <key>StartInterval</key>\n    <integer>'"$start_interval"$'</integer>\n'
        fi
    fi

    # Environment: whatever the existing plist already declares (preserved,
    # so hand-added configuration -- the third-party servers' credentials
    # included -- is never dropped), then the generator's own durable
    # declarations, which win.
    #
    # The four built-ins seed a plist that does not exist yet. They are
    # NOT re-added to an existing one: regenerating a plist must not
    # introduce a variable the running service never had.
    #
    # PATH is the exception: it is generator-owned. Every plist already
    # declares one, so emitting it here OVERRIDES the value preserved
    # from the existing plist rather than introducing a new variable --
    # and it must, because the preserved value predates ~/.local/bin
    # joining the PATH (see _mcp_service_path).
    local env_lines
    env_lines=$(
        {
            if [[ ! -f "$plist_path" ]]; then
                printf 'LANG=%s\n' "en_US.UTF-8"
                printf 'LOG_LEVEL=%s\n' "INFO"
                printf 'MCP_PORT=%s\n' "$port"
            fi
            _plist_env_lines "$plist_path"
            printf 'PATH=%s\n' "$(_mcp_service_path)"
            _server_env_lines "$name"
            # Registry env goes last so it overrides stale values (e.g. an
            # old *_TOOL_PROFILE=full preserved from the existing plist).
            _registry_env_lines "$name"
        } | awk '{ i = index($0, "="); if (i > 0) { val[substr($0,1,i-1)] = substr($0,i+1) } }
                 END { for (k in val) printf "%s=%s\n", k, val[k] }' \
          | LC_ALL=C sort \
          | awk -v retired="$_RETIRED_ENV_KEYS" '
                BEGIN { n = split(retired, a, " "); for (i = 1; i <= n; i++) skip[a[i]] = 1 }
                { i = index($0, "="); if (i > 0 && !(substr($0, 1, i - 1) in skip)) print }'
    )

    # OTLP export tuning and launch ordering.
    #
    # The OTel exporter's default timeout is 10s, but Akosha's
    # spans_substrate write for a full 512-span batch measured ~14s on this
    # machine. Every large batch hit the timeout, was dropped, and logged
    # "Failed to export spans batch due to timeout, max retries or
    # shutdown." -- the message that filled the *.err logs. Give the
    # exporter room and send smaller batches. Applied to any service
    # pointed at an OTLP collector unless the plist or the registry
    # already pins the key.
    #
    # Akosha's MCP server owns the :4318 OTLP receiver every exporter
    # points at. launchd starts all RunAtLoad jobs at once, so the other
    # exporters' launch wrappers wait for that port before starting; the
    # startup race otherwise logs a burst of connection-refused retries.
    if printf '%s\n' "$env_lines" | grep -q '^OTEL_EXPORTER_OTLP_ENDPOINT='; then
        if ! printf '%s\n' "$env_lines" | grep -q '^OTEL_EXPORTER_OTLP_TIMEOUT='; then
            env_lines=$(printf '%s\n%s' "$env_lines" 'OTEL_EXPORTER_OTLP_TIMEOUT=60')
        fi
        if ! printf '%s\n' "$env_lines" | grep -q '^OTEL_BSP_MAX_EXPORT_BATCH_SIZE='; then
            env_lines=$(printf '%s\n%s' "$env_lines" 'OTEL_BSP_MAX_EXPORT_BATCH_SIZE=128')
        fi
        if [[ "$name" != "akosha" ]] && ! printf '%s\n' "$env_lines" | grep -q '^MCP_LAUNCH_WAIT_PORT='; then
            env_lines=$(printf '%s\n%s' "$env_lines" 'MCP_LAUNCH_WAIT_PORT=4318')
        fi
    fi

    local env_xml=""
    while IFS= read -r line; do
        if [[ -n "$line" ]]; then
            local key="${line%%=*}"
            local value="${line#*=}"
            env_xml+=$'        <key>'"$(_xml_escape "$key")"$'</key>\n'
            env_xml+=$'        <string>'"$(_xml_escape "$value")"$'</string>\n'
        fi
    done <<< "$env_lines"

    cat > "$plist_path" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <!-- Identity -->
    <key>Label</key>
    <string>com.mcp.${name}</string>

    <!-- Command -->
    <key>ProgramArguments</key>
    <array>
${program_xml}    </array>
${working_dir_xml}
    <!-- Environment -->
    <key>EnvironmentVariables</key>
    <dict>
${env_xml}    </dict>

    <!-- Auto-start on load -->
    <key>RunAtLoad</key>
    <true/>

    <!-- Auto-restart on crash -->
    <key>KeepAlive</key>
    <dict>
        <key>SuccessfulExit</key>
        <false/>
        <key>Crashed</key>
        <true/>
    </dict>

    <!-- Throttle restarts -->
    <key>ThrottleInterval</key>
    <integer>30</integer>
${start_interval_xml}
    <!-- Logging -->
    <key>StandardOutPath</key>
    <string>${LOG_DIR}/${name}.log</string>
    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/${name}.err</string>

    <!-- Resource limits -->
    <key>SoftResourceLimits</key>
    <dict>
        <key>NumberOfFiles</key>
        <integer>4096</integer>
    </dict>

    <!-- Resource limits.
         There is deliberately NO Memory key here. launchd's
         SoftResourceLimits / HardResourceLimits map onto setrlimit(2),
         and the keys it accepts are Core, CPU, Data, FileSize,
         MemoryLock, NumberOfFiles, NumberOfProcesses, ResidentSetSize,
         Stack and Nice. "Memory" is not one of them, so launchd discards
         it silently: `launchctl print` on a job that declared it still
         reports "jetsam memory limit (active) = (unlimited)", and the
         process runs with an unbounded address space. A key that does
         nothing is worse than no key, because an operator reading the
         plist would believe the server was capped when it is not.

         The key that bounds resident memory is ResidentSetSize -- and on
         macOS that is a jetsam preference, not a hard kill, so it is not
         a substitute for a real cap. If a hard cap is ever wanted, it
         has to come from somewhere that actually enforces one. -->
    <key>HardResourceLimits</key>
    <dict>
        <key>NumberOfFiles</key>
        <integer>8192</integer>
    </dict>

    <!-- Process type -->
    <key>ProcessType</key>
    <string>${process_type}</string>
</dict>
</plist>
EOF

    echo "$plist_path"
}

# Check if a server is healthy (port responding)
check_health() {
    local port=$1
    local max_attempts=3
    local attempt=1

    while [[ $attempt -le $max_attempts ]]; do
        if nc -z localhost "$port" 2>/dev/null; then
            return 0
        fi
        sleep 1
        ((attempt++))
    done
    return 1
}

# Get service status
get_status() {
    local name=$1
    local label="com.mcp.${name}"

    if launchctl print "gui/$(id -u)/${label}" &>/dev/null; then
        local state
        state=$(launchctl print "gui/$(id -u)/${label}" 2>/dev/null | grep "state = " | head -1)
        if [[ "$state" == *"running"* ]]; then
            echo "running"
        elif [[ "$state" == *"stopped"* ]]; then
            echo "stopped"
        else
            echo "unknown"
        fi
    else
        echo "not-loaded"
    fi
}

# Commands
cmd_generate() {
    log_info "Generating launchd plists for ${#MCP_SERVERS[@]} servers..."

    mkdir -p "$LAUNCHAGENTS_DIR" "$LOG_DIR" "$READY_DIR"

    # Optional server name: regenerate ONE server's plist instead of all of
    # them. Every other lifecycle command in this CLI takes a server name
    # (start, stop, restart, logs), and generate was the odd one out --
    # which meant that a one-server configuration change had to be applied
    # by rewriting every MCP server's persistent launchd configuration.
    local only="${1:-}"

    # Fetch the registry env projection once so generate_plist's per-server
    # lookups do not each pay the CLI cold start.
    if [[ -z "${REGISTRY_ENV_ALL:-}" ]]; then
        _load_registry_envs || return 1
    fi

    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"
        if [[ -n "$only" && "$name" != "$only" ]]; then
            continue
        fi
        # The registry projection may supply a checkout path that differs
        # from $HOME/Projects/$name (e.g. mailgun -> ~/Projects/mailgun-mcp).
        local checkout_name="${checkout:-$name}"
        local checkout_path
        if [[ "$checkout_name" = /* ]]; then
            checkout_path="$checkout_name"
        else
            checkout_path="$HOME/Projects/$checkout_name"
        fi
        # Skip servers that have neither a checkout nor an existing plist.
        # Generating a plist for them would register a launchd job that
        # crash-loops every 30s against a program that does not exist.
        if [[ ! -d "$checkout_path" && ! -f "$LAUNCHAGENTS_DIR/com.mcp.${name}.plist" ]]; then
            log_warning "Skipping ${name}: no checkout and no existing plist"
            continue
        fi
        local plist_path
        plist_path=$(generate_plist "$name" "$module" "$port" "$priority" "$qos" "$checkout")
        log_success "Generated: com.mcp.${name}.plist"
    done

    log_info "Plists generated in: $LAUNCHAGENTS_DIR"
}

cmd_load() {
    log_info "Loading MCP server services..."

    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"
        local plist_path="$LAUNCHAGENTS_DIR/com.mcp.${name}.plist"

        if [[ -f "$plist_path" ]]; then
            launchctl load "$plist_path" 2>/dev/null || true
            log_success "Loaded: $name"
        else
            log_error "Plist not found: $name"
        fi
    done
}

cmd_unload() {
    log_info "Unloading MCP server services..."

    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"
        local plist_path="$LAUNCHAGENTS_DIR/com.mcp.${name}.plist"

        launchctl unload "$plist_path" 2>/dev/null || true
        log_info "Unloaded: $name"
    done
}

cmd_start() {
    local name=${1:-}
    if [[ -z "$name" ]]; then
        cmd_load
        return
    fi

    local label="com.mcp.${name}"
    launchctl kickstart "gui/$(id -u)/${label}" 2>/dev/null || {
        log_error "Failed to start $name - is it loaded?"
        return 1
    }
    log_success "Started: $name"
}

cmd_stop() {
    local name=${1:-}
    if [[ -z "$name" ]]; then
        cmd_unload
        return
    fi

    local label="com.mcp.${name}"
    launchctl kill SIGTERM "gui/$(id -u)/${label}" 2>/dev/null || {
        log_error "Failed to stop $name"
        return 1
    }
    log_success "Stopped: $name"
}

cmd_restart() {
    local name=${1:-}
    if [[ -z "$name" ]]; then
        log_info "Restarting all MCP server services..."
        local entry entry_name
        for entry in "${MCP_SERVERS[@]}"; do
            IFS=':' read -r entry_name module port priority qos checkout <<< "$entry"
            if [[ -f "$LAUNCHAGENTS_DIR/com.mcp.${entry_name}.plist" ]]; then
                cmd_stop "$entry_name" || true
            fi
        done
        sleep 2
        for entry in "${MCP_SERVERS[@]}"; do
            IFS=':' read -r entry_name module port priority qos checkout <<< "$entry"
            if [[ -f "$LAUNCHAGENTS_DIR/com.mcp.${entry_name}.plist" ]]; then
                cmd_start "$entry_name" || true
            fi
        done
        return 0
    fi

    cmd_stop "$name"
    sleep 2
    cmd_start "$name"
}

cmd_status() {
    echo "MCP Server Status"
    echo "================="
    printf "%-20s %-12s %-8s %s\n" "SERVER" "LAUNCHD" "PORT" "HEALTH"
    echo "------------------------------------------------------------"

    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"

        local status
        status=$(get_status "$name")

        local health="unknown"
        if [[ "$status" == "running" ]]; then
            if check_health "$port"; then
                health="${GREEN}healthy${NC}"
            else
                health="${RED}unhealthy${NC}"
            fi
        fi

        local status_colored
        case "$status" in
            running) status_colored="${GREEN}$status${NC}" ;;
            stopped) status_colored="${YELLOW}$status${NC}" ;;
            not-loaded) status_colored="${RED}$status${NC}" ;;
            *) status_colored="$status" ;;
        esac

        printf "%-20s " "$name"
        echo -e "$status_colored \t $port \t $health"
    done
}

cmd_logs() {
    local name=${1:-}
    local follow=${2:-}

    if [[ -z "$name" ]]; then
        # Show all logs
        if [[ "$follow" == "-f" ]]; then
            tail -f "$LOG_DIR"/*.log
        else
            for log in "$LOG_DIR"/*.log; do
                echo "=== $(basename "$log") ==="
                tail -20 "$log"
                echo ""
            done
        fi
    else
        local log_file="$LOG_DIR/${name}.log"
        local err_file="$LOG_DIR/${name}.err"

        if [[ "$follow" == "-f" ]]; then
            tail -f "$log_file" "$err_file" 2>/dev/null
        else
            echo "=== STDOUT ==="
            tail -50 "$log_file" 2>/dev/null || echo "No log file"
            echo ""
            echo "=== STDERR ==="
            tail -20 "$err_file" 2>/dev/null || echo "No error file"
        fi
    fi
}

cmd_health() {
    log_info "Running health checks..."
    local healthy=0
    local unhealthy=0

    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"

        if check_health "$port"; then
            log_success "$name (port $port) - healthy"
            # NOT ``((healthy++))``: an arithmetic command's exit status is
            # the value of the expression BEFORE the increment, so the
            # first increment evaluates to 0 -- a non-zero status that
            # ``set -e`` treats as failure. The script would exit after
            # the first healthy server and never report the rest.
            healthy=$((healthy + 1))
        else
            log_error "$name (port $port) - unhealthy"
            unhealthy=$((unhealthy + 1))
        fi
    done

    echo ""
    echo "Summary: $healthy healthy, $unhealthy unhealthy"
}

cmd_install() {
    log_info "Installing MCP launchd services..."

    # Generate plists
    cmd_generate

    # Load all services
    cmd_load

    # Wait for critical services
    log_info "Waiting for critical services to start..."
    sleep 5

    # Show status
    cmd_status

    log_success "Installation complete!"
    log_info "Use 'mcp-ctl status' to check server health"
    log_info "Use 'mcp-ctl logs <name>' to view logs"
}

cmd_uninstall() {
    log_info "Uninstalling MCP launchd services..."

    cmd_unload

    # Remove plists
    for entry in "${MCP_SERVERS[@]}"; do
        IFS=':' read -r name module port priority qos checkout <<< "$entry"
        rm -f "$LAUNCHAGENTS_DIR/com.mcp.${name}.plist"
        log_info "Removed plist: $name"
    done

    log_success "Uninstallation complete!"
}

# Load the server definitions from the registry projection before any
# command runs; servers.yaml is authoritative.
_load_mcp_servers

# Main
case "${1:-}" in
    generate)  cmd_generate "${2:-}" ;;
    load)      cmd_load ;;
    unload)    cmd_unload ;;
    start)     cmd_start "${2:-}" ;;
    stop)      cmd_stop "${2:-}" ;;
    restart)   cmd_restart "${2:-}" ;;
    status)    cmd_status ;;
    logs)      cmd_logs "${2:-}" "${3:-}" ;;
    health)    cmd_health ;;
    install)   cmd_install ;;
    uninstall) cmd_uninstall ;;
    *)
        cat << EOF
MCP Server Control (launchd)

Usage: $0 <command> [options]

Commands:
    generate    Generate launchd plists for all servers
    load        Load all services into launchd
    unload      Unload all services from launchd
    install     Generate plists and load all services
    uninstall   Unload and remove all plists

    start [name]    Start a specific server (or all)
    stop [name]     Stop a specific server (or all)
    restart [name]  Restart a specific server (or all)

    status      Show status of all servers
    health      Run health checks on all servers
    logs [name] [-f]  View logs (all or specific server)

Examples:
    $0 install              # Initial setup
    $0 status               # Check all servers
    $0 logs crackerjack -f  # Follow crackerjack logs
    $0 restart akosha       # Restart a server
    $0 health               # Run health checks
EOF
        ;;
esac
