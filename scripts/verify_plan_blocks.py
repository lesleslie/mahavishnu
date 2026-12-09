#!/usr/bin/env python3
"""Extract-and-execute gate for an implementation plan.

Three tiers, cheapest-signal-first:
  Tier 1  syntax-check every fenced ```python block           (pure signal, no false positives)
  Tier 2  check every path a ```bash block touches exists on disk
  Tier 3  pytest --collect-only every block that is a complete test file

Exit 0 = clean. Exit 1 = findings (for CI-style gating).

``--fleet`` adds a fleet-wide check of the ``blocks_on`` dependency graph:
every target declared in a schema-governed doc store is resolved, and the
resolution has three classes.

  BROKEN   the target names a plan or spec document of the REFERRING
           repository and that document exists nowhere in it -- neither at
           its path nor as an archived copy. A typo, not a deletion. A
           finding: the check fails.
  MISSING  the target names a document under one of the corpus's stores
           that the corpus does not hold: a plan superseded into an
           archive, a feature record that does not exist, a target in
           another repository. Not a defect -- it is what a moved
           document looks like -- so it is disclosed and it does NOT fail
           the check.
  EXTERNAL the target names a document the corpus never walks: an ADR, a
           decision record. It is not work at all, so it blocks nothing.
           Disclosed, and it does NOT fail the check.

A target written in the ``ext:`` form names a tracker, not a path, so it
is never resolved at all. The report counts those separately as
``external``; that count is not the EXTERNAL class's population, and the
``outside`` list is.

The three classes are the corpus module's own, not a second opinion of it:
``mahavishnu.plan_execution_index.dependencies.resolve_blocker`` reads
the same roots this script reads and returns the verdict the execution
index reads, so the checker and the index cannot disagree about what a
dangling reference is. The corpus this script builds holds the same
stores the index's corpus holds, so the two agree about a target that
names a feature record as well.

The two modes are additive: passing a plan still runs the three tiers
exactly as before, and ``--fleet`` adds the link check on top.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.bodai_paths import resolve_projects_root

#: The projects root -- the directory that holds the fleet checkouts.
#: Resolved through the shared chain so this path is correct on every
#: machine rather than correct on one (see ``scripts/bodai_paths``).
PROJECTS_ROOT = resolve_projects_root()

import yaml

from mahavishnu.plan_execution_index.dependencies import (
    CORPUS_STORES,
    PLAN_STORES as _MODULE_PLAN_STORES,
    BlockerState,
    corpus_from_records,
    resolve_blocker,
)

if TYPE_CHECKING:
    from mahavishnu.plan_execution_index.dependencies import Corpus
    from mahavishnu.plan_index.types import PlanRecordDict


FENCE = re.compile(
    r"^(?P<indent>[ ]{0,3})```(?P<lang>[\w+-]*)\s*$\n(?P<body>.*?)^(?P=indent)```",
    re.MULTILINE | re.DOTALL,
)
BASH_CD = re.compile(r"^cd\s+(\S+)", re.MULTILINE)
PY_FILE = re.compile(r"(\S+\.py)\b")
YAML_FILE = re.compile(r"(\S+\.ya?ml)\b")
TOML_FILE = re.compile(r"(\S+\.toml)\b")
TESTPATH = re.compile(r"tests/\S+?\.py")

REPO_ROOTS = [
    Path(PROJECTS_ROOT / "mahavishnu"),
    Path(PROJECTS_ROOT / "akosha"),
    Path(PROJECTS_ROOT / "oneiric"),
    Path(PROJECTS_ROOT / "mcp-common"),
]

# ---------------------------------------------------------------------------
# Fleet-wide blocks_on link check
# ---------------------------------------------------------------------------

#: Stores the document frontmatter schema governs. This is the same list
#: ``scripts/audit_doc_frontmatter.py`` walks (its ``SCHEMA_STORES``); the
#: two are kept in step by
#: ``tests/unit/scripts_tests/test_verify_plan_blocks_fleet.py``.
#:
#: The scan must cover every governed store, not just ``docs/plans/``. The
#: corpus's dangling target is declared in ``docs/decisions/``, a directory
#: a plans-only scan never reads -- so a plans-only scan reports nothing
#: and passes while the fleet deferral it encodes is broken.
SCHEMA_STORES: tuple[str, ...] = (
    "docs/plans/",
    "docs/specs/",
    "docs/decisions/",
    "docs/adr/",
    "docs/followups/",
    "docs/initiatives/",
)

#: The stores that hold plan and spec documents -- the BROKEN
#: vocabulary, and it is narrower than :data:`CORPUS_STORES`. A
#: ``blocks_on`` target naming a plan or spec document of the referring
#: repository that exists NOWHERE in it is a dangling reference, and
#: that is the only reading that escalates.
#:
#: A target under a corpus store the corpus does not hold is MISSING,
#: not EXTERNAL -- including a feature record, which the corpus walks
#: but does not carry. EXTERNAL is for a document under NO corpus
#: store: a decision record, an ADR. It is not work, and not a defect.
#:
#: The list is the module's own, so the two surfaces cannot disagree
#: about what a plan document is.
PLAN_STORES: tuple[str, ...] = _MODULE_PLAN_STORES

#: The stores one walk of a repository reads: the schema-governed
#: stores the scan checks, and the stores the corpus holds. The two
#: sets differ in both directions, so the union is walked once and
#: each set picks what it needs from the result.
_WALKED_STORES: tuple[str, ...] = tuple(dict.fromkeys((*SCHEMA_STORES, *CORPUS_STORES)))

#: Directory names that hold superseded history. A document under one of
#: them still records the links it recorded while it was live; those links
#: are not current obligations.
_ARCHIVE_DIR_NAMES = frozenset({"archive", ".archive"})

#: Drafts are work in progress, not part of the governed corpus.
_DRAFTS_PREFIX = "docs/plans/drafts/"

#: The plan index is generated output ("Do not edit by hand"). It is a
#: navigation map, not a document that declares dependencies.
_GENERATED_INDEX_REL = "docs/plans/PLAN_INDEX.md"

#: Backups are copies of a document, not documents.
_BACKUP_SUFFIXES = (".backup", ".backup.json")

#: A ``blocks_on`` target with this prefix names something outside the doc
#: corpus (an external tracker id), so it is not a path to resolve.
_EXTERNAL_PREFIX = "ext:"


@dataclass(frozen=True)
class FleetReport:
    """The outcome of one fleet-wide ``blocks_on`` scan.

    ``findings`` are the defects: a BROKEN target, or a document whose
    frontmatter cannot be read. They fail the check. ``missing`` are
    the targets that name nothing at all -- a superseded plan, a
    cross-repo reference -- and ``outside`` are the targets that name a
    document the plan corpus never walks: a decision record, an ADR.
    Both are disclosed and both fail nothing, because neither is a
    defect; they are two readings of the same harmless fact, and the
    report says which is which.

    ``external`` is a count, and it counts a third thing: the targets
    written in the ``ext:`` form, which name a tracker rather than a
    path and are never resolved. It is not the EXTERNAL state's
    population -- ``outside`` is.
    """

    documents: int
    entries: int
    external: int
    findings: tuple[str, ...]
    missing: tuple[str, ...]
    outside: tuple[str, ...]


def line_of(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def extract(plan: Path) -> list[dict]:
    text = plan.read_text()
    out = []
    for m in FENCE.finditer(text):
        out.append(
            {
                "lang": m.group("lang") or "(none)",
                "body": m.group("body"),
                "line": line_of(text, m.start()),
            }
        )
    return out


def _syntax_fail(src: str, tag: str) -> str | None:
    """Return an error string if src does not compile, else None."""
    try:
        compile(src, f"<plan:{tag}>", "exec")
        return None
    except SyntaxError as e:
        return f"{type(e).__name__}: {e.msg} (block line {e.lineno})"
    except Exception as e:  # ValueError, TypeError from odd literals
        return f"{type(e).__name__}: {e}"


def _is_intentional_fragment(raw_err: str, ded_err: str) -> bool:
    """True when a block's compile failure is an artifact of being a
    paste-in fragment rather than a defect.

    Two shapes are legitimate in a plan: a signature-only stub whose body
    is elided (``def f():`` with no body), and a method/lifespan body
    indented for insertion into a class or an ``async def``.
    """
    needles = (
        "expected an indented block after function definition",  # sig-only stub
        "'await' outside function",  # async method body
        "expected an indented block after 'match'",  # match stub
    )
    combined = f"{raw_err} | {ded_err}"
    return any(n in combined for n in needles)


def tier1_syntax(blocks: list[dict]) -> list[dict]:
    """Report only blocks that fail BOTH raw and dedented, and are not
    recognizable as intentional paste-in fragments."""
    import textwrap

    bad = []
    fragments = 0
    for b in blocks:
        if b["lang"] != "python":
            continue
        src = b["body"]
        raw_err = _syntax_fail(src, str(b["line"]))
        if raw_err is None:
            continue
        ded_err = _syntax_fail(textwrap.dedent(src), f"{b['line']}:dedented")
        if ded_err is None:
            fragments += 1
            continue
        if _is_intentional_fragment(raw_err, ded_err):
            fragments += 1
            continue
        bad.append({**b, "err": f"raw: {raw_err} | dedented: {ded_err}"})
    print(f"  (intentional fragments skipped: {fragments})")
    return bad


def tier2_paths(blocks: list[dict], plan_text: str) -> list[dict]:
    """Check only paths the plan claims ALREADY EXIST.

    A "Create: foo.py" target is legitimately absent until implemented,
    so its absence is not a defect. Only "Modify"-class targets — existing
    source, config, and manifest files the plan edits in place — are
    meaningful here. Globs and shell-regex fragments are skipped.
    """
    # Paths the plan declares it will CREATE are out of scope. The plan
    # uses both `- Create: \`p\`` (list form) and `**Create:** \`p\``.
    created = set(re.findall(r"\*\*Create:\*\*\s*`([^`]+)`", plan_text))
    created |= set(re.findall(r"^-\s+Create:\s*`([^`]+)`", plan_text, re.MULTILINE))
    created |= set(re.findall(r"^Create:\s*`([^`]+)`", plan_text, re.MULTILINE))
    created |= set(re.findall(r"^-\s+Test:\s*`([^`]+)`", plan_text, re.MULTILINE))

    bad = []
    for b in blocks:
        if b["lang"] not in ("bash", "sh", ""):
            continue
        body = b["body"]
        cds = BASH_CD.findall(body)
        roots = [Path(c) for c in cds if c.startswith(str(PROJECTS_ROOT))]
        targets = (
            set(PY_FILE.findall(body))
            | set(YAML_FILE.findall(body))
            | set(TOML_FILE.findall(body))
        )
        for t in sorted(targets):
            t = t.strip("'\"")
            # Skip globs, regex-ish tokens, and shell punctuation.
            if any(ch in t for ch in "*^|()[") or t.startswith(("--", ".")):
                continue
            # Skip plan-declared creates.
            tail = t.split("/")[-1]
            if t in created or any(c.endswith("/" + tail) for c in created):
                continue
            if t.startswith(str(PROJECTS_ROOT)):
                cand = [Path(t)]
            elif t.startswith("/"):
                continue
            else:
                cand = [(r / t) for r in roots] or [(r / t) for r in REPO_ROOTS]
            if not any(c.exists() for c in cand):
                bad.append(
                    {
                        **b,
                        "err": f"declared-existing path missing: {t}",
                        "roots": [str(r) for r in (roots[:2] or REPO_ROOTS[:1])],
                    }
                )
    return bad


def _repo_for_block(body: str) -> Path | None:
    """Infer which repo a block belongs to from its imports."""
    for pkg, root in (
        ("akosha", str(PROJECTS_ROOT / "akosha")),
        ("oneiric", str(PROJECTS_ROOT / "oneiric")),
        ("mcp_common", str(PROJECTS_ROOT / "mcp-common")),
        ("mahavishnu", str(PROJECTS_ROOT / "mahavishnu")),
    ):
        if re.search(rf"^\s*(?:from|import)\s+{re.escape(pkg)}\b", body, re.MULTILINE):
            return Path(root)
    return None


def tier3_collect(blocks: list[dict]) -> list[dict]:
    """pytest --collect-only each complete test file, in ITS OWN repo's venv.

    Running in the wrong venv is a false signal: mahavishnu's venv has an
    installed copy of akosha, so a block importing akosha can resolve
    against stale site-packages instead of the checkout.
    """
    complete = [
        b
        for b in blocks
        if b["lang"] == "python"
        and b["body"].lstrip().startswith("from __future__ import annotations")
        and "def test_" in b["body"]
    ]
    results = []
    with tempfile.TemporaryDirectory() as td:
        for i, b in enumerate(complete):
            repo = _repo_for_block(b["body"])
            if repo is None:
                continue
            py = repo / ".venv" / "bin" / "python"
            if not py.exists():
                results.append({**b, "err": f"no venv at {py}"})
                continue
            f = Path(td) / f"test_planblock_{i}.py"
            f.write_text(b["body"])
            try:
                p = subprocess.run(
                    [
                        str(py),
                        "-m",
                        "pytest",
                        str(f),
                        "--collect-only",
                        "-q",
                        "-p",
                        "no:cacheprovider",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=90,
                    cwd=str(repo),
                )
            except subprocess.TimeoutExpired:
                results.append({**b, "err": "collect timeout"})
                continue
            if p.returncode != 0:
                tail = (p.stdout + p.stderr).strip().splitlines()
                results.append({**b, "err": "\n".join(tail[-8:]), "repo": str(repo)})
    return results


# ---------------------------------------------------------------------------
# Fleet-wide blocks_on link check
# ---------------------------------------------------------------------------


def _frontmatter_block(text: str) -> str | None:
    """Return the raw YAML frontmatter block, or None when there is none."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].rstrip() == "---":
            return "\n".join(lines[1:index])
    return None


