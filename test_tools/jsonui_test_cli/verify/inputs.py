"""The input files of a record and their hashes (06 §9).

`known_inputs` finds the files known before the native command runs;
`implementation_files` the implementation after it; `changed_during_run`
decides whether the tests may have read something else than what is hashed.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import record
from .coverage import CoverageResult
from .unexecuted import EXTENSIONS, walk_sources

LANGUAGE_OF = {"web": "ts", "android": "kotlin", "ios": "swift"}
_RELATED_TYPES = {"ViewModel", "Repository", "UseCase", "Model", "Service", "Extension"}


class Sha256Cache:
    """sha256 of a file, computed once per (path, size, mtime_ns) in one run (06 §9.4 step 6)."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, int, int], str] = {}

    def get(self, path) -> str | None:
        """None when the file is not there (or cannot be read)."""
        try:
            st = os.stat(path)
        except OSError:
            return None
        key = (os.fspath(path), st.st_size, st.st_mtime_ns)
        if key not in self._seen:
            try:
                self._seen[key] = record.sha256_file(path)
            except OSError:
                return None
        return self._seen[key]


@dataclass
class InputContext:
    app_dir: Path
    screen: str
    platform: str
    spec_directory: Path                 # absolute
    spec_file: Path | None               # the screen's spec (None for _app)
    harness_dir: str = ""                # relative to the app directory
    package: str | None = None
    report: object = None                # GenerationReport of the check, None without branchContracts
    routes: list = field(default_factory=list)
    app_rules: object = None
    units: list = field(default_factory=list)          # ExpectedUnit
    mocks: list = field(default_factory=list)          # index_mock_files(...)
    declaring: list = field(default_factory=list)      # screens declaring branchContracts


