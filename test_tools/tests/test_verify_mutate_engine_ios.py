"""The iOS engine of verify mutate (07 §7.5), without Xcode.

Pure parts directly; the engine end to end against stand-in `xcodebuild` and `xcrun` put first on PATH (Python
scripts in tmp_path): `simctl` lists one device and creates / boots / shuts down / deletes the engine's own,
`build-for-testing` prints swiftc's `error:` lines for a source marked BROKEN or writes one .xctestrun,
`test-without-building` reads the control file and writes a result bundle that the stand-in `xcresulttool` returns.
The real Xcode run is the chapter's trial I (07 §7.5.4).
"""
from __future__ import annotations

import io
import json
import os
import plistlib
import shutil
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import engine_ios as ei
from jsonui_test_cli.verify.mutate_types import CompileError, Job, JobFailed, TestRef
from tests import _verify_mutate_safety as _safety
from tests.test_verify_mutate_engine_android import FakeWorkdir, fake_workdir_module


def test_the_argv():
    raw = {"project": "App.xcodeproj", "scheme": "App", "testTarget": "AppTests", "xcodebuildArgs": ["-quiet"]}
    argv = ei.build_argv(raw, Path("/c/App.xcodeproj"), None, "U1", Path("/w/ios/DerivedData"), Path("/b/_ios-packages"))
    assert argv == ["xcodebuild", "build-for-testing", "-project", "/c/App.xcodeproj", "-scheme", "App",
                    "-destination", "platform=iOS Simulator,id=U1", "-derivedDataPath", "/w/ios/DerivedData",
                    "-only-testing:AppTests", "COMPILER_INDEX_STORE_ENABLE=NO",
                    "-clonedSourcePackagesDirPath", "/b/_ios-packages", "-quiet"]
    assert "-disableAutomaticPackageResolution" not in argv and "-skipPackageUpdates" not in argv
    assert ei.build_argv({"scheme": "P", "testTarget": "T"}, None, None, "U", Path("/d"), Path("/p"))[2:4] == \
        ["-scheme", "P"]
    t = ei.test_argv(Path("/x.xctestrun"), "U1", 120, Path("/w/1.xcresult"), ["T/C/test_a"], Path("/w/ios/DerivedData"))
    assert t[:6] == ["xcodebuild", "test-without-building", "-xctestrun", "/x.xctestrun", "-derivedDataPath",
                     "/w/ios/DerivedData"]
    assert "-default-test-execution-time-allowance" in t and t[t.index("-maximum-test-execution-time-allowance") + 1] \
        == "120" and t[-1] == "-only-testing:T/C/test_a"
    assert t[t.index("-collect-test-diagnostics") + 1] == "never"   # no sysdiagnose on a failure (07 §7.5.2)
    assert ei.allowance([]) == 120 and ei.allowance([0.5, 2]) == 120 and ei.allowance([20]) == 180


def test_selection_errors_and_the_host():
    a = TestRef(("row", "m", 1, None), "method:m", "f", (), "ABranchesTest", "test_onSubmit_branch_1")
    assert ei.only_testing("T", [a], True, ["UnitTests", "ABranchesTest"]) == ["T/ABranchesTest", "T/UnitTests"]
    assert ei.only_testing("T", [a, a], False, []) == ["T/ABranchesTest/test_onSubmit_branch_1"]
    log = "/c/A.swift:3:5: error: cannot find 'x' in scope\n/c/A.swift:3:5: error: cannot find 'x' in scope\n" \
          "/c/B.swift:1:1: warning: w\n"
    assert ei.compile_errors(log, lambda r: "A.swift") == [CompileError("A.swift", 3, 5, "cannot find 'x' in scope",
                                                                         os.path.realpath("/c/A.swift"))]
    listed = {"devices": {"rt.iOS-26": [{"udid": "U", "deviceTypeIdentifier": "dt.iPhone", "name": "n"}]}}
    assert ei.device_source(listed, "U") == ("dt.iPhone", "rt.iOS-26") and ei.device_source(listed, "V") is None