def _frontmatter_unreadable(text: str) -> bool:
    """True when *text* carries a frontmatter block that is not parseable YAML.

    A document we cannot parse is a document whose ``blocks_on`` we cannot
    check, so it has to be reported rather than skipped -- the same silent
    gap the frontmatter audit exists to close.
    """
    block = _frontmatter_block(text)
    if block is None:
        return False
    try:
        yaml.safe_load(block)
    except yaml.YAMLError:
        return True
    return False


def _blocks_on_targets(text: str) -> list[str]:
    """Return the ``blocks_on`` targets declared in *text*'s frontmatter.

    YAML, not a hand-rolled subset: the corpus declares block lists
    (``blocks_on:`` with ``- path`` entries) and flow sequences
    (``blocks_on: []``), and a scalar-only parser reads both as strings.
    """
    block = _frontmatter_block(text)
    if block is None:
        return []
    try:
        parsed = yaml.safe_load(block)
    except yaml.YAMLError:
        return []
    if not isinstance(parsed, dict):
        return []
    value = parsed.get("blocks_on")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _is_excluded(rel: str) -> bool:
    """True when *rel* sits outside the governed corpus."""
    if rel == _GENERATED_INDEX_REL:
        return True
    if rel.startswith(_DRAFTS_PREFIX):
        return True
    if any(part in _ARCHIVE_DIR_NAMES for part in rel.split("/")):
        return True
    return any(rel.endswith(suffix) for suffix in _BACKUP_SUFFIXES)


