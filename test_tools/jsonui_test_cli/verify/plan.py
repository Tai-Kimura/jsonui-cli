"""What `verify run` and `verify mutate` both decide before running (06 §4.1-4.2): the pairs to run, the app
rules, the tree lock's name, the app contracts' targets and which raw result is a declared unit case.

Kept out of run.py so that mutate's verdict modules (07 §12.2) do not reach verify run's own code (the record,
the coverage reading, the unexecuted branches): mutate imports this, not run.py. run.py imports the same names from
here. Moved without change.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from . import config as vconfig
from . import native_results, proc

ORDER = ("web", "android", "ios")


def _err(line: str) -> None:
    print(line, file=sys.stderr)


class _CannotStart(Exception):
    """One pair cannot start; args[0] is the reason."""


@dataclass
class _Plan:
    all_screens: list
    declaring: list
    order: list                   # the screens to run, in order
    unknown: dict                 # screen -> cannot_start reason (every platform)
    platforms: list               # chosen platforms, in ORDER
    named: bool
    project_platforms: list
    pairs: dict                   # platform -> [(screen, "run" | "na" | "cannot", reason)]
    report: object                # UnitContractReport
    spec_directory: Path


def _plan(app_dir: Path, screens, platforms, command: str) -> _Plan:
    from ..branch_tests import (
        BranchTestGenerationError,
        _load_spec,
        _parent_of_sub_spec,
        _screen_of,
        discover_branch_screens,
        effective_platforms,
        resolve_spec_path,
    )
    from ..contract_declarations import parse_declarations
    from ..unit_contracts import UnitContractError, check_unit_contracts

    doc = vconfig.read_app_config(app_dir)
    named_platforms = list(platforms or [])
    project_platforms = vconfig.project_platforms(app_dir)
    if project_platforms is None:
        if not named_platforms:
            raise _CannotStart("jui.config.json declares no platforms — name one with --platform")
        project_platforms = [p for p in ORDER if p in named_platforms]
        declared = None
    else:
        declared = list(project_platforms)
    spec_dir_value = doc.get("spec_directory")
    try:
        declaring, scanned, problems = discover_branch_screens(app_dir)
    except BranchTestGenerationError as e:
        raise _CannotStart(str(e)) from None
    if "_app" in scanned:
        raise _CannotStart("a screen named '_app' cannot be verified — the name is reserved for the app "
                           "contracts records")
    if problems:
        for problem in problems:
            _err(f"{command}: {problem}")
        raise _CannotStart(f"{len(problems)} spec(s) were not read")
    try:
        report = check_unit_contracts(app_dir, project_platforms=project_platforms)
    except UnitContractError as e:
        raise _CannotStart(str(e)) from None
    if report.unreadable_files:
        raise _CannotStart(f"{len(report.unreadable_files)} spec(s) could not be read: "
                           + ", ".join(report.unreadable_files))
    for problem in report.problems:
        _err(f"{command}: {problem}")
    all_set = set(declaring) | {c.screen for c in report.cases if c.screen}
    has_app = any(c.app for c in report.cases)
    if not all_set and not has_app:
        raise _CannotStart(f"no screen declares branchContracts or unitContracts ({len(scanned)} spec(s) scanned)")
    all_screens = sorted(all_set) + (["_app"] if has_app else [])
    if screens:
        order = list(dict.fromkeys(screens))
    else:
        order = all_screens
    unknown: dict[str, str] = {}
    spec_directory = (app_dir / spec_dir_value).resolve() if isinstance(spec_dir_value, str) else app_dir
    for name in order:
        if name in all_screens:
            continue
        try:
            f = resolve_spec_path(name, app_dir, None)
        except BranchTestGenerationError as e:
            unknown[name] = str(e)
            continue
        if not f.exists():
            unknown[name] = f"no screen '{name}' under {spec_dir_value}"
            continue
        parent = _parent_of_sub_spec(f, app_dir)
        if parent is not None:
            unknown[name] = f"'{name}' is a sub-spec of '{_screen_of(parent)}' — run '{_screen_of(parent)}'"
        else:
            unknown[name] = f"'{name}' declares neither branchContracts nor unitContracts"

    chosen = [p for p in ORDER if p in (named_platforms or project_platforms)]
    screen_platforms: dict[str, tuple | str] = {}
    for name in order:
        if name in unknown:
            continue
        if name == "_app":
            screen_platforms[name] = tuple(project_platforms)
            continue
        try:
            spec = _load_spec(resolve_spec_path(name, app_dir, None))
            declarations = parse_declarations(spec)
            screen_platforms[name] = effective_platforms(project_platforms, declarations.platforms)
        except Exception as e:  # SpecTextsError, unreadable spec: the screen cannot start
            screen_platforms[name] = str(e)
    pairs: dict[str, list] = {}
    for p in chosen:
        row = []
        for name in order:
            if name in unknown:
                row.append((name, "cannot", unknown[name]))
            elif declared is not None and named_platforms and p not in declared:
                row.append((name, "na", f"the project does not declare {p}"))
            elif isinstance(screen_platforms[name], str):
                row.append((name, "cannot", screen_platforms[name]))
            elif p not in screen_platforms[name]:
                row.append((name, "na", f"the screen is not declared for {p}"))
            else:
                row.append((name, "run", None))
        pairs[p] = row
    return _Plan(all_screens, declaring, order, unknown, chosen, bool(screens or named_platforms),
                 project_platforms, pairs, report, spec_directory)


def _app_rules(app_dir: Path, plan: _Plan):
    from ..branch_tests import BranchTestGenerationError, _app_rules_for_generation
    if not plan.declaring:
        return None
    try:
        return _app_rules_for_generation(app_dir)
    except BranchTestGenerationError as e:
        raise _CannotStart(str(e)) from None


def _tree_lock_name(app_dir: Path, platform: str) -> str:
    return f"tree-{proc.tree_id(app_dir)}-{platform}.lock"


def _app_targets(plan: _Plan) -> list[str]:
    return list(dict.fromkeys(c.target for c in plan.report.cases if c.app))


def _unit_matches(platform: str, raw, file: str, container: str | None, case: str, packages: dict) -> bool:
    from ..unit_contracts import _as_declared, _discoverable
    if platform == "web":
        return raw.file == os.path.realpath(file) and raw.container == (container or "") \
            and _as_declared("web", raw.name) == case
    if platform == "android":
        if container is None:
            return False
        head, _dot, tail = raw.container.rpartition(".")
        outer, _sep, inner = tail.rpartition("$")
        if (inner or tail) != container:
            return False
        if file not in packages:
            packages[file] = native_results.kotlin_package(file)
        return head == packages[file] and _as_declared("android", raw.name) == case
    return raw.container == container and _discoverable("ios", _as_declared("ios", raw.name)) == case


def run_view(doc: dict) -> dict:
    """07 §12.2: what verify mutate reads of a run record, and nothing else — `inputs` (hash; each file's path, role,
    sha256), `expected`, the `status` of `tests` and `unit` with their keys, and `run.durationMs`. The other keys
    (extents, scope, unexecuted, responses, notes, run.phases ...) are verify run's coverage and display, which mutate
    does not read, so a change in how run makes them reaches mutate only through these values."""
    inputs = doc.get("inputs") or {}
    return {
        "inputs": {"hash": inputs.get("hash"),
                   "files": [{"path": f.get("path"), "role": f.get("role"), "sha256": f.get("sha256")}
                             for f in inputs.get("files") or []]},
        "expected": [{"method": e.get("method"), "branch": e.get("branch"), "also": e.get("also")}
                     for e in doc.get("expected") or []],
        "tests": [{"method": t.get("method"), "branch": t.get("branch"), "also": t.get("also"),
                   "status": t.get("status")} for t in doc.get("tests") or []],
        "unit": [{"target": u.get("target"), "case": u.get("case"), "status": u.get("status")}
                 for u in doc.get("unit") or []],
        "run": {"durationMs": (doc.get("run") or {}).get("durationMs")},
    }