def test_the_host_bundle_of_an_xctestrun(tmp_path):
    p = tmp_path / "a.xctestrun"
    p.write_bytes(plistlib.dumps({"TestConfigurations": [{"TestTargets": [{"TestHostBundleIdentifier": "x.app"}]}],
                                  "__xctestrun_metadata__": {"FormatVersion": 2}}))
    assert ei.host_bundle_id(p) == "x.app"
    p.write_bytes(plistlib.dumps({"T": {"TestBundlePath": "a"}}))
    assert ei.host_bundle_id(p) is None and ei.host_bundle_id(tmp_path / "none") is None


# --- end to end against stand-ins ---

FAKE_XCRUN = r'''#!PYTHON
import json, os, sys
args = sys.argv[1:]
log = os.environ["FAKE_LOG"]
with open(log, "a") as f:
    f.write("xcrun\t" + "\t".join(args) + "\n")
made = os.path.join(os.path.dirname(log), "made.json")
own = json.load(open(made)) if os.path.exists(made) else []
if args[:3] == ["simctl", "list", "devices"]:
    print(json.dumps({"devices": {"rt.iOS-26": [{"udid": os.environ["FAKE_USER_UDID"], "name": "iPhone 17", "isAvailable": True,
                                                 "state": "Shutdown", "deviceTypeIdentifier": "dt.iPhone-17"}] + own}}))
elif args[:2] == ["simctl", "create"]:
    assert args[2].startswith("jsonui-verify-mutate-"), args
    json.dump(own + [{"udid": os.environ["FAKE_UDID"], "name": args[2], "isAvailable": True, "state": "Shutdown"}], open(made, "w"))
    if os.environ.get("FAKE_CREATE_STOPS"):
        sys.exit(1)   # stopped before it printed the UDID: the device exists all the same
    print(os.environ.get("FAKE_CREATE_PRINTS", os.environ["FAKE_UDID"]))
elif args[:2] == ["simctl", "bootstatus"] or args[:2] in (["simctl", "shutdown"], ["simctl", "delete"],
                                                         ["simctl", "terminate"]):
    assert args[2] == os.environ["FAKE_UDID"], args
    if args[1] == "delete":
        json.dump([d for d in own if d["udid"] != args[2]], open(made, "w"))
elif args[:2] == ["swiftc", "--version"]:
    print("Apple Swift version 6.2 (swiftlang-6.2.0.1)")
elif args[:3] == ["xcresulttool", "get", "test-results"]:
    path = args[args.index("--path") + 1]
    print(open(os.path.join(path, "tests.json")).read())
else:
    sys.exit(2)
'''