def _store_documents(root: Path, store: str) -> list[Path]:
    """Return every governed document under one store of one repo root."""
    directory = root / store.rstrip("/")
    if not directory.is_dir():
        return []
    out = []
    for path in sorted(directory.rglob("*.md")):
        if _is_excluded(path.relative_to(root).as_posix()):
            continue
        out.append(path)
    return out


def _stays_inside(root: Path, target: str) -> bool:
    """True when *target* names a path inside the referring repository.

    A target is repo-relative by the schema's rule, so an absolute path
    is never a valid target -- it would let a document name any file on
    the machine, and the checker's answer would then depend on the
    filesystem rather than on the corpus. The same reasoning rules out a
    relative target that escapes its root through ``..`` or a symlink, so
    each candidate is resolved canonically and required to stay inside
    the root it was found under.

    The root is the REFERRING one -- the repository the document was
    read from. A target that resolves in a sibling repository is a
    cross-repo reference, and this check is about what this repository
    claims about itself.

    A target that names nothing resolves to itself, which is inside the
    root: whether the document is there is the resolver's question, not
    this one's.
    """
    candidate = Path(target)
    if candidate.is_absolute():
        return False
    try:
        base = root.resolve()
        resolved = (base / candidate).resolve()
        resolved.relative_to(base)
    except OSError, ValueError:
        # Not contained by this root, or the path cannot be resolved.
        return False
    return True


