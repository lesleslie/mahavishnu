"""Declared RBAC principals — the durable half of the user store.

Why this module exists
----------------------
``RBACManager`` keeps its users in memory: ``self.users`` is a plain
dict with no store behind it. So a principal created while the server
is running is gone when the process ends, and a principal that must
survive a restart has to be *declared* somewhere the server reads at
boot.

That is what this module is: the format, the reader and the writer for
the declared-principals file. The server registers each declared
principal at startup, alongside the two it builds in
(``internal_service`` and ``plan_reader``), and the CLI writes the file
when an operator provisions one.

Why the file and not an MCP tool
--------------------------------
User provisioning used to be the MCP tool ``mahavishnu_create_user``.
It was a privilege-escalation path: the tool carried no auth gate, and
its only check sat inside ``if user_id_caller:`` — a parameter that
defaulted to ``None``. A caller that omitted it reached
``rbac_manager.create_user`` with any role it named, so any client
that could reach the server could mint itself an ``admin``.

The identity channel is still forgeable by name (see
``docs/decisions/2026-12-04-verified-identity-channel.md``), so no gate
built on a caller-supplied name would have been a real boundary. The
tool is gone instead, and provisioning happens where the caller already
holds full trust: in the operator's shell.

Why the file is machine-local
-----------------------------
The file holds *authorization policy*: which principal names exist and
which roles they carry. The identity channel is still a claim, so the
set of names that pass the RBAC lookup is exactly what an attacker
wants to know. Two things follow.

* It must not be **tracked**. The repository is public, so a tracked
  file is a published file: one ``git push`` from publishing the list
  of names a caller can claim. It is also a file ``git checkout``
  rewrites, which resets its permissions and discards the operator's
  declarations.
* It must not be **world-readable**. The file is published at 0600 and
  the directory holding it is created at 0700, so another account on
  the machine can neither read the declarations nor replace the file.

So the store lives at ``~/.mahavishnu/principals.yaml`` — outside every
checkout, so ``git`` can neither publish it nor reset its mode, and the
same file from every checkout and every worktree.
``MAHAVISHNU_PRINCIPALS_FILE`` overrides the location.
"""

from __future__ import annotations

import errno
import logging
import os
from pathlib import Path
import re
import stat
from typing import Any

import yaml

from .atomic import atomic_write_text
from .errors import ConfigurationError

__all__ = [
    "PRINCIPALS_ENV_VAR",
    "PrincipalSpec",
    "default_principals_path",
    "read_principals",
    "write_principals",
]

logger = logging.getLogger(__name__)

PRINCIPALS_ENV_VAR = "MAHAVISHNU_PRINCIPALS_FILE"
"""Environment variable that overrides where the declared principals live."""

#: The machine-local directory that holds the declared principals.
PRINCIPALS_STATE_DIR = ".mahavishnu"

#: The file's name inside that directory.
PRINCIPALS_FILE_NAME = "principals.yaml"

#: The mode the principals file is published with: owner read/write only.
PRINCIPALS_FILE_MODE = 0o600

#: The mode a principals directory is created with, when one is created.
PRINCIPALS_DIR_MODE = 0o700

#: What an environment-variable name must look like.
#:
#: The principals file names the *variable* that holds a principal's
#: credential, never the credential itself. This pattern is what keeps a
#: secret out of the policy file: a value that is not a variable name
#: is rejected at parse time rather than quietly becoming a credential
#: that lives in a YAML file.
_ENV_VAR_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

#: What a redacted credential field reads as.
_REDACTED = "<redacted>"


def _safe_credential_value(value: Any) -> str | None:
    """A credential field as it may appear in an error or a repr.

    A value that names an environment variable is policy, not a
    secret, and it is the useful diagnostic: it says which credential
    is malformed. Anything else is very likely the secret itself —
    every real credential fails the name pattern — so it is replaced.
    ``None`` means no credential is bound, which is neither.

    Args:
        value: The field's value.

    Returns:
        The value if it is a variable name or absent, otherwise a
        redaction.
    """
    if value is None:
        return None
    if isinstance(value, str) and _ENV_VAR_NAME_RE.match(value.strip()):
        return value
    return _REDACTED


