"""iOS's coverage readers (06 §8.3, §12.4, §21.5): llvm-cov regions into arms."""
from __future__ import annotations

from jsonui_test_cli.verify import coverage
from jsonui_test_cli.verify.coverage import Region
from jsonui_test_cli.verify.source_scan import to_index
from jsonui_test_cli.verify.unexecuted import _record_tag, ios_arms
from tests.test_verify_unexecuted import SW_PATH, SWIFT
from tests.test_verify_unexecuted import ios_arms as expected_arms

INIT = "$s6Signup17RegisterViewModelC4datavpfi"
BODY = "$s6Signup17RegisterViewModelC8onSubmityyF"
CLOSURE = "$s6Signup17RegisterViewModelC8onSubmityyFyyYaYbScMYccfU_"

#: 06 §21.5: (record, [(line, col, line, col, count), …]), the record's first region first
FUNCTIONS = [
    (INIT, [(4, 16, 4, 30, 3)]),
    (BODY, [(6, 21, 23, 6, 3), (7, 32, 7, 42, 0), (8, 12, 8, 30, 3), (8, 31, 11, 10, 1)]),
    (CLOSURE, [(13, 21, 22, 10, 2), (14, 16, 17, 14, 2), (15, 51, 17, 14, 1), (17, 42, 19, 14, 1), (19, 21, 21, 14, 0)]),
]


def regions(then_count=1):
    out = []
    for name, rows in FUNCTIONS:
        for i, (l1, c1, l2, c2, n) in enumerate(rows):
            if (l1, c1) == (8, 31):
                n = then_count
            out.append(Region(to_index(SWIFT, l1, c1, "utf8-1"), to_index(SWIFT, l2, c2, "utf8-1"), n, name, i == 0))
    return out


def _key(a):
    return (a.start, a.end, a.kind, a.precision, a.count, a.origin)


def test_the_tags_of_the_record_names():
    assert [_record_tag(n) for n in (INIT, BODY, CLOSURE, "$sA1fA_", "$sxfu0_yyfU1_", "$sxfU_yyfu3_")] == [
        "vpfi", "body", "fU", "fA", "fU", "fu"]


def test_the_arms_of_the_acceptance_input():
    assert sorted(map(_key, ios_arms(SW_PATH, SWIFT, regions()))) == sorted(map(_key, expected_arms()))


def test_an_autoclosure_argument_is_no_arm():
    """fatalError("unexpected")'s message is an @autoclosure: llvm-cov gives it a record of its own (…fu_), which
    makes no arm (06 §12.4 after the I2 trial); the arms of the acceptance input stay the same."""
    msg = SWIFT.index('"unexpected"')
    extra = Region(msg, msg + len('"unexpected"'), 0, CLOSURE[:-1] + "SSyXEfu_", True)
    assert sorted(map(_key, ios_arms(SW_PATH, SWIFT, regions() + [extra]))) == sorted(map(_key, expected_arms()))
    s = "func f(a: Bool, b: Bool) -> Bool {\n    return a && b\n}\n"
    rhs = s.index("b\n")
    (arm,) = ios_arms("x.swift", s, [Region(rhs, rhs + 1, 0, "$s1x1fSbyXEfu_", True)])
    assert (arm.kind, arm.count) == ("logical-rhs", 0)


def test_the_implicit_else_follows_the_then_count():
    assert sorted(map(_key, ios_arms(SW_PATH, SWIFT, regions(3)))) == sorted(map(_key, expected_arms(then_count=3)))