def _record(path: str, *, repo: str) -> PlanRecordDict:
    """One store record, as the corpus builder reads it.

    The checker reads a document's path and nothing else: it is a link
    checker, not an index, so it carries no status, no provenance and no
    lifecycle. The cast records that the runtime record is narrower
    than the declared shape -- the same shape the corpus module's own
    tests build.
    """
    record: dict[str, object] = {
        "plan_id": PurePosixPath(path).stem,
        "path": path,
        "title": path,
        "status": None,
        "role": "implementation",
        "topic": "",
        "date": "",
        "last_reviewed": "",
        "blocks_on": [],
        "sha": "",
        "repo": repo,
        "updated_at_ms": 0,
    }
    return cast("PlanRecordDict", record)


def _corpus_for(root: Path, corpus_documents: list[Path]) -> Corpus:
    """The corpus of one repository: the documents it holds.

    The corpus is what the resolver reads FIRST: a target that names a
    document the corpus holds is resolved, and a target that names none
    is judged against the disk.

    It holds the documents of the stores the corpus module walks --
    :data:`CORPUS_STORES` -- so this checker and the execution index
    answer the same question about the same target. The store decides
    what that means: a target outside those stores is EXTERNAL, and one
    inside them is MISSING or BROKEN.

    A narrower corpus would not be merely incomplete; it would answer
    wrongly. Without the feature-tracking store, a target naming a
    feature record would read MISSING here -- "not indexed" -- while the
    index, which holds that record, resolves it. The checker's report
    would contradict the document it checks.

    The roots travel with the corpus, because the resolver cannot tell a
    dangling reference from a superseded document without the disk. One
    corpus per repository, so the disk it reads is the referring
    repository's: a target that names a sibling repository's document is
    a cross-repo reference, not a link this repository got wrong.
    """
    name = root.name
    records = [
        _record(path.relative_to(root).as_posix(), repo=name)
        for path in corpus_documents
    ]
    return corpus_from_records({name: records}, roots={name: root})


