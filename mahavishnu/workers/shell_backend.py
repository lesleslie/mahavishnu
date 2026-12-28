"""Shell-worker backend for RuntimeKind.SHELL workers.

Workers with ``runtime_kind=RuntimeKind.SHELL`` (after the row review
of 2026-12-15 and Task 17, ``terminal-claude`` and ``terminal-pax``) run a
shell command from their :class:`WorkerConfig` via the
:mod:`mahavishnu.terminal.manager` TerminalManager. This module
replaces the dispatch path that the 2026-09-24 legacy-worker-deprecation
inadvertently broke — that ADR only retired the OS-level syscall-jail
isolated backends (``apple_container``, ``e2b_sandbox``) and kept
``shepherd_backend``, but the implementation in
``WorkerManager._create_worker`` was changed to route *every*
worker_type through ``_create_isolated_worker`` (which only accepts
``shepherd``). This module restores the SHELL path.

The Bifrost Phase D env-injection (``_resolve_worker_env`` in
``mahavishnu/terminal/manager.py``) is what makes the SHELL path
the right place for the ``route_claude_code`` wiring: when a pool
spawns a ``terminal-claude`` SHELL worker, the terminal manager
adds the gateway's ``ANTHROPIC_BASE_URL`` env var to the session,
so the spawned CLI's outbound HTTP flows through Bifrost. The
``route_qwen_code`` half has had no reader since ``terminal-qwen``
was retired on 2026-12-16.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shlex
import tempfile
import time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .base import BaseWorker, WorkerResult, WorkerStatus
from .pax_launch import (
    PAX_DATABASE_ENV,
    PAX_HOME_ENV,
    PAX_WORKER_TYPE,
    PaxModelResolver,
    require_pax_database,
    require_pax_executable,
    require_pax_home,
    resolve_pax_model,
)
from .registry import (
    LAUNCH_READY_ENV_VAR,
    PERMISSION_MODES,
    PROMPT_ENV_VAR,
    PROMPT_FILE_ENV_VAR,
    RESULT_FILE_ENV_VAR,
)

if TYPE_CHECKING:
    from ..terminal.manager import TerminalManager
    from .registry import WorkerConfig

logger = logging.getLogger(__name__)

# Implements: REQ-C08, REQ-C09, REQ-C10 -- one-shot dispatch readiness,
# prompt-delivery fidelity and structured-result enforcement (Control-plane
# Phase 7).

#: Prefix for the completion token appended to every dispatched prompt.
_DONE_SENTINEL_PREFIX = "MAHAVISHNU-DONE-"

#: Placed *after* the sentinel in the instruction, so it marks where the echo
#: of the input ends. The sentinel alone is not a completion signal: the
#: terminal echoes the instruction we sent, so a naive search finds it in the
#: echo within a second and reports completion before the model has replied.
#: Searching for the sentinel *after* this anchor distinguishes the reply.
_ECHO_ANCHOR = "MAHAVISHNU-END-OF-INSTRUCTION"

#: How often the pane is re-read while waiting for the sentinel. One second
#: keeps end-to-end latency close to the CLI's own while costing one tmux
#: capture per poll.
_POLL_INTERVAL_SECONDS = 1.0

#: How many rows a completion poll reads. The poll only has to notice
#: that the run's completion marker has appeared, and the marker is the
#: last thing the shell prints -- so it is in the visible pane. Reading
#: the pane's whole scrollback on every poll would re-read the entire
#: session history once a second for the length of the run: a
#: twenty-minute review polls about 1,200 times, per worker.
_POLL_PANE_ROWS = 64

#: Fallback when neither the task nor the worker config carries a timeout.
_DEFAULT_TIMEOUT_SECONDS = 300

#: Where the one-shot commands send the CLI's stderr. The pane is the
#: CLI's stdout and stderr merged, and the agent CLIs' MCP servers print
#: startup noise there -- which is what the first live dispatch reported
#: as its "output". stdout stays in the pane; stderr goes to the file
#: whose path this variable carries.
STDERR_PATH_ENV_VAR = "MAHAVISHNU_STDERR_PATH"

#: Fallback when the variable is unset: /dev/null, a character device.
#: A regular file in a shared directory would be a symlink target.
_WORKER_STDERR_FALLBACK = "/dev/null"

#: How long to wait for the CLI to draw something before typing into it.
#: The session is launched and the prompt is typed immediately, so without
#: this wait the keystrokes can land while the CLI is still starting --
#: before it has put the terminal into its own input mode -- and be
#: dropped. A CLI that never draws (a plain shell) costs the wait.
_READY_TIMEOUT_SECONDS = 8.0

#: Marker prefixes written to the per-dispatch readiness file by the
#: generated launcher.
READY_MARKER_PREFIX = "__MAHAVISHNU_READY__"
LAUNCH_FAILED_PREFIX = "__MAHAVISHNU_LAUNCH_FAILED__"

#: How often the worker polls the readiness FILE (not the tmux pane) while
#: waiting for the launcher's READY record. A local file read at ~25 ms is
#: ~40x cheaper than a 1.0 s pane capture subprocess and removes the ~0.5 s
#: mean latency the handshake would otherwise add to every dispatch.
_READY_POLL_INTERVAL_SECONDS = 0.025

#: How long a dispatch waits for the launcher's READY marker before the
#: dispatch is reported FAILED with a readiness error. A readiness timeout
#: is a failure, not a hang and not a CLI timeout.
_READINESS_TIMEOUT_SECONDS = 8.0

#: Values a structured result contract accepts as a successful status.
_SUCCESS_STATUS_VALUES = frozenset(
    {"success", "completed", "complete", "ok", "done", "finished"}
)

#: Payload keys a self-describing result contract may use for its output.
_RESULT_PAYLOAD_KEYS = ("final_text", "output", "result", "structured_output")


def build_instruction(prompt: str, marker: str) -> str:
    """The instruction typed into the CLI's input buffer, on ONE line.

    A TUI submits on CR -- what the Enter key sends. A literal LF is not
    a submit; it is inserted into the buffer. So an instruction with
    embedded newlines is delivered as ONE message with the line breaks
    folded to spaces.

    This matters because the instruction carries the completion token:
    delivered across several lines, the CLI's buffer holds the token in
    the middle of the message rather than at the end of the final line,
    and the model is asked to repeat a token it has just been shown
    mid-sentence. Folded, the token is the last thing the model reads
    before it answers.
    """
    flat = re.sub(r"\s*\n\s*", " ", prompt).strip()
    return (
        f"{flat} When you are finished, give your answer and then, on its own "
        f"final line, reply with exactly this token: {marker} {_ECHO_ANCHOR}"
    )


def resolve_permission_mode(
    config: WorkerConfig,
    override: str | None = None,
) -> str | None:
    """Return the agent's approval/sandbox mode, validated against its CLI.

    The settings override (``workers.permission_modes``) wins over the
    registry default. The value is checked against the allowlist for that
    CLI, because it is substituted into a command line -- an unchecked
    settings value could otherwise smuggle a flag into the agent's argv.

    Returns ``None`` for a worker whose CLI has no such flag, and raises
    ``ValueError`` for a mode the CLI does not support.
    """
    mode = override if override is not None else config.permission_mode
    if mode is None:
        return None
    allowed = PERMISSION_MODES.get(config.requires_tool or "")
    if allowed is None:
        raise ValueError(
            f"worker {config.worker_type!r} has tool {config.requires_tool!r} with no "
            f"known permission modes; cannot validate {mode!r}"
        )
    if mode not in allowed:
        raise ValueError(
            f"permission mode {mode!r} is not valid for {config.requires_tool!r}; "
            f"expected one of {sorted(allowed)}"
        )
    return mode


def render_command(
    config: WorkerConfig,
    permission_mode: str | None,
) -> str:
    """Render the registry command with the resolved permission mode.

    The prompt is deliberately *not* substituted here. It reaches the CLI as
    the environment variable ``MAHAVISHNU_PROMPT``, read by the command as
    ``"$MAHAVISHNU_PROMPT"``.

    Interpolating it into the command string would be a shell-injection
    vector: the command reaches tmux as one string that tmux runs via
    ``/bin/sh -c``, so a prompt containing ``;`` or ``$(...)`` would execute.
    The prompt is data and must travel as data.

    The launch protocol (reading the prompt file, exporting
    ``MAHAVISHNU_PROMPT``, emitting the READY record and keeping the CLI's
    login-shell toolchain) lives in :func:`render_launcher`, not in this
    string. This function keeps its two-placeholder contract:
    ``{permission_mode}`` is substituted after bounded validation, and a
    reintroduced ``{prompt}`` raises.
    """
    command = config.command
    if "{permission_mode}" in command:
        if permission_mode is None:
            raise ValueError(
                f"worker {config.worker_type!r} needs a permission mode but none resolved"
            )
        command = command.replace("{permission_mode}", permission_mode)
    if "{prompt}" in command:
        # Defence in depth: the placeholder is gone from the registry, and a
        # reintroduced one must fail loudly rather than reach a shell.
        raise ValueError(
            f"worker {config.worker_type!r} still carries a {{prompt}} placeholder; "
            "the prompt must be passed as data (MAHAVISHNU_PROMPT), never "
            "interpolated into the command"
        )
    return command


#: The generated launcher written next to the prompt file. It is invoked as
#: ``sh <launcher>`` (no execute bit required), reads only the prompt path
#: and the validated registry command, and contains **no caller-supplied
#: text**. The prompt file and ready file paths are read from the inherited
#: session environment; the only variable the launcher creates
#: (``MAHAVISHNU_PROMPT``) is explicitly exported so it crosses ``exec``.
#:
#: ``PATH`` policy (Phase 7, plan §9's fourth deferral): the registry
#: commands are login shells (``sh -lc``) and this launcher keeps that
#: behavior unchanged, so ``path_helper`` may reorder ``PATH`` exactly as it
#: did before. The plan does not choose a new toolchain; Phase 7 makes the
#: preserved login-shell resolution explicit rather than silently changing
#: which executable a dispatch resolves.
#:
#: The subshell around ``exec`` lets a failure to exec the registry command
#: (for example ``ARG_MAX`` on a very large prompt) be reported as a
#: distinct launcher failure instead of vanishing into a readiness timeout.
_LAUNCHER_TEMPLATE = """# Generated by Mahavishnu: one-shot dispatch launcher.
# The prompt is data: it arrives in $MAHAVISHNU_PROMPT_FILE, is read into
# $MAHAVISHNU_PROMPT and exported. It never becomes shell text or an argv
# entry of the launcher.
prompt_file="${MAHAVISHNU_PROMPT_FILE-}"
ready_file="${MAHAVISHNU_LAUNCH_READY_FILE-}"
if [ -z "$ready_file" ]
then
  printf 'mahavishnu launcher: MAHAVISHNU_LAUNCH_READY_FILE is unset\\n' >&2
  exit 65
