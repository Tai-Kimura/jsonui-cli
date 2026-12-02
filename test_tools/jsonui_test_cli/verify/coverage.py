"""Reading a platform's coverage output into per-file values (06 §8).

The three readers are the platform work; the types and the rules every
platform shares (which files are kept, the ViewModel check of §8.1 step 4)
are here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import record


@dataclass
class FileCoverage:
    abs_path: Path
    path: str                 # record path (relative to the repository root)
    executed_lines: int
    raw: object               # web: the file's coverage-final.json value / android: {line: (mi, ci, mb, cb)} / ios: [Region]


@dataclass
class CoverageResult:
    measured: bool
    reason: str | None                    # why not measured (one English sentence)
    files: dict[str, FileCoverage] = field(default_factory=dict)   # real absolute path -> value


@dataclass
class CoverageContext:
    repo_root: str
    source_roots: tuple[Path, ...]
    viewmodel_candidates: list[Path]
    has_branch_tests: bool


def unmeasured(reason: str) -> CoverageResult:
    return CoverageResult(False, reason, {})


def keeps(path: Path, ctx: CoverageContext) -> bool:
    """Only files under the repository root and under a source root are kept."""
    real = Path(record.canonical_path(path)) if Path(path).exists() else Path(path).resolve()
    roots = [Path(record.canonical_path(r)) if Path(r).exists() else Path(r) for r in ctx.source_roots]
    repo = Path(ctx.repo_root)
    return _under(real, repo) and any(_under(real, r) for r in roots)


def _under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def check_viewmodel(result: CoverageResult, ctx: CoverageContext) -> CoverageResult:
    """06 §8.1 step 4 (all three platforms): with branch tests and at least one
    ViewModel candidate, some candidate must have an executed line."""
    if not result.measured or not ctx.has_branch_tests or not ctx.viewmodel_candidates:
        return result
    executed = {os.path.realpath(fc.abs_path) for fc in result.files.values() if fc.executed_lines > 0}
    if any(os.path.realpath(c) in executed for c in ctx.viewmodel_candidates):
        return result
    first = ctx.viewmodel_candidates[0]
    try:
        shown = record.record_path(first, ctx.repo_root)
    except ValueError:
        shown = str(first)
    return unmeasured(f"the ViewModel file {shown} has no executed statement in the coverage report")


# --- the per-platform readers (filled in by the platform work) ---


def read_web(out: Path, ctx: CoverageContext) -> CoverageResult:
    """<out>/coverage/coverage-final.json (06 §8.1). The ViewModel check is the caller's."""
    import json
    path = Path(out) / "coverage" / "coverage-final.json"
    if not path.is_file():
        return unmeasured("vitest wrote no coverage-final.json")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return unmeasured("coverage-final.json is not valid JSON")
    if not isinstance(doc, dict):
        return unmeasured("coverage-final.json is not valid JSON")
    files: dict[str, FileCoverage] = {}
    for key, value in doc.items():
        if not isinstance(value, dict) or not os.path.isabs(key) or not os.path.isfile(key):
            continue
        real = Path(os.path.realpath(key))
        if not keeps(real, ctx):
            continue
        try:
            rel = record.record_path(real, ctx.repo_root)
        except ValueError:
            continue
        statements = value.get("statementMap") or {}
        counts = value.get("s") or {}
        lines = {loc["start"]["line"] for sid, loc in statements.items()
                 if isinstance(counts.get(sid), int) and counts[sid] > 0
                 and isinstance(loc, dict) and isinstance(loc.get("start"), dict)
                 and isinstance(loc["start"].get("line"), int)}
        files[str(real)] = FileCoverage(real, rel, len(lines), value)
    return CoverageResult(True, None, files)


def read_android(out: Path, ctx: CoverageContext) -> CoverageResult:
    """<out>/jacoco.xml (06 §8.2)."""
    raise NotImplementedError("android: L1 §8.2")


def read_ios(derived_data: Path, out: Path, ctx: CoverageContext) -> CoverageResult:
    """`xcrun llvm-cov export` of <DerivedData>/Build/ProfileData (06 §8.3)."""
    raise NotImplementedError("ios: L1 §8.3")
