"""06 §11.6: the iOS launch-only run, and the classes not in the spec that the app's launch alone ran.

No xcodebuild, no simulator: the launch-only run goes through a stand-in run_native and coverage reader, the
regions S (the pair's) and L (the launch's) are written by hand, and every file is under tmp_path.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import coverage, ios_launch, mutate, proc, record, runners
from jsonui_test_cli.verify.coverage import CoverageResult, FileCoverage, Region
from jsonui_test_cli.verify.proc import NativeResult
from jsonui_test_cli.verify.unexecuted import Arm, ExtentInputs, collect_extents, finish

LAUNCH_LINE = "ios: {n} class(es) touched only by the app's launch are left out ({m} branch arm(s))"

VM = "final class RegisterViewModel {\n    func onSubmit() {\n        if a { b() }\n    }\n}\n"
HELPER = ("final class Logger {\n    func log() {\n        if x { y() }\n    }\n}\n"
          "extension Logger {\n    func more() {\n        if z { w() }\n    }\n}\n")
STORE = "final class Store {\n    func put() {\n        if p { q() }\n    }\n}\n"
APP = ("import SwiftUI\n\n@main\nstruct DemoApp: App {\n    var body: some Scene {\n        WindowGroup { Text(\"x\") }\n"
       "    }\n    func open() {\n        if u { v() }\n    }\n}\n")
DELEGATE = "@UIApplicationMain final class AppDelegate: UIResponder {\n    func f() {\n        if d { e() }\n    }\n}\n"
COMMENTED = "// @main\nstruct NotEntry {\n    func g() {\n        if k { l() }\n    }\n}\n"
USE_CASE = "final class SubmitUseCase {\n    func run() {\n        if r { s() }\n    }\n}\n"


class Files:
    """Sources under tmp_path/ios, their record paths and real paths."""

    def __init__(self, tmp_path: Path, **texts: str) -> None:
        self.root = Path(record.canonical_path(tmp_path))
        self.src = self.root / "ios"
        self.src.mkdir(exist_ok=True)
        self.text = {}
        for name, text in texts.items():
            (self.src / f"{name}.swift").write_text(text, encoding="utf-8")
            self.text[name] = text

    def path(self, name):
        return self.src / f"{name}.swift"

    def rel(self, name):
        return f"ios/{name}.swift"

    def real(self, name):
        return record.canonical_path(self.path(name))

    def at(self, name, needle, nth=0):
        """The index of the nth needle in the file."""
        text, i = self.text[name], -1
        for _ in range(nth + 1):
            i = text.index(needle, i + 1)
        return i

    def region(self, name, needle, count, nth=0, length=3):
        start = self.at(name, needle, nth)
        return Region(start, start + length, count, "f", False)


class StandInLaunch:
    """What Narrowing asks of the launch-only run: (counts, reason), and how often it was taken."""

    def __init__(self, counts=None, reason=None):
        self.counts, self.reason, self.calls = counts, reason, 0

    def get(self, runner, job, ctx):
        self.calls += 1
        return self.counts, self.reason


def cov_of(files: Files, regions: dict[str, list[Region]]) -> CoverageResult:
    return CoverageResult(True, None, {files.real(n): FileCoverage(Path(files.real(n)), files.rel(n), 1, rs)
                                       for n, rs in regions.items()})


def launch_of(files: Files, regions: dict[str, list[Region]]) -> dict:
    return {files.real(n): {(r.start, r.end): r.count for r in rs} for n, rs in regions.items()}


def ctx_of(files: Files, names, narrowing, *, screen="register", spec=None, unit_targets=(), vm=True):
    if spec is None and screen != "_app":
        spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
                "dataFlow": {"viewModel": {"methods": [{"name": "onSubmit", "params": []}]}}}
    return ExtentInputs(screen=screen, platform="ios", language="swift", repo_root=str(files.root), spec=spec,
                        viewmodel_files=[files.path("RegisterViewModel")] if vm else [],
                        implementation_files=[files.path(n) for n in names], coverage_files=[],
                        source_roots=(files.src,), unit_targets=list(unit_targets), app_targets=[], method_extents={},
                        narrowing=narrowing)


def narrowing_of(pair: CoverageResult, launch, notes):
    return ios_launch.Narrowing(pair, launch, None, None, None, notes)


def owners(extents):
    """The classes with an extent (the ViewModel's methods are not among them)."""
    return sorted({e.name for e in extents if e.kind == "helper"})


def arm(files: Files, name, needle, count=0, nth=0):
    start = files.at(name, needle, nth)
    return Arm(files.rel(name), start, start + len(needle), "if-then", "arm", count, "if")


# --- 見分け方 ---

def test_a_class_the_launch_alone_ran_gets_no_extent_and_its_arms_are_on_their_own_line(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Logger=HELPER, Store=STORE)
    same = {"Logger": [f.region("Logger", "log", 2), f.region("Logger", "more", 1)],
            "Store": [f.region("Store", "put", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, same), StandInLaunch(launch_of(f, same)), notes)
    extents, sources = collect_extents(ctx_of(f, ["RegisterViewModel", "Logger", "Store"], n), notes)
    assert "Logger" not in owners(extents) and "Store" not in owners(extents)
    assert "onSubmit" in {e.name for e in extents}
    arms = [arm(f, "Logger", "if x"), arm(f, "Logger", "if z"), arm(f, "Store", "if p"),
            arm(f, "RegisterViewModel", "if a")]
    _rows, branches, more = finish(arms, extents, sources, "swift", n.left_out)
    assert LAUNCH_LINE.format(n=2, m=3) in more
    assert not any(m.startswith("arms outside any extent") for m in more)
    assert [b["path"] for b in branches] == ["ios/RegisterViewModel.swift"]


def test_one_region_run_more_by_the_screen_keeps_the_class_and_every_arm_counts(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Logger=HELPER)
    pair = {"Logger": [f.region("Logger", "log", 3), f.region("Logger", "if x", 1)]}
    launch = {"Logger": [f.region("Logger", "log", 2), f.region("Logger", "if x", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, pair), StandInLaunch(launch_of(f, launch)), notes)
    extents, sources = collect_extents(ctx_of(f, ["RegisterViewModel", "Logger"], n), notes)
    assert owners(extents).count("Logger") == 1 and n.left_out == []
    # an arm the launch also ran (L.count > 0) is counted as §12 counts it
    arms = [arm(f, "Logger", "if x", count=0), arm(f, "Logger", "if z", count=0)]
    _rows, branches, more = finish(arms, extents, sources, "swift", n.left_out)
    assert len(branches) == 2
    assert not any(m.startswith("ios: ") for m in more)


def test_a_region_not_in_the_launch_compares_with_zero(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Logger=HELPER)
    pair = {"Logger": [f.region("Logger", "log", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, pair), StandInLaunch({}), notes)
    extents, _sources = collect_extents(ctx_of(f, ["RegisterViewModel", "Logger"], n), notes)
    assert "Logger" in owners(extents)


def test_a_region_run_more_only_inside_an_extension_keeps_the_class(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Logger=HELPER)
    pair = {"Logger": [f.region("Logger", "log", 1), f.region("Logger", "more", 4)]}
    launch = {"Logger": [f.region("Logger", "log", 1), f.region("Logger", "more", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, pair), StandInLaunch(launch_of(f, launch)), notes)
    extents, _sources = collect_extents(ctx_of(f, ["RegisterViewModel", "Logger"], n), notes)
    assert [e.start_line for e in extents if e.name == "Logger"] == [1, 6]


def test_the_viewmodel_and_the_classes_the_spec_names_are_never_narrowed(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, SubmitUseCase=USE_CASE, Store=STORE, Logger=HELPER)
    nothing: dict = {}
    spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
            "dataFlow": {"viewModel": {"methods": [{"name": "onSubmit", "params": []}]},
                         "useCases": [{"name": "SubmitUseCase"}]}}
    notes: list[str] = []
    launch = StandInLaunch(launch_of(f, nothing))
    n = narrowing_of(cov_of(f, nothing), launch, notes)
    extents, _sources = collect_extents(
        ctx_of(f, ["RegisterViewModel", "SubmitUseCase", "Store", "Logger"], n, spec=spec, unit_targets=["Store"]),
        notes)
    names = {e.name for e in extents}
    assert {"onSubmit", "SubmitUseCase", "Store"} <= names
    assert "Logger" not in names
    assert sorted(c for c, *_x in n.left_out) == ["Logger", "Logger"]


def test_the_apps_entry_type_is_left_out_even_when_the_screen_ran_it_more(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, DemoApp=APP, AppDelegate=DELEGATE, NotEntry=COMMENTED)
    pair = {"DemoApp": [f.region("DemoApp", "body", 2)], "AppDelegate": [f.region("AppDelegate", "func f", 2)],
            "NotEntry": [f.region("NotEntry", "func g", 2)]}
    launch = {"DemoApp": [f.region("DemoApp", "body", 1)], "AppDelegate": [f.region("AppDelegate", "func f", 1)],
              "NotEntry": [f.region("NotEntry", "func g", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, pair), StandInLaunch(launch_of(f, launch)), notes)
    extents, sources = collect_extents(ctx_of(f, ["RegisterViewModel", "DemoApp", "AppDelegate", "NotEntry"], n),
                                       notes)
    # "@main" inside a comment is masked: NotEntry is judged by its counts (2 > 1, so it stays)
    assert owners(extents) == ["NotEntry"]
    assert sorted({c for c, *_x in n.left_out}) == ["AppDelegate", "DemoApp"]
    arms = [arm(f, "DemoApp", "if u"), arm(f, "AppDelegate", "if d")]
    _rows, _branches, more = finish(arms, extents, sources, "swift", n.left_out)
    assert LAUNCH_LINE.format(n=2, m=2) in more


def test_an_entry_type_the_spec_names_stays(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, DemoApp=APP)
    notes: list[str] = []
    n = narrowing_of(cov_of(f, {}), StandInLaunch({}), notes)
    extents, _sources = collect_extents(ctx_of(f, ["RegisterViewModel", "DemoApp"], n, unit_targets=["DemoApp"]),
                                        notes)
    assert "DemoApp" in owners(extents) and n.left_out == []


def test_without_the_launch_only_run_no_class_is_narrowed_and_the_note_says_why(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, DemoApp=APP, Logger=HELPER)
    notes: list[str] = []
    n = narrowing_of(cov_of(f, {}), StandInLaunch(None, "xcodebuild wrote no Coverage.profdata"), notes)
    extents, sources = collect_extents(ctx_of(f, ["RegisterViewModel", "DemoApp", "Logger"], n), notes)
    assert owners(extents) == ["DemoApp", "Logger"] and n.left_out == []
    assert notes.count("ios: the launch-only run gave no coverage (xcodebuild wrote no Coverage.profdata); "
                       "classes not in the spec are not narrowed") == 1
    _rows, _branches, more = finish([arm(f, "Logger", "if x")], extents, sources, "swift", n.left_out)
    assert not any(m.startswith("ios: ") for m in more)


def test_a_pair_without_candidates_does_not_take_the_launch_only_run(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, SubmitUseCase=USE_CASE)
    spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
            "dataFlow": {"useCases": [{"name": "SubmitUseCase"}]}}
    launch = StandInLaunch({})
    notes: list[str] = []
    n = narrowing_of(cov_of(f, {}), launch, notes)
    collect_extents(ctx_of(f, ["RegisterViewModel", "SubmitUseCase"], n, spec=spec), notes)
    assert launch.calls == 0


def test_the_app_record_is_narrowed_the_same_way(tmp_path):
    f = Files(tmp_path, DemoApp=APP, Store=STORE, Logger=HELPER)
    pair = {"Store": [f.region("Store", "put", 2)], "Logger": [f.region("Logger", "log", 1)]}
    launch = {"Store": [f.region("Store", "put", 1)], "Logger": [f.region("Logger", "log", 1)]}
    notes: list[str] = []
    n = narrowing_of(cov_of(f, pair), StandInLaunch(launch_of(f, launch)), notes)
    extents, _sources = collect_extents(ctx_of(f, ["DemoApp", "Store", "Logger"], n, screen="_app", vm=False), notes)
    assert owners(extents) == ["Store"]
    assert sorted({c for c, *_x in n.left_out}) == ["DemoApp", "Logger"]


def test_no_narrowing_leaves_collect_extents_as_it_was(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, DemoApp=APP, Logger=HELPER)
    extents, _sources = collect_extents(ctx_of(f, ["RegisterViewModel", "DemoApp", "Logger"], None), [])
    assert owners(extents) == ["DemoApp", "Logger"]
    _rows, _branches, more = finish([], extents, _sources, "swift")
    assert more == []


# --- the run itself (§11.6 steps 1-6) ---

class World:
    def __init__(self, tmp_path, monkeypatch, *, profile=True, timed_out=False, cannot=False):
        self.tmp = tmp_path
        self.derived = tmp_path / "base" / "0123456789abcdef" / "_ios-derived" / "fedcba9876543210"
        for rel in ("Build/ProfileData/X/Coverage.profdata", "Logs/Test/A.xcresult/Info.plist",
                    "Build/Products/Debug-iphonesimulator/App.app/App"):
            (self.derived / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.derived / rel).write_text("old")
        self.argvs: list[list[str]] = []
        self.seen_before_run: list[bool] = []
        self.profile, self.timed_out, self.cannot = profile, timed_out, cannot
        self.real = record.canonical_path(tmp_path)
        monkeypatch.setattr(runners, "_run_native", self.run_native)
        monkeypatch.setattr(runners, "ios_packages_dir", lambda job: tmp_path / "packages")
        monkeypatch.setattr(coverage, "read_ios", self.read_ios)
        self.build_exit = None    # an int: the run's build-for-testing failed with it
        self.runner = SimpleNamespace(derived_data=self.derived, udid="U1", freshened=False, test_argv=self.test_argv)
        self.job = SimpleNamespace(timeout_sec=60, cfg=SimpleNamespace(
            raw={"project": "App.xcodeproj", "scheme": "App", "testTarget": "AppTests"}, cwd=str(tmp_path)))

    def test_argv(self, job, classes, out, coverage):
        """IosRunner.test_argv: the run's build is current (test_verify_ios_derived covers the build itself)."""
        if self.build_exit is not None:
            return None, SimpleNamespace(res=SimpleNamespace(exit=self.build_exit, timed_out=False))
        xr = self.derived / "Build/Products/App_iphonesimulator.xctestrun"
        return runners.ios_argv(job.cfg, "U1", xr, classes, self.derived, out, coverage), None

    def run_native(self, argv, *, cwd, env, timeout_sec, stdout_path, stderr_path):
        if self.cannot:
            raise runners.PlatformCannotStart("cannot start xcodebuild: No such file or directory")
        self.argvs.append(list(argv))
        d = Path(argv[argv.index("-derivedDataPath") + 1])
        assert self.tmp in d.parents
        self.seen_before_run.append((d / "Build/ProfileData").exists() or (d / "Logs/Test").exists())
        if self.profile:
            (d / "Build/ProfileData/X").mkdir(parents=True, exist_ok=True)
            (d / "Build/ProfileData/X/Coverage.profdata").write_text("launch")
        Path(stdout_path).write_text("")
        Path(stderr_path).write_text("")
        return NativeResult(list(argv), 65 if not self.timed_out else 124, 5, self.timed_out, Path(stdout_path),
                            Path(stderr_path))

    def read_ios(self, derived, out, ctx):
        if not (Path(derived) / "Build/ProfileData/X/Coverage.profdata").exists():
            return coverage.unmeasured("xcodebuild wrote no Coverage.profdata")
        fc = FileCoverage(Path(self.real) / "A.swift", "A.swift", 1, [Region(0, 3, 1, "f", True)])
        return CoverageResult(True, None, {str(Path(self.real) / "A.swift"): fc})


def test_the_launch_only_argv_is_the_pairs_with_its_own_bundle_coverage_and_a_test_that_matches_nothing(
        tmp_path, monkeypatch, capsys):
    w = World(tmp_path, monkeypatch)
    launch = ios_launch.LaunchCoverage(tmp_path / "run")
    counts, reason = launch.get(w.runner, w.job, None)
    assert reason is None and counts == {str(Path(w.real) / "A.swift"): {(0, 3): 1}}
    argv = w.argvs[0]
    assert argv[:2] == ["xcodebuild", "test-without-building"]
    assert argv[argv.index("-xctestrun") + 1] == str(w.derived / "Build/Products/App_iphonesimulator.xctestrun")
    assert argv[argv.index("-resultBundlePath") + 1] == str(tmp_path / "run" / "ios" / "_launch" / "result.xcresult")
    assert argv[argv.index("-enableCodeCoverage") + 1] == "YES"
    assert [a for a in argv if a.startswith("-only-testing:")] == ["-only-testing:AppTests/JsonUIVerifyLaunchOnly"]
    assert argv[argv.index("-derivedDataPath") + 1] == str(w.derived)
    # §11.6 step 2: what §6.8 clears was gone before the run; the build products stay
    assert w.seen_before_run == [False]
    assert (w.derived / "Build/Products/Debug-iphonesimulator/App.app/App").exists()
    # the exit code (65 here) is not read; step 6: one line on stderr
    assert "verify run: [ios] launch-only run: " in capsys.readouterr().err


def test_a_second_pair_reuses_it_and_a_fresh_build_takes_it_again(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    launch = ios_launch.LaunchCoverage(tmp_path / "run")
    launch.get(w.runner, w.job, None)
    launch.get(w.runner, w.job, None)
    assert len(w.argvs) == 1
    w.runner.freshened = True          # §6.8 rule 2 started the DerivedData fresh during a later pair
    launch.get(w.runner, w.job, None)
    launch.get(w.runner, w.job, None)
    assert len(w.argvs) == 2


@pytest.mark.parametrize("kind,reason", [
    ("profile", "xcodebuild wrote no Coverage.profdata"),
    ("timed_out", "the launch-only run timed out after 60s"),
    ("cannot", "cannot start xcodebuild: No such file or directory"),
])
def test_a_launch_only_run_that_gives_no_coverage_says_why(tmp_path, monkeypatch, kind, reason):
    w = World(tmp_path, monkeypatch, profile=kind != "profile", timed_out=kind == "timed_out", cannot=kind == "cannot")
    counts, got = ios_launch.LaunchCoverage(tmp_path / "run").get(w.runner, w.job, None)
    assert counts is None and got == reason


def test_the_launch_module_is_no_verdict_module():
    """07 §12.2: mutate's verdict modules do not reach it, so adding it changes no verdict version."""
    assert "verify/ios_launch.py" not in mutate.verdict_modules()
    assert "verify/ios_launch.py" not in mutate.VERDICT_EXCLUDED


def test_run_reads_the_files_of_the_classes_left_out_and_keeps_the_implementation_list(tmp_path, monkeypatch):
    """_Session._extents: the arms of a file whose only class was left out are on the launch's line, and the
    implementation files (inputs, scope.real) it is given stay as they were."""
    from jsonui_test_cli.verify import run as vrun
    f = Files(tmp_path, RegisterViewModel=VM, Logger=HELPER)
    same = {"Logger": [f.region("Logger", "log", 1)]}
    pair = cov_of(f, {"RegisterViewModel": [], **same})
    notes: list[str] = []
    n = narrowing_of(pair, StandInLaunch(launch_of(f, same)), notes)
    impl = [f.path("RegisterViewModel"), f.path("Logger")]
    before = list(impl)
    session = vrun._Session.__new__(vrun._Session)
    session.plan = SimpleNamespace(app_specs=[], pairs={})
    session.store = SimpleNamespace(repo_root=str(f.root))
    monkeypatch.setattr(vrun, "_app_targets", lambda plan: [])
    seen: list[str] = []

    def arms(runner, job, cov, fc, rel, source, extents):
        seen.append(rel)
        return [arm(f, "Logger", "if x")] if rel == "ios/Logger.swift" else [arm(f, "RegisterViewModel", "if a")]

    monkeypatch.setattr(vrun.run_coverage, "arms", arms)
    spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
            "dataFlow": {"viewModel": {"methods": [{"name": "onSubmit", "params": []}]}}}
    job = SimpleNamespace(screen="register", platform="ios", viewmodel_candidates=[f.path("RegisterViewModel")],
                          cfg=SimpleNamespace(source_roots=(f.src,), method_extents={}))
    _rows, branches = session._extents(job, None, pair, spec, impl, notes, n)
    assert impl == before
    assert seen == ["ios/Logger.swift", "ios/RegisterViewModel.swift"]
    assert LAUNCH_LINE.format(n=1, m=1) in notes
    assert [b["path"] for b in branches] == ["ios/RegisterViewModel.swift"]


def test_a_failed_build_for_testing_is_the_launch_only_runs_reason(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.build_exit = 65
    counts, reason = ios_launch.LaunchCoverage(tmp_path / "run").get(w.runner, w.job, None)
    assert counts is None and reason == "the launch-only run's build-for-testing failed (exit 65)"
    assert w.argvs == []