def test_the_export_is_read_per_file(tmp_path):
    src = tmp_path / "ios" / "Signup" / "ViewModel"
    src.mkdir(parents=True)
    vm = src / "RegisterViewModel.swift"
    vm.write_text(SWIFT, encoding="utf-8")
    ctx = coverage.CoverageContext(str(tmp_path.resolve()), ((tmp_path / "ios").resolve(),), [vm.resolve()], True)
    data = {"files": [{"filename": str(vm), "summary": {"lines": {"covered": 12}}},
                      {"filename": "/elsewhere/Other.swift", "summary": {"lines": {"covered": 3}}}],
            "functions": [{"name": name, "filenames": [str(vm)],
                           "regions": [[l1, c1, l2, c2, n, 0, 0, 0] for (l1, c1, l2, c2, n) in rows]
                           + ([[8, 12, 8, 30, 1, 0, 0, 0], [5, 1, 5, 2, 9, 0, 0, 2]] if name == BODY else [])}
                          for name, rows in FUNCTIONS]}
    got = coverage.check_viewmodel(coverage.ios_files(data, ctx, to_index), ctx)
    assert got.measured
    (fc,) = got.files.values()
    assert fc.path == SW_PATH and fc.executed_lines == 12
    # kind 2 dropped; the same range twice is one region with the larger count
    cond = next(r for r in fc.raw if r.start == to_index(SWIFT, 8, 12, "utf8-1"))
    assert cond.count == 3 and cond.record_name == BODY and not cond.first_in_record
    assert len(fc.raw) == 10


# --- the runner's parts (06 §6.5, §7.1, §15; §21.9 case 6) ---

import json  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402

from jsonui_test_cli.verify import proc, runners  # noqa: E402


def test_the_argv():
    """06 §6.5: one build-for-testing of the test target, then test-without-building for each pair's classes."""
    cfg = SimpleNamespace(raw={"scheme": "VerifyApp", "testTarget": "VerifyAppTests", "xcodebuildArgs": ["-quiet"]})
    assert runners.ios_build_argv(cfg, "U1", Path("/run/ios/DerivedData"), Path("/run/ios/register"), True) == [
        "xcodebuild", "build-for-testing", "-scheme", "VerifyApp", "-destination", "platform=iOS Simulator,id=U1",
        "-derivedDataPath", "/run/ios/DerivedData", "-resultBundlePath", "/run/ios/register/build.xcresult",
        "-only-testing:VerifyAppTests", "-enableCodeCoverage", "YES", "-quiet"]
    xr = Path("/run/ios/DerivedData/Build/Products/VerifyApp_iphonesimulator.xctestrun")
    assert runners.ios_argv(cfg, "U1", xr, ["VerifyAppTests/RegisterBranchesTest"], Path("/run/ios/DerivedData"),
                            Path("/run/ios/register"), True) == [
        "xcodebuild", "test-without-building", "-xctestrun", str(xr), "-destination", "platform=iOS Simulator,id=U1",
        "-derivedDataPath", "/run/ios/DerivedData", "-resultBundlePath", "/run/ios/register/result.xcresult",
        "-parallel-testing-enabled", "NO", "-enableCodeCoverage", "YES", "-test-timeouts-enabled", "YES",
        "-default-test-execution-time-allowance", "60", "-maximum-test-execution-time-allowance", "120",
        "-collect-test-diagnostics", "never", "-only-testing:VerifyAppTests/RegisterBranchesTest", "-quiet"]
    cfg.raw["project"] = "App.xcodeproj"
    argv = runners.ios_build_argv(cfg, "U1", Path("/d"), Path("/o"), False)
    assert argv[2:4] == ["-project", "App.xcodeproj"] and "-enableCodeCoverage" not in argv
    argv = runners.ios_argv(cfg, "U1", xr, [], Path("/d"), Path("/o"), False)
    assert "-project" not in argv and "-scheme" not in argv and "-enableCodeCoverage" not in argv


def test_the_classes_of_a_pair():
    unit = lambda case, sites: SimpleNamespace(target="T", case=case, implemented=True, sites=sites)  # noqa: E731
    job = SimpleNamespace(cfg=SimpleNamespace(raw={"testTarget": "VerifyAppTests"}),
                          expected=[SimpleNamespace(container="RegisterBranchesTest")],
                          units=[unit("a", (("/x/A.swift", "ApiClientContractTests"),)), unit("b", (("/x/B.swift", None),)),
                                 unit("c", (("/x/A.swift", "ApiClientContractTests"),))])
    assert runners.ios_classes(job) == (["VerifyAppTests/RegisterBranchesTest", "VerifyAppTests/ApiClientContractTests"],
                                        {("T", "b"): "the test is not inside an XCTestCase class"})


