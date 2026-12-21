"""Mahavishnu-specific IPython magic commands."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from IPython.core.magic import Magics, line_magic, magics_class

from ..core.async_patterns import run_sync
from .formatters import RepoFormatter, WorkflowFormatter

if TYPE_CHECKING:
    from ..core.app import MahavishnuApp

logger = logging.getLogger(__name__)

#: Failures from fetching/formatting a workflow in the magic: event-loop
#: runtime errors, malformed workflow payloads, or missing attributes/keys.
_WORKFLOW_MAGIC_ERRORS: tuple[type[Exception], ...] = (
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)


@magics_class
class MahavishnuMagics(Magics):
    """Mahavishnu-specific magic commands.

    Provides convenience commands for repository and workflow inspection.
    """

    def __init__(self, shell: Any):
        """Initialize magics.

        Args:
            shell: IPython shell instance
        """
        super().__init__(shell)
        self.app: MahavishnuApp | None = None
        self.repo_formatter = RepoFormatter()
        self.workflow_formatter = WorkflowFormatter()

    def set_app(self, app: MahavishnuApp) -> None:
        """Set application reference.

        Args:
            app: MahavishnuApp instance
        """
        self.app = app

    @line_magic
    def repos(self, line: str) -> None:
        """List repositories. Usage: %repos [tag]

        Args:
            line: Command arguments (optional tag filter)
        """
        if not self.app:
            print("No application configured")
            return

        tag = line.strip() or None

        # Get repos from app
        repos = self.app.get_all_repos() if hasattr(self.app, "get_all_repos") else []

        # Filter by tag if specified
        if tag:
            repos = [r for r in repos if tag in r.get("tags", [])]

        self.repo_formatter.format_repos(repos, show_tags=True)

    @line_magic
    def workflow(self, line: str) -> None:
        """Show workflow details. Usage: %workflow <id>

        Args:
            line: Command arguments (workflow ID)
        """
        if not self.app:
            print("No application configured")
            return

        workflow_id = line.strip()
        if not workflow_id:
            print("Usage: %workflow <id>")
            return

        try:
            workflow = run_sync(self.app.workflow_state_manager.get(workflow_id))
            if not workflow:
                print(f"Workflow not found: {workflow_id}")
                return
            self.workflow_formatter.format_workflow_detail(workflow)
        except _WORKFLOW_MAGIC_ERRORS as e:  # report the lookup/formatting failure
            print(f"Error fetching workflow: {e}")
