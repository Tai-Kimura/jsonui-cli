"""The iOS engine of verify mutate (07 §7.5).

The switched sources are built once (`build-for-testing`) in the throwaway copy with a DerivedData of the work
directory; each run is `test-without-building` on a simulator this engine created for itself and deletes at the end.
The user's simulators are never used or booted, the network is never reached (the Swift packages come from the
folder `verify run` filled), and every process goes through proc.run_native / proc.capture.

The same hand-over as engine_android: workdir's Workdir / clone_tree / CopyMap / check_inputs, render(job, dropped),
recover(errors, attempt, dropped). `swiftc_version` (`xcrun swiftc --version`) is read before the first render, for
the switch's `nonisolated` (07 §6.4).
"""
from __future__ import annotations

import json
import math
import os
import plistlib
import re
import shutil
import sys
from pathlib import Path

from . import mutant_switch as ms
from .engine_android import _under, checked_target, config_path, real_existing, tail, worst_hit
from .mutate_types import CompileError, Job, JobFailed, RunResult, TestRef, Verdict

BUILD_TIMEOUT_S = 2700
BASELINE_ALLOWANCE_S = 120
TIMEOUT_MARK = "Test exceeded execution time allowance"
#: what simctl create must print to be recorded as a UDID (simctl also takes "all" and "booted" there, 07 §7.2.2)
UDID_FORM = re.compile(r"^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$")
SWIFT_ERROR = re.compile(r"^(?P<path>/.+?\.swift):(?P<line>\d+):(?P<col>\d+): error: (?P<msg>.*)$", re.M)


def build_argv(raw: dict, project: Path | None, workspace: Path | None, udid: str, derived_data: Path,
               packages: Path) -> list[str]:
    """xcodebuild build-for-testing … (07 §7.5.1 step 3). project / workspace: the config's, already mapped into the
    copy (engine_android.config_path)."""
    argv = ["xcodebuild", "build-for-testing"]
    if project is not None:
        argv += ["-project", str(project)]
    elif workspace is not None:
        argv += ["-workspace", str(workspace)]
    argv += ["-scheme", raw["scheme"], "-destination", f"platform=iOS Simulator,id={udid}",
             "-derivedDataPath", str(derived_data), f"-only-testing:{raw['testTarget']}",
             "COMPILER_INDEX_STORE_ENABLE=NO", "-clonedSourcePackagesDirPath", str(packages),
             *list(raw.get("xcodebuildArgs") or [])]
    return argv


def test_argv(xctestrun: Path, udid: str, allowance: int, bundle: Path, only: list[str],
              derived_data: Path) -> list[str]:
    """xcodebuild test-without-building … (07 §7.5.2 step 2). derived_data: the build's, inside the work folder —
    without -derivedDataPath xcodebuild writes its logs to the default DerivedData, in a folder named after the
    copy's project path, which changes with every run and is never removed. -collect-test-diagnostics never: no
    sysdiagnose on a failure or a timeout; mutate reads only the result and its messages."""
    return ["xcodebuild", "test-without-building", "-xctestrun", str(xctestrun), "-derivedDataPath", str(derived_data),
            "-destination", f"platform=iOS Simulator,id={udid}", "-parallel-testing-enabled", "NO",
            "-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", str(allowance),
            "-maximum-test-execution-time-allowance", str(allowance), "-collect-test-diagnostics", "never",
            "-resultBundlePath", str(bundle),
            *[f"-only-testing:{o}" for o in only]]


test_argv.__test__ = False   # not a pytest test


def allowance(durations: list[float]) -> int:
    """<A>: ceil((3 × max b[t] + 70) / 60) × 60 seconds (07 §9.1)."""
    return math.ceil((3 * max(durations or [0.05]) + 70) / 60) * 60


def only_testing(target: str, tests: list[TestRef], baseline: bool, unit_classes: list[str]) -> list[str]:
    out: list[str] = []
    if baseline:
        for c in [t.container for t in tests] + unit_classes:
            v = f"{target}/{c}"
            if c and v not in out:
                out.append(v)
        return out
    for t in tests:
        v = f"{target}/{t.container}/{t.name}"
        if v not in out:
            out.append(v)
    return out


