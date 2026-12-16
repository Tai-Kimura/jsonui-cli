"""06 §6.8: verify run keeps the iOS DerivedData at <base>/<store key>/_ios-derived/<tree id>/.

Everything runs against a stand-in run_native, capture and xcresult reader, with the store base
(JSONUI_TEST_VERIFY_DIR) and HOME in tmp_path: no xcodebuild, no simulator, nothing under the real ~/Library.
"""
from __future__ import annotations

import hashlib
import itertools
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import proc, record, runners
from jsonui_test_cli.verify.proc import NativeResult

KEY = "0123456789abcdef"
XCODE = "Xcode 27.3\nBuild version 27C47"


class World:
    def __init__(self, tmp_path, monkeypatch):
        self.base = tmp_path / "base"
        self.home = tmp_path / "home"
        self.home.mkdir()
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv(record.BASE_ENV, str(self.base))
        monkeypatch.setattr(record, "locate_store",
                            lambda app: record.StoreLocation(KEY, self.base / KEY, str(app), str(app), "."))
        self.xcode = XCODE
        self.results = []          # per test run: a list of rows (empty = no result)
        self.runs = []             # the DerivedData of each native command, build and test alike
        self.actions = []          # (xcodebuild action, argv) of each native command
        self.build_exit = 0
        self.build_xctestruns = 1  # how many .xctestrun a build leaves
        monkeypatch.setattr(proc, "capture", self.capture)
        monkeypatch.setattr(runners, "_run_native", self.run_native)
        monkeypatch.setattr(runners, "read_xcresult", lambda *a, **k: self.results.pop(0) if self.results else ["r"])
        monkeypatch.setattr(runners, "ios_classes", lambda job: (["AppTests/T"], {}))
        monkeypatch.setattr(runners, "ios_packages_dir", lambda job: tmp_path / "packages")
        (tmp_path / "packages").mkdir()
        (tmp_path / "packages" / "p").write_text("x")
        self.runner = runners.IosRunner()
        self.runner.udid = "U1"
        self.tmp = tmp_path

    def capture(self, argv, **kw):
        if argv == ["xcodebuild", "-version"]:
            return (0, self.xcode + "\n", "") if self.xcode is not None else (1, "", "no xcode")
        return 0, "", ""

    def run_native(self, argv, *, cwd, env, timeout_sec, stdout_path, stderr_path):
        d = Path(argv[argv.index("-derivedDataPath") + 1])
        self.runs.append(d)
        self.actions.append((argv[1], list(argv), timeout_sec))
        # the stand-in writes only under tmp_path; a path elsewhere is the finding, not a place to build in
        assert d.is_absolute() and self.tmp in d.parents, f"DerivedData outside the test's folder: {d}"
        exit_code = 0
        if argv[1] == "build-for-testing":
            for rel in ("Build/Products/Debug-iphonesimulator/App.app/App", "Build/Intermediates.noindex/A.o",
                        "ModuleCache.noindex/M.pcm"):
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text("built")
            for i in range(self.build_xctestruns):
                (d / f"Build/Products/App_{i}.xctestrun").write_text("plist")
            exit_code = self.build_exit
            Path(stdout_path).write_text("the build's log\n")
        else:
            assert argv[1] == "test-without-building", argv
            xr = Path(argv[argv.index("-xctestrun") + 1])
            assert xr.exists() and xr.parent == d / "Build/Products", xr
            for rel in ("Build/ProfileData/X/Coverage.profdata", "Logs/Test/Run.xcresult/Info.plist"):
                (d / rel).parent.mkdir(parents=True, exist_ok=True)
                (d / rel).write_text("tested")
            Path(stdout_path).write_text("")
        Path(stderr_path).write_text("")
        return NativeResult(list(argv), exit_code, 5, False, Path(stdout_path), Path(stderr_path))

    def job(self, app, screen="register"):
        out = self.tmp / "run" / "ios" / screen
        return SimpleNamespace(app_dir=app, out=out, screen=screen, notes=[], coverage=True, timeout_sec=60,
                               cfg=SimpleNamespace(raw={"scheme": "App"}, cwd=str(app)))

    def pair(self, app, screen="register"):
        job = self.job(app, screen)
        self.runner.clear_outputs(job)
        return self.runner._execute(job)

    @contextmanager
    def session(self):
        """What IosRunner.session resets, without a simulator."""
        self.runner.derived_data, self.runner.xcode, self.runner.freshened = None, None, False
        self.runner._reset_build()
        yield
        self.runner.derived_data = None
        self.runner._reset_build()


