"""06 §11.6: the iOS launch-only run, and which classes not in the spec it alone ran.

iOS tests run inside the host app, so the app's launch code runs before any test. A class the launch alone ran is
left out of the extents (§11.5), so its branches are not added to every screen's unexecuted.

For verify run only: run.py imports this, no verdict module of mutate does (07 §12.2). It reads runners.py and
coverage.py and changes neither.
"""
from __future__ import annotations

import re
import shutil
import sys
import time
from pathlib import Path

from . import coverage, proc, runners
from .unexecuted import _declared_classes, _prepare

#: §11.6 step 3: an -only-testing value that matches no test (the I3 trial: exit 0, "Executed 0 tests", a profile).
LAUNCH_ONLY = "JsonUIVerifyLaunchOnly"

#: §11.6 "アプリの入口の型": attributes that make a type declaration the app's entry.
_ENTRY_ATTR = re.compile(r"@(?:main|UIApplicationMain)\b")
_ATTRS_BEFORE = re.compile(r"(?:@\w+(?:\([^)]*\))?\s*)+$")
_DECL_KEYWORD = re.compile(r"\b(?:class|struct|enum|actor)\b")


def is_entry_type(code: str, head_start: int, open_at: int) -> bool:
    """The declaration's attributes, read in the masked code (comments and strings are blank there): those in its
    head before the keyword, and those written just before the head (an attribute on its own line)."""
    head = code[head_start:open_at]
    k = _DECL_KEYWORD.search(head)
    attrs = head[:k.start()] if k else ""
    before = _ATTRS_BEFORE.search(code[:head_start].rstrip())
    if before:
        attrs = before.group(0) + " " + attrs
    return bool(_ENTRY_ATTR.search(attrs))


class LaunchCoverage:
    """The launch-only run of one verify run (§11.6 steps 1-6): taken when first needed, reused by later pairs, and
    taken again after the kept DerivedData was started fresh (§6.8 rule 2)."""

    def __init__(self, run_dir) -> None:
        self.out = Path(run_dir) / "ios" / "_launch"
        self._taken = False
        self._freshened: bool | None = None
        self.counts: dict[str, dict[tuple[int, int], int]] | None = None   # real path -> (start, end) -> count
        self.reason: str | None = None
        self.runs = 0
        self.taken_ms = 0   # the time of every launch-only run so far (run_timings: a pair's launchOnlyMs)

    def get(self, runner, job, ctx) -> tuple[dict | None, str | None]:
        if not self._taken or self._freshened != runner.freshened:
            t0 = time.monotonic()
            try:
                self.counts, self.reason = self._take(runner, job, ctx)
            finally:
                self.taken_ms += int((time.monotonic() - t0) * 1000)
            self._taken, self._freshened = True, runner.freshened
        return self.counts, self.reason

    def _take(self, runner, job, ctx):
        self.runs += 1
        derived = runner.derived_data
        target = job.cfg.raw.get("testTarget")
        if derived is None or runner.udid is None:
            return None, "the iOS session has no DerivedData or simulator"
        if not isinstance(target, str) or not target:
            return None, "test.verify.ios.testTarget is not set"
        # §11.6 step 2: what §6.8 clears before each screen, so the profile is the launch's alone
        for parts in runners.KEPT_CLEARED:
            shutil.rmtree(Path(derived).joinpath(*parts), ignore_errors=True)
        if self.out.exists():
            shutil.rmtree(self.out)
        self.out.mkdir(parents=True)
        t0 = time.monotonic()
        try:
            try:
                # the run's build-for-testing, or a new one if it is not current (06 §6.5)
                argv, build = runner.test_argv(job, [f"{target}/{LAUNCH_ONLY}"], self.out, True)
                if argv is None:
                    return None, (f"the launch-only run's build-for-testing timed out after {job.timeout_sec}s"
                                  if build.res.timed_out else
                                  f"the launch-only run's build-for-testing failed (exit {build.res.exit})")
                res = runners._run_native(argv, cwd=Path(job.cfg.cwd), env=proc.child_env(),
                                          timeout_sec=job.timeout_sec, stdout_path=self.out / "stdout.log",
                                          stderr_path=self.out / "stderr.log")
            except runners.PlatformCannotStart as e:
                return None, e.args[0]
            # the exit code is not read: a run that matches no test may end non-zero (§11.6 step 3)
            if res.timed_out:
                return None, f"the launch-only run timed out after {job.timeout_sec}s"
            cov = coverage.read_ios(Path(derived), self.out, ctx)
        finally:
            print(f"verify run: [ios] launch-only run: {time.monotonic() - t0:.0f}s", file=sys.stderr)
        if not cov.measured:
            return None, cov.reason
        return {real: {(r.start, r.end): r.count for r in fc.raw} for real, fc in cov.files.items()}, None