def test_the_test_results_tree():
    data = {"testNodes": [{"nodeType": "Test Plan", "name": "P", "children": [{"nodeType": "Unit test bundle", "children": [
        {"nodeType": "Test Suite", "name": "RegisterBranchesTest", "children": [
            {"nodeType": "Test Case", "name": "test_onSubmit_branch_1()", "result": "Failed", "durationInSeconds": 0.0125,
             "children": [{"nodeType": "Repetition", "children": [
                 {"nodeType": "Failure Message", "name": "  XCTAssertEqual failed  "}]},
                 {"nodeType": "Failure Message", "name": "second"}]},
            {"nodeType": "Test Case", "name": "test_onSubmit_branch_2()", "result": "Passed", "duration": "0.5s"},
            {"nodeType": "Test Case", "name": "test_x()", "result": "Expected Failure"},
            {"nodeType": "Test Case", "name": "test_y()", "result": "Skipped"},
            {"nodeType": "Test Case", "name": "test_z()", "result": "Mixed"}]}]}]}]}
    rows = runners.xcresult_results(data)
    assert [(r.container, r.name, r.reported, r.status, r.duration_ms, r.failure) for r in rows] == [
        ("RegisterBranchesTest", "test_onSubmit_branch_1", "test_onSubmit_branch_1()", "failed", 13, "XCTAssertEqual failed"),
        ("RegisterBranchesTest", "test_onSubmit_branch_2", "test_onSubmit_branch_2()", "passed", 500, None),
        ("RegisterBranchesTest", "test_x", "test_x()", "passed", None, None),
        ("RegisterBranchesTest", "test_y", "test_y()", "skipped", None, None),
        ("RegisterBranchesTest", "test_z", "test_z()", "failed", None, "unrecognised result: Mixed")]


def test_the_xcodebuild_log_when_the_bundle_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (1, "", "error: no bundle"))
    log = tmp_path / "stdout.log"
    log.write_text("Test Case '-[VerifyAppTests.RegisterBranchesTest test_onSubmit_branch_1]' passed (0.012 seconds).\n"
                   "Test Case '-[VerifyAppTests.RegisterBranchesTest test_onSubmit_branch_2]' failed (1.5 seconds).\n",
                   encoding="utf-8")
    notes = []
    rows = runners.read_xcresult(tmp_path / "result.xcresult", log, tmp_path, notes=notes)
    assert [(r.container, r.name, r.status, r.duration_ms, r.failure) for r in rows] == [
        ("RegisterBranchesTest", "test_onSubmit_branch_1", "passed", 12, None),
        ("RegisterBranchesTest", "test_onSubmit_branch_2", "failed", 1500, "")]
    assert notes == ["results were read from the xcodebuild log"]
    log.write_text("nothing\n", encoding="utf-8")
    assert runners.read_xcresult(tmp_path / "result.xcresult", log, tmp_path) is None


def _devices(*rows):
    return json.dumps({"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-26-5": [
        {"udid": u, "name": n, "state": s, "isAvailable": True} for u, n, s in rows]}})


