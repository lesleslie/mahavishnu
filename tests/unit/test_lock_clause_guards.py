"""Guards that the lock carries the floor the decision record ratified.

Rule 3 of `docs/decisions/2026-12-06-pydantic-ai-posture.md` sets the
fleet's `pydantic-ai-slim` floor at `~=2.79`, and the 2026-12-09 lock move
made the lock resolve 2.80.0. Nothing in the tree enforced either. The
clause is hand-written, `uv lock --check` proves the lock matches the
clause rather than that the clause is the floor, and
`tests/unit/test_fastmcp_version.py` asserts a lower bound on fastmcp --
`>= 3.4` -- which 4.2.7 and 4.2.5 both satisfy, so it cannot see the
downgrade that the `mcp` extra's cap forced on the MAIN dependency.

These guards read the declared clause and the resolved lock, so the floor
and the shipped closure are observable rather than assumed.

They deliberately do not pin fastmcp's exact version. A lower bound is
the house style in ``test_fastmcp_version.py``, so that a routine upgrade
does not break the suite; an exact pin here would turn every
``uv lock --upgrade`` into a test failure. What these pin is the
relationship the lock move rests on:

- the ``ai`` group's clause is rule 3's floor -- it admits 2.79.0 and
  excludes both 3.0 and 2.78.0, so a clause of ``>=2.55`` cannot pass;
- the lock delivers that floor, for the slim package and for the graph it
  pins exactly;
- the resolved fastmcp satisfies the main declaration and clears the
  advisory floor (4.1.2 -- the declared pin admits 4.1.0 and 4.1.1, which
  carry both advisories the fastmcp carve-out names);
- the [tool.uv].override-dependencies entries for fastmcp and
  fastmcp-slim admit the Session-Buddy 0.41.0 floor (4.2.9) and keep
  the <5 ceiling; this accepts the kept-alive stdio leak that the
  upstream cap guarded against (decision 2026-12-26);
- fastmcp and fastmcp-slim resolve to the same version, because fastmcp
  pins its slim package exactly;
- the prefect floor is the first release that declares no orjson, the
  ceiling keeps the permanent cooldown carve-out from admitting an
  unreviewed 3.10, and the lock carries no orjson at all;
- the class-4 carve-out stays deleted: neither pydantic-ai-slim nor
  pydantic-graph is in the carve-out table of either file, so the plain
  cooldown governs them -- and a re-added entry, which would freeze the
  package at the version it resolved to, fails loudly. Should an entry
  ever stand, it reads the same in both files and is not stamped with the
  repo's "no limit" sentinel.

The helpers those checks rest on have their own guarantees, which one
class pins: a declared package is matched by its exact name, so a sibling
that starts with the same characters cannot answer for it; a name the
searched list does not declare fails loudly rather than quietly borrowing
a neighbour's specifier; a requirement the name pattern cannot read fails
loudly too; a loud failure names the declaration it searched; that label
cannot be omitted; and each live lookup supplies its own declaration
label.
"""

from __future__ import annotations

from datetime import UTC, datetime
import inspect
from pathlib import Path
import re
import sys
import tomllib
from typing import cast

from packaging.specifiers import SpecifierSet
from packaging.version import Version
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
UV_LOCK_PATH = REPO_ROOT / "uv.lock"

#: The name (and optional extras) of a PEP 508 requirement, so the version
#: specifier can be read off the end of it.
_REQUIREMENT_NAME = re.compile(r"^[A-Za-z0-9._-]+(\[[^\]]*\])?")

#: Rule 3's floor, as the decision record states it: a minor floor, so
#: 2.79.0 is admissible and 3.0 is not.
FLOOR_ADMITS = "2.79.0"
FLOOR_EXCLUDES = "3.0.0"

#: The release before the floor, which a minor floor must exclude. A clause
#: of `>=2.55` admits 2.79.0 and excludes 3.0 too, so admitting the floor
#: and excluding 3.0 are not enough on their own.
FLOOR_EXCLUDES_PREDECESSOR = "2.78.0"

#: The release that fixes both advisories the fastmcp carve-out names --
#: GHSA-7xgj-8392-5q4r and GHSA-vqqp-x5qm-5qp4. The declared pin admits
#: 4.1.0 and 4.1.1, which carry them, so the pin alone is not a floor
#: that can see a downgrade.
ADVISORY_FLOOR = "4.1.2"

