"""The shapes verify mutate and its engines share (07 §7.1).

mutate.py builds Jobs and drives an Engine per platform (engine_web.py, engine_android.py, engine_ios.py); an Engine
runs chosen tests with one mutant on (or none) and answers a RunResult. The reach record of a run is read by
mutant_switch.read_reach.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

#: How bad a verdict is, when one unit test case has several results (the worst one counts, 07 §7.1).
VERDICT_ORDER = {"failed": 3, "timeout": 2, "none": 1, "passed": 0}


@dataclass(frozen=True)
class TestRef:
    key: tuple                 # ("row", method, branch, also) or ("unit", target, case)
    unit: str                  # "method:<M>" or "helper:<T>"
    file: str                  # the test file (record path)
    titles: tuple[str, ...]    # web: every ancestor describe's title + the test's title. Android / iOS: ()
    container: str             # web: titles[0] ("" without a describe). Android: the class's full name. iOS: the class name
    name: str                  # web: the test's title (titles[-1]). Android / iOS: the test function's name

    __test__ = False           # not a pytest class


@dataclass(frozen=True)
class Verdict:
    status: str                # "passed" | "failed" | "timeout" | "none"
    duration_s: float
    message: str               # the failure's first 500 characters ("" without one)


@dataclass
class RunResult:
    process: str               # "ok" | "timeout" | "crash" | "build_error"
    verdicts: dict             # TestRef -> Verdict
    wall_s: float
    reach: dict | None         # only for a run that recorded its reach (07 §6.6)
    log_tail: str              # the last 4,000 characters of the run's stdout and stderr files
    raw: list | None = None    # the first baseline only (reach=True): every runners.RawResult read, so mutate.py can
                               # make the unit tests' TestRefs (07 §7.1, 06 §7.3 step 2)
    errors: list = field(default_factory=list)   # build_error: the CompileErrors read (07 §7.6), for recover
    reach_file: object = None  # the reach record of a run that recorded it, so mutate.py can read the unit tests' reach
                               # with mutant_switch.read_reach once it has made their TestRefs
    exit: int | None = None    # Android / iOS: the native command's exit (07 §8 step 4)
    error_line: str | None = None   # Android / iOS: 06 §14.4's <line> of the run's output (07 §8 step 4)


@dataclass
class Job:
    screen: str                # a screen id or "_app"
    platform: str
    cfg: object                # config.PlatformConfig (06 §3.2)
    spec: dict                 # the merged spec
    run: dict                  # the run.json read
    rows: list = field(default_factory=list)        # list[TestRef] of the rows (run.expected's order, no control copy)
    unit_sites: list = field(default_factory=list)  # the pair's ExpectedUnit (06 §5.4)
    units: list = field(default_factory=list)       # list[TestRef] of the unit tests, from the first baseline
    scopes: dict = field(default_factory=dict)      # plan_scopes' result
    mutants: list = field(default_factory=list)     # the pair's mutants (number, id, owner, state)


@dataclass(frozen=True)
class CompileError:
    """One error line of a build (07 §7.6): `path` is the record path (None when the file is outside the switched
    sources; `real` is then the path the compiler printed)."""
    path: str | None
    line: int
    col: int
    msg: str
    real: str


class JobFailed(Exception):
    """A pair that cannot go on: mutate.py writes `failed: <code>` with `text` (07 §2.3). `screen` None means every
    job the engine was prepared with (one build serves them all)."""

    def __init__(self, screen: str | None, code: str, text: str, screens: tuple[str, ...] | None = None):
        super().__init__(text)
        self.screen, self.code, self.text = screen, code, text
        #: every pair the failure is about (several pairs may share one switched file); (screen,) by default
        self.screens: tuple[str, ...] = tuple(screens) if screens else ((screen,) if screen is not None else ())


class Engine(Protocol):
    platform: str

    def prepare(self, jobs: list[Job]) -> None:
        """The work directory, (the throwaway copy,) the switched sources, the build."""

    def run(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float) -> RunResult:
        """`mutant` is k (0 = none on). With every test of the job (a baseline) the run is per file / class and
        results not in `tests` are dropped (07 §8)."""

    def close(self) -> None:
        """Clean up (may be called more than once)."""


def worst(verdicts: list[Verdict]) -> Verdict:
    """The worst of several results of one unit test case (failed > timeout > none > passed)."""
    return max(verdicts, key=lambda v: VERDICT_ORDER.get(v.status, 3))