def _session(monkeypatch, tmp_path, listed, destination):
    calls = []

    def capture(argv, **kw):
        calls.append(argv)
        if argv[:4] == ["xcrun", "simctl", "list", "devices"]:
            return 0, listed, ""
        return 0, "", ""
    monkeypatch.setattr(proc, "capture", capture)
    monkeypatch.setattr(runners, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.delenv(runners.UDID_ENV, raising=False)
    runner = runners.IosRunner()
    cfg = SimpleNamespace(raw={"destination": destination})
    return runner, cfg, calls


def test_two_simulators_of_one_name_cannot_start(monkeypatch, tmp_path):
    runner, cfg, _calls = _session(monkeypatch, tmp_path, _devices(("A", "fixture", "Shutdown"), ("B", "fixture", "Booted")),
                                   {"name": "fixture"})
    with pytest.raises(runners.PlatformCannotStart, match="2 simulators are named 'fixture'"):
        with runner.session(tmp_path, cfg, tmp_path / "run", 1):
            pass


@pytest.mark.parametrize("state,shut", [("Shutdown", True), ("Booted", False)])
def test_only_a_simulator_this_run_booted_is_shut_down(monkeypatch, tmp_path, state, shut):
    runner, cfg, calls = _session(monkeypatch, tmp_path, _devices(("U1", "fixture", state)), {"name": "fixture"})
    with runner.session(tmp_path, cfg, tmp_path / "run", 1):
        # the kept DerivedData is found from the first pair, not from the run folder (06 §6.8)
        assert runner.udid == "U1" and runner.derived_data is None
    assert ["xcrun", "simctl", "bootstatus", "U1", "-b"] in calls
    assert (["xcrun", "simctl", "shutdown", "U1"] in calls) is shut
    assert (tmp_path / "_locks" / "sim-U1.lock").exists()


def test_the_udid_of_the_environment_wins(monkeypatch, tmp_path):
    runner, cfg, _calls = _session(monkeypatch, tmp_path, _devices(("U1", "fixture", "Booted")), {"name": "other"})
    monkeypatch.setenv(runners.UDID_ENV, "U1")
    with runner.session(tmp_path, cfg, tmp_path / "run", 1):
        assert runner.udid == "U1"
    monkeypatch.setenv(runners.UDID_ENV, "U9")
    with pytest.raises(runners.PlatformCannotStart, match="no available simulator with UDID U9"):
        with runner.session(tmp_path, cfg, tmp_path / "run", 1):
            pass


def test_the_packages_are_kept_in_one_place(tmp_path, monkeypatch):
    """06 §6.5 after the P1 trial: -clonedSourcePackagesDirPath right after -derivedDataPath; the folder is the
    setting's (from cwd), else <base>/<store key>/_ios-packages."""
    cfg = SimpleNamespace(raw={"scheme": "S", "testTarget": "T"}, cwd=tmp_path / "ios")
    argv = runners.ios_build_argv(cfg, "U1", Path("/d"), Path("/o"), False, cloned_packages=Path("/p"))
    i = argv.index("-derivedDataPath")
    assert argv[i:i + 4] == ["-derivedDataPath", "/d", "-clonedSourcePackagesDirPath", "/p"]
    assert "-clonedSourcePackagesDirPath" not in runners.ios_build_argv(cfg, "U1", Path("/d"), Path("/o"), False)
    cfg.raw["clonedPackagesDir"] = "~/Library/Caches/pkgs"
    assert runners.ios_packages_dir(SimpleNamespace(cfg=cfg, app_dir=tmp_path)) == Path.home() / "Library/Caches/pkgs"
    cfg.raw["clonedPackagesDir"] = str(tmp_path / "abs")
    assert runners.ios_packages_dir(SimpleNamespace(cfg=cfg, app_dir=tmp_path)) == tmp_path / "abs"
    del cfg.raw["clonedPackagesDir"]
    from jsonui_test_cli.verify import record
    monkeypatch.setattr(record, "locate_store", lambda app: SimpleNamespace(dir=tmp_path / "base" / "k1"))
    assert runners.ios_packages_dir(SimpleNamespace(cfg=cfg, app_dir=tmp_path)) == tmp_path / "base" / "k1" / "_ios-packages"


# --- the review's N2-N4: nothing left booted, no exception for a missing tool ---

import signal  # noqa: E402


def test_no_xcode_is_cannot_start_before_any_xcrun(monkeypatch, tmp_path):
    runner, cfg, calls = _session(monkeypatch, tmp_path, _devices(("U1", "fixture", "Shutdown")), {"name": "fixture"})
    monkeypatch.setattr(runners, "which", lambda name: None)
    with pytest.raises(runners.PlatformCannotStart, match="xcodebuild is not on PATH"):
        with runner.session(tmp_path, cfg, tmp_path / "run", 1):
            pass
    assert calls == []


def test_a_tool_that_cannot_start_is_cannot_start(monkeypatch, tmp_path):
    runner, cfg, _calls = _session(monkeypatch, tmp_path, "", {"name": "fixture"})
    monkeypatch.setattr(runners, "which", lambda name: "/usr/bin/" + name)

    def broken(argv, **kw):
        raise FileNotFoundError(2, "No such file or directory")
    monkeypatch.setattr(proc, "capture", broken)
    with pytest.raises(runners.PlatformCannotStart, match="cannot start xcrun: No such file or directory"):
        with runner.session(tmp_path, cfg, tmp_path / "run", 1):
            pass


@pytest.mark.parametrize("boot", ["fails", "interrupted"])
def test_a_boot_that_fails_or_is_interrupted_is_shut_down(monkeypatch, tmp_path, boot):
    calls, handlers = [], []

    def capture(argv, **kw):
        calls.append(argv)
        if argv[:4] == ["xcrun", "simctl", "list", "devices"]:
            return 0, _devices(("U1", "fixture", "Shutdown")), ""
        if argv[:3] == ["xcrun", "simctl", "bootstatus"]:
            if boot == "interrupted":
                raise KeyboardInterrupt
            return 1, "", "Unable to boot device\n"
        if argv[:3] == ["xcrun", "simctl", "shutdown"]:
            handlers.append(set(signal.pthread_sigmask(signal.SIG_BLOCK, [])))
        return 0, "", ""
    monkeypatch.setattr(proc, "capture", capture)
    monkeypatch.setattr(runners, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.delenv(runners.UDID_ENV, raising=False)
    runner = runners.IosRunner()
    cfg = SimpleNamespace(raw={"destination": {"name": "fixture"}})
    before = signal.getsignal(signal.SIGINT)
    with pytest.raises(runners.PlatformCannotStart if boot == "fails" else KeyboardInterrupt):
        with runner.session(tmp_path, cfg, tmp_path / "run", 1):
            pass
    assert ["xcrun", "simctl", "shutdown", "U1"] in calls
    # a second Ctrl-C or a closed terminal cannot skip the shutdown: the three signals are held (pending) meanwhile
    assert len(handlers) == 1 and {signal.SIGINT, signal.SIGTERM, signal.SIGHUP} <= handlers[0]
    assert not {signal.SIGINT, signal.SIGTERM, signal.SIGHUP} & set(signal.pthread_sigmask(signal.SIG_BLOCK, []))
    assert signal.getsignal(signal.SIGINT) == before   # and the handler is back afterwards


# --- the fixture files of 06 §19.3 ---

FIX = Path(__file__).parent / "fixtures" / "verify" / "ios"


def test_the_fixture_export(tmp_path):
    assert (FIX / "RegisterViewModel.swift").read_text(encoding="utf-8") == SWIFT
    src = tmp_path / "ios" / "Signup" / "ViewModel"
    src.mkdir(parents=True)
    vm = src / "RegisterViewModel.swift"
    vm.write_text(SWIFT, encoding="utf-8")
    data = json.loads((FIX / "llvm-cov-export.json").read_text(encoding="utf-8").replace("$SOURCE", str(vm)))["data"][0]
    ctx = coverage.CoverageContext(str(tmp_path.resolve()), ((tmp_path / "ios").resolve(),), [vm.resolve()], True)
    (fc,) = coverage.ios_files(data, ctx, to_index).files.values()
    assert fc.executed_lines == 12
    assert sorted(map(_key, ios_arms(SW_PATH, SWIFT, fc.raw))) == sorted(map(_key, expected_arms()))


def test_the_fixture_results(tmp_path, monkeypatch):
    rows = runners.xcresult_results(json.loads((FIX / "xcresult-tests.json").read_text(encoding="utf-8")))
    assert [(r.container, r.reported, r.status, r.duration_ms) for r in rows][-1] == (
        "RegisterBranchesTest", "test_onSubmit_branch_5_also_422()", "passed", 810)
    assert rows[2].failure == 'XCTAssertEqual failed: ("Register") is not equal to ("Login")'
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (1, "", "no bundle"))
    notes = []
    logged = runners.read_xcresult(tmp_path / "none.xcresult", FIX / "xcodebuild.log", tmp_path, notes=notes)
    assert [(r.name, r.status) for r in logged] == [(r.name, r.status) for r in rows]
    assert notes == ["results were read from the xcodebuild log"]