def _redacted_entry(entry: Any) -> str:
    """An entry as a repr, with any credential value kept out of it.

    The read path reports the whole entry in the details of every
    malformed-entry error, so a file that holds a pasted secret leaks
    it through errors that have nothing to do with the credential.

    Args:
        entry: The entry, as read from the file.

    Returns:
        The entry's repr, with the credential field redacted unless it
        names an environment variable.
    """
    if not isinstance(entry, dict):
        return repr(entry)
    redacted = dict(entry)
    if "credential_env_var" in redacted:
        redacted["credential_env_var"] = _safe_credential_value(
            redacted["credential_env_var"]
        )
    return repr(redacted)


class PrincipalSpec:
    """One declared principal.

    Attributes:
        user_id: The principal's identity.
        roles: The role names it carries.
        allowed_repos: The repositories it is scoped to, or ``None`` for
            every repository.
        credential_env_var: The environment variable that holds the
            credential this principal speaks with, or ``None`` for a
            principal that is reachable by name only.

            The *name* of the variable, never its value: the file is
            authorization policy and it lives at 0600, but a secret
            belongs in the environment, where it can be rotated without
            rewriting the policy. A principal that names a credential is
            bound to it — see
            :mod:`mahavishnu.mcp.identity`.
    """

    __slots__ = ("allowed_repos", "credential_env_var", "roles", "user_id")

    def __init__(
        self,
        user_id: str,
        roles: list[str],
        allowed_repos: list[str] | None = None,
        credential_env_var: str | None = None,
    ) -> None:
        self.user_id = user_id
        self.roles = list(roles)
        self.allowed_repos = allowed_repos
        self.credential_env_var = credential_env_var

    def __repr__(self) -> str:
        """The spec as a repr, with the credential field kept safe.

        A spec can hold a value that is not a variable name — that is
        what the write path refuses — and a repr reaches logs and
        tracebacks. So the field is shown only when it names an
        environment variable.
        """
        return (
            f"PrincipalSpec(user_id={self.user_id!r}, roles={self.roles!r}, "
            f"allowed_repos={self.allowed_repos!r}, "
            f"credential_env_var={_safe_credential_value(self.credential_env_var)!r})"
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PrincipalSpec):
            return NotImplemented
        return (
            self.user_id == other.user_id
            and self.roles == other.roles
            and self.allowed_repos == other.allowed_repos
            and self.credential_env_var == other.credential_env_var
        )