@pytest.fixture
def w(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def _app(tmp_path, name="app"):
    app = tmp_path / name
    app.mkdir(exist_ok=True)
    return app


def _tree(app) -> str:
    return hashlib.sha256(os.fsencode(os.path.realpath(app))).hexdigest()[:16]


def test_the_place_is_the_store_and_the_tree(w, tmp_path):
    app, other = _app(tmp_path), _app(tmp_path, "worktree")
    with w.session():
        e = w.pair(app)
    with w.session():
        w.pair(other)
    want = w.base / KEY / "_ios-derived" / _tree(app)
    elsewhere = w.base / KEY / "_ios-derived" / _tree(other)
    assert w.runs == [want, want, elsewhere, elsewhere] and want != elsewhere   # each: build, then test
    assert e.state["derivedData"] == want
    assert proc.tree_id(app) == _tree(app)   # the tree lock's id (06 §15.2)
    for d in (w.base / KEY, w.base / KEY / "_ios-derived", want):
        assert d.stat().st_mode & 0o777 == 0o700
    assert not (w.home / "Library").exists()


def test_the_kept_folder_outlives_the_run_and_a_second_run_builds_on_it(w, tmp_path):
    app = _app(tmp_path)
    with w.session():
        w.pair(app)
    d = w.runs[0]
    assert (d / "Build/Products/Debug-iphonesimulator/App.app/App").exists()   # after the session ended
    with w.session():
        w.pair(app)
    assert w.runs == [d] * 4


def test_each_screen_clears_only_profile_data_and_test_logs(w, tmp_path, capsys):
    app = _app(tmp_path)
    with w.session():
        w.pair(app, "first")
        d = w.runs[0]
        w.runner.clear_outputs(w.job(app, "second"))
        assert not (d / "Build/ProfileData").exists() and not (d / "Logs/Test").exists()
        for kept in ("Build/Products/Debug-iphonesimulator/App.app/App", "Build/Intermediates.noindex/A.o",
                     "ModuleCache.noindex/M.pcm", runners.KEPT_XCODE):
            assert (d / kept).exists(), kept
    assert capsys.readouterr().err == ""


def test_another_xcode_starts_it_fresh_with_one_line(w, tmp_path, capsys):
    app = _app(tmp_path)
    with w.session():
        w.pair(app)
    d = w.runs[0]
    assert (d / runners.KEPT_XCODE).read_text() == XCODE and (d / runners.KEPT_XCODE).stat().st_mode & 0o777 == 0o600
    assert capsys.readouterr().err == ""          # made for the first time: no line
    with w.session():
        w.runner.clear_outputs(w.job(app))
        assert (d / "Build/Products/Debug-iphonesimulator/App.app/App").exists()   # the same Xcode keeps it
    w.xcode = "Xcode 27.4\nBuild version 27D1"
    with w.session():
        w.runner.clear_outputs(w.job(app))
        assert not (d / "Build").exists() and (d / runners.KEPT_XCODE).read_text() == w.xcode
    assert capsys.readouterr().err.splitlines() == [
        "verify run: [ios] the kept DerivedData was built by another Xcode — starting it fresh"]


def test_an_xcode_that_cannot_say_its_version_is_not_compared(w, tmp_path):
    app = _app(tmp_path)
    with w.session():
        w.pair(app)
    d = w.runs[0]
    w.xcode = None
    with w.session():
        w.runner.clear_outputs(w.job(app))
    assert (d / "Build/Products/Debug-iphonesimulator/App.app/App").exists()


def test_a_screen_with_no_result_is_retried_once_from_fresh_and_only_once_per_run(w, tmp_path, capsys):
    app = _app(tmp_path)
    with w.session():
        w.pair(app, "warm")
        d = w.runs[0]
        (d / "Build/Intermediates.noindex/broken.o").write_text("stale")
        capsys.readouterr()
        w.results = [[], ["r"]]           # no result, then a result after the fresh start
        e = w.pair(app, "first")
        # warm's build and test; first's test, then the fresh build and its test
        assert e.results == ["r"] and [a for a, _, _ in w.actions] == [
            "build-for-testing", "test-without-building", "test-without-building", "build-for-testing",
            "test-without-building"]
        assert not (d / "Build/Intermediates.noindex/broken.o").exists()
        assert (d / runners.KEPT_XCODE).read_text() == XCODE
        assert capsys.readouterr().err.splitlines() == [
            "verify run: [ios] first: no result from the kept DerivedData — retrying once from a fresh build"]
        w.results = [[]]                  # a second no-result screen of the same run: not again
        e = w.pair(app, "second")
        assert e.results == [] and len(w.runs) == 6 and capsys.readouterr().err == ""
    with w.session():                     # a new run may start it fresh again
        w.results = [[], []]
        e = w.pair(app, "third")
        assert e.results == [] and len(w.runs) == 10   # build and test, fresh build and test


def test_the_removal_takes_only_the_kept_shape(tmp_path):
    good = tmp_path / KEY / "_ios-derived" / "fedcba9876543210"
    good.mkdir(parents=True)
    for bad in (tmp_path, tmp_path / KEY, tmp_path / KEY / "_ios-derived", tmp_path / "x" / "_ios-derived" / KEY,
                tmp_path / KEY / "other" / "fedcba9876543210"):
        bad.mkdir(parents=True, exist_ok=True)
        with pytest.raises(ValueError):
            runners.remove_kept_derived(bad)
        assert bad.exists()
    runners.remove_kept_derived(good)
    assert not good.exists()


# --- 06 §6.5: build-for-testing once per run, test-without-building for each pair ---


def test_one_build_for_testing_serves_every_pair_of_the_run(w, tmp_path, capsys):
    app = _app(tmp_path)
    with w.session():
        first, second, third = w.pair(app, "a"), w.pair(app, "b"), w.pair(app, "c")
    assert [a for a, _, _ in w.actions] == ["build-for-testing"] + ["test-without-building"] * 3
    build = w.actions[0][1]
    d = w.base / KEY / "_ios-derived" / _tree(app)
    assert build[build.index("-resultBundlePath") + 1] == str(tmp_path / "run/ios/a/build.xcresult")
    for (_a, argv, _t), screen in zip(w.actions[1:], "abc"):
        assert argv[argv.index("-xctestrun") + 1] == str(d / "Build/Products/App_0.xctestrun")
        assert argv[argv.index("-resultBundlePath") + 1] == str(tmp_path / "run/ios" / screen / "result.xcresult")
    # the record's run.command is the command that ran the tests
    assert first.command[:2] == second.command[:2] == ["xcodebuild", "test-without-building"]
    # run_timings: the pair that built has its end; the others ran no build
    assert first.state["built"] is True and isinstance(first.state["buildEnd"], float)
    assert second.state == third.state == {"derivedData": d, "built": False, "buildEnd": None}
    assert (tmp_path / "run/ios/a/build-stdout.log").read_text() == "the build's log\n"
    assert capsys.readouterr().err == ""


def test_a_source_changed_after_the_build_builds_again_with_one_line(w, tmp_path, capsys):
    app = _app(tmp_path)
    (app / "A.swift").write_text("let a = 1\n")
    with w.session():
        w.pair(app, "a")
        w.pair(app, "b")
        (app / "A.swift").write_text("let a = 22\n")
        e = w.pair(app, "c")
        w.pair(app, "d")
    assert [a for a, _, _ in w.actions] == ["build-for-testing", "test-without-building", "test-without-building",
                                             "build-for-testing", "test-without-building", "test-without-building"]
    assert e.state["built"] is True
    assert capsys.readouterr().err.splitlines() == [
        "verify run: [ios] c: the sources changed since the build — building for testing again"]


def test_a_files_content_rewritten_at_the_same_size_builds_again(w, tmp_path, capsys):
    """Each file's (size, mtime_ns) is compared, not the folders': an edit inside an existing file, the same size
    and no file added, removed or renamed, still builds again."""
    app = _app(tmp_path)
    src = app / "Sources" / "Feature"
    src.mkdir(parents=True)
    f = src / "A.swift"
    f.write_text("let a = 1\n")
    os.utime(f, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    folder_mtime = (src.stat().st_mtime_ns, app.stat().st_mtime_ns)
    with w.session():
        w.pair(app, "a")
        f.write_text("let a = 2\n")            # same size
        os.utime(f, ns=(1_700_000_000_500_000_000, 1_700_000_000_500_000_000))
        assert (src.stat().st_mtime_ns, app.stat().st_mtime_ns) == folder_mtime   # the folders did not change
        e = w.pair(app, "b")
    assert [a for a, _, _ in w.actions] == ["build-for-testing", "test-without-building",
                                             "build-for-testing", "test-without-building"]
    assert e.state["built"] is True


def test_a_new_session_builds_again(w, tmp_path):
    app = _app(tmp_path)
    with w.session():
        w.pair(app, "a")
    with w.session():
        w.pair(app, "a")
    assert [a for a, _, _ in w.actions] == ["build-for-testing", "test-without-building"] * 2


def test_a_failed_build_is_the_pairs_result_and_the_next_pair_builds_again(w, tmp_path, capsys):
    app = _app(tmp_path)
    w.build_exit = 65
    w.results = [[], [], []]
    with w.session():
        e = w.pair(app, "a")
        # no result: once per run from a fresh DerivedData, which fails again
        assert [a for a, _, _ in w.actions] == ["build-for-testing", "build-for-testing"]
        assert e.exit == 65 and e.results == [] and e.command[:2] == ["xcodebuild", "build-for-testing"]
        out = tmp_path / "run/ios/a"
        assert (out / "stdout.log").read_text() == "the build's log\n" and not (out / "build-stdout.log").exists()
        w.build_exit = 0
        e = w.pair(app, "b")
    assert [a for a, _, _ in w.actions][2:] == ["build-for-testing", "test-without-building"]
    assert e.exit == 0 and e.state["built"] is True


def test_a_build_that_leaves_no_single_xctestrun_is_a_failed_build(w, tmp_path, capsys):
    app = _app(tmp_path)
    w.build_xctestruns = 0
    w.results = [[], []]
    with w.session():
        e = w.pair(app, "a")
    assert [a for a, _, _ in w.actions] == ["build-for-testing", "build-for-testing"] and e.results == []
    assert "build-for-testing left 0 .xctestrun in" in capsys.readouterr().err


def test_an_earlier_builds_xctestrun_is_removed_before_the_build(w, tmp_path):
    app = _app(tmp_path)
    d = w.base / KEY / "_ios-derived" / _tree(app)
    with w.session():
        w.pair(app, "a")
    (d / "Build/Products/Other_iphonesimulator.xctestrun").write_text("old")
    with w.session():
        w.pair(app, "a")
    assert sorted(p.name for p in (d / "Build/Products").glob("*.xctestrun")) == ["App_0.xctestrun"]


def test_the_test_gets_what_the_build_left_of_the_pairs_time_out(w, tmp_path, monkeypatch):
    app = _app(tmp_path)
    clock = itertools.count(1000.0, 40.0)   # each call 40 s later: the build took 40 s of the pair's 60
    monkeypatch.setattr(runners.time, "time", lambda: next(clock))
    with w.session():
        w.pair(app, "a")
    assert [t for _a, _argv, t in w.actions] == [60, 20]


def test_the_launch_only_run_uses_the_runs_build(w, tmp_path):
    app = _app(tmp_path)
    with w.session():
        w.pair(app, "a")
        argv, build = w.runner.test_argv(w.job(app, "a"), ["AppTests/JsonUIVerifyLaunchOnly"], tmp_path / "launch",
                                         True)
    d = w.base / KEY / "_ios-derived" / _tree(app)
    assert build is None and argv[:4] == ["xcodebuild", "test-without-building", "-xctestrun",
                                          str(d / "Build/Products/App_0.xctestrun")]
    assert "-enableCodeCoverage" in argv and len(w.actions) == 2
