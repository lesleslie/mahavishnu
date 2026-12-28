"""Module-level Shepherd task backing the ``command`` shortcut.

req: REQ-BIFROST-033 (worker substrate)

This module exists to be *registerable*, and that constraint dictates its
shape. Shepherd's ``TaskLibrary.register`` reads the source of the module
that defines a task and refuses two things:

- a body that is not introspectable (so no per-call closure);
- **any relative import anywhere in the defining module**.

``shepherd_backend.py`` is full of relative imports, so a task defined there
can never be registered::

    TaskRegistrationError: task source
    'mahavishnu.workers.shepherd_backend:_run_shell_command'
    uses relative import at line 55; register an explicit task bundle instead

The command is passed as a task argument, not captured in a closure or a
module global: Shepherd keys a registered task by import path, so every
dispatch resolves to the same callable, and the confined task runs in a
separate subprocess where process-global state is not shared with the
caller.

The task body runs the command inside the Shepherd jail and writes its
stdout, stderr and exit code to ``RESULT_FILENAME`` through the workspace
grant, so the parent worker can map the command outcome into a
:class:`~mahavishnu.workers.base.WorkerResult`.
"""

from __future__ import annotations

# Absolute import only. Shepherd rejects a defining module containing a
# *relative* import, and it resolves the annotation below through
# ``typing.get_type_hints``, which needs ``GitRepo`` in this module's globals --
# so it cannot move into a TYPE_CHECKING block despite being used only in an
# annotation.
from pathlib import Path

from shepherd import GitRepo  # noqa: TC002, RUF100

#: Workspace-relative file the task writes its command result into. The
#: parent reads it from the retained run output (or the workspace on disk);
#: it remains part of the run's published workspace output.
RESULT_FILENAME = ".mahavishnu-shepherd-result.json"


def run_shell_command(repo: GitRepo, command: str) -> str:
    """Execute ``command`` inside the jail and record its result.

    ``repo`` is the workspace grant the substrate binds. It declares the
    confinement contract -- Shepherd refuses a run whose signature carries
    no ``GitRepo`` handle -- and is also the write surface this body uses
    to record the command outcome in the workspace.

    Callers validate the command first: ``_exec_guard`` runs at the
    ``execute`` boundary, before the command reaches here.
    """
    import json
    import subprocess

    completed = subprocess.run(
        ["/bin/sh", "-c", command],
        capture_output=True,
        text=True,
        check=False,
    )
    payload = {
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "exit_code": completed.returncode,
    }
    Path(RESULT_FILENAME).write_bytes(json.dumps(payload).encode("utf-8"))
    return completed.stdout
