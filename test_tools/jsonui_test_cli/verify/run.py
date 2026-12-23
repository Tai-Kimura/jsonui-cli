"""`jsonui-test verify run` (06 §4, §14): run each (screen, platform) natively and record it.

The platform-neutral flow lives here: choosing the pairs, the config, the
locks and the per-run directory, binding and the up-to-date check, the
expected tests and unit cases, input hashes, turning raw results into the
record's `tests` / `unit`, `scope`, `extents`, `unexecuted`, `responses`,
writing the record, the verdicts and the output. What a platform does with
its native tools goes through `runners.RUNNERS[platform]`.
"""
from __future__ import annotations

import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import __version__
from ..contracts_coverage import (
    EXIT_CANNOT_START,
    EXIT_PASS,
    EXIT_UNCOVERED,
    EXIT_UNMEASURED,
    compose_exit,
)
from . import config as vconfig
from . import ios_launch, proc, record, run_coverage, run_timings, runners
from .coverage import CoverageContext, CoverageResult, check_viewmodel, unmeasured
from .expected import ExpectedUnit, branch_container, expected_keys, expected_tests, expected_units
from .inputs import (
    InputContext,
    Sha256Cache,
    changed_during_run,
    implementation_files,
    known_inputs,
    related_files,
    stat_files,
    stat_snapshot,
    viewmodel_candidates,
)
# 07 §12.2: what mutate shares with verify run lives in plan.py, so mutate's verdict modules do not reach this file;
# the names stay importable from here
from .plan import ORDER, _app_rules, _app_targets, _CannotStart, _err, _Plan, _plan, _tree_lock_name, _unit_matches  # noqa: F401
from .unexecuted import ExtentInputs, collect_extents, finish

VERDICT_EXIT = {"pass": EXIT_PASS, "failed": EXIT_UNCOVERED, "cannot_start": EXIT_CANNOT_START,
                "unmeasured": EXIT_UNMEASURED}
EXIT_VERDICT = {v: k for k, v in VERDICT_EXIT.items()}
LANGUAGE_OF = {"web": "ts", "android": "kotlin", "ios": "swift"}


@dataclass
class PairSummary:
    screen: str
    exit: int
    verdict: str
    record: str | None = None
    hash: str | None = None
    tests: dict = field(default_factory=lambda: _counts())
    unit: dict = field(default_factory=lambda: _counts())
    unexecuted: dict = field(default_factory=lambda: {"measured": False, "count": 0, "suppressed": 0,
                                                       "reason": None})
    unit_missing: list = field(default_factory=list)
    scope_measured: bool = False
    responses_measured: bool = False
    duration_ms: int = 0
    #: run_timings.KEYS -> ms or None; None = the pair did not get as far as a phase was timed
    phases: dict | None = None
    notes: list = field(default_factory=list)
    #: The text lines under the pair's line (failed / missing); not in the JSON.
    details: list = field(default_factory=list)


@dataclass
class PlatformSummary:
    platform: str
    exit: int
    verdict: str
    screens: list = field(default_factory=list)
    note: str | None = None
    #: 06 §6.9 sharedMs: the platform's times that go in no pair
    shared_ms: dict = field(default_factory=run_timings.shared)


@dataclass
class VerifySummary:
    exit: int
    error: str | None
    platforms: list = field(default_factory=list)
    store: str | None = None
    store_key: str | None = None


def _counts() -> dict:
    return {"expected": 0, "passed": 0, "failed": 0, "skipped": 0, "missing": 0}




def _no_result_reason(platform: str, screen: str, execution, out_dir: Path) -> str:
    """06 §14.3-14.4: the reason of a command that left no result; on Android and iOS with the first error line of
    its output, and the error lines (or the last 40) go to standard error once (also with --json)."""
    reason = f"the test command produced no result (exit {execution.exit})"
    if platform not in runners.NATIVE_TOOL:
        return reason
    so, se = runners.read_logs(out_dir)
    for line in runners.native_block(platform, screen, execution.exit, so, se):
        _err(line)
    line = runners.native_line(platform, so, se)
    return f"{reason}: {line}" if line else reason


# --- output ---


def _row_label(method: str, branch: int, also: str | None) -> str:
    return f"{method} branch {branch}" + (f" also {also}" if also is not None else "")


def _first_line(message: str | None) -> str:
    return (message or "").split("\n", 1)[0][:200]


def format_text(summary: VerifySummary) -> list[str]:
    if summary.error is not None:
        return ["verify run: exit 2"]
    lines = [f"[{p.platform}] exit {p.exit} ({p.verdict})"
             for p in summary.platforms if p.verdict != "not_applicable"]
    lines.append(f"verify run: exit {summary.exit}")
    return lines


def to_json(summary: VerifySummary) -> dict:
    return {
        "format": "jsonui-verify-run-summary", "version": 1,
        "store": summary.store, "storeKey": summary.store_key, "error": summary.error,
        "platforms": [{
            "platform": p.platform, "exit": p.exit, "verdict": p.verdict,
            "screens": [{
                "screen": s.screen, "exit": s.exit, "verdict": s.verdict, "record": s.record, "hash": s.hash,
                "tests": dict(s.tests), "unit": dict(s.unit), "unexecuted": dict(s.unexecuted),
                "unitMissing": [dict(u) for u in s.unit_missing],
                "scopeMeasured": s.scope_measured, "responsesMeasured": s.responses_measured,
                "durationMs": s.duration_ms, "phases": dict(s.phases) if s.phases is not None else None,
                "notes": list(s.notes)} for s in p.screens],
            "sharedMs": dict(p.shared_ms),
            **({"note": p.note} if p.note is not None else {})} for p in summary.platforms],
        "exit": summary.exit,
    }


