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
from .engine_android import last_error_line, tail
from .mutate_types import CompileError, Job, JobFailed, RunResult, TestRef, Verdict

BUILD_TIMEOUT_S = 2700
BASELINE_ALLOWANCE_S = 120
TIMEOUT_MARK = "Test exceeded execution time allowance"
SWIFT_ERROR = re.compile(r"^(?P<path>/.+?\.swift):(?P<line>\d+):(?P<col>\d+): error: (?P<msg>.*)$", re.M)


def build_argv(raw: dict, clone_cwd: Path, udid: str, derived_data: Path, packages: Path) -> list[str]:
    """xcodebuild build-for-testing … (07 §7.5.1 step 3)."""
    argv = ["xcodebuild", "build-for-testing"]
    if raw.get("project"):
        argv += ["-project", str(clone_cwd / raw["project"])]
    elif raw.get("workspace"):
        argv += ["-workspace", str(clone_cwd / raw["workspace"])]
    argv += ["-scheme", raw["scheme"], "-destination", f"platform=iOS Simulator,id={udid}",
             "-derivedDataPath", str(derived_data), f"-only-testing:{raw['testTarget']}",
             "COMPILER_INDEX_STORE_ENABLE=NO", "-clonedSourcePackagesDirPath", str(packages),
             *list(raw.get("xcodebuildArgs") or [])]
    return argv