FAKE_XCODEBUILD = r'''#!PYTHON
import json, os, plistlib, sys, time
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as f:
    f.write("xcodebuild\t" + "\t".join(args) + "\n")
work = os.environ["GIT_CEILING_DIRECTORIES"]
if args[0] == "build-for-testing":
    assert "-clonedSourcePackagesDirPath" in args
    if os.environ.get("FAKE_BUILD_FAILS"):   # a failure that is no compile error (a missing toolchain part)
        print("Command line invocation:")
        print(os.environ["FAKE_BUILD_FAILS"])
        print("error: a later one")
        print("** BUILD FAILED **")
        sys.exit(65)
    src = os.path.join(os.getcwd(), "Sources", "A.swift")
    if "BROKEN" in open(src).read():
        print(os.path.realpath(src) + ":3:5: error: cannot find 'x' in scope")
        sys.exit(65)
    products = os.path.join(args[args.index("-derivedDataPath") + 1], "Build", "Products")
    os.makedirs(products, exist_ok=True)
    with open(os.path.join(products, "App.xctestrun"), "wb") as f:
        f.write(plistlib.dumps({"TestConfigurations": [{"TestTargets": [{"TestHostBundleIdentifier": "x.host"}]}]}))
    sys.exit(0)
assert args[0] == "test-without-building", args
# as xcodebuild does: the logs go to -derivedDataPath, or without it to the default DerivedData, in a folder named
# after the project of the xctestrun's path
if "-derivedDataPath" in args:
    logs = os.path.join(args[args.index("-derivedDataPath") + 1], "Logs", "Test")
else:
    xctestrun = args[args.index("-xctestrun") + 1]
    logs = os.path.join(os.environ["HOME"], "Library", "Developer", "Xcode", "DerivedData",
                        "App-" + str(abs(hash(xctestrun)) % 10 ** 8), "Logs", "Test")
os.makedirs(logs, exist_ok=True)
open(os.path.join(logs, "run.log"), "a").close()
control = open(os.path.join(work, "switch", "control")).read().split("\n")
k = int(control[0] or 0)
reach = control[1] if len(control) > 1 else ""
if k == 9:
    time.sleep(60)
only = [a[len("-only-testing:"):] for a in args if a.startswith("-only-testing:")]
cases = []
for o in only:
    parts = o.split("/")
    names = [parts[2]] if len(parts) == 3 else ["test_onSubmit_branch_1", "test_onSubmit_branch_2"]
    for n in names:
        if reach:
            with open(reach, "a") as f:
                f.write(parts[1] + "/" + n + "\t-1\n")
        node = {"nodeType": "Test Case", "name": n + "()", "result": "Passed",
                "durationInSeconds": 40 if (k == 0 and n.endswith("_2")) else 0.5}
        if k == 0 and n.endswith("_2"):   # one test reported twice: the longer first, the shorter last
            cases.append({"nodeType": "Test Suite", "name": parts[1], "children": [dict(node)]})
            node["durationInSeconds"] = 0.5
        if k == 15 and n.endswith("_1"):  # one test reported twice: Passed, then Failed
            cases.append({"nodeType": "Test Suite", "name": parts[1], "children": [dict(node)]})
            node.update(result="Failed", children=[{"nodeType": "Failure Message", "name": "second run failed"}])
        if k == 12 and n.endswith("_1"):
            node["result"] = "unknown"
        if k == 2 and n.endswith("_1"):
            node.update(result="Failed", children=[{"nodeType": "Failure Message", "name": "XCTAssertTrue failed"}])
        if k == 3 and n.endswith("_1"):
            node.update(result="Failed", children=[{"nodeType": "Failure Message",
                                                    "name": "Test exceeded execution time allowance of 2 minutes"}])
        if k == 4 and n.endswith("_1"):   # an assertion failed first, then the allowance ran out
            node.update(result="Failed", children=[
                {"nodeType": "Failure Message", "name": "XCTAssertTrue failed"},
                {"nodeType": "Repetition", "name": "First Run", "children": [
                    {"nodeType": "Failure Message", "name": "Test exceeded execution time allowance of 2 minutes"}]}])
        cases.append({"nodeType": "Test Suite", "name": parts[1], "children": [node]})
if k == 7:
    sys.exit(70)   # no result bundle at all
if k == 13:   # a bundle xcresulttool cannot read; the log says the test failed
    os.makedirs(args[args.index("-resultBundlePath") + 1])
    print("Test Case '-[VerifyAppTests.ABranchesTest test_onSubmit_branch_1]' failed (0.100 seconds).")
    sys.exit(65)
if k == 8:
    cases = cases[:1]   # a partial bundle
bundle = args[args.index("-resultBundlePath") + 1]
os.makedirs(bundle)
with open(os.path.join(bundle, "tests.json"), "w") as f:
    json.dump({"testNodes": cases}, f)
'''

SWIFT_BRANCHES = """import XCTest

final class ABranchesTest: XCTestCase {
  @MainActor func test_onSubmit_branch_1() {
    XCTAssertTrue(true)
  }

  @MainActor func test_onSubmit_branch_2() {
    XCTAssertTrue(true)
  }
}
"""
SRC = "ios/Sources/A.swift"