#: The fastmcp floor Session-Buddy 0.41.0 requires. pydantic-ai-slim's
#: `mcp` extra caps `fastmcp-slim[client]<4.2.6` because of the kept-alive
#: stdio leak (pydantic/pydantic-ai#15162, over PrefectHQ/fastmcp#6717).
#: The [tool.uv].override-dependencies entries admit this floor and
#: accept that leak under docs/decisions/2026-12-26-fastmcp-4.2.9-override.md.
FASTMCP_FLOOR = "4.2.9"
FASTMCP_CEILING = "5.0.0"

#: The two packages of the resolution's closure that the class-4 carve-out
#: named. A resolution is gated by its whole closure, so both were exempt.
#: The carve-out expired on 2026-12-16 and was deleted on 2026-12-18; these
#: are now the packages that must stay OUT of the carve-out table.
CARVEOUT_PACKAGES = ("pydantic-ai-slim", "pydantic-graph")

#: The stamp the two class-4 entries carried when they were deleted.
EXPIRED_CLASS4_STAMP = "2026-12-16T01:14:36Z"

#: The stamp this repo's carve-out table uses to mean "no limit". Class 4
#: exists for one adoption, so it must not carry it.
UNBOUNDED_STAMP = "2099-12-31T23:59:59Z"

#: The first prefect release that declares no orjson. prefect 3.9.7
#: declared `orjson<4.0,>=3.7`; 3.9.8 declares none. No orjson release is
#: fixed -- PYSEC-2026-4403 through 4406 all carry no fixed version and
#: 3.13.0 is still the newest on PyPI -- so the only way out of those
#: advisories is a dependency that stops asking for the package.
ORJSON_FREE_FLOOR = "3.9.8"

#: The release before that floor, which still declared orjson. A clause
#: that admits it admits a resolution that pulls the unfixed package, so
#: the floor has to exclude it rather than merely sit below it.
ORJSON_CARRYING_RELEASE = "3.9.7"

#: The release beyond the declared ceiling. The prefect cooldown carve-out
#: is permanent -- every future prefect is admissible the moment it is
#: published -- so without a ceiling a 3.10 arrives with its floors
#: raised and no review, which is the situation the ceiling exists to
#: prevent.
PREFECT_CEILING = "3.10.0"


def _pyproject() -> dict[str, object]:
    """Return the parsed pyproject.toml."""
    return tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))


def _uv_lock() -> dict[str, object]:
    """Return the parsed uv.lock."""
    return tomllib.loads(UV_LOCK_PATH.read_text(encoding="utf-8"))


def _specifier(requirement: str) -> str:
    """Return the version specifier of a PEP 508 requirement.

    ``pydantic-ai-slim[mcp,openai]~=2.79`` yields ``~=2.79``, and
    ``fastmcp>=4.1.0,<5`` yields ``>=4.1.0,<5``.
    """
    return _REQUIREMENT_NAME.sub("", requirement, count=1).strip()


def _requirement_name(requirement: str) -> str:
    """Return the package name of a PEP 508 requirement.

    ``fastmcp>=4.1.0,<5`` yields ``fastmcp``, and
    ``pydantic-ai-slim[mcp,openai]~=2.79`` yields ``pydantic-ai-slim``.

    The name is compared exactly, never by prefix: a guard that matched
    ``fastmcp-slim`` when it meant ``fastmcp`` would assert about the
    wrong package and still pass.
    """
    match = _REQUIREMENT_NAME.match(requirement)
    if match is None:
        pytest.fail(f"Unparsable requirement: {requirement!r}")
    return match.group(0).split("[", 1)[0]


def _declared_specifier(requirements: list[str], package: str, source: str) -> str:
    """Return the specifier a requirement list declares for a package.

    The name is compared exactly, never by prefix: a list holding both
    `fastmcp-slim` and `fastmcp` would, under prefix matching, answer
    with whichever came first -- and a guard that checked the wrong
    package would still pass.

    ``source`` is required, and it names the list in the failure
    message, so a loud failure says which declaration was searched. It
    has no default: a caller that forgot to label its lookup would
    otherwise fail with a message that names no declaration at all.
    """
    for requirement in requirements:
        if _requirement_name(requirement) == package:
            return _specifier(requirement)
    pytest.fail(f"No {package} requirement in {source}")