# --- choosing what to run (06 §4.1, §4.2) ---


def _nothing_reason(plan: _Plan, screens) -> str:
    who = ", ".join(dict.fromkeys(screens)) if screens else "every screen"
    return f"nothing to run for {who} on {', '.join(plan.platforms)}"


# --- the run ---


def run_verify(app_dir: Path, *, screens, platforms, coverage, timeout, lock_wait, keep_temp,
               progress) -> VerifySummary:
    """Never raises: what cannot start becomes a cannot_start pair or summary.error."""
    app_dir = Path(app_dir)
    command = "verify run"
    say = progress or (lambda _line: None)
    summary = VerifySummary(exit=0, error=None)

    def fail_app(reason: str) -> VerifySummary:
        summary.platforms = []
        summary.error = reason
        summary.exit = EXIT_CANNOT_START
        _err(f"{command}: cannot start — {reason}")
        return summary

    try:
        plan = _plan(app_dir, screens, platforms, command)
    except vconfig.VerifyConfigError as e:
        return fail_app(str(e.args[0]))
    except _CannotStart as e:
        return fail_app(str(e.args[0]))
    if not any(kind != "na" for p in plan.platforms for _s, kind, _r in plan.pairs[p]):
        return fail_app(_nothing_reason(plan, screens))

    # The handlers go in with the signals held, so none arrives before the try below
    # (06 §16.1); the held ones are delivered once inside it.
    held = proc.hold_interrupts()
    saved = proc.trap_interrupts()
    base = record.verify_base()
    run_dir: Path | None = None
    try:
        proc.release_interrupts(held)
        proc.keep_awake(command)   # 06 §16.4: after the handlers, before the first platform
        try:
            proc.sweep_stale(base, command)
            held = proc.hold_interrupts()   # the folder is made and known before a signal lands
            try:
                run_dir = proc.new_run_dir(base, "run")
            finally:
                proc.release_interrupts(held)
        except OSError as e:
            return fail_app(f"cannot write {base}: {e.strerror or e}")
        proc.set_run_dir(run_dir)
        try:
            store = record.locate_store(app_dir)
        except record.VerifyStoreError as e:
            return fail_app(str(e))
        try:
            proc.make_dirs(base, store.dir)
        except OSError as e:
            return fail_app(f"cannot write {store.dir}: {e.strerror or e}")
        summary.store, summary.store_key = str(store.dir), store.key
        say(f"{command}: store {store.dir}")
        session = _Session(app_dir, plan, store, base, run_dir, coverage, timeout, lock_wait, say,
                           named_platforms=list(platforms or []))
        try:
            session.app_rules = _app_rules(app_dir, plan)
        except _CannotStart as e:
            return fail_app(str(e.args[0]))
        for platform in plan.platforms:
            # Joined before the platform runs, so an interrupt keeps its finished pairs (06 §16.1).
            current = PlatformSummary(platform, 0, "pass")
            summary.platforms.append(current)
            summary.platforms[-1] = session.run_platform(platform, current)
        composed = [p.exit for p in summary.platforms if p.verdict != "not_applicable"]
        if not composed:
            # 0 pairs composed would read as a pass (06 §2.3).
            return fail_app(_nothing_reason(plan, screens))
        summary.exit = compose_exit(composed)
        return summary
    except proc.Interrupted as e:
        # A platform interrupted before any pair finished is left out (§16.1).
        summary.platforms = [p for p in summary.platforms if p.screens or p.note is not None
                             or p.verdict != "pass"]
        for p in summary.platforms:
            _compose_platform(p)
        summary.exit = 128 + int(e.args[0])
        return summary
    finally:
        proc.ignore_interrupts(saved)
        proc.kill_live()
        proc.stop_awake()
        if run_dir is not None:
            if keep_temp:
                _err(f"{command}: kept {run_dir}")
            else:
                shutil.rmtree(run_dir, ignore_errors=True)
        proc.clear_run_dir()
        proc.restore_interrupts(saved)


def _compose_platform(p: PlatformSummary) -> None:
    """The verdict of a platform from the pairs it holds (used when a run is interrupted)."""
    composed = [s.exit for s in p.screens if s.verdict != "not_applicable"]
    if composed:
        p.exit = compose_exit(composed)
        p.verdict = EXIT_VERDICT[p.exit]
    elif p.screens:
        p.exit, p.verdict = 0, "not_applicable"


@dataclass
class _Waiting:
    """06 §6.4 "報告をまとめる": an Android pair whose tests ran and whose coverage reading (step 7 on) waits for the
    batched report; `gen` is the pair's own steps, paused there."""
    screen: str
    gen: object
    clock: run_timings.Clock
    started: float
    job: object = None
    execution: object = None
    paused: float = 0.0
    waited_ms: int = 0