fi
fail_launch() {
  rc="$1"
  phase="$2"
  reason="$3"
  if [ -e "$ready_file" ]
  then
    printf '{failed} rc=%s phase=%s reason=%s\\n' "$rc" "$phase" "$reason" >> "$ready_file"
  fi
  exit "$rc"
}
if [ -z "$prompt_file" ]
then
  fail_launch 66 ready prompt_file_unset
fi
if [ ! -r "$prompt_file" ]
then
  fail_launch 66 ready prompt_file_unreadable
fi
{PROMPT_ENV_VAR}="$(cat "$prompt_file" && printf .)" || fail_launch 66 ready prompt_read_failed
{PROMPT_ENV_VAR}="${{PROMPT_ENV_VAR}%.}"
export {PROMPT_ENV_VAR}
prompt_bytes="$(printf '%s' "${PROMPT_ENV_VAR}" | wc -c | tr -d '[:space:]')" || fail_launch 70 ready prompt_length_failed
if [ -z "$prompt_bytes" ]
then
  fail_launch 70 ready prompt_length_failed
fi
prompt_digest="unavailable"
digest_line=""
if command -v shasum >/dev/null 2>&1
then
  digest_line="$(printf '%s' "${PROMPT_ENV_VAR}" | shasum -a 256 2>/dev/null)" || digest_line=""
elif command -v sha256sum >/dev/null 2>&1
then
  digest_line="$(printf '%s' "${PROMPT_ENV_VAR}" | sha256sum 2>/dev/null)" || digest_line=""
fi
if [ -n "$digest_line" ]
then
  candidate="${digest_line%% *}"
  invalid_chars="$(printf '%s' "$candidate" | tr -d '0-9a-fA-F')"
  if [ -z "$invalid_chars" ] && [ "${#candidate}" -eq 64 ]
  then
    prompt_digest="$candidate"
  fi
fi
printf '{ready} prompt_bytes=%s sha256=%s\\n' "$prompt_bytes" "$prompt_digest" > "$ready_file" || fail_launch 73 ready ready_marker_failed
(
  exec sh -c {command}
)
launch_rc=$?
if [ "$launch_rc" -eq 126 ] || [ "$launch_rc" -eq 127 ]
then
  fail_launch "$launch_rc" exec exec_failed