@pytest.fixture
def world(tmp_path, monkeypatch, no_real_kills):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("xcrun", FAKE_XCRUN), ("xcodebuild", FAKE_XCODEBUILD)):
        p = bin_dir / name
        p.write_text(text.replace("#!PYTHON", "#!" + sys.executable), encoding="utf-8")
        p.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    # the engine must reach the stand-ins only: never the real simctl (07 15.4)
    assert shutil.which("xcrun") == str(bin_dir / "xcrun") and shutil.which("xcodebuild") == str(bin_dir / "xcodebuild")
    log = tmp_path / "calls.txt"
    monkeypatch.setenv("FAKE_LOG", str(log))
    udid = str(uuid.uuid4()).upper()   # a real-form UDID, random per test (07 15.4)
    monkeypatch.setenv("FAKE_UDID", udid)
    user_udid = _safety.udid()          # the person's device: never shut down or deleted
    monkeypatch.setenv("FAKE_USER_UDID", user_udid)
    # 07 15.4: the real delete_simulator_guarded runs under the net; its device list is the stand-in simctl's state
    # (read from the stand-in's file, no process), and its deletions are the net's records
    net = no_real_kills
    made = log.parent / "made.json"

    def names():
        listed = {user_udid: "iPhone 17"}
        if made.exists():
            listed.update({d["udid"]: d["name"] for d in json.loads(made.read_text())})
        return {u: n for u, n in listed.items() if u not in net.deleted}
    from jsonui_test_cli.verify import workdir as wd
    monkeypatch.setattr(wd, "_simulator_names", names)
    app = tmp_path / "app"
    (app / "ios" / "Sources").mkdir(parents=True)
    (app / "ios" / "Sources" / "A.swift").write_text("struct A {}\n", encoding="utf-8")
    (app / "ios" / "Tests").mkdir()
    (app / "ios" / "Tests" / "ABranchesTest.swift").write_text(SWIFT_BRANCHES, encoding="utf-8")
    store_dir = tmp_path / "base" / "key"
    (store_dir / "_ios-packages" / "checkouts").mkdir(parents=True)
    work = FakeWorkdir(tmp_path / "work")
    work.path.mkdir()
    work.sims = []
    work.add_simulator = work.sims.append
    cfg = SimpleNamespace(cwd=app / "ios", raw={"scheme": "App", "testTarget": "AppTests",
                                               "destination": {"name": "iPhone 17"}})
    rows = [TestRef(("row", "onSubmit", n, None), "method:onSubmit", "ios/Tests/ABranchesTest.swift", (),
                    "ABranchesTest", f"test_onSubmit_branch_{n}") for n in (1, 2)]
    job = Job("register", "ios", cfg, {}, {"inputs": {"files": []}}, rows=rows)
    store = SimpleNamespace(repo_root=app, key="key", dir=store_dir)
    return SimpleNamespace(app=app, work=work, job=job, rows=rows, store=store, log=log, udid=udid, user=user_udid, net=net)


def engine(w, render, recover=None):
    return ei.IosEngine(w.app, w.store, w.work, SimpleNamespace(clone_root=None, clone_exclude=[]), render,
                        out=io.StringIO(), recover=recover, workdir_mod=fake_workdir_module())


def test_one_build_then_runs_on_its_own_simulator(world):
    w = world
    before = {p: p.read_bytes() for p in w.app.rglob("*") if p.is_file()}
    e = engine(w, lambda job, dropped: {SRC: "struct A { var x = JuiMutant_cedf17.pick(1, 1, 2) }\n"})
    e.prepare([w.job])
    assert e.swiftc_version.startswith("Apple Swift version 6.2") and w.work.sims == [w.udid]
    marked = (w.work.path / "clone" / w.rows[0].file).read_text()
    assert ('UserDefaults.standard.register(defaults: ["JuiMutantRow": "ABranchesTest/test_onSubmit_branch_1"]);'
            ' defer { UserDefaults.standard.register(defaults: ["JuiMutantRow": ""]) };') in marked

    base = e.run(w.job, w.rows, 0, True, 60)
    assert base.process == "ok" and {v.status for v in base.verdicts.values()} == {"passed"}
    assert base.reach[w.rows[1]].entries == {1} and len(base.raw) == 3   # row 2 is reported twice
    calls = w.log.read_text().splitlines()
    assert "-only-testing:AppTests/ABranchesTest" in calls[-2].split("\t")
    assert "120" in calls[-2].split("\t")
    assert not list((w.work.path / "ios" / "results").glob("*.xcresult"))   # read, then removed

    assert e.run(w.job, [w.rows[0]], 2, False, 60).verdicts[w.rows[0]].status == "failed"
    slow = e.run(w.job, [w.rows[0]], 3, False, 60)
    assert slow.verdicts[w.rows[0]].status == "timeout" and slow.process == "ok"
    late = e.run(w.job, [w.rows[0]], 4, False, 60)   # the timeout is any of the messages, not only the first
    assert late.verdicts[w.rows[0]].status == "timeout" and late.verdicts[w.rows[0]].message.startswith("XCTAssertTrue")
    assert "-only-testing:AppTests/ABranchesTest/test_onSubmit_branch_1" in w.log.read_text()
    stopped = e.run(w.job, [w.rows[0]], 9, False, 1)
    assert stopped.process == "timeout" and stopped.verdicts[w.rows[0]].status == "none"
    assert f"xcrun\tsimctl\tterminate\t{w.udid}\tx.host" in w.log.read_text()
    e.close()
    e.close()
    assert w.net.deleted == [w.udid]                         # once, its own device, through the guarded function
    assert w.user not in "".join(x for x in w.log.read_text().splitlines() if not x.startswith("xcrun\tsimctl\tlist"))
    assert {p: p.read_bytes() for p in w.app.rglob("*") if p.is_file()} == before