class _Session:
    def __init__(self, app_dir, plan, store, base, run_dir, coverage, timeout, lock_wait, say, *,
                 named_platforms):
        self.app_dir = Path(app_dir).resolve()
        self.plan = plan
        self.store = store
        self.base = base
        self.run_dir = run_dir
        self.coverage = coverage
        self.timeout = timeout
        self.lock_wait = lock_wait
        self.say = say
        self.named_platforms = named_platforms
        self.app_rules = None
        self.hashes = Sha256Cache()
        self._mocks = None
        self._launch = None   # 06 §11.6: the iOS launch-only run of this verify run
        self._clock: run_timings.Clock | None = None   # the pair being run
        self._reports = 0     # 06 §6.4: the batched reports of this verify run (reports-<n>)
        self.mocks_dir = vconfig.mocks_dir(app_dir)

    @property
    def mocks(self):
        if self._mocks is None:
            from ..branch_spec import BranchTestGenerationError, index_mock_files
            try:
                self._mocks = index_mock_files((self.app_dir / self.mocks_dir).resolve())
            except BranchTestGenerationError:
                self._mocks = []
        return self._mocks

    # -- one platform --

    def run_platform(self, platform: str, out: PlatformSummary | None = None) -> PlatformSummary:
        rows = self.plan.pairs[platform]
        out = out if out is not None else PlatformSummary(platform, 0, "pass")
        pending_na: list[str] = []   # not-applicable lines held until the platform shows another line
        shown = False

        def flush() -> None:
            nonlocal shown
            if not shown:
                for held in pending_na:
                    self.say(held)
                pending_na.clear()
                shown = True

        def cannot(screen: str, reason: str) -> None:
            _err(f"verify run: [{platform}] {screen}: cannot start — {reason}")
            out.screens.append(PairSummary(screen, EXIT_CANNOT_START, "cannot_start", notes=[reason]))
            flush()

        def not_applicable(screen: str, reason: str) -> None:
            out.screens.append(PairSummary(screen, 0, "not_applicable", notes=[reason]))
            line = f"[{platform}] {screen}: not applicable ({reason})"
            if shown:
                self.say(line)
            else:
                pending_na.append(line)

        def settle(pair: PairSummary, at: int | None = None) -> None:
            """A pair's outcome into out.screens (at its place when it waited for a batched report) and its lines."""
            if pair.verdict == "cannot_start":
                _err(f"verify run: [{platform}] {pair.screen}: cannot start — {pair.notes[0]}")
                flush()
            elif pair.verdict == "not_applicable":
                pair = PairSummary(pair.screen, 0, "not_applicable", notes=[pair.notes[0]])   # as not_applicable()
                line = f"[{platform}] {pair.screen}: not applicable ({pair.notes[0]})"
                if shown:
                    self.say(line)
                else:
                    pending_na.append(line)
            else:
                flush()
                for line in self._pair_lines(platform, pair):
                    self.say(line)
            if at is None:
                out.screens.append(pair)
            else:
                out.screens.insert(at, pair)

        def the_rest(reason: str) -> None:
            # A pair that was not applicable stays so; only the pairs that would have run cannot start.
            done = {s.screen for s in out.screens}
            for screen, kind, own in rows:
                if screen in done:
                    continue
                if kind == "na":
                    not_applicable(screen, own)
                elif kind == "cannot":
                    cannot(screen, own)
                else:
                    cannot(screen, reason)

        to_run = [r for r in rows if r[1] == "run"]
        cfg = None
        if to_run:
            try:
                cfg = vconfig.load(self.app_dir, platform)
            except vconfig.VerifyNotConfigured:
                if platform in self.named_platforms:
                    _err(f"verify run: [{platform}] cannot start — test.verify.{platform} is not configured")
                    return PlatformSummary(platform, EXIT_CANNOT_START, "cannot_start")
                self.say(f"[{platform}] not configured — test.verify.{platform} is missing (unmeasured)")
                return PlatformSummary(platform, EXIT_UNMEASURED, "unmeasured",
                                       note=f"test.verify.{platform} is missing")
            except vconfig.VerifyConfigError as e:
                _err(f"verify run: [{platform}] cannot start — {e.args[0]}")
                return PlatformSummary(platform, EXIT_CANNOT_START, "cannot_start")

        if cfg is None:
            for screen, kind, reason in rows:
                (cannot if kind == "cannot" else not_applicable)(screen, reason)
        else:
            runner = runners.RUNNERS[platform]
            try:
                with proc.lock(self.base, _tree_lock_name(self.app_dir, platform), self.lock_wait):
                    with runner.session(self.base, cfg, self.run_dir, self.lock_wait):
                        waiting: list[tuple[int, _Waiting]] = []   # (where in out.screens, the pair)
                        try:
                            for screen, kind, reason in rows:
                                if kind == "cannot":
                                    cannot(screen, reason)
                                elif kind == "na":
                                    not_applicable(screen, reason)
                                else:
                                    got = self.run_pair(platform, screen, cfg, runner)
                                    if isinstance(got, _Waiting):
                                        waiting.append((len(out.screens), got))
                                        if len(waiting) >= runners.REPORT_BATCH:
                                            self._report_batch(platform, cfg, runner, waiting, out, settle)
                                    else:
                                        settle(got)
                        except runners.PlatformCannotStart:
                            # the pairs whose tests ran still get their reports and records
                            self._report_batch(platform, cfg, runner, waiting, out, settle)
                            raise
                        # 06 §6.4: after the platform's last screen, however few are waiting
                        self._report_batch(platform, cfg, runner, waiting, out, settle)
            except proc.LockBusy as e:
                the_rest(str(e))
            except runners.PlatformCannotStart as e:
                the_rest(str(e.args[0]))
            except NotImplementedError as e:
                # A platform whose native part this build does not have yet.
                the_rest(f"{platform} is not supported by this build yet ({e})")

        if platform == "ios" and self._launch is not None and self._launch.runs:
            out.shared_ms["launchOnlyMs"] = self._launch.taken_ms   # 06 §6.9
        composed = [s.exit for s in out.screens if s.verdict != "not_applicable"]
        if not composed:
            if not shown and not self.plan.named:
                self.say(f"[{platform}] not applicable")
            else:
                flush()
            out.exit, out.verdict = 0, "not_applicable"
            return out
        out.exit = compose_exit(composed)
        out.verdict = EXIT_VERDICT[out.exit]
        return out

    # -- one pair (06 §4.3) --

    def run_pair(self, platform: str, screen: str, cfg, runner) -> PairSummary | _Waiting:
        """The pair's outcome, or, for an Android pair with coverage, _Waiting: its tests ran and the rest (step 7's
        coverage on) goes on after the batched report (06 §6.4), through _resume."""
        started = time.monotonic()
        w = _Waiting(screen, self._run_pair(platform, screen, cfg, runner), run_timings.Clock(started=started),
                     started)
        return self._step(platform, w)

    def _resume(self, platform: str, w: _Waiting) -> PairSummary:
        # 06 §6.9: the wait for the batched report and the report itself are in no pair's afterMs or durationMs
        w.waited_ms = int((time.monotonic() - w.paused) * 1000)
        w.clock.not_after_ms += w.waited_ms
        return self._step(platform, w)

    def _step(self, platform: str, w: _Waiting) -> PairSummary | _Waiting:
        self._clock = w.clock
        try:
            try:
                w.job, w.execution = w.gen.send(None)
            except StopIteration as stop:
                pair = stop.value
            else:
                w.paused = time.monotonic()
                return w
        except (_CannotStart, runners.PairCannotStart) as e:
            pair = PairSummary(w.screen, EXIT_CANNOT_START, "cannot_start", notes=[str(e.args[0])])
        except NotImplementedError as e:
            pair = PairSummary(w.screen, EXIT_CANNOT_START, "cannot_start",
                               notes=[f"{platform} is not supported by this build yet ({e})"])
        finally:
            self._clock = None
        pair.duration_ms = int((time.monotonic() - w.started) * 1000) - w.waited_ms
        if pair.phases is None and pair.verdict != "not_applicable":
            pair.phases = run_timings.phases(w.clock)
        return pair

    def _report_batch(self, platform: str, cfg, runner, waiting: list, out: PlatformSummary, settle) -> None:
        """06 §6.4 "報告をまとめる": one Gradle for the waiting pairs that have an exec and did not time out (none, no
        Gradle), its time in sharedMs.coverageReportMs (§6.9), then each pair's steps from 7 on, in screen order."""
        if not waiting:
            return
        batch = list(waiting)
        waiting.clear()
        targets = [w for _at, w in batch if not w.execution.timed_out and (Path(w.job.out) / "jacoco.exec").exists()]
        if targets:
            self._reports += 1
            timeout = self.timeout or cfg.timeout_sec
            rep = runner.report(cfg, self.run_dir, [w.job for w in targets], self._reports, timeout)
            _err(f"verify run: [{platform}] coverage report for {len(targets)} screen(s): "
                 f"{rep.duration_ms / 1000:.1f}s")
            out.shared_ms["coverageReportMs"] = (out.shared_ms.get("coverageReportMs") or 0) + rep.duration_ms
            for w in targets:
                if rep.timed_out:
                    w.execution.coverage_reason = f"the coverage report run timed out after {timeout}s"
                elif rep.exit != 0 and not (Path(w.job.out) / "jacoco.xml").exists():
                    w.execution.coverage_reason = (f"the coverage report run failed (exit {rep.exit})"
                                                   + (f": {rep.line}" if rep.line else ""))
        for i, (at, w) in enumerate(batch):
            settle(self._resume(platform, w), at + i)

    def _run_pair(self, platform: str, screen: str, cfg, runner) -> PairSummary:
        from ..branch_tests import generate_branch_tests
        from ..branch_spec import (
            BranchTestGenerationError,
            SpecTextsError,
            _load_spec,
            resolve_spec_path,
        )
        plan = self.plan
        app = self.app_dir
        package = cfg.raw.get("package") if platform == "android" else None
        module = cfg.raw.get("module") if platform == "ios" else None
        notes: list[str] = []
        bound = None
        report = None
        expected = []
        spec = None
        spec_file = None
        if screen in plan.declaring:
            from .expected import bind_screen
            try:
                bound = bind_screen(screen, app, None, self.mocks_dir, platform, package=package, module=module,
                                    config_platforms=plan.project_platforms, app_rules=self.app_rules,
                                    condition_controls=cfg.condition_controls)
            except (BranchTestGenerationError, SpecTextsError) as e:
                raise _CannotStart(str(e)) from None
            if not bound.applicable:
                return PairSummary(screen, 0, "not_applicable", notes=[f"the screen is not declared for {platform}"])
            spec, spec_file = bound.spec, bound.spec_file
            try:
                report = generate_branch_tests(
                    screen, app, out_dir=cfg.generated_dir, harness_dir=cfg.harness_dir,
                    mocks_dir=self.mocks_dir, platform=platform, package=package, module=module, check=True,
                    config_platforms=plan.project_platforms, app_rules=self.app_rules,
                    condition_controls=cfg.condition_controls)
            except (BranchTestGenerationError, SpecTextsError) as e:
                raise _CannotStart(str(e)) from None
            if report.drifted or report.absent:
                paths = [os.path.relpath(p, app) for p in sorted(report.drifted, key=str)] + \
                        [os.path.relpath(p, app) for p in sorted(report.absent, key=str)]
                raise _CannotStart(
                    f"generated tests are not current ({len(report.drifted)} drifted, {len(report.absent)} "
                    f"absent: {', '.join(paths[:3])}) — run jsonui-test generate branch-tests {screen} "
                    f"--platform {platform}; if the files live elsewhere, set test.verify.{platform}"
                    f".generatedDir / harnessDir / package / module")
            if report.harness_absent:
                raise _CannotStart(f"the harness {_rel(report.harness_file, app)} is missing")
            if report.conditions_hook_absent:
                raise _CannotStart(
                    f"the harness-conditions hook {_rel(report.conditions_hook_file, app)} is missing")
            expected = expected_tests(bound, platform, package) if report.platform_applicable else []
        elif screen != "_app":
            try:
                spec_file = resolve_spec_path(screen, app, None)
                spec = _load_spec(spec_file)
            except (BranchTestGenerationError, SpecTextsError, OSError, ValueError) as e:
                raise _CannotStart(str(e)) from None
        units = expected_units(plan.report, screen, platform, plan.project_platforms)
        if not expected and not units:
            return PairSummary(screen, 0, "not_applicable", notes=[f"no test on {platform}"])
        control = sum(1 for t in expected if t.control)
        if control:
            notes.append(f"control copies not recorded: {control}")

        out_dir = self.run_dir / platform / screen
        proc.make_dirs(self.run_dir / platform, out_dir)
        vm_candidates = viewmodel_candidates(spec or {}, list(cfg.source_roots), platform) \
            if screen != "_app" else []
        job = runners.PairJob(
            app_dir=app, repo_root=self.store.repo_root, base=self.base, run_dir=self.run_dir, out=out_dir,
            screen=screen, platform=platform, cfg=cfg, package=package, report=report, expected=expected,
            units=units, coverage=self.coverage, timeout_sec=self.timeout or cfg.timeout_sec,
            viewmodel_candidates=vm_candidates, notes=notes)
        reason = runner.prepare(job)
        if reason:
            raise _CannotStart(reason)

        # 5. inputs known before the run, and the source roots' stat
        ictx = InputContext(
            app_dir=app, screen=screen, platform=platform, spec_directory=plan.spec_directory,
            spec_file=spec_file, harness_dir=cfg.harness_dir, package=package, report=report,
            routes=list(bound.routes) if bound is not None else [], app_rules=self.app_rules, units=units,
            mocks=self.mocks if bound is not None else [], declaring=plan.declaring)
        known = known_inputs(ictx)
        before = {os.fspath(p): self.hashes.get(p) for p, _role in known}
        openapi_before = self._openapi(app) if bound is not None else []
        snapshot = stat_snapshot(list(cfg.source_roots))
        impl_spec = spec if screen != "_app" else {"unitContracts": [{"target": t} for t in _app_targets(plan)]}
        stat_files(related_files(impl_spec or {}, cfg, platform), snapshot)

        # 6. run
        runners.clear_common_outputs(out_dir)
        runner.clear_outputs(job)
        clock = self._clock or run_timings.Clock()
        clock.native_begins()
        try:
            execution = runner.execute(job)
        finally:
            clock.native_ends()
        clock.split = run_timings.split_native(platform, out_dir, execution, job, since=clock.native_wall)

        # 7. results
        tests, missing_keys = _tests(execution.results or [], expected, screen, platform, package, report, notes)
        unit_rows, unit_missing = _units(execution, units, platform, app, plan.spec_directory)
        failed = sum(1 for t in tests if t["status"] == "failed") + \
            sum(1 for u in unit_rows if u["status"] == "failed")
        missing = len(missing_keys) + sum(1 for u in unit_rows if u["status"] == "missing")
        skipped_count = sum(1 for t in tests if t["status"] == "skipped") + \
            sum(1 for u in unit_rows if u["status"] == "skipped")
        skipped = skipped_count > 0
        no_result = not execution.results
        if self.coverage and isinstance(runner, runners.AndroidRunner):
            # 06 §6.4: the coverage reading (step 7 on) waits for the batched report of this screen's exec
            yield job, execution

        cov_ctx = CoverageContext(self.store.repo_root, cfg.source_roots, vm_candidates, bool(
            [t for t in expected if not t.control]))
        if not self.coverage:
            cov = unmeasured("coverage was not requested (--no-coverage)")
        elif execution.coverage_unavailable:
            cov = unmeasured(execution.coverage_unavailable)
        elif execution.timed_out:
            cov = unmeasured(f"the test command timed out after {job.timeout_sec}s")
        elif no_result:
            cov = unmeasured(_no_result_reason(platform, screen, execution, out_dir))
        elif execution.coverage_reason:
            cov = unmeasured(execution.coverage_reason)
        else:
            cov = check_viewmodel(run_coverage.read_coverage(runner, job, execution, cov_ctx), cov_ctx)
        all_passed = (not failed and not missing and not skipped and not no_result)
        if cov.measured and all_passed:
            unexecuted_reason = None
        elif not cov.measured:
            unexecuted_reason = cov.reason
        else:
            unexecuted_reason = (f"not every test passed ({failed} failed, {skipped_count} skipped, "
                                 f"{missing} missing)")

        # 8. implementation files, hashes after the run
        impl = implementation_files(cov, cfg, impl_spec or {}, platform)
        entries = known + [(p, "implementation") for p in impl]
        after = {os.fspath(p): self.hashes.get(p) for p, _role in entries}
        changed = changed_during_run(before, snapshot, after, repo_root=self.store.repo_root)

        # 9. scope, extents, unexecuted, responses
        real = []
        by_real = {os.path.realpath(fc.abs_path): fc for fc in cov.files.values()}
        for p in impl:
            try:
                rp = record.record_path(p, self.store.repo_root)
            except ValueError as e:
                raise _CannotStart(f"cannot record {p} as an input: {e}") from None
            fc = by_real.get(os.path.realpath(p)) if cov.measured else None
            real.append({"path": rp, "executedLines": (fc.executed_lines if fc else 0) if cov.measured else None})
        real.sort(key=lambda r: r["path"].encode("utf-8"))
        mocked = [{"op": r.op, "method": r.method, "path": r.path, "scenarios": list(r.scenarios)}
                  for r in (bound.routes if bound is not None else [])]
        extents_rec: list = []
        branches: list = []
        launch: set[str] = set()
        if unexecuted_reason is None:
            narrowing = None
            if isinstance(runner, runners.IosRunner):
                # 06 §11.6: the launch-only run, taken when a class not in the spec first needs it
                if self._launch is None:
                    self._launch = ios_launch.LaunchCoverage(self.run_dir)
                narrowing = ios_launch.Narrowing(cov, self._launch, runner, job, cov_ctx, notes)
            launch_before = self._launch.taken_ms if self._launch is not None else 0
            extents_rec, branches = self._extents(job, runner, cov, spec, impl, notes, narrowing)
            if narrowing is not None:
                launch = narrowing.launch_files
            if self._launch is not None:
                # 06 §6.9: the launch-only run is the platform's (sharedMs), in no pair's afterMs
                clock.not_after_ms += self._launch.taken_ms - launch_before
        if launch:
            real = [r for r in real if r["path"] not in launch]
            entries = [(p, "launch" if role == "implementation" and record.record_path(p, self.store.repo_root)
                        in launch else role) for p, role in entries]
        responses = self._responses(app, screen, platform, bound, openapi_before, notes)
        for entry in responses["openapi"]:
            now = self.hashes.get(Path(self.store.repo_root) / entry["path"])
            if now != entry["sha256"] and entry["path"] not in changed:
                changed.append(entry["path"])

        pair = PairSummary(screen, 0, "pass")
        pair.tests = {"expected": len(expected_keys(expected)),
                      "passed": sum(1 for t in tests if t["status"] == "passed"),
                      "failed": sum(1 for t in tests if t["status"] == "failed"),
                      "skipped": sum(1 for t in tests if t["status"] == "skipped"),
                      "missing": len(missing_keys)}
        pair.unit = {"expected": len(units),
                     "passed": sum(1 for u in unit_rows if u["status"] == "passed"),
                     "failed": sum(1 for u in unit_rows if u["status"] == "failed"),
                     "skipped": sum(1 for u in unit_rows if u["status"] == "skipped"),
                     "missing": sum(1 for u in unit_rows if u["status"] == "missing")}
        pair.unexecuted = {"measured": unexecuted_reason is None,
                           "count": sum(1 for b in branches if b["suppressed"] is None),
                           "suppressed": sum(1 for b in branches if b["suppressed"] is not None),
                           "reason": unexecuted_reason}
        pair.unit_missing = unit_missing
        pair.scope_measured = cov.measured
        pair.responses_measured = responses["measured"]
        pair.details = _detail_lines(tests, missing_keys, unit_rows, expected)

        verdict = "pass"
        if failed or missing or no_result or execution.timed_out:
            verdict = "failed"
        elif skipped or not cov.measured or unexecuted_reason is not None or \
                (bound is not None and not responses["measured"]):
            verdict = "unmeasured"
        if changed:
            # No record; unmeasured whatever the tests said (06 §9.4 step 4, §14.3).
            for path in changed:
                _err(f"verify: inputs changed during the run: {path}")
            notes.append(f"inputs changed during the run: {', '.join(changed)}")
            pair.notes = notes
            pair.verdict, pair.exit = "unmeasured", EXIT_UNMEASURED
            return pair

        for p, _role in entries:
            try:
                record.record_path(p, self.store.repo_root)
            except ValueError as e:
                raise _CannotStart(f"cannot record {os.path.abspath(p)} as an input: {e}") from None
        inputs = record.build_inputs([(os.fspath(p), role) for p, role in entries], self.store.repo_root)
        pair.phases = run_timings.phases(clock)
        doc = {
            "format": record.FORMAT, "version": record.VERSION, "kind": "run",
            "screen": screen, "platform": platform,
            "tool": {"name": "jsonui-test", "version": __version__},
            "run": {"at": execution.at, "durationMs": execution.duration_ms,
                    "command": list(execution.command), "exit": execution.exit, "phases": dict(pair.phases)},
            "inputs": inputs,
            "tests": tests,
            "expected": expected_keys(expected),
            "unit": unit_rows,
            "scope": {"measured": cov.measured, "real": real, "mocked": mocked},
            "extents": extents_rec,
            "unexecuted": {"measured": unexecuted_reason is None, "reason": unexecuted_reason,
                           "branches": branches},
            "responses": responses,
        }
        try:
            path = record.write_record(self.store.dir, doc)
        except record.VerifyRecordError as e:
            raise _CannotStart(f"the record was not written ({e.args[0]})") from None
        pair.record, pair.hash = str(path), inputs["hash"]
        pair.notes = notes
        pair.verdict, pair.exit = verdict, VERDICT_EXIT[verdict]
        return pair

    # -- pieces --

    def _openapi(self, app: Path) -> list[dict]:
        out: dict[str, dict] = {}
        for entry in vconfig.mock_config(app).get("swagger") or []:
            if not isinstance(entry, str) or not entry:
                continue
            p = Path(entry)
            p = (p if p.is_absolute() else app / p).resolve()
            if not p.is_file():
                continue
            try:
                rp = record.record_path(p, self.store.repo_root)
            except ValueError:
                continue
            sha = self.hashes.get(p)
            if sha is not None:
                out[rp] = {"path": rp, "sha256": sha}
        return [out[k] for k in sorted(out, key=lambda s: s.encode("utf-8"))]

    def _responses(self, app, screen, platform, bound, openapi, notes) -> dict:
        none = {"measured": False, "openapi": [], "ops": []}
        if bound is None:
            return none
        from ..contracts_coverage import CannotStart, CoverageTotalsError, run_coverage
        from ..contracts_coverage import to_json as coverage_json
        try:
            report = run_coverage(app, platforms=[platform], screen=screen)
        except (CannotStart, CoverageTotalsError) as e:
            notes.append(f"responses: {e}")
            return none
        doc = coverage_json(report)
        screens = (doc.get("platforms") or [{}])[0].get("screens") or []
        s = next((x for x in screens if x.get("spec") == screen), None)
        if s is None or s.get("not_evaluated_reason"):
            return none
        ops: dict[tuple, dict] = {}
        for item in s.get("statuses") or []:
            key = (item["method"], item["op"])
            op = ops.setdefault(key, {"op": item["op"], "method": item["route_method"], "path": item["route_path"],
                                      "viewModelMethod": item["method"], "statuses": []})
            if item["status"] is None:
                notes.append(f"responses: {item['op']} is unmeasured ({item['reason']})")
                continue
            op["statuses"].append({"status": item["status"], "state": item["state"], "by": item["by"],
                                   "reason": item["reason"], "branch": item["branch"]})
        for op in ops.values():
            op["statuses"].sort(key=lambda x: x["status"].encode("utf-8"))
        return {"measured": True, "openapi": openapi, "ops": list(ops.values())}

    def _extents(self, job, runner, cov: CoverageResult, spec, impl, notes, narrowing=None) -> tuple[list, list]:
        plan = self.plan
        language = LANGUAGE_OF[job.platform]
        if job.screen == "_app":
            targets = _app_targets(plan)
        else:
            targets = list(dict.fromkeys(
                u.get("target") for u in (spec or {}).get("unitContracts") or []
                if isinstance(u, dict) and isinstance(u.get("target"), str)))
        ctx = ExtentInputs(
            screen=job.screen, platform=job.platform, language=language, repo_root=self.store.repo_root,
            spec=spec if job.screen != "_app" else None, viewmodel_files=job.viewmodel_candidates,
            implementation_files=impl, coverage_files=[fc.abs_path for fc in cov.files.values()],
            source_roots=job.cfg.source_roots, unit_targets=targets, app_targets=_app_targets(plan),
            method_extents=job.cfg.method_extents.get(job.screen, {}), narrowing=narrowing)
        extents, sources = collect_extents(ctx, notes)
        left_out = narrowing.left_out if narrowing is not None else []
        by_rel = {fc.path: fc for fc in cov.files.values()}
        arms = []
        # a file with a class left out (06 §11.6) is read too, so its arms are counted on the launch's line
        paths = {e.path for e in extents} | {path for _c, path, _s, _e in left_out}
        for rel in sorted(paths, key=lambda s: s.encode("utf-8")):
            fc = by_rel.get(rel)
            if fc is None or rel not in sources:
                continue
            arms.extend(run_coverage.arms(runner, job, cov, fc, rel, sources[rel], [e for e in extents if e.path == rel]))
        extent_rows, branches, more = finish(arms, extents, sources, language, left_out)
        notes.extend(more)
        if narrowing is not None:
            # 06 §11.6, the end: a file whose every class only the launch ran is an input with the role launch
            narrowing.launch_files = ios_launch.launch_only_files(sources, language, left_out,
                                                                  {e.path for e in extents})
        return extent_rows, branches

    def _pair_lines(self, platform: str, pair: PairSummary) -> list[str]:
        t, u, x = pair.tests, pair.unit, pair.unexecuted
        if x["measured"]:
            ux = f"unexecuted {x['count']} (+{x['suppressed']} suppressed)"
        else:
            ux = f"unexecuted unmeasured ({x['reason']})"
        head = f"[{platform}] {pair.screen}"
        lines = [f"{head}: tests {t['passed']}/{t['expected']} passed, {t['failed']} failed, {t['missing']} missing; "
                 f"unit {u['passed']}/{u['expected']} passed, {u['failed']} failed, {u['missing']} missing; {ux}; "
                 f"hash {pair.hash[:7] if pair.hash else '-'}; {pair.verdict}"]
        lines += [f"{head}:   {d}" for d in pair.details]
        for m in pair.unit_missing:
            _err(f"verify run: [{platform}] {pair.screen}: missing unit {m['target']} {m['case']} — {m['reason']}")
        if pair.record:
            lines.append(f"{head}: wrote {Path(pair.record).name}")
        lines += [f"{head}:   note {n}" for n in pair.notes]
        return lines