fi
exit "$launch_rc"
"""


def render_launcher(config: WorkerConfig, permission_mode: str | None) -> str:
    """Generate the one-shot dispatch launcher script text.

    The launcher is built only from :func:`render_command`'s validated
    registry command and the fixed shell template: no caller-supplied text
    (the prompt, a task value or a cwd) is written into it. The prompt file
    path travels in the inherited environment, not in this file.

    ``PATH`` policy (explicit): the launcher does not scrub or reorder
    ``PATH`` and the registry commands keep their login shells (``sh -lc``),
    so the toolchain resolution is exactly the pre-launcher one — including
    macOS ``path_helper``'s demotion of inherited directories behind the
    system directories. Phase 7 preserves that resolution deliberately
    rather than changing it silently.
    """
    command = render_command(config, permission_mode)
    if "\x00" in command:
        raise ValueError(
            f"worker {config.worker_type!r}'s rendered command contains a NUL byte"
        )
    return (
        _LAUNCHER_TEMPLATE.replace("{failed}", LAUNCH_FAILED_PREFIX)
        .replace("{ready}", READY_MARKER_PREFIX)
        .replace("{PROMPT_ENV_VAR}", PROMPT_ENV_VAR)
        .replace("{command}", shlex.quote(command))
    )


def render_launch_command(
    launcher_path: str | Path,
    *,
    cwd: str | Path | None = None,
) -> str:
    """Build the command handed to the terminal manager for a launcher.

    The launcher is invoked as ``sh <launcher>`` so it needs no execute bit.
    When ``cwd`` is set the whole launch — including the launcher — is
    skipped if the directory cannot be entered, matching the previous
    ``cd <dir> && ( ... )`` behavior.
    """
    launch = f"sh {shlex.quote(str(launcher_path))}"
    if cwd is not None:
        launch = f"cd {shlex.quote(str(cwd))} && ( {launch} )"
    return launch


def _resolve_timeout(task: dict[str, Any], config: WorkerConfig) -> float:
    """Pick the execution timeout from the task, then the worker config."""
    for source in (task.get("timeout"), getattr(config, "default_timeout", None)):
        if source is None:
            continue
        try:
            value = float(source)
        except TypeError, ValueError:
            continue
        if value > 0:
            return value
    return float(_DEFAULT_TIMEOUT_SECONDS)


@dataclass(frozen=True)
class DeliveryRecord:
    """What the readiness handshake reported about prompt delivery."""

    expected_prompt_bytes: int
    expected_prompt_sha256: str
    launcher_prompt_bytes: int | None
    launcher_prompt_sha256: str | None
    delivery_fidelity: str
    ready_latency_seconds: float


@dataclass(frozen=True)
class ResultContract:
    """The verdict from a selected CLI's own structured result contract."""

    ok: bool
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _prompt_digest(prompt: str) -> tuple[int, str]:
    """Byte length and SHA-256 hex digest of the prompt the CLI will read."""
    encoded = prompt.encode("utf-8")
    return len(encoded), hashlib.sha256(encoded).hexdigest()


def _complete_lines(text: str) -> list[str]:
    """Lines that end in a newline, so a partially written marker is ignored."""
    return [line[:-1] for line in text.splitlines(keepends=True) if line.endswith("\n")]


def _parse_marker_fields(line: str, prefix: str) -> dict[str, str] | None:
    """Parse ``key=value`` fields from a marker line carrying ``prefix``."""
    stripped = line.strip()
    if not stripped.startswith(prefix):
        return None
    fields: dict[str, str] = {}
    for token in stripped[len(prefix) :].split():
        if "=" in token:
            key, value = token.split("=", 1)
            fields[key] = value
    return fields


