#!/bin/bash
# launch_with_healthcheck.sh
#
# Wraps an MCP server launch with a post-start /health smoke check.
#
# Behavior:
#   1. Parse args: <health-url> [--timeout SECONDS=30] -- <command> [args...]
#   2. Start <command> in the background; capture its PID.
#   3. Poll <health-url> every 0.5s until --timeout seconds elapse.
#   4. On success: wait for the command and propagate its exit code.
#   5. On timeout: kill the command, exit 1.
#      This way launchd's KeepAlive.Crashed=true will trigger a restart,
#      surfacing silent pre-bind crashes in `launchctl list` exit codes
#      instead of as log-only restart storms.
#
# WHAT COUNTS AS "UP":
#
#   ANY HTTP response counts. The question this wrapper answers is "has the
#   server started serving?", not "is the server healthy?" -- a 503 from a
#   server that is still warming up is proof that it is bound and answering.
#
#   The earlier version used `curl -fsS`, which fails on any HTTP status
#   >= 400, so a warming-up server (503) and a degraded server (503) both
#   looked identical to a server that had not bound its port yet. Akosha
#   returns 503 while its feeds warm up, so the wrapper never saw it become
#   healthy and killed it at the ceiling -- repeatedly, on a server that was
#   serving perfectly well. A launchd restart storm caused by a healthy
#   server is worse than no healthcheck at all.
#
#   The per-request budget is generous (${CURL_MAX_TIME}s) because a health
#   check that takes a second under load is SLOW, not dead. A request that
#   gets no response at all within that budget still counts as not-up, so a
#   genuinely wedged server is still caught and killed.
#
#   The poll is bounded by a WALL-CLOCK DEADLINE, not by an attempt count.
#   An attempt count and a per-request budget MULTIPLY, so the real ceiling
#   would be attempts * CURL_MAX_TIME -- 105 minutes for a 300-second
#   --timeout. The per-request budget is additionally capped by whatever is
#   left of the deadline, so the last request cannot push the total past
#   --timeout either. Measured overshoot is ~1s, from bash's whole-second
#   SECONDS counter.
#
# Usage example (from a launchd plist):
#   <string>~/.local/state/mcp/scripts/launch_with_healthcheck.sh</string>
#   <string>http://127.0.0.1:8680/health</string>
#   <string>--</string>
#   <string>~/Projects/mahavishnu/scripts/launch_mcp_with_secrets.py</string>
#
# Exit codes:
#   0   command exited cleanly after /health became healthy
#   1   /health never responded within --timeout, or command died unexpectedly
#   2   argument parsing error

set -u