class Narrowing:
    """One pair's use of the launch-only run (§11.6 "見分け方"). collect_extents asks `keep` for each class not in
    the spec; the launch-only run is taken only when the first such class is asked about."""

    def __init__(self, pair_cov, launch: LaunchCoverage, runner, job, ctx, notes: list[str]) -> None:
        self._pair = {real: fc.raw for real, fc in pair_cov.files.items()}
        self._launch, self._runner, self._job, self._ctx, self._notes = launch, runner, job, ctx, notes
        self._asked = False
        self._counts: dict | None = None
        self.left_out: list[tuple[str, str, int, int]] = []   # (class, record path, start, end)
        self.launch_files: set[str] = set()                     # record paths whose role is launch (set by run)

    def _launch_counts(self):
        if not self._asked:
            self._asked = True
            self._counts, reason = self._launch.get(self._runner, self._job, self._ctx)
            if self._counts is None:
                self._notes.append(f"ios: the launch-only run gave no coverage ({reason}); classes not in the spec "
                                   "are not narrowed")
        return self._counts

    @staticmethod
    def is_entry_type(code: str, head_start: int, open_at: int) -> bool:
        return is_entry_type(code, head_start, open_at)

    def keep(self, name: str, spans: list[tuple[str, str, int, int, bool]]) -> bool:
        """spans: (record path, real path, start, end, entry) of the class's bodies and extensions. False = the
        launch alone ran it (or it is the app's entry type): no extent; the spans are remembered for finish."""
        counts = self._launch_counts()
        if counts is None:
            return True
        if not any(entry for *_x, entry in spans):
            for _rel, real, start, end, _entry in spans:
                launch = counts.get(real) or {}
                for r in self._pair.get(real) or []:
                    if start <= r.start < end and r.count > launch.get((r.start, r.end), 0):
                        return True
        self.left_out.extend((name, rel, start, end) for rel, _real, start, end, _entry in spans)
        return False



def launch_only_files(sources: dict[str, str], language: str, left_out: list[tuple[str, str, int, int]],
                      kept_paths=()) -> set[str]:
    """The record paths whose role is `launch` (06 §11.6, the end): files that declare at least one type of §11.2
    (nested ones too) and whose every declaration is a class the launch alone ran (left_out; the app's entry type
    is one). A file where such a class sits next to one that stays (the ViewModel, a class the spec names, a class
    the screen ran: kept_paths holds the paths of the record's extents), or with no declaration, stays
    `implementation`. With no launch-only run there is no left_out and so no `launch` file.

    The role keeps the file an input, so the run's freshness still reads it; `verify mutate` reads only
    `implementation` files for its units' hashes and its scopes (07 §12.2, §5.1), so an edit to such a file leaves
    them as they were."""
    spans: dict[str, set[tuple[int, int]]] = {}
    for _name, rel, start, end in left_out:
        spans.setdefault(rel, set()).add((start, end))
    kept = set(kept_paths)
    out: set[str] = set()
    for rel, mine in spans.items():
        if rel in kept or rel not in sources:
            continue
        declared = [(b.head_start, b.close + 1) for _n, b in _declared_classes(_prepare(sources[rel], language, rel),
                                                                               language)]
        if declared and all(d in mine for d in declared):
            out.add(rel)
    return out