def _broken_detail(target: str) -> str:
    """Why a target is broken, in the operator's words.

    A target that names a plan or spec document is broken because the
    document is not there -- not at its path, and not as an archived
    copy of itself. Anything else is broken because it is not a path
    this repository owns.
    """
    if target.startswith(PLAN_STORES):
        return "a plan or spec document that exists nowhere in this repository"
    return "not a repo-relative path inside this repository"


def _broken_finding(rel: str, target: str) -> str:
    """The finding for one BROKEN target.

    The class is named, so a reader can tell a broken link from a
    target that resolves to nothing -- the two need opposite handling.
    """
    return f"{rel}: BROKEN blocks_on target — {_broken_detail(target)}: {target}"


def scan_fleet_links(repo_roots: list[Path]) -> FleetReport:
    """Scan every governed store under every root for broken ``blocks_on``.

    A finding names the referring document, the target path, and the
    resolution state -- the three things a reader needs to fix it. A
    target that resolves to nothing the corpus covers is a MISSING
    notice, not a finding: a superseded plan is still a document, and
    its absence is not a defect. A target that names a document the
    corpus never walks -- a decision record, an ADR -- is an EXTERNAL
    notice, and it fails nothing either: it is not work.

    The two notice kinds are disclosed separately because they are
    different facts: "the corpus does not hold this plan document" and
    "this target does not name a plan document at all" are not the same
    sentence.
    """
    findings: list[str] = []
    notices: list[str] = []
    outside: list[str] = []
    documents = 0
    entries = 0
    external = 0
    for root in repo_roots:
        if not root.is_dir():
            continue
        # One walk per store, and the corpus is built from the same
        # walk the scan reads: a document the corpus does not hold is a
        # document the scan did not read either. The corpus holds the
        # stores the corpus module walks -- the plan, spec and
        # feature-tracking stores -- while the scan reads the
        # schema-governed stores. The two sets differ in both
        # directions, and the corpus is the one that has to match the
        # index's: a corpus without the feature-tracking store would
        # call a feature record "not indexed" while the index, which
        # holds it, resolves it.
        documents_by_store = {
            store: _store_documents(root, store) for store in _WALKED_STORES
        }
        corpus = _corpus_for(
            root,
            [path for store in CORPUS_STORES for path in documents_by_store[store]],
        )
        for store in SCHEMA_STORES:
            for path in documents_by_store[store]:
                rel = path.relative_to(root).as_posix()
                text = path.read_text(encoding="utf-8", errors="replace")
                if _frontmatter_unreadable(text):
                    findings.append(
                        f"{rel}: frontmatter is not parseable YAML -- "
                        "blocks_on could not be checked"
                    )
                    continue
                targets = _blocks_on_targets(text)
                if not targets:
                    continue
                documents += 1
                for target in targets:
                    if target.startswith(_EXTERNAL_PREFIX):
                        external += 1
                        continue
                    entries += 1
                    if not _stays_inside(root, target):
                        findings.append(_broken_finding(rel, target))
                        continue
                    resolution = resolve_blocker(target, repo=root.name, corpus=corpus)
                    if resolution.state is BlockerState.BROKEN:
                        findings.append(_broken_finding(rel, target))
                    elif resolution.state is BlockerState.MISSING:
                        notices.append(
                            f"{rel}: MISSING blocks_on target — superseded, "
                            f"archived, or not indexed: {target}"
                        )
                    elif resolution.state is BlockerState.EXTERNAL:
                        outside.append(
                            f"{rel}: EXTERNAL blocks_on target — a document outside "
                            f"the plan corpus, so it is not work and blocks "
                            f"nothing: {target}"
                        )
    return FleetReport(
        documents=documents,
        entries=entries,
        external=external,
        findings=tuple(findings),
        missing=tuple(notices),
        outside=tuple(outside),
    )


