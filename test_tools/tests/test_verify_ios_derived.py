"""06 §6.8: verify run keeps the iOS DerivedData at <base>/<store key>/_ios-derived/<tree id>/.

Everything runs against a stand-in run_native, capture and xcresult reader, with the store base
(JSONUI_TEST_VERIFY_DIR) and HOME in tmp_path: no xcodebuild, no simulator, nothing under the real ~/Library.
"""
from __future__ import annotations

import hashlib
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
        self.results = []          # per run: a list of rows (empty = no result)
        self.runs = []             # (screen, derived) per run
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
        # the stand-in writes only under tmp_path; a path elsewhere is the finding, not a place to build in
        assert d.is_absolute() and self.tmp in d.parents, f"DerivedData outside the test's folder: {d}"
        for rel in ("Build/Products/Debug-iphonesimulator/App.app/App", "Build/Intermediates.noindex/A.o",
                    "Build/ProfileData/X/Coverage.profdata", "Logs/Test/Run.xcresult/Info.plist",
                    "ModuleCache.noindex/M.pcm"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text("built")
        Path(stdout_path).write_text("")
        Path(stderr_path).write_text("")
        return NativeResult(list(argv), 0, 5, False, Path(stdout_path), Path(stderr_path))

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
        yield
        self.runner.derived_data = None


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
    assert w.runs == [want, w.base / KEY / "_ios-derived" / _tree(other)] and want != w.runs[1]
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
    assert w.runs == [d, d]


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
        assert e.results == ["r"] and len(w.runs) == 3
        assert not (d / "Build/Intermediates.noindex/broken.o").exists()
        assert (d / runners.KEPT_XCODE).read_text() == XCODE
        assert capsys.readouterr().err.splitlines() == [
            "verify run: [ios] first: no result from the kept DerivedData — retrying once from a fresh build"]
        w.results = [[]]                  # a second no-result screen of the same run: not again
        e = w.pair(app, "second")
        assert e.results == [] and len(w.runs) == 4 and capsys.readouterr().err == ""
    with w.session():                     # a new run may start it fresh again
        w.results = [[], []]
        e = w.pair(app, "third")
        assert e.results == [] and len(w.runs) == 6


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
