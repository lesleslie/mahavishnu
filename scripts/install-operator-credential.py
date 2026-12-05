#!/usr/bin/env python3
"""Install the operator credential that the verified identity channel needs.

What this does
--------------
The identity channel (``docs/decisions/2026-12-04-verified-identity-channel.md``)
authorises a principal by the credential the request presents. The
credential has to exist in two places, because two processes read it:

* the **server** reads ``~/.config/secrets.env`` at launch (mcp-common's
  launcher injects that file into the server's environment);
* the **MCP client** reads the shell environment, so the variable also
  goes in ``~/.zshenv`` — Claude Code expands ``${VAR}`` in a remote
  server's ``headers``.

And the principal the credential names has to be **declared**, in
``~/.mahavishnu/principals.yaml``, with the variable named — never the
value.

So this script does five things, in this order:

1. repairs the permissions of the files it is about to write a
   credential into, so another account on the machine cannot read the
   secret (and reports the repair — narrowing the mode of
   ``~/.zshenv`` is a visible change);
2. generates ``MAHAVISHNU_OPERATOR_CREDENTIAL`` and installs it in
   ``~/.config/secrets.env`` and ``~/.zshenv``;
3. points the local-scope ``~/.claude.json`` entry for the mahavishnu
   server at ``Bearer ${MAHAVISHNU_OPERATOR_CREDENTIAL}``;
4. declares the ``mahavishnu-operator`` principal with the
   ``admin`` role and the credential binding;
5. sets ``MAHAVISHNU_IDENTITY__MODE=verified`` in the server's
   environment.

Steps 4 and 5 take effect at the server's **next start**, together —
the declared principals are read at boot and the identity mode is read at
boot — so there is no window in which an ``admin`` principal exists
while the gate still trusts a claimed name. The gate in ``claimed``
mode would honour *any* caller that named ``mahavishnu-operator``,
which is exactly the hole the verified channel exists to close.

The credential files are written through
:func:`mahavishnu.core.atomic.atomic_write_text` — a uniquely named
temp file at 0600, ``fchmod`` on the open descriptor so the file is
never observable at a wider mode, then ``os.replace``. A plain
``open(..., "a")`` would create a *new* file at the default umask and
leave an existing one at whatever mode it had, which for a credential
file is the difference between a secret and a published one.

The script never prints a credential value.

Usage
-----

    python3 scripts/install-operator-credential.py            # do it
    python3 scripts/install-operator-credential.py --dry-run  # show what would change

Then restart the server and start a new Claude Code session:

    launchctl kickstart -k gui/$(id -u)/com.mcp.mahavishnu

A new Claude Code session is needed because ``~/.claude.json`` is read
at session start.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import stat
import sys

# The mahavishnu package is needed for the atomic owner-only write and
# for the principals store. This script is run from a checkout, so the
# repository root goes on the path directly.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from mahavishnu.core.atomic import atomic_write_text  # path bootstrap above

CREDENTIAL_ENV_VAR = "MAHAVISHNU_OPERATOR_CREDENTIAL"
MODE_ENV_VAR = "MAHAVISHNU_IDENTITY__MODE"
OPERATOR_PRINCIPAL = "mahavishnu-operator"
OPERATOR_ROLE = "admin"

#: The mode a file that holds a credential is published with: owner
#: read/write only. A credential that another account on the machine
#: can read is a credential that account can use.
SECRET_FILE_MODE = 0o600

FLEET_HEADER = '"Bearer ${MAHAVISHNU_FLEET_CREDENTIAL}"'
OPERATOR_HEADER = '"Bearer ${MAHAVISHNU_OPERATOR_CREDENTIAL}"'


def _mode_of(path: Path) -> str:
    """Return the permission bits of ``path``, as octal.

    Args:
        path: The file to inspect.

    Returns:
        The mode as ``"0644"``, or ``"----"`` when the file is absent.
    """
    if not path.exists():
        return "----"
    return f"{path.stat().st_mode & 0o777:04o}"


def _ensure_owner_only(path: Path) -> str:
    """Make sure ``path`` is not readable by another account.

    The files this script writes carry a live credential. A file left
    at the default umask (typically 0644) hands that credential to
    every other account on the machine, so the mode is repaired before
    anything new is written into it — and the repair is reported, not
    silent: narrowing the mode of ``~/.zshenv`` is a visible change.

    Args:
        path: The file to check.

    Returns:
        A one-line description of what happened.
    """
    if not path.exists():
        return "absent"
    if path.is_symlink():
        return "refused: is a symlink"
    mode = path.stat().st_mode & 0o777
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        os.chmod(path, SECRET_FILE_MODE)
        return f"repaired: {mode:04o} -> {SECRET_FILE_MODE:04o}"
    return f"ok ({mode:04o})"


def _append_once(path: Path, block: str, marker: str) -> str:
    """Append ``block`` to ``path`` atomically, at owner-only permissions.

    The append is a full rewrite through
    :func:`mahavishnu.core.atomic.atomic_write_text`: a uniquely named
    temp file at 0600, ``fchmod`` on the open descriptor so the file is
    never observable at a wider mode, then ``os.replace`` over the
    destination. A plain ``open(..., "a")`` would create a *new* file at
    the default umask and would leave an existing one at whatever mode
    it had — which for a credential file is the difference between a
    secret and a published one.

    Args:
        path: The file to append to.
        block: The text to append.
        marker: A string that means "this is already installed".

    Returns:
        A one-line description of what happened.
    """
    if not path.exists():
        return "absent"
    if path.is_symlink():
        return "refused: is a symlink"
    text = path.read_text(encoding="utf-8")
    if marker in text:
        return "already-present"
    if text and not text.endswith("\n"):
        text += "\n"
    atomic_write_text(path, text + block, mode=SECRET_FILE_MODE)
    return "installed"


def _swap_client_header(path: Path, dry_run: bool) -> str:
    """Point the mahavishnu MCP entry at the operator credential.

    The replacement is a literal, single-occurrence string swap, so the
    rest of ``~/.claude.json`` — including other servers' own
    ``Authorization`` headers — is preserved byte for byte.

    Args:
        path: The Claude configuration file.
        dry_run: When true, report what would change without writing.

    Returns:
        A one-word description of what happened.
    """
    if not path.exists():
        return "absent"
    raw = path.read_text(encoding="utf-8")
    if OPERATOR_HEADER in raw:
        return "already-present"
    if raw.count(FLEET_HEADER) != 1:
        return f"not-found ({raw.count(FLEET_HEADER)} fleet headers)"
    if not dry_run:
        path.write_text(raw.replace(FLEET_HEADER, OPERATOR_HEADER), encoding="utf-8")
    return "would-swap" if dry_run else "swapped"


def _declare_operator(path: Path, dry_run: bool) -> str:
    """Declare the operator principal, bound to its credential.

    The write goes through ``mahavishnu.core.principals.write_principals``
    so it is atomic, owner-only, and refuses a location this account
    cannot trust — the same guarantees the rest of the store has.

    Args:
        path: The principals file.
        dry_run: When true, report what would change without writing.

    Returns:
        A one-word description of what happened.
    """
    from mahavishnu.core.principals import (
        PrincipalSpec,
        read_principals,
        write_principals,
    )

    existing = read_principals(path)
    if any(principal.user_id == OPERATOR_PRINCIPAL for principal in existing):
        return "already-present"
    if dry_run:
        return "would-declare"

    updated = [
        PrincipalSpec(
            user_id=principal.user_id,
            roles=list(principal.roles),
            allowed_repos=principal.allowed_repos,
            credential_env_var=principal.credential_env_var,
        )
        for principal in existing
    ]
    updated.append(
        PrincipalSpec(
            user_id=OPERATOR_PRINCIPAL,
            roles=[OPERATOR_ROLE],
            credential_env_var=CREDENTIAL_ENV_VAR,
        )
    )
    write_principals(updated, path)
    return "declared"


def main(argv: list[str] | None = None) -> int:
    """Install the operator credential and its principal binding."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would change without writing anything",
    )
    parser.add_argument(
        "--principals-file",
        default=None,
        help="the principals file (default: ~/.mahavishnu/principals.yaml)",
    )
    args = parser.parse_args(argv)
    dry_run = args.dry_run

    home = Path.home()
    secrets_path = home / ".config" / "secrets.env"
    zshenv_path = home / ".zshenv"
    claude_json_path = home / ".claude.json"
    principals_path = (
        Path(args.principals_file)
        if args.principals_file
        else home / ".mahavishnu" / "principals.yaml"
    )

    value = secrets.token_urlsafe(48)
    assert len(value) >= 32

    if dry_run:
        print("dry run — nothing is written")
        for path in (secrets_path, zshenv_path):
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            state = "already-present" if CREDENTIAL_ENV_VAR in text else "would-install"
            print(f"  {path}: {state} (mode {_mode_of(path)})")
        print(f"  {claude_json_path}: {_swap_client_header(claude_json_path, True)}")
        print(f"  {principals_path}: {_declare_operator(principals_path, True)}")
        return 0

    # The permission repair comes FIRST: a file that another account can
    # read must not hold a credential before anything new is written
    # into it, and the repair is reported rather than made silently.
    for path in (secrets_path, zshenv_path):
        print(f"{path}: {_ensure_owner_only(path)}")

    secret_state = _append_once(
        secrets_path,
        (
            "\n# Operator credential for the Mahavishnu MCP server — the credential\n"
            "# the operator's MCP client presents, bound to the mahavishnu-operator\n"
            "# principal. Must match the same variable in ~/.zshenv.\n"
            f"{CREDENTIAL_ENV_VAR}={value}\n"
            f"{MODE_ENV_VAR}=verified\n"
        ),
        CREDENTIAL_ENV_VAR,
    )
    print(f"{secrets_path}: {secret_state}")

    zsh_state = _append_once(
        zshenv_path,
        (
            "\n# Operator credential for the Mahavishnu MCP server — must match\n"
            "# MAHAVISHNU_OPERATOR_CREDENTIAL in ~/.config/secrets.env\n"
            f"export {CREDENTIAL_ENV_VAR}={value}\n"
        ),
        CREDENTIAL_ENV_VAR,
    )
    print(f"{zshenv_path}: {zsh_state}")

    print(f"{claude_json_path}: {_swap_client_header(claude_json_path, False)}")
    print(f"{principals_path}: {_declare_operator(principals_path, False)}")

    print()
    print("Next:")
    print("  launchctl kickstart -k gui/$(id -u)/com.mcp.mahavishnu")
    print(
        "  # then start a NEW Claude Code session — ~/.claude.json is read at session start"
    )
    print()
    print("Check with:  mahavishnu auth status")
    return 0


if __name__ == "__main__":
    sys.exit(main())