def test_argv(xctestrun: Path, udid: str, allowance: int, bundle: Path, only: list[str]) -> list[str]:
    """xcodebuild test-without-building … (07 §7.5.2 step 2)."""
    return ["xcodebuild", "test-without-building", "-xctestrun", str(xctestrun),
            "-destination", f"platform=iOS Simulator,id={udid}", "-parallel-testing-enabled", "NO",
            "-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", str(allowance),
            "-maximum-test-execution-time-allowance", str(allowance), "-resultBundlePath", str(bundle),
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
        self.swiftc_version = ""
        self.switched: dict[str, str] = {}
        self.unmarked: set[tuple[str, str]] = set()
        self.unit_classes: dict[str, list[str]] = {}
        self.durations: dict[TestRef, float] = {}
        self.dropped = None
        self.i = 0
        self.closed = False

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
        from .runners import pick_simulator
        self.jobs = list(jobs)
        cfg = self.jobs[0].cfg
        self.raw = cfg.raw
        if shutil.which("xcodebuild") is None or shutil.which("xcrun") is None:
            raise JobFailed(None, "tool-missing", "xcodebuild is not on PATH")
        mc = self.mcfg
        clone_root = Path(os.path.realpath(self.app_dir / (getattr(mc, "clone_root", None) or ".")))
        clone = self._work() / "clone"
        cwd_rel = os.path.relpath(os.path.realpath(cfg.cwd), clone_root)
        if cwd_rel.startswith(".."):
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
        for job in self.jobs:
            changed = self.wd.check_inputs(job.run, self.copy_map)
            if changed:
                raise JobFailed(job.screen, "inputs-changed", f"{changed[0]} changed after the run record")
        _code, so, se = self._capture(["xcrun", "swiftc", "--version"])
        self.swiftc_version = so + se
        for d in ("tmp", "reach", "ios/results"):
            (self._work() / d).mkdir(parents=True, exist_ok=True)
        self._mark_tests()
        ms.write_control(self._work(), 0, None)
        self._simulator(pick_simulator)
        derived = self._work() / "ios" / "DerivedData"
        attempt = 0
        while True:
            self._write_switched()
            i = self._next()
            o, e = self._logs(i)
            res = proc.run_native(build_argv(self.raw, self.cwd, self.udid, derived, packages), cwd=self.cwd,
                                  env=self._env(), timeout_sec=BUILD_TIMEOUT_S, stdout_path=o, stderr_path=e)
            if res.exit == 0 and not res.timed_out:
                break
            logs = tail(o, e, limit=10 ** 9)
            errors = compile_errors(logs, self._record)
            if res.timed_out or not errors:
                line = next((ln.strip() for ln in reversed(logs.splitlines()) if "error:" in ln), None)
                raise JobFailed(None, "build-failed", f"the build of the copy failed (exit {res.exit}): "
                                                      f"{line or last_error_line(logs)}")
            outside = next((x for x in errors if x.path is None), None)
            if outside is not None:
                raise JobFailed(None, "build-failed", f"the build failed outside the switched sources: "
                                                      f"{outside.real}:{outside.line}: {outside.msg}")
            attempt += 1
            nxt = self.recover(errors, attempt, self.dropped) if self.recover is not None else None
            if nxt is None:
                x = errors[0]
                raise JobFailed(None, "build-failed", f"the switched sources could not be made to build after "
                                                      f"{attempt - 1} passes: {x.path}:{x.line}: {x.msg}")
            self.dropped = nxt
        found = sorted((derived / "Build" / "Products").glob("*.xctestrun"))
        if len(found) != 1:
            raise JobFailed(None, "build-failed",
                            f"expected one .xctestrun in {derived / 'Build' / 'Products'}, found {len(found)}")
        self.xctestrun = found[0]

    def _simulator(self, pick_simulator) -> None:
        """07 §7.5.1 step 2: a simulator of its own, of the same device type and runtime as the configured one."""
        from .runners import PlatformCannotStart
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
        code, out, err = self._capture(["xcrun", "simctl", "create", self.work.simulator_name, kind[0], kind[1]])
        udid = out.strip()
        if code != 0 or not udid:
            raise JobFailed(None, "tool-missing",
                            f"could not create a simulator: {(err.strip().splitlines() or [''])[0]}")
        self.udid = udid
        self.work.add_simulator(udid)
        code, out, err = self._capture(["xcrun", "simctl", "bootstatus", udid, "-b"], timeout_sec=300)
        if code != 0:
            raise JobFailed(None, "tool-missing",
                            f"could not create a simulator: {(err.strip().splitlines() or [''])[0]}")

    def _write_switched(self) -> None:
        texts: dict[str, str] = {}
        for job in self.jobs:
            for path, text in (self.render(job, self.dropped) or {}).items():
                if path in texts and texts[path] != text:
                    raise JobFailed(None, "build-failed", f"{path} was rendered twice with different text")
                texts[path] = text
        for path, text in texts.items():
            target = self.copy_map.to_copy(path)
            if target is None:
                raise JobFailed(None, "unsupported-config",
                                f"{path} is outside test.verify.mutate.cloneRoot ({self.copy_map.src}) — widen cloneRoot")
            Path(target).write_text(text, encoding="utf-8")
        self.switched = texts

    def _mark_tests(self) -> None:
        repo = os.path.realpath(self.store.repo_root)
        done: set[str] = set()
        for job in self.jobs:
            for t in job.rows:
                if t.file in done:
                    continue
                target = self.copy_map.to_copy(t.file)
                if target is None:
                    continue
                marked, names = ms.mark_generated_tests(Path(target).read_text(encoding="utf-8"), "swift")
                Path(target).write_text(marked, encoding="utf-8")
                self.unmarked |= {(t.container, n) for n in names}
                done.add(t.file)
            classes: list[str] = []
            for u in job.unit_sites:
                if not u.implemented:
                    continue
                for file, container in u.sites:
                    if container is not None and container not in classes:
                        classes.append(container)
                    rec = os.path.relpath(os.path.realpath(file), repo).replace(os.sep, "/")
                    if rec in done:
                        continue
                    target = self.copy_map.to_copy(rec)
                    if target is None:
                        continue
                    marked, missed = ms.mark_unit_tests(Path(target).read_text(encoding="utf-8"), "swift")
                    Path(target).write_text(marked, encoding="utf-8")
                    self.unmarked |= set(missed)
                    done.add(rec)
            self.unit_classes[job.screen] = classes

    def unmarked_refs(self, tests: list[TestRef]) -> frozenset:
        return frozenset(t for t in tests if (t.container, t.name) in self.unmarked)

    # -- 07 §7.5.2 --
    def run(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float) -> RunResult:
        from . import proc
        from .runners import read_xcresult
        baseline = reach   # the first baseline is the only run that records its reach (07 §8)
        i = self._next()
        reach_path = self._work() / "reach" / f"{i}.tsv" if reach else None
        if reach_path is not None:
            reach_path.write_text("", encoding="utf-8")   # the Swift switch appends to an existing file
        ms.write_control(self._work(), mutant, reach_path)
        allow = BASELINE_ALLOWANCE_S if baseline else allowance([self.durations.get(t, 0.05) for t in tests])
        bundle = self._work() / "ios" / "results" / f"{i}.xcresult"
        only = only_testing(self.raw["testTarget"], tests, baseline, self.unit_classes.get(job.screen, []))
        o, e = self._logs(i)
        res = proc.run_native(test_argv(self.xctestrun, self.udid, allow, bundle, only), cwd=self.cwd,
                              env=self._env(), timeout_sec=math.ceil(timeout_s), stdout_path=o, stderr_path=e)
        if res.timed_out:
            host = host_bundle_id(self.xctestrun)
            if host:
                self._capture(["xcrun", "simctl", "terminate", self.udid, host])
        out_dir = self._work() / "ios" / "results" / f"{i}"
        out_dir.mkdir(parents=True, exist_ok=True)
        rows = read_xcresult(bundle, o, out_dir) if bundle.exists() else None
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
            r = hits[0]
            message = r.failure or ""
            if r.status == "passed":
                status = "passed"
            elif r.status == "failed":
                status = "timeout" if message.startswith(TIMEOUT_MARK) else "failed"
            else:
                status = "none"
            verdicts[t] = Verdict(status, max((r.duration_ms or 0) / 1000, 0.0), message[:500])
        if baseline:
            for t, v in verdicts.items():
                self.durations[t] = max(v.duration_s, 0.05)
        process = "timeout" if res.timed_out else ("crash" if rows is None else "ok")
        got_reach = None
        if reach_path is not None:
            got_reach = ms.read_reach(reach_path, list(tests), "ios", self.unmarked_refs(tests))
        return RunResult(process, verdicts, res.duration_ms / 1000, got_reach, tail(o, e),
                         raw=list(rows or []) if baseline else None, reach_file=reach_path)

    # -- 07 §7.5.3 --
    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.udid:
            from .runners import _shutdown_uninterrupted
            try:
                _shutdown_uninterrupted(self.udid)
            finally:
                self._capture(["xcrun", "simctl", "delete", self.udid])
                self.udid = None