def _is_generated(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "@generated" in f.read(400)
    except OSError:
        return False


def _spec_files(ctx: InputContext) -> list[Path]:
    from ..branch_tests import APP_CONTRACTS_SPEC_TYPE, PARENT_SPEC_TYPE
    from ..branch_tests import _spec_files as all_specs
    if ctx.screen == "_app":
        out = []
        for p in all_specs(ctx.spec_directory):
            try:
                with open(p, encoding="utf-8") as f:
                    raw = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(raw, dict) and raw.get("type") == APP_CONTRACTS_SPEC_TYPE:
                out.append(p)
        return out
    if ctx.spec_file is None:
        return []
    out = [ctx.spec_file]
    try:
        with open(ctx.spec_file, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        raw = None
    if isinstance(raw, dict) and raw.get("type") == PARENT_SPEC_TYPE:
        for entry in raw.get("subSpecs") or []:
            ref = entry.get("file") if isinstance(entry, dict) else None
            if not isinstance(ref, str) or not ref:
                continue
            for base in (ctx.spec_file.parent, ctx.spec_directory):
                candidate = (base / ref).resolve()
                if candidate.is_file():
                    out.append(candidate)
                    break
    rules = ctx.app_rules
    if ctx.report is not None and rules is not None:
        for p in (getattr(rules, "spec_file", None), getattr(rules, "conditions_file", None)):
            if p is not None:
                out.append(Path(p))
    return out


def _harness_aux(ctx: InputContext) -> list[Path]:
    from ..branch_tests import _pascal, _relative_kotlin_paths
    base = ctx.app_dir / ctx.harness_dir
    if ctx.platform == "android":
        base = base / _relative_kotlin_paths(ctx.package or "")
    if not base.is_dir():
        return []
    others = [s for s in ctx.declaring if s != ctx.screen]
    own = {"android": f"{_pascal(ctx.screen)}BranchHarness.kt",
           "ios": f"{_pascal(ctx.screen)}BranchHarness.swift"}.get(ctx.platform)
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if name.startswith(".") or not p.is_file() or _is_generated(p):
                continue
            if ctx.platform == "web" and name in {f"{o}.ts" for o in others}:
                continue
            if ctx.platform in ("android", "ios") and name.endswith(("BranchHarness.kt", "BranchHarness.swift")) \
                    and name != own:
                continue
            out.append(p)
    return out


def known_inputs(ctx: InputContext) -> list[tuple[Path, str]]:
    """The inputs known before the run, as (absolute path, role) (06 §9.1)."""
    from ..branch_tests import find_mock
    from ..mock.body_file import body_file_path
    out: list[tuple[Path, str]] = []
    out += [(p, "spec") for p in _spec_files(ctx)]
    r = ctx.report
    if r is not None:
        if r.test_file is not None:
            out.append((Path(r.test_file), "generated-test"))
        if r.runtime_file is not None:
            out.append((Path(r.runtime_file), "runtime"))
        if r.harness_file is not None:
            out.append((Path(r.harness_file), "harness"))
        if r.conditions_hook_file is not None:
            out.append((Path(r.conditions_hook_file), "harness"))
        out += [(p, "harness") for p in _harness_aux(ctx)]
    for u in ctx.units:
        for site, _container in u.sites:
            out.append((Path(site), "unit-test"))
    for route in ctx.routes:
        mock = find_mock(ctx.mocks, route.method, route.path)
        if mock is None:
            continue
        files = set(mock.scenario_files.values()) | {mock.file}
        for f in sorted(files, key=str):
            out.append((Path(f), "mock"))
        for name, scenario in (mock.scenarios or {}).items():
            body = body_file_path(mock.scenario_files.get(name, mock.file), scenario)
            if body is not None:
                out.append((Path(body), "mock"))
    seen: set[tuple[str, str]] = set()
    unique = []
    for p, role in out:
        key = (str(p), role)
        if key not in seen and Path(p).is_file():
            seen.add(key)
            unique.append((Path(p), role))
    return unique


def _walk_files(roots) -> list[Path]:
    from .unexecuted import SKIP_DIRS
    out = []
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                out.append(Path(dirpath) / name)
    return out


def stat_snapshot(source_roots: list[Path]) -> dict[str, tuple[int, int]]:
    """(st_size, st_mtime_ns) of every regular file under the source roots, by real path."""
    snap: dict[str, tuple[int, int]] = {}
    for p in _walk_files(source_roots):
        try:
            st = os.stat(p)
        except OSError:
            continue
        if os.path.isfile(p):
            snap[os.path.realpath(p)] = (st.st_size, st.st_mtime_ns)
    return snap


def viewmodel_candidates(spec: dict, source_roots: list[Path], platform: str) -> list[Path]:
    """Files named <metadata.name>ViewModel.<ext> under the source roots (06 §9.3 step 1)."""
    name = ((spec or {}).get("metadata") or {}).get("name")
    if not isinstance(name, str) or not name:
        return []
    exts = EXTENSIONS[LANGUAGE_OF[platform]]
    wanted = {f"{name}ViewModel{e}" for e in exts}
    return [p for p in walk_sources(source_roots, LANGUAGE_OF[platform]) if p.name in wanted]


def _under(path: Path, base: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(base))
        return True
    except ValueError:
        return False


def _is_test_file(path: Path, cfg, platform: str) -> bool:
    app = cfg.app_dir or cfg.cwd
    dirs = [app / cfg.generated_dir, app / cfg.harness_dir, *cfg.unit_test_dirs]
    if platform == "ios" and isinstance(cfg.raw.get("testTarget"), str):
        dirs.append(cfg.cwd / cfg.raw["testTarget"])
    if any(_under(path, d) for d in dirs):
        return True
    if platform == "web" and (".test." in path.name or ".spec." in path.name):
        return True
    return False


def implementation_files(coverage: CoverageResult, cfg, spec: dict, platform: str) -> list[Path]:
    """`implementation` inputs: from coverage when measured (06 §9.2), from names otherwise (§9.3)."""
    if coverage.measured:
        out = [fc.abs_path for fc in coverage.files.values()
               if fc.executed_lines > 0 and not _is_test_file(fc.abs_path, cfg, platform)
               and not _is_generated(fc.abs_path)]
        return sorted(set(out), key=str)
    language = LANGUAGE_OF[platform]
    exts = EXTENSIONS[language]
    spec = spec or {}
    names: list[str] = []
    flow = spec.get("dataFlow") or {}
    for group in ("repositories", "useCases"):
        for item in flow.get(group) or []:
            if isinstance(item, dict) and isinstance(item.get("name"), str):
                names.append(item["name"])
    for item in spec.get("unitContracts") or []:
        if isinstance(item, dict) and isinstance(item.get("target"), str):
            names.append(item["target"])
    wanted = {n + e for n in names for e in exts}
    found = set(viewmodel_candidates(spec, list(cfg.source_roots), platform))
    found |= {p for p in walk_sources(cfg.source_roots, language) if p.name in wanted}
    found |= set(related_files(spec, cfg, platform))
    return sorted(found, key=str)


def related_files(spec: dict, cfg, platform: str) -> list[Path]:
    """The existing `relatedFiles` of 06 §9.3 step 3 (they may lie outside the source roots)."""
    exts = EXTENSIONS[LANGUAGE_OF[platform]]
    app = cfg.app_dir or cfg.cwd
    out = []
    for item in (spec or {}).get("relatedFiles") or []:
        if not isinstance(item, dict) or item.get("type") not in _RELATED_TYPES:
            continue
        rel = item.get("path")
        if not isinstance(rel, str) or not rel:
            continue
        declared = item.get("platform")
        if declared is not None and declared != platform:
            continue
        if declared is None and not rel.endswith(exts):
            continue
        p = app / rel
        if p.is_file():
            out.append(p.resolve())
    return out


def stat_files(paths, snapshot: dict[str, tuple[int, int]]) -> dict[str, tuple[int, int]]:
    """Add the (st_size, st_mtime_ns) of each existing file to snapshot (06 §9.4 step 1)."""
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if os.path.isfile(p):
            snapshot[os.path.realpath(p)] = (st.st_size, st.st_mtime_ns)
    return snapshot


def changed_during_run(before: dict[str, str], snapshot, after_files, *,
                       repo_root: str | None = None) -> list[str]:
    """Paths that changed while the tests ran (06 §9.4 step 3).

    before: {absolute path: sha256} taken before the run; after_files:
    {absolute path: sha256 or None (gone)} taken after it, implementation
    files included; snapshot: `stat_snapshot` before the run. A file in
    before must hash the same; an implementation file not in before must
    have kept its (size, mtime_ns). Returned as record paths when repo_root
    is given, sorted.
    """
    changed: set[str] = set()
    for path, sha in before.items():
        if after_files.get(path) != sha:
            changed.add(path)
    for path, sha in after_files.items():
        if path in before:
            continue
        if sha is None:
            changed.add(path)
            continue
        try:
            st = os.stat(path)
        except OSError:
            changed.add(path)
            continue
        if snapshot.get(os.path.realpath(path)) != (st.st_size, st.st_mtime_ns):
            changed.add(path)
    out = []
    for path in changed:
        if repo_root is not None:
            try:
                out.append(record.record_path(path, repo_root))
                continue
            except (ValueError, OSError):
                # Gone: the parent still resolves.
                parent = os.path.realpath(os.path.dirname(path))
                out.append(os.path.relpath(os.path.join(parent, os.path.basename(path)), repo_root))
                continue
        out.append(path)
    return sorted(out, key=lambda s: s.encode("utf-8"))