def read_bundle(bundle: Path, capture) -> list | None:
    """The result bundle's tests (07 §7.5.2 step 3): Passed and Expected Failure are passed, Failed is failed, any
    other result is none. None when xcresulttool cannot read it (the run is a crash; the xcodebuild log is not read)."""
    from .native_results import xcresult_results
    code, out, _err = capture(["xcrun", "xcresulttool", "get", "test-results", "tests", "--path", str(bundle),
                               "--compact"])
    if code != 0:
        return None
    try:
        rows = xcresult_results(json.loads(out))
    except ValueError:
        return None
    for r in rows:   # runners maps an unknown result to failed ("unrecognised result: …"): here it is no verdict
        if r.status == "failed" and (r.failure or "").startswith("unrecognised result:"):
            r.status, r.failure = "skipped", None
    return rows


def compile_errors(text: str, to_record) -> list[CompileError]:
    """The Swift error lines of a build's output (07 §7.6)."""
    seen, out = set(), []
    for m in SWIFT_ERROR.finditer(text):
        real = os.path.realpath(m.group("path"))
        key = (real, m.group("line"), m.group("col"), m.group("msg"))
        if key in seen:   # xcodebuild repeats each error in its summary
            continue
        seen.add(key)
        out.append(CompileError(to_record(real), int(m.group("line")), int(m.group("col")), m.group("msg"), real))
    return out


def device_source(listed: dict, udid: str) -> tuple[str, str] | None:
    """(deviceTypeIdentifier, runtime key) of the simulator `udid` in `simctl list devices -j`."""
    for runtime, group in (listed.get("devices") or {}).items():
        for d in group or []:
            if isinstance(d, dict) and d.get("udid") == udid:
                return d.get("deviceTypeIdentifier") or "", runtime
    return None


def host_bundle_id(xctestrun: Path) -> str | None:
    """TestHostBundleIdentifier of the .xctestrun (any format version), or None (a Swift package's tests)."""
    try:
        doc = plistlib.loads(Path(xctestrun).read_bytes())
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("TestHostBundleIdentifier"), str):
                return node["TestHostBundleIdentifier"]
            for v in node.values():
                got = walk(v)
                if got:
                    return got
        elif isinstance(node, list):
            for v in node:
                got = walk(v)
                if got:
                    return got
        return None
    return walk(doc)