def _rel(path, app: Path) -> str:
    return os.path.relpath(path, app) if path is not None else "?"


# --- tests and unit (06 §7.2, §7.3) ---

_RANK = {"passed": 0, "skipped": 1, "failed": 2}


def _merge(entries: list[dict]) -> dict:
    first = entries[0]
    status = max((e["status"] for e in entries), key=lambda s: _RANK[s])
    durations = [e["durationMs"] for e in entries if e["durationMs"] is not None]
    failure = next((e["failure"] for e in entries if e["status"] == "failed"), None)
    return {**first, "status": status, "durationMs": sum(durations) if durations else None,
            "failure": failure if status == "failed" else None}


def _tests(results, expected, screen, platform, package, report, notes) -> tuple[list[dict], list[tuple]]:
    """The record's `tests` and the expected keys without a result (06 §7.2)."""
    by_name = {(e.container, e.name): e for e in expected}
    if platform == "web":
        test_file = os.path.realpath(report.test_file) if report is not None and report.test_file else None
        mine = [r for r in results if test_file is not None and r.file == test_file]
    else:
        container = branch_container(screen, platform, package) if report is not None else None
        mine = [r for r in results if container is not None and r.container == container]
    grouped: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for r in mine:
        e = by_name.get((r.container, r.name))
        if e is not None:
            key, control = (e.method, e.branch, e.also), e.control
        else:
            parsed = None
            if platform == "web":
                if r.container.startswith(f"{screen}."):
                    t = record.parse_web_title(r.name)
                    if t is not None:
                        parsed = (r.container[len(screen) + 1:], t[0], t[1], t[2])
            else:
                parsed = record.parse_test_name(platform, r.name)
            if parsed is None:
                notes.append(f"unrecognised test name: {r.name}")
                continue
            key, control = (parsed[0], parsed[1], parsed[2]), parsed[3]
        if control:
            continue
        entry = {"method": key[0], "branch": key[1], "also": key[2], "name": r.reported, "status": r.status,
                 "durationMs": r.duration_ms,
                 "failure": {"message": r.failure or ""} if r.status == "failed" else None}
        if key not in grouped:
            order.append(key)
        grouped.setdefault(key, []).append(entry)
    tests = [_merge(grouped[k]) for k in order]
    present = set(order)
    missing = [(e.method, e.branch, e.also) for e in expected if not e.control
               and (e.method, e.branch, e.also) not in present]
    return tests, missing


