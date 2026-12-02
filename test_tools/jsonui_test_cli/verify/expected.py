"""The tests a (screen, platform) is expected to have (06 §5).

`bind_screen` is the generator's own first half (branch_tests.py), so the
expected names are made by the same code that wrote the generated files.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..branch_tests import (  # noqa: F401  (bind_screen / BoundScreen are re-exported)
    BoundScreen,
    GenerationReport,
    _pascal,
    _row_title,
    _rows_in_order,
    bind_screen,
    kotlin_test_name,
    swift_test_name,
)
from ..unit_contracts import PAIR_IMPLEMENTED, PAIR_MISSING, PAIR_UNATTRIBUTED


@dataclass(frozen=True)
class ExpectedTest:
    method: str
    branch: int
    also: str | None
    control: bool
    container: str     # web: "<screen>.<method>" / android: "<package>.<Pascal>BranchesTest" / ios: "<Pascal>BranchesTest"
    name: str          # web: the it title / android: the function name (no backticks) / ios: the function name (no "()")


def branch_container(screen: str, platform: str, package: str | None) -> str:
    """The class (Android / iOS) the generated branch tests of a screen live in."""
    if platform == "android":
        return f"{package}.{_pascal(screen)}BranchesTest"
    return f"{_pascal(screen)}BranchesTest"


def expected_tests(bound: BoundScreen, platform: str, package: str | None) -> list[ExpectedTest]:
    """Every generated test of the screen on the platform, in file order (control copies included)."""
    if not bound.applicable:
        return []
    methods = (bound.spec.get("branchContracts") or {}).get("methods") or {}
    out: list[ExpectedTest] = []
    for method_name, contract in methods.items():
        if not isinstance(contract, dict):
            continue
        counting = GenerationReport(screen=bound.screen)  # the counts are not used
        for item in _rows_in_order(contract, method_name, bound.rows, platform, counting):
            if item[0] != "row":
                continue
            row = item[1]
            if platform == "web":
                container, name = f"{bound.screen}.{method_name}", _row_title(contract, row)
            elif platform == "android":
                container, name = branch_container(bound.screen, platform, package), kotlin_test_name(row)
            else:
                container, name = branch_container(bound.screen, platform, package), swift_test_name(row)
            out.append(ExpectedTest(row.method, row.number, row.also[0] if row.also else None,
                                    bool(row.control_of), container, name))
    return out


def expected_keys(tests: list[ExpectedTest]) -> list[dict]:
    """The record's `expected`: the non-control tests' {method, branch, also}."""
    return [{"method": t.method, "branch": t.branch, "also": t.also} for t in tests if not t.control]


@dataclass(frozen=True)
class ExpectedUnit:
    target: str
    case: str
    implemented: bool                 # pair_status == PAIR_IMPLEMENTED
    sites: tuple[tuple[str, str | None], ...]   # (absolute path, class or describe); empty unless implemented
    why_missing: str | None           # why it is not implemented


def expected_units(report, screen: str, platform: str,
                   project_platforms: list[str]) -> list[ExpectedUnit]:
    """The unitContracts cases of the screen (or of the app contracts specs for
    `_app`) that apply to the platform, in declaration order, once each."""
    out: list[ExpectedUnit] = []
    seen: set[tuple[str, str]] = set()
    for case in report.cases:
        if screen == "_app":
            if not case.app:
                continue
        elif case.screen != screen:
            continue
        if platform not in (case.platforms or tuple(project_platforms)):
            continue
        key = (case.target, case.name)
        if key in seen:
            continue
        seen.add(key)
        if platform in report.unscannable:
            out.append(ExpectedUnit(case.target, case.name, False, (), report.unscannable[platform]))
            continue
        status = report.pair_status.get(platform, {}).get(key)
        if status == PAIR_IMPLEMENTED:
            sites = tuple(report.pair_sites.get(platform, {}).get(key, ()))
            out.append(ExpectedUnit(case.target, case.name, True, sites, None))
        elif status == PAIR_MISSING:
            out.append(ExpectedUnit(case.target, case.name, False, (), "no test implements this case"))
        elif status == PAIR_UNATTRIBUTED:
            out.append(ExpectedUnit(
                case.target, case.name, False, (),
                f"tests implement this name but none can be placed in {case.target}"))
        else:
            out.append(ExpectedUnit(case.target, case.name, False, (),
                                    f"the case is not declared for {platform}"))
    return out