class IosEngine:
    platform = "ios"

    def __init__(self, app_dir: Path, store, workdir, mcfg, render, out=None, *, recover=None, workdir_mod=None):
        self.app_dir, self.store, self.work, self.mcfg = Path(app_dir), store, workdir, mcfg
        self.render, self.recover = render, recover
        self.out = out if out is not None else sys.stderr
        if workdir_mod is None:
            from . import workdir as workdir_mod   # noqa: F811
        self.wd = workdir_mod
        self.jobs: list[Job] = []
        self.copy_map = None
        self.cwd: Path | None = None
        self.raw: dict = {}
        self.udid: str | None = None
        self.xctestrun: Path | None = None
        self.derived: Path | None = None   # the build's DerivedData, also the runs' (prepare)
        self.swiftc_version = ""
        self.switched: dict[str, str] = {}
        self.marked: set[tuple[str, str]] = set()
        self.unit_classes: dict[str, list[str]] = {}
        self.durations: dict[tuple[str, str], float] = {}   # (class, name) -> seconds, from the first baseline
        self.dropped = None
        self.i = 0
        self.closed = False
        self.creating = False
        self.project: Path | None = None
        self.workspace: Path | None = None

    def _work(self) -> Path:
        return Path(self.work.path)

    def _next(self) -> int:
        self.i += 1
        return self.i

    def _logs(self, i: int) -> tuple[Path, Path]:
        d = self._work() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{i}.out", d / f"{i}.err"

    def _env(self) -> dict[str, str]:
        from . import proc
        return proc.child_env({"GIT_CEILING_DIRECTORIES": str(self._work()), "TMPDIR": str(self._work() / "tmp") + "/"})

    def _capture(self, argv: list[str], timeout_sec: int = 120) -> tuple[int, str, str]:
        from . import proc
        try:
            return proc.capture(argv, timeout_sec=timeout_sec)
        except OSError as e:
            return 127, "", f"cannot start {argv[0]}: {e.strerror or e}"

    def _record(self, real: str) -> str | None:
        cm = self.copy_map
        clone = os.path.realpath(cm.clone)
        if not (real == clone or real.startswith(clone + os.sep)):
            return None
        original = os.path.join(os.path.realpath(cm.src), os.path.relpath(real, clone))
        rec = os.path.relpath(original, os.path.realpath(cm.repo_root)).replace(os.sep, "/")
        return rec if rec in self.switched else None

    def _packages(self) -> Path:
        value = self.raw.get("clonedPackagesDir")
        return Path(os.path.expanduser(value)) if value else Path(self.store.dir) / "_ios-packages"

    # -- 07 §7.5.1 --
    def prepare(self, jobs: list[Job]) -> None:
        from . import proc
        from .native_results import pick_simulator
        self.jobs = list(jobs)
        cfg = self.jobs[0].cfg
        self.raw = cfg.raw
        if shutil.which("xcodebuild") is None or shutil.which("xcrun") is None:
            raise JobFailed(None, "tool-missing", "xcodebuild is not on PATH")
        mc = self.mcfg
        clone_root = Path(os.path.realpath(self.app_dir / (getattr(mc, "clone_root", None) or ".")))
        clone = self._work() / "clone"
        cwd_rel = os.path.relpath(os.path.realpath(cfg.cwd), clone_root)
        if cwd_rel == os.pardir or cwd_rel.startswith(os.pardir + os.sep):   # not a folder named "..x"
            raise JobFailed(None, "unsupported-config",
                            f"test.verify.ios.cwd {cfg.cwd} is outside test.verify.mutate.cloneRoot ({clone_root})"
                            " — widen cloneRoot")
        packages = self._packages()
        if not packages.is_dir() or not any(packages.iterdir()):
            screen = self.jobs[0].screen
            raise JobFailed(None, "build-failed", f"no resolved packages at {packages} — run "
                                                  f"`jsonui-test verify run {screen} --platform ios` first")
        try:
            self.wd.clone_tree(clone_root, clone, list(getattr(mc, "clone_exclude", None) or []))
        except Exception as e:
            raise JobFailed(None, getattr(e, "code", "clone-failed"), str(e)) from e
        self.copy_map = self.wd.CopyMap(clone_root, clone, Path(self.store.repo_root))
        self.cwd = clone / cwd_rel
        if not _under(real_existing(str(self.cwd)), os.path.realpath(clone)):   # a directory on the way links out
            raise JobFailed(None, "unsupported-config", f"{cfg.cwd} resolves outside the copy "
                                                        f"({real_existing(str(self.cwd))}) — it is reached through a link")
        self.project = (config_path(cfg.cwd, self.raw["project"], clone_root, clone, "ios", "project")
                        if self.raw.get("project") else None)
        self.workspace = (config_path(cfg.cwd, self.raw["workspace"], clone_root, clone, "ios", "workspace")
                          if self.raw.get("workspace") and not self.raw.get("project") else None)
        stale = [(job.screen, changed[0]) for job in self.jobs
                 for changed in [self.wd.check_inputs(job.run, self.copy_map)] if changed]
        if stale:   # every pair whose inputs changed, in one failure (the others still run)
            raise JobFailed(stale[0][0], "inputs-changed",
                            "; ".join(f"{sc}: {f} changed after the run record" for sc, f in stale),
                            screens=tuple(sc for sc, _ in stale))
        _code, so, se = self._capture(["xcrun", "swiftc", "--version"])
        self.swiftc_version = so + se
        for d in ("tmp", "reach", "ios/results"):
            (self._work() / d).mkdir(parents=True, exist_ok=True)
        self._mark_tests()
        ms.write_control(self._work(), 0, None)
        self._simulator(pick_simulator)
        derived = self.derived = self._work() / "ios" / "DerivedData"
        attempt = 0
        while True:
            self._write_switched()
            i = self._next()
            o, e = self._logs(i)
            res = proc.run_native(build_argv(self.raw, self.project, self.workspace, self.udid, derived, packages), cwd=self.cwd,
                                  env=self._env(), timeout_sec=BUILD_TIMEOUT_S, stdout_path=o, stderr_path=e)
            if res.exit == 0 and not res.timed_out:
                break
            logs = tail(o, e, limit=10 ** 9)
            errors = compile_errors(logs, self._record)
            if res.timed_out or not errors:
                from .native_results import build_failed_text
                raise JobFailed(None, "build-failed", build_failed_text("ios", res.exit, o, e))
            outside = next((x for x in errors if x.path is None), None)
            if outside is not None:
                raise JobFailed(None, "build-failed", f"the build failed outside the switched sources: "
                                                      f"{outside.real}:{outside.line}: {outside.msg}")
            attempt += 1
            nxt = self.recover(errors, attempt, self.dropped) if self.recover is not None else None
            if nxt is None:
                x = errors[0]
                raise JobFailed(None, "build-failed", f"the switched sources could not be made to build after "
                                                      f"3 passes: {x.path}:{x.line}: {x.msg}")
            self.dropped = nxt
        found = sorted((derived / "Build" / "Products").glob("*.xctestrun"))
        if len(found) != 1:
            raise JobFailed(None, "build-failed",
                            f"expected one .xctestrun in {derived / 'Build' / 'Products'}, found {len(found)}")
        self.xctestrun = found[0]

    def _simulator(self, pick_simulator) -> None:
        """07 §7.5.1 step 2: a simulator of its own, of the same device type and runtime as the configured one."""
        from .native_results import PlatformCannotStart
        code, out, err = self._capture(["xcrun", "simctl", "list", "devices", "-j"])
        try:
            listed = json.loads(out) if code == 0 else {}
        except ValueError:
            listed = {}
        try:
            source_udid, _booted = pick_simulator(self.raw.get("destination") or {}, listed)
        except PlatformCannotStart as e:
            raise JobFailed(None, "tool-missing", str(e)) from None
        kind = device_source(listed, source_udid)
        if kind is None:
            raise JobFailed(None, "tool-missing", f"could not create a simulator: {source_udid} is not listed")
        from . import proc
        held = proc.hold_interrupts()   # from create until the UDID is in lock.json (07 §7.2.2)
        try:
            self.creating = True
            code, out, err = self._capture(["xcrun", "simctl", "create", self.work.simulator_name, kind[0], kind[1]])
            udid = out.strip()
            if code != 0 or not UDID_FORM.fullmatch(udid):   # not a UDID: never recorded; close finds it by name
                raise JobFailed(None, "tool-missing",
                                f"could not create a simulator: {(err.strip().splitlines() or [''])[0]}")
            self.udid = udid
            self.work.add_simulator(udid)
            self.creating = False
        finally:
            proc.release_interrupts(held)
        code, out, err = self._capture(["xcrun", "simctl", "bootstatus", udid, "-b"], timeout_sec=300)
        if code != 0:
            raise JobFailed(None, "tool-missing",
                            f"could not create a simulator: {(err.strip().splitlines() or [''])[0]}")

    def _in_copy(self, rec: str, screen: str | tuple[str, ...]) -> Path:
        """The copy's file of record path rec, checked to stay inside the copy (07 §7.2.3, §7.2.4). A path that
        leaves it fails the pairs it belongs to only (screen, or every screen that rendered it), not every pair."""
        screens = (screen,) if isinstance(screen, str) else tuple(screen)
        try:
            target = self.copy_map.to_copy(rec)
            if target is None:
                raise JobFailed(None, "unsupported-config",
                                f"{rec} is outside test.verify.mutate.cloneRoot ({self.copy_map.src}) — widen cloneRoot")
            return checked_target(Path(target), self.copy_map.clone, rec)
        except JobFailed as e:
            if e.screen is None:
                raise JobFailed(screens[0], e.code, e.text, screens=screens) from None
            raise

    def _write_switched(self) -> None:
        texts: dict[str, str] = {}
        owner: dict[str, list[str]] = {}
        for job in self.jobs:
            for path, text in (self.render(job, self.dropped) or {}).items():
                if path in texts and texts[path] != text:
                    raise JobFailed(None, "build-failed", f"{path} was rendered twice with different text")
                texts[path] = text
                if job.screen not in owner.setdefault(path, []):
                    owner[path].append(job.screen)
        for path, text in texts.items():
            self._in_copy(path, tuple(owner[path])).write_text(text, encoding="utf-8")
        self.switched = texts

    def _mark_tests(self) -> None:
        repo = os.path.realpath(self.store.repo_root)
        done: set[str] = set()
        users: dict[str, list[str]] = {}   # record path -> every pair (screen) that uses the file

        def unit_rec(file: str) -> str:
            return os.path.relpath(os.path.realpath(file), repo).replace(os.sep, "/")

        for job in self.jobs:
            recs = [t.file for t in job.rows] + [unit_rec(f) for u in job.unit_sites if u.implemented for f, _ in u.sites]
            for rec in recs:
                if job.screen not in users.setdefault(rec, []):
                    users[rec].append(job.screen)
        for job in self.jobs:
            for t in job.rows:
                if t.file in done:
                    continue
                target = self._in_copy(t.file, tuple(users[t.file]))
                marked, got = ms.mark_generated_tests(target.read_text(encoding="utf-8"), "swift", t.file)
                target.write_text(marked, encoding="utf-8")
                self.marked |= got
                done.add(t.file)
            classes: list[str] = []
            for u in job.unit_sites:
                if not u.implemented:
                    continue
                for file, container in u.sites:
                    if container is not None and container not in classes:
                        classes.append(container)
                    rec = unit_rec(file)
                    if rec in done:
                        continue
                    target = self._in_copy(rec, tuple(users[rec]))
                    marked, got = ms.mark_unit_tests(target.read_text(encoding="utf-8"), "swift", rec)
                    target.write_text(marked, encoding="utf-8")
                    self.marked |= got
                    done.add(rec)
            self.unit_classes[job.screen] = classes

    def unmarked_refs(self, tests: list[TestRef]) -> frozenset:
        """The tests that got no row mark: their reach is unknown, never empty (07 §6.5's last item)."""
        return frozenset(t for t in tests if (t.container, t.name) not in self.marked)

    # -- 07 §7.5.2 --
    def run(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float) -> RunResult:
        from . import proc
        baseline = reach   # the first baseline is the only run that records its reach (07 §8)
        i = self._next()
        reach_path = self._work() / "reach" / f"{i}.tsv" if reach else None
        if reach_path is not None:
            reach_path.write_text("", encoding="utf-8")   # the Swift switch appends to an existing file
        ms.write_control(self._work(), mutant, reach_path)
        allow = BASELINE_ALLOWANCE_S if baseline else allowance([self.durations.get((t.container, t.name), 0.05)
                                                                   for t in tests])
        bundle = self._work() / "ios" / "results" / f"{i}.xcresult"
        only = only_testing(self.raw["testTarget"], tests, baseline, self.unit_classes.get(job.screen, []))
        o, e = self._logs(i)
        res = proc.run_native(test_argv(self.xctestrun, self.udid, allow, bundle, only, self.derived), cwd=self.cwd,
                              env=self._env(), timeout_sec=math.ceil(timeout_s), stdout_path=o, stderr_path=e)
        if res.timed_out:
            host = host_bundle_id(self.xctestrun)
            if host and self.udid and UDID_FORM.fullmatch(self.udid):   # only this run's own, checked UDID
                self._capture(["xcrun", "simctl", "terminate", self.udid, host])
        out_dir = self._work() / "ios" / "results" / f"{i}"
        out_dir.mkdir(parents=True, exist_ok=True)
        rows = read_bundle(bundle, self._capture) if bundle.exists() else None
        shutil.rmtree(bundle, ignore_errors=True)
        shutil.rmtree(out_dir, ignore_errors=True)
        by_key: dict = {}
        for r in rows or []:
            by_key.setdefault((r.container, r.name), []).append(r)
        verdicts = {}
        for t in tests:
            hits = by_key.get((t.container, t.name), [])
            if not hits:
                verdicts[t] = Verdict("none", 0.0, "")
                continue
            def status_of(r):
                if r.status == "passed":
                    return "passed"
                if r.status == "failed":
                    said = r.messages or (r.failure or "",)   # any of them: an assertion may come first (07 §9.2)
                    return "timeout" if any(m.startswith(TIMEOUT_MARK) for m in said) else "failed"
                return "none"
            r, status = worst_hit(hits, status_of)
            verdicts[t] = Verdict(status, max((r.duration_ms or 0) / 1000, 0.0), (r.failure or "")[:500])
        if baseline:   # every test of the run, unit tests included (07 §8 step 5)
            for r in rows or []:   # several results of one test: the longest
                k = (r.container, r.name)
                self.durations[k] = max(self.durations.get(k, 0.05), (r.duration_ms or 0) / 1000, 0.05)
        process = "timeout" if res.timed_out else ("crash" if rows is None else "ok")
        got_reach = None
        if reach_path is not None:
            got_reach = ms.read_reach(reach_path, list(tests), "ios", self.unmarked_refs(tests))
        from .native_results import native_line_of
        return RunResult(process, verdicts, res.duration_ms / 1000, got_reach, tail(o, e),
                         raw=list(rows or []) if baseline else None, reach_file=reach_path, exit=res.exit,
                         error_line=native_line_of("ios", o, e) if not rows else None)

    # -- 07 §7.5.3 --
    def close(self) -> None:
        """07 §7.5.3. The device is shut down and deleted only through the work directory's one checked function
        (07 §7.2.2: the UDID's form, this run's name, read again from the list at that moment); a create stopped before
        its UDID came back is found there by this run's name. The caller holds the signals around the whole close."""
        if self.closed:
            return
        self.closed = True
        if self.udid or self.creating:
            self.work.delete_simulator(self.udid)
            self.udid = None