def default_principals_path() -> Path:
    """Return the path the declared principals are read from.

    ``MAHAVISHNU_PRINCIPALS_FILE`` wins; otherwise the file is at
    ``~/.mahavishnu/principals.yaml``. That location is machine-local
    on purpose: it is outside every checkout, so ``git`` can neither
    publish the declarations nor reset the file's permissions, and it
    is the same file from every checkout and every worktree.

    Returns:
        The path. The file is not required to exist.
    """
    override = os.environ.get(PRINCIPALS_ENV_VAR, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / PRINCIPALS_STATE_DIR / PRINCIPALS_FILE_NAME


def _assert_safe_parent(target: Path) -> None:
    """Refuse a location another account on the machine could write to.

    A group- or world-writable directory lets another local user
    replace the principals file between one boot and the next — the
    same escalation as writing the file directly, one step removed.
    The dedicated state directory is created at 0700 for this reason.

    Args:
        target: The principals file.

    Raises:
        ConfigurationError: The directory is writable by other users,
            or could not be read.
    """
    parent = target.parent
    try:
        mode = parent.stat().st_mode
    except OSError as exc:
        raise ConfigurationError(
            message=f"the directory holding the principals file could not be read: {exc}",
            details={"path": str(target), "directory": str(parent)},
        ) from exc
    if mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise ConfigurationError(
            message=(
                "the directory holding the principals file is writable by other "
                f"users: {parent}"
            ),
            details={"path": str(target), "directory": str(parent)},
        )


def _assert_owned_by_effective_user(target: Path) -> None:
    """Refuse a principals file this account does not own.

    A file owned by somebody else can be replaced by its owner at any
    moment, so its contents are not a trust decision this account gets
    to make.

    Args:
        target: The principals file.

    Raises:
        ConfigurationError: The file belongs to another user.
    """
    try:
        info = target.stat()
    except OSError:
        return
    if info.st_uid != os.geteuid():
        raise ConfigurationError(
            message=f"the principals file is not owned by the running user: {target}",
            details={"path": str(target)},
        )


def _refuse_symlink_target(path: Path) -> None:
    """Refuse to write through a symlink at ``path`` (CWE-59).

    Mirrors ``mahavishnu.core.json_state_store._refuse_symlink_target``:
    the destination is opened with ``O_NOFOLLOW``, so the check and the
    open cannot disagree about what the path is.

    The atomic write that follows would not follow the link either —
    ``os.replace`` swaps the directory entry rather than writing
    through it — so this is not the control that closes the
    arbitrary-overwrite hole. It is here so an operator who keeps the
    file behind a symlink (a dotfiles checkout, say) is told, instead
    of discovering later that their symlink was replaced by a regular
    file.

    Args:
        path: The principals file.

    Raises:
        ConfigurationError: The path is a symlink.
    """
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return  # first write — no inode to verify yet
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ConfigurationError(
                message=(
                    f"refusing to write through a symlink: {path}. Point "
                    f"{PRINCIPALS_ENV_VAR} at the file itself instead."
                ),
                details={"path": str(path)},
            ) from exc
        raise
    os.close(fd)


def _prepare_parent(target: Path) -> None:
    """Create the principals directory when it is missing.

    The directory is created at 0700: it holds authorization policy,
    and it is the boundary that stops another local account from
    replacing the file.

    **A directory that already exists keeps the mode it has.** This
    function creates the directory; it does not police one it finds.
    A 0755 directory is therefore still 0755 after a write, which is
    why :func:`_warn_if_the_directory_is_permissive` says so out loud
    rather than the record claiming a boundary the code does not draw.

    Args:
        target: The principals file.

    Raises:
        OSError: The directory could not be created.
    """
    parent = target.parent
    if parent.exists():
        return
    parent.mkdir(parents=True, mode=PRINCIPALS_DIR_MODE, exist_ok=True)
    # ``mkdir`` masks the requested mode with the umask, and
    # ``parents=True`` ignores the mode for the intermediate
    # directories. The leaf is the one that matters, so set it
    # explicitly.
    os.chmod(parent, PRINCIPALS_DIR_MODE)


def _warn_if_permissive(target: Path) -> None:
    """Warn when the principals file is accessible to other users.

    The write path publishes the file at 0600, so this only fires for
    a file somebody created by hand — worth saying out loud, because
    the contents are the list of names the identity channel accepts.

    The **directory** is warned about too, and it is the boundary that
    matters: a 0755 directory lets another local account replace the
    file, whatever mode the file itself carries. The write path creates
    the directory at 0700, but a directory that already existed keeps
    the mode it was created with, so the warning is the only thing that
    says so.

    Args:
        target: The principals file.
    """
    try:
        mode = target.stat().st_mode
    except OSError:
        return
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        logger.warning(
            "The principals file is accessible to other users: %s",
            target,
        )
    _warn_if_the_directory_is_permissive(target.parent)


def _warn_if_the_directory_is_permissive(directory: Path) -> None:
    """Warn when the principals directory is accessible to other users.

    Args:
        directory: The directory that holds the principals file.
    """
    try:
        mode = directory.stat().st_mode
    except OSError:
        return
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        logger.warning(
            "The principals directory is accessible to other users, so the "
            "principals file can be replaced: %s",
            directory,
        )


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
            details={"entry": _redacted_entry(entry)},
        )
    user_id = entry.get("user_id")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ConfigurationError(
            message=f"principals[{index}] has no user_id",
            details={"entry": _redacted_entry(entry)},
        )
    roles = entry.get("roles")
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        raise ConfigurationError(
            message=f"principals[{index}] ({user_id}) has no list of role names",
            details={"entry": _redacted_entry(entry)},
        )
    allowed_repos = entry.get("allowed_repos")
    if allowed_repos is not None and not isinstance(allowed_repos, list):
        raise ConfigurationError(
            message=f"principals[{index}] ({user_id}) has a malformed allowed_repos",
            details={"entry": _redacted_entry(entry)},
        )
    credential_env_var = entry.get("credential_env_var")
    if credential_env_var is not None:
        if not isinstance(credential_env_var, str) or not credential_env_var.strip():
            raise ConfigurationError(
                message=(
                    f"principals[{index}] ({user_id}) has a malformed "
                    "credential_env_var"
                ),
                details={"entry": _redacted_entry(entry)},
            )
        credential_env_var = credential_env_var.strip()
        if not _ENV_VAR_NAME_RE.match(credential_env_var):
            raise ConfigurationError(
                message=(
                    f"principals[{index}] ({user_id}) names a credential that is "
                    "not an environment variable name; the file holds policy, "
                    "the secret belongs in the environment"
                ),
                details={
                    "entry": _redacted_entry(entry),
                    "credential_env_var_invalid": True,
                },
            )
    return PrincipalSpec(
        user_id=user_id.strip(),
        roles=[role.strip() for role in roles],
        allowed_repos=(
            [str(repo) for repo in allowed_repos] if allowed_repos is not None else None
        ),
        credential_env_var=credential_env_var,
    )