def test_the_runs_leave_nothing_in_the_default_derived_data(world, tmp_path, monkeypatch):
    """test-without-building gets the build's -derivedDataPath (inside the work folder): no folder is added to the
    default DerivedData (HOME is a temporary folder here: the real ~/Library is never looked at)."""
    home = tmp_path / "home"
    default = home / "Library" / "Developer" / "Xcode" / "DerivedData"
    default.mkdir(parents=True)
    (default / "Other-abc").mkdir()                       # someone else's folder: stays as it is
    monkeypatch.setenv("HOME", str(home))
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([w.job])
    e.run(w.job, w.rows, 0, True, 60)
    e.run(w.job, [w.rows[0]], 2, False, 60)
    assert sorted(p.name for p in default.iterdir()) == ["Other-abc"]   # no folder added
    derived = w.work.path / "ios" / "DerivedData"                       # the build's
    runs = [ln.split("\t") for ln in w.log.read_text().splitlines() if ln.startswith("xcodebuild\ttest-without-building")]
    assert len(runs) == 2
    for argv in runs:
        assert "-derivedDataPath" in argv and Path(argv[argv.index("-derivedDataPath") + 1]) == derived
    assert w.work.path in derived.parents and (derived / "Logs" / "Test" / "run.log").is_file()
    e.close()


def test_a_build_that_fails_without_compile_errors_names_its_first_error_line(world, monkeypatch):
    """07 §7.5.1 step 3 with 06 §14.4's choice: the first error line, not the last."""
    metal = "error: cannot execute tool 'metal' due to missing Metal Toolchain"
    monkeypatch.setenv("FAKE_BUILD_FAILS", metal)
    with pytest.raises(JobFailed) as e:
        engine(world, lambda job, dropped: {SRC: "struct A {}\n"}).prepare([world.job])
    assert e.value.code == "build-failed" and e.value.text == f"the build of the copy failed (exit 65): {metal}"


def test_compile_errors_go_to_recover(world):
    seen = []
    e = engine(world, lambda job, dropped: {SRC: "struct A {}\n" if dropped else "BROKEN\n"},
               lambda errors, attempt, dropped: seen.append(errors) or {1})
    e.prepare([world.job])
    assert [(x.path, x.line, x.col) for x in seen[0]] == [(SRC, 3, 5)]
    e.close()


def test_no_packages_means_no_build(world):
    for p in sorted((world.store.dir / "_ios-packages").rglob("*"), reverse=True):
        p.rmdir()
    with pytest.raises(JobFailed) as e:
        engine(world, lambda job, dropped: {}).prepare([world.job])
    assert e.value.code == "build-failed" and "run `jsonui-test verify run register --platform ios` first" in e.value.text
    assert not world.log.exists()   # nothing started


def test_the_three_project_forms_and_the_args_last():
    base = {"scheme": "S", "testTarget": "T", "xcodebuildArgs": ["-quiet", "X=1"]}
    project = ei.build_argv(base, Path("/c/A.xcodeproj"), None, "U", Path("/d"), Path("/p"))
    workspace = ei.build_argv(base, None, Path("/c/A.xcworkspace"), "U", Path("/d"), Path("/p"))
    package = ei.build_argv(base, None, None, "U", Path("/d"), Path("/p"))
    assert project[2:4] == ["-project", "/c/A.xcodeproj"] and workspace[2:4] == ["-workspace", "/c/A.xcworkspace"]
    assert package[2:4] == ["-scheme", "S"]
    assert all(a[-2:] == ["-quiet", "X=1"] for a in (project, workspace, package))