def _declared_ai_clause() -> str:
    """Return the `ai` group's declared specifier for pydantic-ai-slim."""
    groups = cast("dict[str, list[str]]", _pyproject()["dependency-groups"])
    return _declared_specifier(
        groups.get("ai", []),
        "pydantic-ai-slim",
        "the `ai` dependency group",
    )


def _declared_pin(package: str) -> str:
    """Return the declared specifier for a main project dependency."""
    project = cast("dict[str, object]", _pyproject()["project"])
    return _declared_specifier(
        cast("list[str]", project["dependencies"]),
        package,
        "[project].dependencies",
    )


def _declared_override_requirement(package: str) -> str:
    """Return the `[tool.uv].override-dependencies` requirement for a package."""
    tool = cast("dict[str, object]", _pyproject()["tool"])
    uv = cast("dict[str, object]", tool["uv"])
    requirements = cast("list[str]", uv["override-dependencies"])
    for requirement in requirements:
        if _requirement_name(requirement) == package:
            return requirement
    pytest.fail(f"No {package} requirement in [tool.uv].override-dependencies")


def _locked_version(package: str) -> str:
    """Return the version uv.lock resolved for a package."""
    entries = cast("list[dict[str, object]]", _uv_lock()["package"])
    for entry in entries:
        if entry["name"] == package:
            return cast("str", entry["version"])
    pytest.fail(f"No {package} entry in uv.lock")


def _locked_package_names() -> set[str]:
    """Return the names of every package uv.lock resolved.

    This is the absence check's counterpart to `_locked_version`: the
    orjson guard asks whether a package is NOT in the lock, and a helper
    that fails loudly when a package is missing cannot answer that.
    """
    entries = cast("list[dict[str, object]]", _uv_lock()["package"])
    return {cast("str", entry["name"]) for entry in entries}


def _carveout_tables() -> tuple[dict[str, str], dict[str, str]]:
    """Return the carve-out tables from pyproject.toml and from uv.lock."""
    tool = cast("dict[str, object]", _pyproject()["tool"])
    uv = cast("dict[str, object]", tool["uv"])
    options = cast("dict[str, object]", _uv_lock()["options"])
    declared = cast("dict[str, str]", uv["exclude-newer-package"])
    locked = cast("dict[str, str]", options["exclude-newer-package"])
    return declared, locked


def _parse_stamp(stamp: str) -> datetime:
    """Return the instant an ``exclude-newer`` stamp names."""
    return datetime.fromisoformat(stamp)


class TestTheFloorIsEnforced:
    """The ratified floor must be in the clause, and the lock must deliver it."""

    def test_the_clause_is_the_ratified_floor(self) -> None:
        """The `ai` group must declare a minor floor at 2.79.

        Rule 3 chose `~=2.79` over `>=2.79`: the floor must admit the
        version the harness pins and must exclude 3.0, which the harness
        cannot use.
        """
        clause = _declared_ai_clause()
        specifier = SpecifierSet(clause)
        assert specifier.contains(FLOOR_ADMITS), (
            f"the `ai` group's clause '{clause}' does not admit "
            f"{FLOOR_ADMITS}; rule 3's floor requires it to"
        )
        assert not specifier.contains(FLOOR_EXCLUDES), (
            f"the `ai` group's clause '{clause}' admits {FLOOR_EXCLUDES}; "
            "rule 3's floor is a minor floor and must not"
        )
        assert not specifier.contains(FLOOR_EXCLUDES_PREDECESSOR), (
            f"the `ai` group's clause '{clause}' admits "
            f"{FLOOR_EXCLUDES_PREDECESSOR}; rule 3's floor is a minor floor "
            "at 2.79, so it must exclude the release before it"
        )

    def test_the_lock_delivers_the_floor(self) -> None:
        """The locked pydantic-ai-slim must satisfy the declared clause."""
        clause = _declared_ai_clause()
        resolved = Version(_locked_version("pydantic-ai-slim"))
        assert SpecifierSet(clause).contains(resolved, prereleases=True), (
            f"uv.lock resolves pydantic-ai-slim {resolved}, which the `ai` "
            f"group's clause '{clause}' does not admit"
        )

    def test_the_closure_delivers_the_floor_too(self) -> None:
        """The graph the slim package pins exactly must deliver it as well.

        A resolution is gated by its whole closure: pydantic-ai-slim pins
        pydantic-graph to the same version, so the graph carries the floor
        for both.
        """
        clause = _declared_ai_clause()
        resolved = Version(_locked_version("pydantic-graph"))
        assert SpecifierSet(clause).contains(resolved, prereleases=True), (
            f"uv.lock resolves pydantic-graph {resolved}, which the `ai` "
            f"group's clause '{clause}' does not admit"
        )