def read_principals(path: Path | None = None) -> list[PrincipalSpec]:
    """Read the declared principals.

    A missing file is not an error: it means "no declared principals",
    which is the state a fresh machine is in.

    The trust decision is made about the *resolved* path, so a symlink
    is followed but the file it lands on is still checked: it must be a
    regular file this account owns, in a directory no other account can
    write to.

    Args:
        path: The file to read, or ``None`` for the default location.

    Returns:
        The principals the file declares.

    Raises:
        ConfigurationError: The file exists but does not parse, declares
            an entry that is not well-formed, or lives somewhere this
            account cannot trust.
    """
    target = path or default_principals_path()
    resolved = target.resolve()
    if not resolved.is_file():
        return []
    _assert_safe_parent(resolved)
    _assert_owned_by_effective_user(resolved)
    _warn_if_permissive(resolved)
    try:
        document = yaml.safe_load(resolved.read_text(encoding="utf-8"))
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

    The write is atomic and owner-only: the content goes to a uniquely
    named temporary file in the same directory, published with
    ``os.replace`` at mode 0600. A concurrent reader sees either the
    previous file or the complete new one, never a half-written one —
    so a reader arriving mid-write cannot find a truncated principals
    file that fails to parse and silently drops every declaration.

    Args:
        principals: The principals to declare.
        path: The file to write, or ``None`` for the default location.

    Returns:
        The path written.

    Raises:
        ConfigurationError: The file could not be written, the location
            is not one this account can trust, or a principal names a
            credential that is not an environment variable name.
    """
    for principal in principals:
        variable = principal.credential_env_var
        if variable is None:
            continue
        if not _ENV_VAR_NAME_RE.match(variable):
            # The file is policy; the secret belongs in the environment.
            # A credential that is not a variable name is a secret that
            # someone meant to put in a policy file, and refusing it here
            # is the last gate before it lands in one.
            raise ConfigurationError(
                message=(
                    f"principal {principal.user_id!r} names a credential that is "
                    "not an environment variable name; the file holds policy, "
                    "the secret belongs in the environment"
                ),
                details={
                    "user_id": principal.user_id,
                    "credential_env_var_invalid": True,
                },
            )
    target = path or default_principals_path()
    document = {
        "principals": [
            {
                "user_id": principal.user_id,
                "roles": principal.roles,
                "allowed_repos": principal.allowed_repos,
                "credential_env_var": principal.credential_env_var,
            }
            for principal in principals
        ]
    }
    text = yaml.safe_dump(document, sort_keys=False, default_flow_style=False)
    try:
        _prepare_parent(target)
        _warn_if_the_directory_is_permissive(target.parent)
        _assert_safe_parent(target)
        _refuse_symlink_target(target)
        _assert_owned_by_effective_user(target)
        atomic_write_text(target, text, mode=PRINCIPALS_FILE_MODE)
    except ConfigurationError:
        raise
    except OSError as exc:
        raise ConfigurationError(
            message=f"the principals file could not be written: {exc}",
            details={"path": str(target)},
        ) from exc
    return target
