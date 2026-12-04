"""Declared RBAC principals — the durable half of the user store.

Why this module exists
----------------------
``RBACManager`` keeps its users in memory: ``self.users`` is a plain
dict with no store behind it. So a principal created while the server
is running is gone when the process ends, and a principal that must
survive a restart has to be *declared* somewhere the server reads at
boot.

That is what this module is: the format, the reader and the writer for
``settings/principals.yaml``. The server registers each declared
principal at startup, alongside the two it builds in
(``internal_service`` and ``plan_reader``), and the CLI writes the file
when an operator provisions one.

Why the file and not an MCP tool
--------------------------------
User provisioning used to be the MCP tool ``mahavishnu_create_user``.
It was a privilege-escalation path: the tool carried no auth gate, and
its only check sat inside ``if user_id_caller:`` — a parameter that
defaults to ``None``. A caller that omitted it reached
``rbac_manager.create_user`` with any role it named, so any client
that could reach the server could mint itself an ``admin``.

The identity channel is still forgeable by name (see
``docs/decisions/2026-12-04-verified-identity-channel.md``), so no gate
built on a caller-supplied name would have been a real boundary. The
tool is gone instead, and provisioning happens where the caller already
holds full trust: in the operator's shell.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigurationError

__all__ = [
    "PRINCIPALS_ENV_VAR",
    "PrincipalSpec",
    "default_principals_path",
    "read_principals",
    "write_principals",
]

PRINCIPALS_ENV_VAR = "MAHAVISHNU_PRINCIPALS_FILE"
"""Environment variable that overrides where the declared principals live."""

#: The file's default location, relative to the repository root.
PRINCIPALS_RELATIVE_PATH = "settings/principals.yaml"


class PrincipalSpec:
    """One declared principal.

    Attributes:
        user_id: The principal's identity.
        roles: The role names it carries.
        allowed_repos: The repositories it is scoped to, or ``None`` for
            every repository.
    """

    __slots__ = ("allowed_repos", "roles", "user_id")

    def __init__(
        self,
        user_id: str,
        roles: list[str],
        allowed_repos: list[str] | None = None,
    ) -> None:
        self.user_id = user_id
        self.roles = list(roles)
        self.allowed_repos = allowed_repos

    def __repr__(self) -> str:
        return (
            f"PrincipalSpec(user_id={self.user_id!r}, roles={self.roles!r}, "
            f"allowed_repos={self.allowed_repos!r})"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PrincipalSpec):
            return NotImplemented
        return (
            self.user_id == other.user_id
            and self.roles == other.roles
            and self.allowed_repos == other.allowed_repos
        )


def default_principals_path() -> Path:
    """Return the path the declared principals are read from.

    ``MAHAVISHNU_PRINCIPALS_FILE`` wins; otherwise the file is at
    ``settings/principals.yaml`` in the repository root.

    Returns:
        The path. The file is not required to exist.
    """
    override = os.environ.get(PRINCIPALS_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    # ``mahavishnu/core/principals.py`` → the repository root is two
    # levels up. An installed wheel has no repository root, and the
    # path simply does not exist there — which is not an error.
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root / PRINCIPALS_RELATIVE_PATH


def _coerce(entry: Any, index: int) -> PrincipalSpec:
    """One declared entry as a :class:`PrincipalSpec`.

    Args:
        entry: The entry, as read from the file.
        index: Its position, for the error message.

    Returns:
        The principal it declares.

    Raises:
        ConfigurationError: The entry is not a well-formed declaration.
    """
    if not isinstance(entry, dict):
        raise ConfigurationError(
            message=f"principals[{index}] is not a mapping",
            details={"entry": repr(entry)},
        )
    user_id = entry.get("user_id")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ConfigurationError(
            message=f"principals[{index}] has no user_id",
            details={"entry": repr(entry)},
        )
    roles = entry.get("roles")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise ConfigurationError(
            message=f"principals[{index}] ({user_id}) has no list of role names",
            details={"entry": repr(entry)},
        )
    allowed_repos = entry.get("allowed_repos")
    if allowed_repos is not None and not isinstance(allowed_repos, list):
        raise ConfigurationError(
            message=f"principals[{index}] ({user_id}) has a malformed allowed_repos",
            details={"entry": repr(entry)},
        )
    return PrincipalSpec(
        user_id=user_id.strip(),
        roles=[role.strip() for role in roles],
        allowed_repos=(
            [str(repo) for repo in allowed_repos] if allowed_repos is not None else None
        ),
    )


def read_principals(path: Path | None = None) -> list[PrincipalSpec]:
    """Read the declared principals.

    A missing file is not an error: it means "no declared principals",
    which is the state a fresh checkout is in.

    Args:
        path: The file to read, or ``None`` for the default location.

    Returns:
        The principals the file declares.

    Raises:
        ConfigurationError: The file exists but does not parse, or
            declares an entry that is not well-formed.
    """
    target = path or default_principals_path()
    if not target.is_file():
        return []
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(
            message=f"the principals file could not be read: {exc}",
            details={"path": str(target)},
        ) from exc

    if document is None:
        return []
    if not isinstance(document, dict) or "principals" not in document:
        raise ConfigurationError(
            message="the principals file has no 'principals' key",
            details={"path": str(target)},
        )
    entries = document.get("principals")
    if not isinstance(entries, list):
        raise ConfigurationError(
            message="'principals' is not a list",
            details={"path": str(target)},
        )
    return [_coerce(entry, index) for index, entry in enumerate(entries)]


def write_principals(principals: list[PrincipalSpec], path: Path | None = None) -> Path:
    """Write the declared principals.

    The file is written whole, so a caller that wants to change one
    entry reads the file first and writes back the result.

    Args:
        principals: The principals to declare.
        path: The file to write, or ``None`` for the default location.

    Returns:
        The path written.

    Raises:
        ConfigurationError: The file could not be written.
    """
    target = path or default_principals_path()
    document = {
        "principals": [
            {
                "user_id": principal.user_id,
                "roles": principal.roles,
                "allowed_repos": principal.allowed_repos,
            }
            for principal in principals
        ]
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            yaml.safe_dump(document, sort_keys=False, default_flow_style=False),
            encoding="utf-8",
        )
    except OSError as exc:
        raise ConfigurationError(
            message=f"the principals file could not be written: {exc}",
            details={"path": str(target)},
        ) from exc
    return target