def _units(execution, units: list[ExpectedUnit], platform: str, app: Path, spec_directory: Path):
    """The record's `unit` and the missing cases with their reasons (06 §7.3)."""
    rows: list[dict] = []
    missing: list[dict] = []
    results = execution.results or []
    packages: dict = {}

    def gone(u: ExpectedUnit, reason: str) -> None:
        rows.append({"target": u.target, "case": u.case, "name": None, "status": "missing",
                     "durationMs": None, "failure": None})
        missing.append({"target": u.target, "case": u.case, "reason": reason})

    for u in units:
        if not u.implemented:
            gone(u, u.why_missing or "no test implements this case")
            continue
        reason = (execution.unit_reasons or {}).get((u.target, u.case))
        found = [r for r in results for file, container in u.sites
                 if _unit_matches(platform, r, file, container, u.case, packages)]
        if not found:
            where = ", ".join(_rel(f, app) for f, _c in u.sites)
            gone(u, reason or f"the runner reported no result for this test ({where})")
            continue
        entries = [{"target": u.target, "case": u.case, "name": r.reported, "status": r.status,
                    "durationMs": r.duration_ms,
                    "failure": {"message": r.failure or ""} if r.status == "failed" else None} for r in found]
        rows.append(_merge(entries))
    return rows, missing


def _detail_lines(tests, missing_keys, unit_rows, expected) -> list[str]:
    lines = []
    by_key = {(t["method"], t["branch"], t["also"]): t for t in tests}
    for key in [(e.method, e.branch, e.also) for e in expected if not e.control]:
        t = by_key.get(key)
        if t is None:
            lines.append(f"missing {_row_label(*key)}")
        elif t["status"] == "failed":
            lines.append(f"failed {_row_label(*key)}: {_first_line(t['failure']['message'])}")
    expected_set = {(e.method, e.branch, e.also) for e in expected}
    for t in tests:
        if (t["method"], t["branch"], t["also"]) not in expected_set and t["status"] == "failed":
            lines.append(f"failed {_row_label(t['method'], t['branch'], t['also'])}: "
                         f"{_first_line(t['failure']['message'])}")
    for u in unit_rows:
        if u["status"] == "failed":
            lines.append(f"failed unit {u['target']} {u['case']}: {_first_line(u['failure']['message'])}")
        elif u["status"] == "missing":
            lines.append(f"missing unit {u['target']} {u['case']}")
    return lines