if [ $# -lt 3 ]; then
  echo "Usage: $0 <health-url> [--timeout SECONDS=30] -- <command> [args...]" >&2
  exit 2
fi

HEALTH_URL="$1"
shift

TIMEOUT=30
if [ "${1:-}" = "--timeout" ]; then
  TIMEOUT="$2"
  shift 2
fi

if [ "${1:-}" != "--" ]; then
  echo "Usage: $0 <health-url> [--timeout SECONDS=30] -- <command> [args...]" >&2
  exit 2
fi
shift

if [ $# -lt 1 ]; then
  echo "Error: no command provided after --" >&2
  exit 2
fi

CMD=("$@")

# Per-request budget for the health poll. Generous on purpose: a health
# check that takes a second or two under load is SLOW, not dead, and
# cutting the request off mid-flight would make a serving server look
# like a dead one.
CURL_MAX_TIME=10
# A port that is not bound yet refuses instantly on loopback, so the
# connect timeout only bounds the pathological case.
CONNECT_TIMEOUT=2

# Optional pre-launch wait: when MCP_LAUNCH_WAIT_PORT is set, wait for
# that local TCP port to accept connections before starting the command.
# Akosha's MCP server owns the fleet's OTLP receiver on :4318 and launchd
# starts every RunAtLoad job at once; without the wait the other exporters
# start before the receiver is bound and log connection-refused retries
# for their first trace batches. Bounded by MCP_LAUNCH_WAIT_TIMEOUT (or
# 180s): if the port never opens, the server starts anyway rather than
# being held hostage to a missing dependency.
if [ -n "${MCP_LAUNCH_WAIT_PORT:-}" ]; then
  WAIT_TIMEOUT="${MCP_LAUNCH_WAIT_TIMEOUT:-180}"
  WAIT_DEADLINE=$(( SECONDS + WAIT_TIMEOUT ))
  until nc -z 127.0.0.1 "$MCP_LAUNCH_WAIT_PORT" 2>/dev/null; do
    if [ "$SECONDS" -ge "$WAIT_DEADLINE" ]; then
      echo "launch_with_healthcheck: port $MCP_LAUNCH_WAIT_PORT not listening after ${WAIT_TIMEOUT}s; starting anyway" >&2
      break
    fi
    sleep 0.5
  done
fi

# Start the actual command in background. We do NOT put it in its own
# process group — we want to signal just this PID, not ourselves.
"${CMD[@]}" &
PID=$!

# Trap signals so we always clean up the child before exiting.
# IMPORTANT: cleanup returns 0 explicitly so it doesn't shadow the
# explicit `exit 1` we issue on timeout (otherwise the trap's last
# command's exit code can override the script's exit code).
cleanup() {
  if kill -0 "$PID" 2>/dev/null; then
    kill -TERM "$PID" 2>/dev/null || true
    for _ in 1 2 3 4 5; do
      kill -0 "$PID" 2>/dev/null || break
      sleep 1
    done
    kill -0 "$PID" 2>/dev/null && kill -KILL "$PID" 2>/dev/null || true
  fi
  wait "$PID" 2>/dev/null
  return 0
}
trap cleanup EXIT INT TERM

# Poll /health until it responds, or until the deadline.
#
# The loop is bounded by a WALL-CLOCK DEADLINE, not by an attempt count.
# An attempt count and a per-request budget MULTIPLY: there are
# TIMEOUT*2 attempts and each one can burn the full CURL_MAX_TIME, so the
# real ceiling was attempts * CURL_MAX_TIME -- 105 minutes for a
# 300-second --timeout. That breaks the contract this script documents
# and leaves launchd waiting on a wedged server far past its ceiling.
#
# SECONDS is a bash builtin counting whole seconds since the shell
# started, so the deadline costs no fork.
#
# The deadline covers the POLL phase only, matching the documented
# contract ("poll up to --timeout seconds"); the command's own startup
# time is not counted against it.
DEADLINE=$(( SECONDS + TIMEOUT ))
SLEEP_INTERVAL=0.5
HEALTHY=0
while :; do
  # Check the command is still alive first.
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "launch_with_healthcheck: command (PID $PID) died before becoming healthy" >&2
    exit 1
  fi
  REMAINING=$(( DEADLINE - SECONDS ))
  if [ "$REMAINING" -le 0 ]; then
    break
  fi
  # Cap the per-request budget by what is left of the overall deadline,
  # so the last request cannot push the total past --timeout.
  REQUEST_BUDGET=$REMAINING
  if [ "$REQUEST_BUDGET" -gt "$CURL_MAX_TIME" ]; then
    REQUEST_BUDGET=$CURL_MAX_TIME
  fi
  # No -f: ANY HTTP status counts as "the server is serving". Only a
  # request that gets NO response at all within the budget means "not up".
  curl -sS -o /dev/null \
    --connect-timeout "$CONNECT_TIMEOUT" \
    --max-time "$REQUEST_BUDGET" \
    "$HEALTH_URL" 2>/dev/null
  if [ $? -eq 0 ]; then
    HEALTHY=1
    break
  fi
  # Never sleep past the deadline: the sleep is the last thing that could
  # push the total beyond --timeout. REMAINING is a whole number of
  # seconds, so a fractional comparison against SLEEP_INTERVAL is not an
  # option here.
  if [ $(( DEADLINE - SECONDS )) -le 0 ]; then
    break
  fi
  sleep "$SLEEP_INTERVAL"
done

if [ "$HEALTHY" -ne 1 ]; then
  echo "launch_with_healthcheck: $HEALTH_URL did not respond within ${TIMEOUT}s, killing PID $PID" >&2
  exit 1
fi

# Health endpoint is responding — wait for the command to exit naturally.
# launchd will see the exit code of the command.
wait "$PID"
EXIT_CODE=$?

# Disable the trap so cleanup doesn't run on the natural exit path.
trap - EXIT INT TERM
cleanup
exit "$EXIT_CODE"