def test_the_packages_folder_from_the_config_or_next_to_the_records(world, tmp_path, monkeypatch):
    e = engine(world, lambda job, dropped: {})
    e.raw = {}
    assert e._packages() == world.store.dir / "_ios-packages"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    e.raw = {"clonedPackagesDir": "~/pkgs"}
    assert e._packages() == tmp_path / "home" / "pkgs"
    e.raw = {"clonedPackagesDir": "/abs/pkgs"}
    assert e._packages() == Path("/abs/pkgs")


def test_no_bundle_and_a_partial_one(world, monkeypatch):
    from jsonui_test_cli.verify import proc
    seen = []
    real = proc.run_native

    def spy(argv, **kw):
        seen.append((argv, kw))
        return real(argv, **kw)
    monkeypatch.setattr(proc, "run_native", spy)
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([w.job])
    none = e.run(w.job, w.rows, 7, False, 60)
    assert none.process == "crash" and {v.status for v in none.verdicts.values()} == {"none"}
    part = e.run(w.job, w.rows, 8, False, 60)
    assert part.process == "ok" and [part.verdicts[t].status for t in w.rows] == ["passed", "none"]
    work = w.work.path
    builds = [kw for argv, kw in seen if argv[0] == "xcodebuild"]   # (proc.capture's short reads go through it too)
    assert len(builds) == 3
    for kw in builds:
        assert kw["env"]["GIT_CEILING_DIRECTORIES"] == str(work) and kw["env"]["TMPDIR"] == f"{work / 'tmp'}/"
        assert kw["cwd"] == work / "clone" / "ios" and kw["stdout_path"].parent == work / "logs"
    e.close()


# --- the review of 76effbcb9 (B4, N3, n2, n4) ---

def test_an_absolute_project_is_mapped_into_the_copy_and_one_outside_is_refused(world):
    """B4: -project names the copy's project, never the user's (the switch would not be in it)."""
    w = world
    w.job.cfg.raw["project"] = str(w.app / "ios" / "App.xcodeproj")
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([w.job])
    builds = [x.split("\t") for x in w.log.read_text().splitlines() if x.startswith("xcodebuild\tbuild-for-testing")]
    assert builds[0][builds[0].index("-project") + 1] == str(w.work.path / "clone" / "ios" / "App.xcodeproj")
    e.close()


@pytest.mark.parametrize("key,value", [("workspace", "../../elsewhere/A.xcworkspace"), ("project", "/elsewhere/A.xcodeproj")])
def test_a_project_outside_the_copy_is_refused(world, key, value):
    world.job.cfg.raw[key] = value
    with pytest.raises(JobFailed) as e:
        engine(world, lambda job, dropped: {}).prepare([world.job])
    assert e.value.code == "unsupported-config" and e.value.text.startswith(f"test.verify.ios.{key} {value} is outside")
    assert not world.log.exists() or "build-for-testing" not in world.log.read_text()


def test_an_unknown_result_is_no_verdict_and_an_unreadable_bundle_is_a_crash(world):
    """N3: only Passed, Expected Failure and Failed are verdicts; a bundle xcresulttool cannot read is a crash, and the
    xcodebuild log's 'failed' line is not read as a kill."""
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([w.job])
    unknown = e.run(w.job, [w.rows[0]], 12, False, 60)
    assert unknown.process == "ok" and unknown.verdicts[w.rows[0]].status == "none"
    unread = e.run(w.job, [w.rows[0]], 13, False, 60)
    assert unread.process == "crash" and unread.verdicts[w.rows[0]].status == "none"
    e.close()


def test_the_allowance_comes_from_every_test_of_the_baseline(world):
    """n2: the baseline's durations (every result, not only the rows asked for) give <A>: 40 s → 240 s."""
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([w.job])
    e.run(w.job, [w.rows[0]], 0, True, 60)        # the class runs whole: row 2's 40 s is in its results
    e.run(w.job, [w.rows[1]], 0, False, 60)
    tests = [x for x in w.log.read_text().splitlines() if x.startswith("xcodebuild\ttest-without-building")]
    argv = tests[-1].split("\t")
    assert argv[argv.index("-default-test-execution-time-allowance") + 1] == "240"
    e.close()