def read_launch_markers(
    ready_path: str | Path | None,
) -> tuple[dict[str, str] | None, dict[str, str] | None]:
    """Read the readiness file, returning ``(failure, ready)`` marker fields.

    A failure record wins over a READY record: a launcher writes the READY
    line immediately before ``exec`` and only appends a failure line if the
    registry command could not be exec'd.
    """
    if ready_path is None:
        return None, None
    try:
        text = Path(ready_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    failure: dict[str, str] | None = None
    ready: dict[str, str] | None = None
    for line in _complete_lines(text):
        failed = _parse_marker_fields(line, LAUNCH_FAILED_PREFIX)
        if failed is not None:
            failure = failed
            continue
        marker = _parse_marker_fields(line, READY_MARKER_PREFIX)
        if marker is not None:
            ready = marker
    return failure, ready


def build_delivery_record(
    ready_fields: dict[str, str],
    *,
    expected_prompt_bytes: int,
    expected_prompt_sha256: str,
    ready_latency_seconds: float,
) -> DeliveryRecord:
    """Compare the launcher's reported prompt bytes/digest with what was written.

    The digest pins the **exported string**, not the file: the launcher
    hashes the bytes it actually read and exported into
    ``MAHAVISHNU_PROMPT``. Where no portable hashing tool exists the marker
    says ``sha256=unavailable`` and the result is ``unverified`` rather
    than a pass the worker did not perform.

    Threat model: this detects truncation, partial writes and wrong-file
    mix-ups. It is advisory, not an integrity guarantee: it does not defend
    against a malicious caller (the caller chooses the prompt), prompt
    injection through repository content, or a compromised host that can
    edit both the prompt file and the readiness marker. Never report a
    verified digest as "the prompt was authentic".
    """
    raw_bytes = ready_fields.get("prompt_bytes")
    try:
        reported_bytes = int(raw_bytes) if raw_bytes is not None else None
    except ValueError:
        reported_bytes = None
    reported_sha = ready_fields.get("sha256")
    if reported_sha is not None:
        reported_sha = reported_sha.strip().lower()
    if reported_sha == "unavailable" or reported_sha is None:
        fidelity = "unverified"
        launcher_sha: str | None = None
    elif re.fullmatch(r"[0-9a-f]{64}", reported_sha):
        launcher_sha = reported_sha
        if (
            reported_bytes == expected_prompt_bytes
            and reported_sha == expected_prompt_sha256
        ):
            fidelity = "verified"
        else:
            fidelity = "mismatch"
    else:
        fidelity = "unverified"
        launcher_sha = None
    return DeliveryRecord(
        expected_prompt_bytes=expected_prompt_bytes,
        expected_prompt_sha256=expected_prompt_sha256,
        launcher_prompt_bytes=reported_bytes,
        launcher_prompt_sha256=launcher_sha,
        delivery_fidelity=fidelity,
        ready_latency_seconds=ready_latency_seconds,
    )


def validate_structured_result(data: Any, *, source: str) -> ResultContract:
    """Apply §4.8's rule to one parsed structured result object.

    A non-success status or ``is_error: true`` is a failure even when the
    process exited 0, and a success status with a missing structured payload
    is a failure.
    """
    if not isinstance(data, dict):
        return ResultContract(
            ok=False,
            error=f"{source}: structured result is not a JSON object",
            metadata={"result_contract": source},
        )
    metadata: dict[str, Any] = {"result_contract": source}
    for key in (
        "status",
        "subtype",
        "exit_reason",
        "is_error",
        "usage",
        "total_cost_usd",
        "session_id",
        "duration_ms",
    ):
        if key in data:
            metadata[key] = data[key]
    is_error: Any = data.get("is_error", data.get("isError", False))
    if isinstance(is_error, str):
        is_error = is_error.strip().lower() in {"true", "1", "yes"}
    status_value: str | None = None
    for key in ("status", "subtype", "exit_reason"):
        if key in data and data[key] is not None:
            status_value = str(data[key]).strip().lower()
            metadata["result_status"] = status_value
            break
    if bool(is_error):
        return ResultContract(
            ok=False,
            error=f"{source}: CLI reported is_error=true",
            metadata=metadata,
        )
    if status_value is not None and status_value not in _SUCCESS_STATUS_VALUES:
        return ResultContract(
            ok=False,
            error=f"{source}: non-success result status {status_value!r}",
            metadata=metadata,
        )
    payload_key = next((key for key in _RESULT_PAYLOAD_KEYS if key in data), None)
    if payload_key is None or data.get(payload_key) is None:
        return ResultContract(
            ok=False,
            error=(
                f"{source}: success status with a missing structured result payload"
            ),
            metadata=metadata,
        )
    metadata["payload_key"] = payload_key
    if isinstance(data.get(payload_key), str):
        metadata["final_text"] = data[payload_key]
    return ResultContract(ok=True, error=None, metadata=metadata)


def evaluate_pax_result_file(path: str | Path | None) -> ResultContract:
    """Read and validate ``terminal-pax``'s result-file contract."""
    source = "terminal-pax"
    if path is None:
        return ResultContract(
            ok=False,
            error=f"{source}: missing structured result (no result file path)",
            metadata={"result_contract": source},
        )
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return ResultContract(
            ok=False,
            error=f"{source}: missing structured result ({exc.__class__.__name__})",
            metadata={"result_contract": source},
        )
    if not raw.strip():
        return ResultContract(
            ok=False,
            error=f"{source}: missing structured result (result file is empty)",
            metadata={"result_contract": source},
        )
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return ResultContract(
            ok=False,
            error=f"{source}: invalid structured result ({exc})",
            metadata={"result_contract": source},
        )
    contract = validate_structured_result(data, source=source)
    if contract.ok and isinstance(data, dict):
        metadata = dict(contract.metadata)
        final = data.get("final_text")
        if isinstance(final, str):
            metadata["final_text"] = final
        return ResultContract(ok=True, error=None, metadata=metadata)
    return contract


def evaluate_claude_result_frame(pane: str) -> ResultContract:
    """Validate the transitional ``terminal-claude`` stream-json result frame."""
    source = "terminal-claude"
    frames: list[dict[str, Any]] = []
    for raw in pane.splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            frames.append(data)
    if not frames:
        return ResultContract(
            ok=False,
            error=f"{source}: missing structured result (no stream-json result frame)",
            metadata={"result_contract": source},
        )
    return validate_structured_result(frames[-1], source=source)


def _sentinel_span(pane: str, marker: str) -> tuple[int, int] | None:
    """Locate a genuine reply's sentinel in the pane.

    Returns ``(answer_start, marker_end)`` for the model's own reply, or
    ``None`` when the model has not answered yet.

    The instruction we send contains the sentinel, so the terminal's echo of
    that instruction contains it too. A plain substring search therefore
    finds the sentinel in the echo within a second -- before the model has
    produced anything -- and reports a completed dispatch that never
    happened. Verified live: a dispatch "succeeded" in 1.05s with the
    prompt's own text as its output, and Bifrost logged no request at all.

    The instruction ends with an anchor *after* the sentinel, so the echo
    reads ``... <marker> <anchor>`` while a genuine reply puts the marker
    on its own, further down the pane. The sentinel therefore only counts
    when it appears after the anchor.

    The pane is flattened first: tmux renders wrapped lines as separate
    rows, so the anchor can straddle a newline. Flattening replaces each
    newline with one space, so indices are unchanged and still address the
    original string.

    An adapter that does not echo at all (the mock) has no anchor; there the
    sentinel can only have come from a reply.
    """
    flat = pane.replace("\n", " ")
    anchor_at = flat.rfind(_ECHO_ANCHOR)
    search_from = anchor_at + len(_ECHO_ANCHOR) if anchor_at != -1 else 0
    found = flat.find(marker, search_from)
    if found == -1:
        return None
    return search_from, found + len(marker)


def _sentinel_replied(pane: str, marker: str) -> bool:
    """True only when the *model* replied, not when the terminal echoed us."""
    return _sentinel_span(pane, marker) is not None


def _completion_pattern(markers: list[str]) -> re.Pattern[str]:
    """Match the shell's standalone record, not its mention in CLI output."""
    alternatives = "|".join(re.escape(marker) for marker in markers if marker)
    if not alternatives:
        return re.compile(r"(?!)")
    return re.compile(rf"^(?:{alternatives})(?: rc=([0-9]+))?[ \t\r]*$", re.MULTILINE)


def _parse_exit_code(match: re.Match[str]) -> int | None:
    """Read the status, retaining compatibility with bare shell markers."""
    return int(match[1]) if match[1] is not None else None


def _output_since(before: str, pane: str, marker: str) -> str:
    """Return the model's answer for this call, without prior history.

    ``capture_output`` returns the whole scrollback, so a long-lived session
    would otherwise hand every ``execute()`` the output of all previous ones.
    The slice starts past the pre-send snapshot; if that anchor is gone (the
    adapter trimmed its buffer), fall back to everything rather than
    silently returning nothing.

    The answer is the text between the end of the echoed instruction and the
    sentinel the model was asked to append -- not the echo, and not the
    sentinel itself.
    """
    if before and pane.startswith(before):
        pane = pane[len(before) :]
    span = _sentinel_span(pane, marker)
    if span is None:
        return pane.strip()
    answer_start, marker_end = span
    return pane[answer_start : marker_end - len(marker)].strip()


class ShellWorker(BaseWorker):
    """A worker that runs a registered shell command in a terminal session.

    The session is launched via the shared :class:`TerminalManager`
    (which routes through the configured adapter — ``mock``,
    ``tmux``, or ``crow``). The session id becomes the
    worker id; one session per worker. ``execute()`` is a
    thin pass-through to the terminal manager's execute interface
    for one-shot prompts; long-lived sessions stay up between
    ``execute()`` calls and only get torn down by ``stop()``.
    """

    def __init__(
        self,
        *,
        config: WorkerConfig,
        terminal_manager: TerminalManager | None,
        session_buddy_client: Any | None = None,
        permission_mode: str | None = None,
        cwd: str | Path | None = None,
        model: str | None = None,
        pax_model_resolver: PaxModelResolver | None = None,
    ) -> None:
        super().__init__(worker_type=config.worker_type)
        self.config = config
        # The resolved approval/sandbox mode, already validated against the
        # CLI's allowlist by :func:`resolve_permission_mode`. ``None`` means
        # "use the registry default", resolved at start().
        self._permission_mode = permission_mode
        # The directory the session starts in. Set by the worktree
        # isolation path (``pool_route_execute`` -> task["cwd"]) so the
        # worker edits the isolated checkout instead of the source repo.
        self._cwd = cwd
        self._model = model
        # Route lookup for terminal-pax when no explicit model is given.
        # Without one, resolve_pax_model refuses (fail closed) rather than
        # inheriting Pax's saved model; the pool and MCP-tool paths hold the
        # same resolver, so every entry point routes identically.
        self._pax_model_resolver = pax_model_resolver
        # terminal_manager may be None at __init__ time when the
        # pool hasn't finished wiring it; the first ``start()``
        # call surfaces the diagnostic. We don't pre-validate
        # here so the pool can construct the worker first and the
        # error message is in the right lifecycle frame.
        self._terminal_manager = terminal_manager
        self._session_buddy_client = session_buddy_client
        self._session_id: str | None = None
        # True when the prompt was delivered with the launch command (the
        # one-shot shape) rather than typed into the session by execute().
        self._prompt_delivered = False
        # The private stderr file for this invocation, when the command
        # redirects stderr. Drained and removed when the run finishes.
        self._stderr_path: str | None = None
        # The file holding the prompt for this invocation, when the prompt
        # was delivered with the launch command. Removed when the run
        # finishes or the worker is stopped.
        self._prompt_file: str | None = None
        # Per-dispatch private artifacts (prompt, launcher, readiness
        # record, result file) all live in one 0700 directory created with
        # mkdtemp; each file inside is mkstemp (O_EXCL, 0600).
        self._dispatch_dir: str | None = None
        self._launcher_file: str | None = None
        self._ready_file: str | None = None
        self._result_file: str | None = None
        # Digest and byte length of the prompt the worker wrote, for the
        # delivery-fidelity comparison against what the launcher reported.
        self._prompt_bytes: int | None = None
        self._prompt_sha256: str | None = None
        self._delivery: DeliveryRecord | None = None
        # Launch start used to measure ready_latency_seconds.
        self._launch_started_mono: float | None = None
        # The pool's dispatch observer: receives ("ready", payload) when
        # the launcher's READY record arrives. The pool owns the dispatch
        # record; the worker only reports the event.
        self._dispatch_observer: Any | None = None

    def set_dispatch_observer(self, observer: Any | None) -> None:
        """Attach the pool's callback for dispatch readiness events."""
        self._dispatch_observer = observer

    def _notify_dispatch(self, event: str, payload: dict[str, Any]) -> None:
        observer = self._dispatch_observer
        if observer is None:
            return
        try:
            observer(event, payload)
        except Exception:  # observer is advisory; never break the dispatch
            logger.exception("ShellWorker dispatch observer failed for event %s", event)

    async def start(self, *, prompt: str | None = None) -> str:
        if self._terminal_manager is None:
            raise RuntimeError(
                f"ShellWorker {self.worker_type!r} requires an initialized "
                f"terminal_manager. Check the pool's terminal_manager wiring "
                f"and the orchestrator's startup logs."
            )
        # The Bifrost Phase D env-injection runs inside
        # ``terminal_manager.launch_sessions`` — it injects
        # OPENAI_BASE_URL / ANTHROPIC_BASE_URL based on the
        # configured bifrost.routing flags. We don't need to
        # know about that here; it's the terminal manager's job.
        mode = resolve_permission_mode(self.config, self._permission_mode)

        # The prompt is data, so it travels as an environment variable that
        # the command reads as "$MAHAVISHNU_PROMPT". It is never
        # interpolated into the command string: the command reaches tmux as
        # a single string that tmux runs via /bin/sh -c, so an interpolated
        # prompt containing ";" or "$(...)" would execute.
        #
        # It travels in a FILE, though, not in the variable itself: the
        # session is launched by handing tmux "-e KEY=VALUE" pairs, so tmux
        # reads the prompt out of its own argv -- and tmux caps that
        # command at roughly 16-24 KB (measured on this host: 16 KB
        # launched, 24 KB failed with "command too long"). A prompt that
        # big is ordinary, and the failure it produced named neither the
        # prompt nor the limit. The generated launcher reads the file into
        # MAHAVISHNU_PROMPT, exports it, emits READY, then execs the
        # validated registry command.
        env_overrides: dict[str, str] = {}
        # Propagate the control plane's span context into the worker's
        # process environment so the worker's own spans join the tree.
        # No current span -> the helper returns an empty mapping.
        from mahavishnu.core.observability import current_trace_env

        env_overrides.update(current_trace_env())
        if self.worker_type == PAX_WORKER_TYPE:
            env_overrides["MAHAVISHNU_PAX_MODEL"] = resolve_pax_model(
                prompt or "", self._model, self._pax_model_resolver
            )
            env_overrides["MAHAVISHNU_PAX_EXECUTABLE"] = require_pax_executable()
            env_overrides[PAX_DATABASE_ENV] = require_pax_database()
            profile_root = require_pax_home()
            env_overrides[PAX_HOME_ENV] = profile_root
            # The profile root is the worker's XDG_CONFIG_HOME, so its MCP
            # server mounts and logs stay its own instead of the operator's.
            env_overrides["XDG_CONFIG_HOME"] = profile_root
        if prompt is not None:
            env_overrides[PROMPT_FILE_ENV_VAR] = self._write_prompt_file(prompt)
            self._ready_file = self._create_private_file("ready-", ".marker")
            env_overrides[LAUNCH_READY_ENV_VAR] = self._ready_file
            if self.worker_type == PAX_WORKER_TYPE:
                self._result_file = self._create_private_file("result-", ".json")
                env_overrides[RESULT_FILE_ENV_VAR] = self._result_file
            launcher = self._write_launcher(mode)
            command = render_launch_command(launcher, cwd=self._cwd)
            # The prompt went out with the launch command, so the CLI is
            # already running it. ``execute()`` must first await the
            # launcher's READY handshake, then wait for completion.
            self._prompt_delivered = True
            self._launch_started_mono = time.monotonic()
        else:
            command = render_command(self.config, mode)
            if self._cwd is not None:
                command = f"cd {shlex.quote(str(self._cwd))} && ( {command} )"

        # The one-shot commands send the CLI's stderr to a file rather
        # than to the pane, where the MCP servers' startup noise would sit
        # at the head and hide the answer.
        #
        # The decision is made against the REGISTRY command (self.config.command),
        # not the rendered launch string: with a generated launcher the
        # string handed to tmux is ``sh <launcher>`` and never contains
        # MAHAVISHNU_STDERR_PATH, so checking the rendered command would
        # silently send stderr to /dev/null and lose the failure diagnostic.
        #
        # The file is created HERE, not by the shell: a fixed pathname in
        # a shared directory is a symlink target for anything else on the
        # machine, and the default umask would make it world-readable.
        # mkstemp creates it atomically (O_EXCL) with mode 0600, and the
        # path is unique per invocation so concurrent workers cannot
        # interleave into the same file.
        if STDERR_PATH_ENV_VAR in self.config.command:
            fd, path = tempfile.mkstemp(
                prefix="mahavishnu-worker-stderr-",
                suffix=".log",
                dir=self._dispatch_dir,
            )
            os.close(fd)
            env_overrides[STDERR_PATH_ENV_VAR] = path
            self._stderr_path = path

        try:
            sessions = await self._terminal_manager.launch_sessions(
                command=command,
                count=1,
                worker_type=self.worker_type,
                env_overrides=env_overrides,
            )
        except BaseException:
            self._drain_stderr()
            self._cleanup_dispatch_files()
            raise
        if not sessions:
            self._drain_stderr()
            self._cleanup_dispatch_files()
            raise RuntimeError(
                f"ShellWorker {self.worker_type!r} failed to launch a "
                f"terminal session (adapter returned no session ids)"
            )
        self._session_id = sessions[0]
        self._status = WorkerStatus.RUNNING
        logger.info(
            f"ShellWorker started: worker_type={self.worker_type} session_id={self._session_id}"
        )
        return self._session_id

    async def execute(self, task: dict[str, Any]) -> WorkerResult:
        """Wait for the CLI to finish and report what it produced.

        req: Phase 4 -- this used to return ``COMPLETED`` unconditionally
        without sending anything, which was indistinguishable from real work:
        a dispatch through ``WorkerOrchestratorAdapter`` went green in
        0.187s with empty output while Bifrost logged nothing at all.

        Two shapes, picked by how the prompt was delivered:

        - **One-shot** (the prompt went out with the launch command, so the
          CLI is already running it): wait for a completion marker to
          appear in the pane. The registry's command ends with a
          ``printf`` of that marker, so it lands when the CLI exits --
          no cooperation from the model required.
        - **Interactive** (the prompt is typed into a live session): the
          CLI has no completion signal of its own, so the prompt is
          suffixed with a unique sentinel and the pane is polled until
          the sentinel comes back. Polling ``capture_output`` alone
          cannot work -- an LLM pausing between tokens is
          indistinguishable from being done.

        The session is long-lived and is left running; only ``stop()`` tears
        it down. Output is the pane text produced by *this* call, computed by
        slicing away the snapshot taken before the prompt was sent, so
        consecutive calls on one worker do not return each other's history.
        """
        if not self._session_id:
            return WorkerResult(
                worker_id="unknown",
                status=WorkerStatus.FAILED,
                error="ShellWorker.execute called before start()",
            )
        if self._terminal_manager is None:
            # ``start()`` is the guard for this, but ``execute`` may be reached
            # through a pool that constructed the worker before wiring it.
            return WorkerResult(
                worker_id=self._session_id,
                status=WorkerStatus.FAILED,
                error=f"ShellWorker {self.worker_type!r} has no terminal_manager",
            )
        prompt = task.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return WorkerResult(
                worker_id=self._session_id,
                status=WorkerStatus.FAILED,
                error="ShellWorker.execute requires a non-empty 'prompt' in the task",
            )

        if self._prompt_delivered:
            readiness = await self._await_launch_ready(task)
            if isinstance(readiness, WorkerResult):
                return readiness
            return await self._await_completion(task)

        marker = f"{_DONE_SENTINEL_PREFIX}{uuid4().hex[:12]}"
        # Wait for the CLI to draw before typing: the session was launched
        # a moment ago and the keystrokes would otherwise land before the
        # CLI owns the terminal, and be dropped.
        await self._await_ready()
        before = await self._terminal_manager.capture_output(self._session_id)
        await self._terminal_manager.send_command(
            self._session_id,
            build_instruction(prompt, marker),
        )

        timeout_s = _resolve_timeout(task, self.config)
        deadline = time.monotonic() + timeout_s
        pane = before
        while time.monotonic() < deadline:
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
            # The cheap poll only has to see the marker. The precise
            # check needs the anchor that tells the model's marker from
            # the terminal's echo of ours, and the answer between them,
            # so the history is read once -- when the marker turns up --
            # rather than on every poll.
            pane = await self._terminal_manager.capture_output(
                self._session_id, lines=_POLL_PANE_ROWS
            )
            if marker in pane:
                full = await self._terminal_manager.capture_output(self._session_id)
                if _sentinel_replied(full, marker):
                    return WorkerResult(
                        worker_id=self._session_id,
                        status=WorkerStatus.COMPLETED,
                        output=_output_since(before, full, marker),
                        exit_code=0,
                        duration_seconds=timeout_s - (deadline - time.monotonic()),
                        metadata={"session_id": self._session_id, "sentinel": marker},
                    )
                pane = full
            if self._status is WorkerStatus.CANCELLED:
                break

        return WorkerResult(
            worker_id=self._session_id,
            status=WorkerStatus.TIMEOUT,
            output=_output_since(before, pane, marker),
            error=(
                f"CLI did not emit sentinel {marker!r} within {timeout_s}s; "
                "the prompt may not have been accepted by the session"
            ),
            duration_seconds=timeout_s,
            metadata={
                "session_id": self._session_id,
                "sentinel": marker,
                "timed_out": True,
            },
        )

    def _ensure_dispatch_dir(self) -> str:
        """Create (once) the 0700 directory holding this dispatch's files."""
        if self._dispatch_dir is None:
            self._dispatch_dir = tempfile.mkdtemp(prefix="mahavishnu-dispatch-")
        return self._dispatch_dir

    def _create_private_file(self, prefix: str, suffix: str) -> str:
        """Create an O_EXCL 0600 file inside the per-dispatch directory."""
        fd, path = tempfile.mkstemp(
            prefix=prefix, suffix=suffix, dir=self._ensure_dispatch_dir()
        )
        os.close(fd)
        return path

    def _write_launcher(self, permission_mode: str | None) -> str:
        """Write the generated dispatch launcher to a private file."""
        script = render_launcher(self.config, permission_mode)
        fd, path = tempfile.mkstemp(
            prefix="launch-", suffix=".sh", dir=self._ensure_dispatch_dir()
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(script)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(path).unlink()
            raise
        self._launcher_file = path
        return path

    def _write_prompt_file(self, prompt: str) -> str:
        """Write the prompt to a private file and return its path.

        The file is created with ``mkstemp`` (O_EXCL, mode 0600) so the
        name is unique per invocation and cannot be pre-created by
        another process on the machine -- a fixed pathname in a shared
        directory is a symlink target. The path is the only thing that
        rides the environment; the prompt itself never becomes an argv
        entry, which is what tmux's command limit would reject.

        The digest and byte count are computed over the exact bytes
        written, for comparison against what the launcher reports
        actually reading and exporting.
        """
        encoded = prompt.encode("utf-8")
        fd, path = tempfile.mkstemp(
            prefix="prompt-", suffix=".txt", dir=self._ensure_dispatch_dir()
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(path).unlink()
            raise
        self._prompt_file = path
        self._prompt_bytes = len(encoded)
        self._prompt_sha256 = hashlib.sha256(encoded).hexdigest()
        return path

    def _cleanup_prompt_file(self) -> None:
        """Remove the prompt file, if this invocation wrote one."""
        path = self._prompt_file
        self._prompt_file = None
        if path is None:
            return
        with contextlib.suppress(OSError):
            Path(path).unlink()

    def _cleanup_dispatch_files(self) -> None:
        """Remove the prompt, launcher, readiness and result files."""
        for attr in ("_prompt_file", "_launcher_file", "_ready_file", "_result_file"):
            path = getattr(self, attr)
            setattr(self, attr, None)
            if path is not None:
                with contextlib.suppress(OSError):
                    Path(path).unlink()
        directory = self._dispatch_dir
        self._dispatch_dir = None
        if directory is not None:
            with contextlib.suppress(OSError):
                Path(directory).rmdir()

    def _drain_stderr(self, limit: int = 2000) -> str:
        """Read this invocation's stderr tail and remove the file.

        The file was created with mkstemp (0600, unique, no symlink
        following) so nothing else on the machine can read it or point
        it somewhere else. It is removed here so no diagnostic litter
        accumulates in the temp directory.
        """
        path = self._stderr_path
        self._stderr_path = None
        if path is None:
            return ""
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:
            return ""
        finally:
            with contextlib.suppress(OSError):
                Path(path).unlink()
        text = text.strip()
        return text[-limit:] if len(text) > limit else text

    def _delivery_metadata(self) -> dict[str, Any]:
        """Prompt-delivery facts attached to every result after READY."""
        delivery = self._delivery
        if delivery is not None:
            return {
                "delivery_fidelity": delivery.delivery_fidelity,
                "prompt_sha256": delivery.expected_prompt_sha256,
                "prompt_bytes": delivery.expected_prompt_bytes,
                "launcher_prompt_bytes": delivery.launcher_prompt_bytes,
                "launcher_prompt_sha256": delivery.launcher_prompt_sha256,
                "ready_latency_seconds": delivery.ready_latency_seconds,
            }
        if self._prompt_sha256 is not None:
            return {
                "prompt_sha256": self._prompt_sha256,
                "prompt_bytes": self._prompt_bytes,
            }
        return {}

    def _readiness_failure(
        self,
        message: str,
        *,
        condition: str,
        failure: dict[str, str] | None,
        duration_seconds: float,
    ) -> WorkerResult:
        """Build a FAILED readiness result and discard this dispatch's files."""
        metadata = dict(self._delivery_metadata())
        stderr_tail = self._drain_stderr()
        metadata.update(
            {
                "session_id": self._session_id,
                "condition": condition,
                "readiness_error": True,
                "stderr_tail": stderr_tail,
            }
        )
        if failure is not None:
            metadata["launcher_failure"] = dict(failure)
        self._cleanup_dispatch_files()
        suffix = f"; the CLI's stderr: {stderr_tail}" if stderr_tail else ""
        return WorkerResult(
            worker_id=self._session_id or "unknown",
            status=WorkerStatus.FAILED,
            output=None,
            error=f"{message}{suffix}",
            exit_code=None,
            duration_seconds=duration_seconds,
            metadata=metadata,
        )

    async def _await_launch_ready(
        self, task: dict[str, Any]
    ) -> DeliveryRecord | WorkerResult:
        """Wait for the generated launcher's READY record on its file.

        Polling the per-dispatch file at ~25 ms replaces the pane capture
        subprocess at 1.0 s: the marker is written immediately before the
        launcher ``exec``s the CLI, so the handshake costs milliseconds and
        spawns no subprocess. A missing READY after the timeout, a launcher
        that exits before READY and an ``exec`` failure each return FAILED
        with a readiness diagnosis rather than a TIMEOUT.
        """
        if self._ready_file is None:
            return DeliveryRecord(
                expected_prompt_bytes=self._prompt_bytes or 0,
                expected_prompt_sha256=self._prompt_sha256 or "",
                launcher_prompt_bytes=None,
                launcher_prompt_sha256=None,
                delivery_fidelity="unverified",
                ready_latency_seconds=0.0,
            )
        task_timeout = _resolve_timeout(task, self.config)
        timeout_s = (
            min(_READINESS_TIMEOUT_SECONDS, task_timeout)
            if task_timeout > 0
            else _READINESS_TIMEOUT_SECONDS
        )
        start = (
            self._launch_started_mono
            if self._launch_started_mono is not None
            else time.monotonic()
        )
        deadline = time.monotonic() + timeout_s
        while True:
            failure, ready = read_launch_markers(self._ready_file)
            elapsed = max(0.0, time.monotonic() - start)
            if failure is not None:
                phase = failure.get("phase", "ready")
                rc = failure.get("rc", "?")
                reason = failure.get("reason", "unknown")
                if phase == "exec":
                    message = (
                        "launcher could not exec the registry command "
                        f"(rc={rc}, reason={reason}); readiness handshake failed"
                    )
                    condition = "launcher_exec_failed"
                else:
                    message = (
                        f"launcher failed before READY (rc={rc}, reason={reason}); "
                        "readiness handshake did not complete"
                    )
                    condition = "launcher_exit_before_ready"
                return self._readiness_failure(
                    message,
                    condition=condition,
                    failure=failure,
                    duration_seconds=elapsed,
                )
            if ready is not None:
                raw_bytes = ready.get("prompt_bytes")
                try:
                    reported_bytes = int(raw_bytes) if raw_bytes is not None else None
                except ValueError:
                    reported_bytes = None
                if reported_bytes is None:
                    return self._readiness_failure(
                        "launcher readiness marker is malformed (missing "
                        "prompt_bytes); readiness handshake failed",
                        condition="malformed_ready_marker",
                        failure=ready,
                        duration_seconds=elapsed,
                    )
                delivery = build_delivery_record(
                    ready,
                    expected_prompt_bytes=self._prompt_bytes or 0,
                    expected_prompt_sha256=self._prompt_sha256
                    or hashlib.sha256(b"").hexdigest(),
                    ready_latency_seconds=elapsed,
                )
                self._delivery = delivery
                self._notify_dispatch(
                    "ready",
                    {
                        "worker_id": self._session_id,
                        "prompt_bytes": delivery.launcher_prompt_bytes
                        if delivery.launcher_prompt_bytes is not None
                        else delivery.expected_prompt_bytes,
                        "expected_prompt_bytes": delivery.expected_prompt_bytes,
                        "ready_latency_seconds": delivery.ready_latency_seconds,
                        "prompt_sha256": delivery.expected_prompt_sha256,
                        "launcher_prompt_bytes": delivery.launcher_prompt_bytes,
                        "launcher_prompt_sha256": delivery.launcher_prompt_sha256,
                        "delivery_fidelity": delivery.delivery_fidelity,
                    },
                )
                return delivery
            if time.monotonic() >= deadline:
                return self._readiness_failure(
                    f"launcher readiness timeout: no {READY_MARKER_PREFIX} "
                    f"marker within {timeout_s:.3f}s; readiness handshake failed",
                    condition="readiness_timeout",
                    failure=None,
                    duration_seconds=elapsed,
                )
            await asyncio.sleep(_READY_POLL_INTERVAL_SECONDS)

    def _evaluate_result_contract(
        self, pane: str, exit_code: int | None
    ) -> ResultContract:
        """Validate the selected worker CLI's own structured result contract."""
        if self.worker_type == PAX_WORKER_TYPE:
            return evaluate_pax_result_file(self._result_file)
        if self.worker_type == "terminal-claude":
            return evaluate_claude_result_frame(pane)
        return ResultContract(ok=True)

    async def _await_completion(self, task: dict[str, Any]) -> WorkerResult:
        """Wait for the CLI to exit, signalled by a completion marker.

        The registry's one-shot commands end with a ``printf`` of the
        marker, so the marker lands exactly when the CLI is done -- no
        cooperation from the model required, and no dependence on the
        model emitting a token on a line of its own.

        A worker whose config declares no completion marker can only be
        waited on until the timeout; that is reported as a timeout
        rather than a silent success. A zero exit is not enough on its
        own: the selected CLI's structured result contract must also say
        success with its payload present.
        """
        markers = list(self.config.completion_markers or [])
        completion = _completion_pattern(markers)
        timeout_s = _resolve_timeout(task, self.config)
        deadline = time.monotonic() + timeout_s
        manager = self._terminal_manager
        session_id = self._session_id
        if manager is None or session_id is None:
            return WorkerResult(
                worker_id=session_id or "unknown",
                status=WorkerStatus.FAILED,
                error=f"ShellWorker {self.worker_type!r} has no terminal session",
            )
        pane = await manager.capture_output(session_id, lines=_POLL_PANE_ROWS)
        while time.monotonic() < deadline:
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)
            pane = await manager.capture_output(session_id, lines=_POLL_PANE_ROWS)
            if (record := completion.search(pane)) is not None:
                # The marker is the last thing the shell prints, so the
                # poll that sees it is enough to know the run is over.
                # The answer may be longer than the pane, though, so
                # read the history once, now that there is nothing left
                # to wait for -- polling it every second would re-read
                # the whole session once a second for the length of
                # the run.
                pane = await manager.capture_output(session_id)
                stderr_tail = self._drain_stderr()
                exit_code = _parse_exit_code(record)
                contract = self._evaluate_result_contract(pane, exit_code)
                output = completion.sub("", pane).strip()
                metadata: dict[str, Any] = {
                    "session_id": session_id,
                    "completion_markers": markers,
                    "stderr_tail": stderr_tail,
                    **self._delivery_metadata(),
                    **contract.metadata,
                }
                # The launcher read the prompt file before exec'ing the
                # CLI, so it is safe to remove the dispatch's files now.
                self._cleanup_dispatch_files()
                duration = timeout_s - (deadline - time.monotonic())
                if exit_code not in (None, 0):
                    # The CLI exited non-zero: it failed. Reporting this
                    # as a success is how a dispatch "went green in
                    # 0.187s with empty output while Bifrost logged
                    # nothing at all" -- the marker alone only says the
                    # process ended, not that it did the work.
                    return WorkerResult(
                        worker_id=session_id,
                        status=WorkerStatus.FAILED,
                        output=output,
                        error=(
                            f"CLI exited with status {exit_code}"
                            + (
                                f"; the CLI's stderr: {stderr_tail}"
                                if stderr_tail
                                else ""
                            )
                        ),
                        exit_code=exit_code,
                        duration_seconds=duration,
                        metadata=metadata,
                    )
                if not contract.ok:
                    return WorkerResult(
                        worker_id=session_id,
                        status=WorkerStatus.FAILED,
                        output=output,
                        error=contract.error
                        or f"{self.worker_type}: structured result rejected",
                        exit_code=exit_code,
                        duration_seconds=duration,
                        metadata=metadata,
                    )
                return WorkerResult(
                    worker_id=session_id,
                    status=WorkerStatus.COMPLETED,
                    output=output,
                    exit_code=exit_code,
                    duration_seconds=duration,
                    metadata=metadata,
                )
            if self._status is WorkerStatus.CANCELLED:
                break

        # A launcher whose ``exec`` failed can append its failure record
        # just after the READY poll saw the marker; report that as the
        # distinct launcher failure instead of a CLI timeout.
        late_failure, _ = read_launch_markers(self._ready_file)
        if late_failure is not None:
            rc = late_failure.get("rc", "?")
            reason = late_failure.get("reason", "unknown")
            phase = late_failure.get("phase", "exec")
            if phase == "exec":
                message = (
                    "launcher could not exec the registry command "
                    f"(rc={rc}, reason={reason}); readiness handshake failed"
                )
                condition = "launcher_exec_failed"
            else:
                message = (
                    f"launcher failed before READY (rc={rc}, reason={reason}); "
                    "readiness handshake did not complete"
                )
                condition = "launcher_exit_before_ready"
            return self._readiness_failure(
                message,
                condition=condition,
                failure=late_failure,
                duration_seconds=timeout_s,
            )
        stderr_tail = self._drain_stderr()
        metadata = {
            "session_id": session_id,
            "timed_out": True,
            **self._delivery_metadata(),
        }
        self._cleanup_dispatch_files()
        return WorkerResult(
            worker_id=session_id,
            status=WorkerStatus.TIMEOUT,
            output=pane.strip(),
            error=(
                f"CLI did not emit any completion marker {markers!r} within {timeout_s}s"
                + (f"; the CLI's stderr: {stderr_tail}" if stderr_tail else "")
            ),
            duration_seconds=timeout_s,
            metadata=metadata,
        )

    async def _await_ready(self, timeout_s: float = _READY_TIMEOUT_SECONDS) -> None:
        """Wait for the CLI to draw something before typing into it.

        The session is launched and the prompt is typed immediately, so
        without this wait the keystrokes can land while the CLI is still
        starting -- before it has put the terminal into its own input
        mode -- and be dropped. A live dispatch then waits the full
        timeout for a model reply that was never asked for.

        A CLI that never draws (a plain shell) costs the wait and then
        the input is typed anyway.
        """
        deadline = time.monotonic() + timeout_s
        manager = self._terminal_manager
        session_id = self._session_id
        if manager is None or session_id is None:
            return
        while time.monotonic() < deadline:
            pane = await manager.capture_output(session_id)
            if pane.strip():
                return
            await asyncio.sleep(_POLL_INTERVAL_SECONDS)

    async def stop(self) -> None:
        # Drain and unlink the stderr file here too: a stopped or timed-out
        # dispatch previously leaked a /tmp/mahavishnu-worker-stderr-*.log.
        self._drain_stderr()
        self._cleanup_dispatch_files()
        if self._session_id and self._terminal_manager is not None:
            try:
                # TerminalManager exposes close_session (singular); close_sessions
                # does not exist on the manager — that was an API drift typo.
                await self._terminal_manager.close_session(self._session_id)
            except Exception:  # shutdown cleanup — best-effort, never fatal
                logger.exception(
                    f"ShellWorker.stop: close_session failed for session_id={self._session_id}"
                )
        # WorkerStatus has no STOPPED; CANCELLED is the right value for a
        # cooperative shutdown (DEGRADED is for runtime degradation, not stop).
        self._status = WorkerStatus.CANCELLED

    async def status(self) -> WorkerStatus:
        """Return the worker's current status.

        SHELL workers are long-lived sessions; the status field
        is the source of truth (set by ``start()`` and ``stop()``).
        A future iteration could poll the terminal manager for
        session liveness, but for the gate's purpose the cached
        status is sufficient.
        """
        return self._status

    async def get_progress(self) -> dict[str, Any]:
        """Return a minimal progress snapshot.

        The Qwen gate's pass criterion is the llm_dispatch.log
        caller_id line, not progress metrics. This method
        returns the cached status + session_id so any future
        progress-aware caller (e.g. a CLI ``worker status``
        command) can see at least the worker_type and session_id.
        """
        return {
            "status": self._status.value,
            "session_id": self._session_id,
            "worker_type": self.worker_type,
            "output_preview": "",
        }


__all__ = ["ShellWorker"]