def check_fleet_links(repo_roots: list[Path]) -> list[str]:
    """Return one finding per BROKEN ``blocks_on`` target.

    A target that resolves to nothing the corpus covers is not a
    finding: it is disclosed by the report, and it fails nothing.
    """
    return list(scan_fleet_links(repo_roots).findings)


def _report_fleet(repo_roots: list[Path]) -> int:
    """Print the fleet report and return the number of findings."""
    report = scan_fleet_links(repo_roots)
    print(
        f"FLEET blocks_on: {report.entries} entries checked across "
        f"{report.documents} documents, {len(SCHEMA_STORES)} stores, "
        f"{len(repo_roots)} repo roots"
    )
    if report.external:
        print(f"  ({report.external} external 'ext:' targets skipped)")
    for finding in report.findings:
        print(f"  {finding}")
    if report.missing:
        print(
            f"\nMISSING blocks_on targets ({len(report.missing)}) — "
            "superseded, archived, or not indexed; disclosed, not findings:"
        )
        for notice in report.missing:
            print(f"  {notice}")
    if report.outside:
        print(
            f"\nEXTERNAL blocks_on targets ({len(report.outside)}) — targets "
            "outside the plan corpus: they are not work, so they block "
            "nothing; disclosed, not findings:"
        )
        for notice in report.outside:
            print(f"  {notice}")
    print(f"\nFLEET FINDINGS: {len(report.findings)}")
    return len(report.findings)


def _plan_tiers(plan: Path, tier: int) -> int:
    """Run the three plan tiers and return the number of findings."""
    blocks = extract(plan)
    py = sum(1 for b in blocks if b["lang"] == "python")
    sh = sum(1 for b in blocks if b["lang"] in ("bash", "sh", ""))
    print(f"blocks: {len(blocks)} total, {py} python, {sh} bash\n")

    total = 0
    if tier >= 1:
        bad = tier1_syntax(blocks)
        print(f"TIER 1 — python syntax: {len(bad)}/{py} blocks fail")
        for b in bad:
            print(f"  L{b['line']}: {b['err']}")
        total += len(bad)

    if tier >= 2:
        bad = tier2_paths(blocks, plan.read_text())
        print(f"\nTIER 2 — bash paths: {len(bad)} findings")
        seen = set()
        for b in bad:
            k = (b["err"], tuple(b["roots"]))
            if k in seen:
                continue
            seen.add(k)
            print(f"  L{b['line']}: {b['err']}")
        total += len(bad)

    if tier >= 3:
        bad = tier3_collect(blocks)
        print(f"\nTIER 3 — pytest collect: {len(bad)} failures")
        for b in bad:
            print(f"  L{b['line']}: {b['err'][:300]}")
        total += len(bad)

    print(f"\nTOTAL FINDINGS: {total}")
    return total


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "plan",
        type=Path,
        nargs="?",
        help="plan file to validate (optional when --fleet is given)",
    )
    parser.add_argument("--tier", type=int, default=3)
    parser.add_argument(
        "--fleet",
        action="store_true",
        help="check every blocks_on target across the fleet's doc stores",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        action="append",
        dest="repo_roots",
        help="repository root to scan (repeatable; default: the fleet roots)",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.plan is None and not args.fleet:
        parser.error("a plan path is required unless --fleet is given")

    total = 0
    if args.plan is not None:
        total += _plan_tiers(args.plan, args.tier)
    if args.fleet:
        total += _report_fleet(args.repo_roots or REPO_ROOTS)
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main())