def test_a_create_stopped_before_its_udid_leaves_no_device(world, monkeypatch):
    """n4: the device exists but its UDID never came back; close finds it by this run's name and deletes it."""
    monkeypatch.setenv("FAKE_CREATE_STOPS", "1")
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    with pytest.raises(JobFailed):
        e.prepare([w.job])
    e.close()
    assert w.net.deleted == [w.udid]                         # found by this run's name


def test_one_test_reported_twice_takes_the_worse(world):
    """The review's z5: Passed and Failed for one test is failed."""
    e = engine(world, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([world.job])
    r = e.run(world.job, [world.rows[0]], 15, False, 60)
    assert r.verdicts[world.rows[0]].status == "failed" and r.verdicts[world.rows[0]].message == "second run failed"
    e.close()


def test_reformatted_generated_heads_have_an_unknown_reach(world):
    """The review's z5: heads not in branch_tests.py's shape get no mark, and their reach is unknown."""
    f = world.app / world.rows[0].file
    f.write_text(SWIFT_BRANCHES.replace("  @MainActor func test_", "  @MainActor\n  func test_"), encoding="utf-8")
    e = engine(world, lambda job, dropped: {SRC: "struct A {}\n"})
    e.prepare([world.job])
    base = e.run(world.job, world.rows, 0, True, 60)
    assert base.reach == {world.rows[0]: None, world.rows[1]: None}
    e.close()


def test_create_is_held_until_its_udid_is_recorded(world, monkeypatch):
    """The review's z5 / 07 §7.2.2: hold → create → record the UDID → release (the earlier mask given back)."""
    from jsonui_test_cli.verify import proc
    events = []
    n = iter(range(1000))

    def hold():
        t = f"M{next(n)}"
        events.append(f"hold {t}")
        return t
    monkeypatch.setattr(proc, "hold_interrupts", hold)
    monkeypatch.setattr(proc, "release_interrupts", lambda m: events.append(f"release {m}"))
    adds = world.work.add_simulator
    world.work.add_simulator = lambda u: (events.append("add"), adds(u))
    e = engine(world, lambda job, dropped: {SRC: "struct A {}\n"})
    real = e._capture
    e._capture = lambda argv, **kw: (events.append(argv[2]) if argv[:2] == ["simctl", "create"] or argv[1:3] == ["simctl", "create"] else None) or real(argv, **kw)
    e.prepare([world.job])
    # the engine's own hold is the last one opened before create (run_native holds around each command too)
    i = events.index("create")
    mine = [x for x in events[:i] if x.startswith("hold ")][-1].split()[1]
    assert events.index(f"release {mine}") > events.index("add") > i
    e.close()


def test_a_create_output_not_of_udid_form_is_never_used(world, monkeypatch):
    """The review's S1: simctl takes "all" and "booted" where a UDID goes; a create that prints such a word is not
    recorded, and the device is removed through the work directory's one function, by this run's name only."""
    monkeypatch.setenv("FAKE_CREATE_PRINTS", "all")
    w = world
    e = engine(w, lambda job, dropped: {SRC: "struct A {}\n"})
    with pytest.raises(JobFailed):
        e.prepare([w.job])
    assert e.udid is None and w.work.sims == []
    e.close()
    log = w.log.read_text()
    assert "\tall" not in log and "booted" not in log.replace("bootstatus", "")
    assert w.net.deleted == [w.udid]                         # by this run's name only


def test_every_pair_whose_inputs_changed_is_named_in_one_failure(world):
    """The designer's e-1: the input check gathers every changed pair before it fails."""
    w = world
    other = Job("login", "ios", w.job.cfg, {}, {"inputs": {"files": []}}, rows=list(w.rows))
    e = ei.IosEngine(w.app, w.store, w.work, SimpleNamespace(clone_root=None, clone_exclude=[]),
                     lambda job, dropped: {SRC: "struct A {}\n"}, out=io.StringIO(), recover=None,
                     workdir_mod=fake_workdir_module([SRC]))
    with pytest.raises(JobFailed) as ex:
        e.prepare([w.job, other])
    assert ex.value.code == "inputs-changed" and ex.value.screens == ("register", "login")
    e.close()