class TestTheShippedClosureIsConsistent:
    """The production closure the lock moves must satisfy its declaration."""

    def test_the_locked_fastmcp_satisfies_its_declared_pin(self) -> None:
        """The locked fastmcp must satisfy the main dependency's pin.

        `fastmcp` is a main dependency, so the version the lock resolves is
        the version the shipped MCP server runs on.
        """
        pin = _declared_pin("fastmcp")
        resolved = Version(_locked_version("fastmcp"))
        assert SpecifierSet(pin).contains(resolved, prereleases=True), (
            f"uv.lock resolves fastmcp {resolved}, which the declared pin "
            f"'{pin}' does not admit"
        )

    def test_the_locked_fastmcp_clears_the_advisory_floor(self) -> None:
        """The resolved fastmcp must be at or above the advisory fix.

        The declared pin (`fastmcp>=4.1.0,<5`) admits 4.1.0 and 4.1.1, and
        both of those carry GHSA-7xgj-8392-5q4r and GHSA-vqqp-x5qm-5qp4.
        The advisories are fixed in 4.1.2, which is the floor the sibling
        repository uses for the same two. Without this assertion a lock at
        fastmcp 4.1.0 would pass every other guard in this file -- and the
        change that moves fastmcp in the shipped closure is this one.
        """
        resolved = Version(_locked_version("fastmcp"))
        assert resolved >= Version(ADVISORY_FLOOR), (
            f"uv.lock resolves fastmcp {resolved}; both advisories the "
            f"fastmcp carve-out names are fixed in {ADVISORY_FLOOR}"
        )

    def test_the_fastmcp_override_admits_the_session_buddy_floor(self) -> None:
        """The uv override must admit fastmcp 4.2.9 while preserving the ceiling.

        Session-Buddy 0.41.0 requires fastmcp>=4.2.9, while the `ai`
        group's pydantic-ai-slim[mcp] extra caps `fastmcp-slim[client]`
        below 4.2.6 because fastmcp 4.2.6+ keeps a Client's sampling,
        elicitation and roots callbacks alive after a stdio toolset is
        dropped (pydantic/pydantic-ai#15162, over PrefectHQ/fastmcp#6717).
        The operator accepted the leak on 2026-12-26 (see
        docs/decisions/2026-12-26-fastmcp-4.2.9-override.md); this guard
        pins the override that carries that decision.
        """
        fastmcp_spec = SpecifierSet(
            _specifier(_declared_override_requirement("fastmcp"))
        )
        assert fastmcp_spec.contains(Version(FASTMCP_FLOOR)), (
            "the fastmcp override must admit the Session-Buddy 0.41.0 floor "
            f"{FASTMCP_FLOOR}"
        )
        assert not fastmcp_spec.contains(Version(FASTMCP_CEILING)), (
            f"the fastmcp override must stay below {FASTMCP_CEILING}"
        )
        slim_requirement = _declared_override_requirement("fastmcp-slim")
        slim_spec = SpecifierSet(_specifier(slim_requirement))
        assert slim_spec.contains(Version(FASTMCP_FLOOR))
        assert not slim_spec.contains(Version(FASTMCP_CEILING))
        extras = slim_requirement.partition("[")[2].partition("]")[0]
        assert "client" in extras and "server" in extras, (
            "the fastmcp-slim override must keep both extras that fastmcp pins"
        )

    def test_the_fastmcp_pair_resolves_together(self) -> None:
        """fastmcp and fastmcp-slim must resolve to the same version.

        fastmcp pins its slim package exactly, so the pair moves as one.
        The decision record's override specifiers exist to keep that
        relationship while lifting the version, and this is the assertion
        that keeps it observable.
        """
        fastmcp = _locked_version("fastmcp")
        slim = _locked_version("fastmcp-slim")
        assert fastmcp == slim, (
            f"uv.lock resolves fastmcp {fastmcp} and fastmcp-slim {slim}; "
            "fastmcp pins its slim package exactly, so the pair must agree"
        )


