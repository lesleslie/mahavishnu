"""Guard against an absolute home path reaching a published artifact.

Mahavishnu is a public repository on GitHub, so a tracked absolute path
discloses two things to anyone who clones the repository: the operator's
account name and the shape of their machine. A path under a home
directory says both without saying anything about the control plane.

The rule is that no tracked file names the operator's home directory.
Prose uses the home-relative form, which still runs in a shell and names
no account. Code resolves a path from the checkout it is running in --
from its own file location for its own repository, from the projects
root for a sibling repository, and from the user's home for a
user-global directory -- so the path is correct on every machine rather
than correct on one.

**The guard names one account, not any account.** A tracked file may
legitimately write ``/Users/someone`` or ``/home/user`` to illustrate a
path shape; those name nobody. The disclosure is the operator's own
account, so that is what the guard looks for. A broad "any account"
rule would fail on the tree's own placeholder prose, and a guard that
must be silenced on ordinary documentation is a guard that gets
silenced.

Nothing is exempt. A dated plan records what was decided; the absolute
path in its command transcript is incidental to that decision, and
rewriting it costs the record nothing. A guard that exempted the dated
records would let the disclosure grow back into them one plan at a time.

The guard scans itself, so this file contains none of the text it
forbids. Every spelling below -- in the patterns and in the test cases
that pin them -- is assembled from parts for that reason. A guard that
cannot scan itself has to exempt itself, and an exempt file is a hole.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests.unit._tracked_file_scan import committable_files, read_text

REPO_ROOT = Path(__file__).resolve().parents[2]

#: The home-directory names this guard refuses. Assembled from parts so
#: this file does not contain the literal text it forbids.
_HOME_SEGMENTS = ("Us" + "ers", "ho" + "me")

#: The account name the spellings below use. Also assembled from parts.
_ACCOUNT = "le" + "s"

#: An account name is a whole path segment. A longer account name is a
#: different directory; the guard looks for the operator's exact account.
_ACCOUNT_END = r"(?![A-Za-z0-9._-])"

#: The mangled form separates its segments with dashes, so a dash ends
#: the account rather than continuing it.
_MANGLED_END = r"(?![A-Za-z0-9_])"

#: A path root is not part of a longer word or a URL. ``example.com``'s
#: ``/home/`` is a route, not a filesystem root.
_PATH_START = r"(?<![\w.-])"


def _home_patterns() -> tuple[re.Pattern[str], ...]:
    """Every spelling of an absolute home path this guard refuses.

    Six spellings, because a disclosure that is trivially re-encoded is
    still a disclosure: the plain path, its percent-encoded form, its
    JSON-escaped form, the Windows backslash form, the POSIX home form,
    and the mangled form.

    The mangled form is the one that hides best. A project memory
    directory is named after the project's absolute path with its slashes
    replaced by dashes, so the account and the layout are spelled out in
    one flat name -- and no slash-delimited pattern can see it.
    """
    patterns: list[re.Pattern[str]] = []
    for segment in _HOME_SEGMENTS:
        plain = "/" + segment + "/"
        patterns.append(re.compile(_PATH_START + re.escape(plain) + _ACCOUNT + _ACCOUNT_END))
        patterns.append(
            re.compile(
                "%2[fF]" + segment + "%2[fF]" + _ACCOUNT + _ACCOUNT_END,
                re.IGNORECASE,
            )
        )
        patterns.append(re.compile(r"\\/" + segment + r"\\/" + _ACCOUNT + _ACCOUNT_END))
        patterns.append(re.compile(r"\\" + segment + r"\\" + _ACCOUNT + _ACCOUNT_END))
        # The mangled form: the account directory with its slashes
        # replaced by dashes. The leading dash comes from the absolute
        # path's own leading slash, so the marker is a dash, the home
        # segment, and another dash.
        patterns.append(
            re.compile(
                r"(?:^|[/\s\"'(=`])-" + segment + r"-" + _ACCOUNT + _MANGLED_END
            )
        )
    return tuple(patterns)


_HOME_PATTERNS = _home_patterns()


def _disclosure_spellings() -> tuple[str, ...]:
    """The ways a disclosure can be written, each one the guard must catch."""
    home = "/" + _HOME_SEGMENTS[0] + "/"
    posix = "/" + _HOME_SEGMENTS[1] + "/"
    return (
        home + _ACCOUNT + "/Projects",
        home + _ACCOUNT,
        "%2F" + _HOME_SEGMENTS[0] + "%2F" + _ACCOUNT + "%2F",
        "%2f" + _HOME_SEGMENTS[0].lower() + "%2f" + _ACCOUNT,
        "\\/" + _HOME_SEGMENTS[0] + "\\/" + _ACCOUNT,
        "C:\\" + _HOME_SEGMENTS[0] + "\\" + _ACCOUNT + "\\Projects",
        posix + _ACCOUNT + "/Projects",
        "~/.claude/projects/-" + _HOME_SEGMENTS[0] + "-" + _ACCOUNT
        + "-Projects-mahavishnu/memory/MEMORY.md",
    )


def _placeholder_spellings() -> tuple[str, ...]:
    """The forms that name no account, and so are not disclosures."""
    home = "/" + _HOME_SEGMENTS[0] + "/"
    posix = "/" + _HOME_SEGMENTS[1] + "/"
    return (
        home + "someone/projects",
        home + "YOU/projects",
        home + "fake/projects",
        home + "...",
        home,
        posix + "user/projects",
        posix + "path/to/project",
        home + "lesson",
    )


def _violations(files: list[Path]) -> dict[str, list[str]]:
    """Tracked files carrying an absolute home path, by file and why.

    A file's own path counts as a hit. A directory name in a tracked path
    is as visible as the same name in the prose, and the file listing is
    what a reader sees first.
    """
    found: dict[str, list[str]] = {}
    for path in files:
        relative = path.relative_to(REPO_ROOT)
        hits: list[str] = []
        for pattern in _HOME_PATTERNS:
            match = pattern.search(relative.as_posix())
            if match is not None:
                hits.append(f"file name: {match.group(0)!r}")
                break
        text = read_text(path)
        if text is not None:
            for line_number, line in enumerate(text.splitlines(), start=1):
                for pattern in _HOME_PATTERNS:
                    match = pattern.search(line)
                    if match is not None:
                        hits.append(f"line {line_number}: {match.group(0)!r}")
                        break
        if hits:
            found[relative.as_posix()] = hits
    return found


class TestHomePatterns:
    """The guard's own coverage, pinned.

    A guard nobody tests is a guard whose coverage quietly shrinks. Each
    spelling below is a way a disclosure can be written; each one the
    guard must catch is a case it would otherwise miss.
    """

    @pytest.mark.parametrize("text", _disclosure_spellings())
    def test_catches_every_disclosure_spelling(self, text: str) -> None:
        """Each spelling of an absolute home path is caught."""
        assert any(pattern.search(text) for pattern in _HOME_PATTERNS), (
            f"the guard would not catch {text!r}"
        )

    @pytest.mark.parametrize("text", _placeholder_spellings())
    def test_does_not_catch_a_placeholder(self, text: str) -> None:
        """A placeholder names nobody, so it is not a disclosure."""
        assert not any(pattern.search(text) for pattern in _HOME_PATTERNS), (
            f"the guard would reject {text!r}, which names no account"
        )


def test_no_tracked_file_names_an_absolute_home_path() -> None:
    """No tracked file may contain an absolute home path."""
    # req: REQ-MVLEAK-001
    # req: REQ-MVLEAK-003
    try:
        files = committable_files(REPO_ROOT)
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.fail(f"the guard could not enumerate the tracked files: {exc!r}")

    # req: REQ-MVLEAK-002
    assert files, (
        "the guard enumerated no files to scan -- the git enumeration "
        "broke, so the guard is checking nothing and would pass on a tree "
        "it never looked at"
    )

    violations = _violations(files)
    assert violations == {}, (
        "absolute home paths in tracked files (use the home-relative form "
        "in prose, derive a path from the checkout in code, and tokenize a "
        "launchd plist): "
        f"{violations}"
    )