class TestTheNameMatching:
    """The helpers' own guarantees: exact name matching, a loud failure
    for an undeclared or unparsable requirement, a message that names
    the declaration it searched, and a label that cannot be omitted."""

    def test_a_sibling_package_keeps_its_own_name(self) -> None:
        """The package name must not be read as a prefix of a longer name.

        The tree has no colliding sibling today, so without this the
        exactness could be reverted to prefix matching and every other
        guard in this file would stay green.
        """
        assert _requirement_name("fastmcp>=4.1.0,<5") == "fastmcp"
        assert _requirement_name("fastmcp-slim>=4.1.0,<5") == "fastmcp-slim"
        assert (
            _requirement_name("pydantic-ai-slim[mcp,openai]~=2.79")
            == "pydantic-ai-slim"
        )

    def test_a_sibling_package_is_not_matched_by_prefix(self) -> None:
        """A longer name that starts with the wanted one must not match.

        With both declared and the longer one first, prefix matching
        answers with the wrong package's specifier -- and every other
        guard in this file stays green, because the tree has no such
        collision today.
        """
        declared = ["fastmcp-slim[client]>=4.0.0,<5", "fastmcp>=4.1.0,<5"]
        assert (
            _declared_specifier(declared, "fastmcp", "[project].dependencies")
            == ">=4.1.0,<5"
        )
        assert (
            _declared_specifier(declared, "fastmcp-slim", "[project].dependencies")
            == ">=4.0.0,<5"
        )

    def test_an_undeclared_package_fails_loudly(self) -> None:
        """A name absent from the declared list must not resolve.

        The list here is local on purpose. The tree declares no sibling
        today, so asserting against the live pyproject would fail for a
        non-defect reason the day it gained one -- and the property
        under test is the lookup's, not the tree's.
        """
        with pytest.raises(pytest.fail.Exception):
            _declared_specifier(
                ["fastmcp>=4.1.0,<5"], "fastmcp-slim", "[project].dependencies"
            )

    def test_an_unparsable_requirement_fails_loudly(self) -> None:
        """A requirement the name pattern cannot read must fail loudly.

        Without the branch the helper would raise AttributeError on the
        None match -- louder, but not one that says which requirement
        it could not read. The message must name the requirement, so the
        match pins the value and not just the prefix.
        """
        with pytest.raises(
            pytest.fail.Exception, match=r"Unparsable requirement: '==2\.0'"
        ):
            _requirement_name("==2.0")

    def test_the_failure_message_names_the_list_it_searched(self) -> None:
        """A loud failure must say which declaration was searched.

        The context is the point of the message: without it a reader has
        to guess which list the lookup walked. The `source` argument is
        the only thing that carries it, so it is pinned here.

        Both lookups use a local list, for the reason the sibling test
        gives: the property under test is the message's, not the tree's.
        """
        with pytest.raises(
            pytest.fail.Exception,
            match=r"No fastmcp-slim requirement in \[project\]\.dependencies",
        ):
            _declared_specifier([], "fastmcp-slim", "[project].dependencies")
        with pytest.raises(
            pytest.fail.Exception,
            match=r"No pydantic-ai-slim requirement in the `ai` dependency group",
        ):
            _declared_specifier([], "pydantic-ai-slim", "the `ai` dependency group")

    def test_the_source_label_cannot_be_omitted(self) -> None:
        """The `source` label must have no default.

        The helper's message names the declaration it searched, and its
        docstring says the label is required. A default would make both
        quietly untrue: a caller that forgot the label would get a
        message naming no declaration at all, and every other guard in
        this file would stay green, because nothing else here can see a
        default.

        The signature is asserted directly for that reason. The second
        assertion is the same guarantee from the caller's side: omitting
        the label fails at the call site rather than mislabelling the
        message.
        """
        parameter = inspect.signature(_declared_specifier).parameters["source"]
        assert parameter.default is inspect.Parameter.empty
        with pytest.raises(TypeError):
            _declared_specifier([], "fastmcp-slim")  # ty: ignore[missing-argument]

    def test_the_production_lookups_supply_their_own_source(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Each live lookup must pass its own declaration label.

        The helper's message format is pinned above; this pins that the
        production call sites supply the label themselves. `source` is
        required, so a caller that forgot to label its lookup fails at
        the call site rather than quietly mislabelling the message.

        `_pyproject` is stubbed with the two declarations empty, so the
        lookups fail and the test does not depend on what the tree
        happens to declare.
        """
        stubbed: dict[str, object] = {
            "project": {"dependencies": []},
            "dependency-groups": {"ai": []},
        }
        monkeypatch.setattr(sys.modules[__name__], "_pyproject", lambda: stubbed)
        with pytest.raises(
            pytest.fail.Exception,
            match=r"No fastmcp-slim requirement in \[project\]\.dependencies",
        ):
            _declared_pin("fastmcp-slim")
        with pytest.raises(
            pytest.fail.Exception,
            match=r"No pydantic-ai-slim requirement in the `ai` dependency group",
        ):
            _declared_ai_clause()


class TestTheClass4Carveout:
    """The class-4 carve-out is bounded, and both files must say so."""

    def test_the_carveout_is_bounded_and_reads_the_same_in_both_files(self) -> None:
        """Should a class-4 entry ever stand, it must be bounded and identical.

        `exclude-newer-package` is a ceiling, not a window: an unbounded
        stamp would make every future release of these two packages
        admissible the day it is published, with no scrutiny at all.
        With the entries deleted this holds vacuously;
        `test_the_expired_carveout_stays_deleted` is what forbids them.
        """
        declared, locked = _carveout_tables()
        for package in CARVEOUT_PACKAGES:
            if package not in declared:
                assert package not in locked, (
                    f"{package} is carved out in uv.lock but not in "
                    "pyproject.toml; the two must agree"
                )
                continue
            assert declared[package] == locked[package], (
                f"{package} is carved out at {declared[package]} in "
                f"pyproject.toml and {locked[package]} in uv.lock"
            )
            assert declared[package] != UNBOUNDED_STAMP, (
                f"{package}'s carve-out is stamped {UNBOUNDED_STAMP}, which "
                "means no limit; class 4 exists for one adoption and must "
                "stay bounded"
            )

    def test_the_expired_carveout_stays_deleted(self) -> None:
        """The class-4 packages must be absent from both carve-out tables.

        `exclude-newer-package` is a ceiling, so once its stamp is in the
        past the entry freezes the package at whatever it resolved to.
        The class-4 stamp expired on 2026-12-16 and the entries were
        deleted on 2026-12-18. Asserting absence, rather than skipping a
        missing entry, is what keeps this from passing vacuously: a
        re-added entry fails here whether or not its stamp has passed.
        """
        declared, locked = _carveout_tables()
        for package in CARVEOUT_PACKAGES:
            assert package not in declared, (
                f"{package} is back in pyproject.toml's "
                "[tool.uv.exclude-newer-package]; the class-4 carve-out "
                "expired on 2026-12-16 and the plain seven-day cooldown "
                "governs it now, while an entry freezes the package at the "
                "version it resolved to"
            )
            assert package not in locked, (
                f"{package} is back in uv.lock's "
                "[options.exclude-newer-package]; delete it and re-lock"
            )

    def test_a_standing_carveout_stamp_would_be_expired(self) -> None:
        """Any class-4 stamp this repo could re-add is already in the past.

        The deleted entries carried 2026-12-16T01:14:36Z. Pinning that the
        stamp has passed is what makes re-adding it a defect rather than a
        valid bounded carve-out.
        """
        assert _parse_stamp(EXPIRED_CLASS4_STAMP) < datetime.now(UTC)


class TestTheOrjsonFreeFloor:
    """The orjson-free line must be in the clause, and the lock must carry it.

    The four orjson advisories (PYSEC-2026-4403 through 4406) carry no
    fixed version, and 3.13.0 is still the newest release on PyPI, so
    there is no orjson to upgrade to. The only way out is a dependency
    that stops asking for the package: prefect 3.9.8 declares no orjson,
    and prefect 3.9.7 still declared `orjson<4.0,>=3.7`.

    The fix therefore lives or dies with the prefect FLOOR. A floor below
    3.9.8 admits a prefect that pulls orjson back; a floor of 3.9.8 with
    no ceiling admits a 3.10 whose floors nobody reviewed, because the
    prefect cooldown carve-out is permanent -- every future prefect is
    admissible the moment it is published.

    Nothing else in the tree can see this. The gate's osv-scanner reads
    the lock, so it fires only AFTER a resolve has already pulled the
    package back -- and it reads the lock these guards are about. These
    read the DECLARED clause and the RESOLVED lock, so the floor is
    observable before a resolve breaks it rather than after.
    """

    def test_the_clause_admits_the_first_orjson_free_release(self) -> None:
        """The declared prefect clause must admit 3.9.8.

        This is the upper side of the floor, and it is not the same
        assertion as the exclusion below. 3.9.8 is the first prefect
        release that declares no orjson, so a clause that sits ABOVE it
        excludes the release that carries the fix -- and the exclusion
        guard below cannot see that, because 3.9.7 is below a floor of
        3.9.9 too, and so is already excluded.

        Between the two, the floor is pinned exactly at the orjson-free
        release: this one refuses a floor above it, the next refuses a
        floor below it.
        """
        clause = _declared_pin("prefect")
        assert SpecifierSet(clause).contains(Version(ORJSON_FREE_FLOOR)), (
            f"the declared prefect clause '{clause}' does not admit "
            f"{ORJSON_FREE_FLOOR}, the first prefect release that declares "
            "no orjson; a floor above it excludes the release that carries "
            "the fix"
        )

    def test_the_clause_excludes_the_release_that_still_carried_orjson(
        self,
    ) -> None:
        """The declared prefect clause must exclude 3.9.7.

        3.9.7 declared `orjson<4.0,>=3.7`. A clause that admits it
        admits a resolution with orjson in it, so the floor has to
        exclude the release rather than merely rank below it.
        """
        clause = _declared_pin("prefect")
        assert not SpecifierSet(clause).contains(Version(ORJSON_CARRYING_RELEASE)), (
            f"the declared prefect clause '{clause}' admits "
            f"{ORJSON_CARRYING_RELEASE}, which still declared orjson; the "
            "floor must exclude that release, not merely rank below it"
        )

    def test_the_clause_excludes_the_release_beyond_the_ceiling(self) -> None:
        """The declared prefect clause must exclude 3.10.

        The prefect carve-out in the cooldown table is permanent, so
        without a ceiling a 3.10 is admissible the moment it is
        published, with its floors raised and no review.
        """
        clause = _declared_pin("prefect")
        assert not SpecifierSet(clause).contains(Version(PREFECT_CEILING)), (
            f"the declared prefect clause '{clause}' admits "
            f"{PREFECT_CEILING}; the cooldown carve-out is permanent, so a "
            "release past the ceiling must be excluded by the clause "
            "rather than arriving unexamined"
        )

    def test_the_lock_resolves_a_prefect_the_clause_admits(self) -> None:
        """The locked prefect must satisfy the declared clause."""
        clause = _declared_pin("prefect")
        resolved = Version(_locked_version("prefect"))
        assert SpecifierSet(clause).contains(resolved, prereleases=True), (
            f"uv.lock resolves prefect {resolved}, which the declared "
            f"clause '{clause}' does not admit"
        )

    def test_the_lock_carries_no_orjson(self) -> None:
        """No orjson entry may appear in the lock at all.

        This is the assertion the other four support. The advisories have
        no fixed release, so an orjson in the lock cannot be upgraded out
        of them -- it can only be removed by a dependency that stops
        asking for the package. Every other way in is worse: a suppression
        would hide the package rather than the advisory, and a pin below
        3.9.8's floor would reintroduce it on the next resolve.
        """
        assert "orjson" not in _locked_package_names(), (
            "uv.lock resolves orjson; the advisories it carries have no "
            "fixed release, so the package must leave the lock entirely "
            "rather than be upgraded"
        )
