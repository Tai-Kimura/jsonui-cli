"""07 §7.2 and §15: the work directory, the sweep, the throwaway copy, the path map, S5 and S8."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import proc, workdir as wd
from jsonui_test_cli.verify.record import sha256_file


def _tree(root: Path) -> None:
    files = {
        "a.txt": "a", ".git/HEAD": "x", "sub/.git": "gitdir: ../.git", ".gradle/x": "1", "m/.kotlin/k": "1",
        "x.xcresult/i": "1", "p/DerivedData/d": "1", "p/xcuserdata/u": "1", ".idea/w": "1", "q/.build/b": "1",
        "android/build.gradle.kts": "", "android/build/out": "1", "web/build/keep.txt": "keep",
        "fixtures/big": "1", "deep/skip/me": "1", "deep/keep/me": "1",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "web" / "node_modules").mkdir()
    (root / "link").symlink_to("a.txt")


def _listing(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_clone_tree_exclusions(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src)
    stats = wd.clone_tree(src, dst, ["fixtures", "deep/skip"], free_bytes=lambda: 10 ** 12)
    assert _listing(dst) == ["a.txt", "android", "android/build.gradle.kts", "deep", "deep/keep", "deep/keep/me",
                             "link", "m", "node_modules", "p", "q", "sub", "web", "web/build", "web/build/keep.txt",
                             "web/node_modules"]
    assert os.readlink(dst / "link") == "a.txt"
    assert os.readlink(dst / "node_modules") == str(src / "node_modules")
    assert stats.files == 4


def test_clone_without_clonefile_copies(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    _tree(src)
    monkeypatch.setattr(wd, "_clonefile", lambda: None)
    stats = wd.clone_tree(src, dst, [], free_bytes=lambda: 10 ** 12)
    assert not stats.cloned and stats.copied_bytes == sum((src / p).stat().st_size for p in
                                                          ("a.txt", "android/build.gradle.kts", "web/build/keep.txt",
                                                           "fixtures/big", "deep/skip/me", "deep/keep/me"))
    assert (dst / "a.txt").read_text() == "a"


def test_clone_limits(tmp_path, monkeypatch):
    src = tmp_path / "src"
    _tree(src)
    monkeypatch.setattr(wd, "MAX_FILES", 2)
    with pytest.raises(wd.CloneFailed) as e:
        wd.clone_tree(src, tmp_path / "d1", [], free_bytes=lambda: 10 ** 12)
    assert str(e.value) == "the copy would hold more than 2 files — add test.verify.mutate.cloneExclude"
    monkeypatch.setattr(wd, "MAX_FILES", 300_000)
    monkeypatch.setattr(wd, "_clonefile", lambda: None)
    with pytest.raises(wd.CloneFailed) as e:
        wd.clone_tree(src, tmp_path / "d2", [], free_bytes=lambda: 3 * 10 ** 9)
    assert str(e.value) == f"less than 15.0 GB free at {tmp_path} (3.0 GB) — the copy and its build need room"
    assert e.value.code == "clone-failed"


def test_copy_map_and_inputs(tmp_path):
    repo = tmp_path / "repo"
    (repo / "app" / "src").mkdir(parents=True)
    (repo / "shared").mkdir()
    (repo / "app" / "src" / "a.ts").write_text("a", encoding="utf-8")
    (repo / "shared" / "b.ts").write_text("b", encoding="utf-8")
    clone = tmp_path / "work" / "clone"
    clone.parent.mkdir()
    wd.clone_tree(repo / "app", clone, [], free_bytes=lambda: 10 ** 12)
    cm = wd.CopyMap(repo / "app", clone, repo)
    assert cm.to_copy("app/src/a.ts") == clone / "src" / "a.ts"
    assert cm.to_copy("shared/b.ts") is None
    inner = wd.CopyMap(repo / "app" / "src", clone, repo / "app" / "src")
    assert inner.to_copy("../../shared/b.ts") is None and inner.to_copy("a.ts") == clone / "a.ts"
    run = {"inputs": {"files": [{"path": "app/src/a.ts", "sha256": sha256_file(repo / "app/src/a.ts")},
                                {"path": "shared/b.ts", "sha256": sha256_file(repo / "shared/b.ts")}]}}
    assert wd.check_inputs(run, cm) == []
    (clone / "src" / "a.ts").write_text("changed in the copy", encoding="utf-8")
    (repo / "shared" / "b.ts").write_text("changed", encoding="utf-8")
    assert wd.check_inputs(run, cm) == ["app/src/a.ts", "shared/b.ts"]
    assert wd.check_inputs(run, None, repo) == ["shared/b.ts"]


KEY = "0123456789abcdef"


@pytest.fixture(autouse=True)
def no_simctl(monkeypatch):
    """Never reach the machine's simulators (xcrun simctl): the names come from here, deletions are recorded."""
    deleted: list[str] = []
    names: dict[str, str] = {}
    monkeypatch.setattr(wd, "_simulator_names", lambda: dict(names))
    monkeypatch.setattr(wd, "_delete_simulator", deleted.append)
    return SimpleNamespace(deleted=deleted, names=names)


def _lock(path: Path, pid: int, token: str, **extra) -> None:
    path.mkdir(parents=True, exist_ok=True)
    doc = {"pid": pid, "procStart": "x", "token": token, "processMarker": f"jui.verify.mutate.run={token}",
           "simulators": [], **extra}
    (path / "lock.json").write_text(json.dumps(doc), encoding="utf-8")


def test_acquire_close_and_the_sweep(tmp_path, monkeypatch, no_simctl):
    monkeypatch.setenv(wd.WORK_ENV, str(tmp_path / "W"))
    root = wd.work_root()
    assert root == tmp_path / "W"
    dead = root / KEY / "ios-999999-abcdef"
    _lock(dead, 999999, "abcdef", simulators=["U1", "U2"])
    no_simctl.names.update({"U1": "jsonui-verify-mutate-999999-abcdef", "U2": "someone-elses"})
    old = root / KEY / "web-999998-000000"
    old.mkdir()
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    young = root / KEY / "web-999997-111111"
    young.mkdir()
    work = wd.acquire(root, KEY, "web", 5, base=tmp_path / "base", lock_name="tree-x-web.lock")
    assert not dead.exists() and not old.exists() and young.exists()
    assert no_simctl.deleted == ["U1"]
    assert work.marker == f"jui.verify.mutate.run={work.token}"
    assert work.simulator_name == f"jsonui-verify-mutate-{os.getpid()}-{work.token}"
    doc = json.loads((Path(work.path) / "lock.json").read_text())
    assert doc["pid"] == os.getpid() and doc["processMarker"] == work.marker and doc["simulators"] == []
    work.add_simulator("UDID-1")
    assert json.loads((Path(work.path) / "lock.json").read_text())["simulators"] == ["UDID-1"]
    work.simulators.clear()
    # S8: the tree lock is held while the work directory lives
    with pytest.raises(proc.LockBusy) as e:
        wd.acquire(root, KEY, "web", 1, base=tmp_path / "base", lock_name="tree-x-web.lock")
    assert str(e.value) == f"another verify holds tree-x-web.lock (pid {os.getpid()})"
    work.close()
    work.close()
    assert not Path(work.path).exists()
    again = wd.acquire(root, KEY, "web", 1, base=tmp_path / "base", lock_name="tree-x-web.lock")
    again.keep = True
    again.close()
    assert Path(again.path).exists()


def test_the_sweep_leaves_what_is_not_its_own(tmp_path, no_simctl):
    root = tmp_path / "W"
    mine_name_but_foreign_lock = root / KEY / "web-999999-abcdef"
    _lock(mine_name_but_foreign_lock, 999999, "fedcba")                     # token differs from the name
    os.utime(mine_name_but_foreign_lock, (time.time() - 3600, time.time() - 3600))
    marker_lie = root / KEY / "android-999996-aaaaaa"
    _lock(marker_lie, 999996, "aaaaaa", processMarker="python", simulators=["U9"])
    no_simctl.names["U9"] = "a device of the user's"
    others = [root / "notes", root / KEY / "_ios-packages", root / "abc" / "web-1-000000", root / KEY / "keep.txt"]
    for o in others[:3]:
        o.mkdir(parents=True)
        os.utime(o, (time.time() - 3600, time.time() - 3600))
    others[3].write_text("x", encoding="utf-8")
    wd.sweep(root)
    assert all(o.exists() for o in others)
    # an untrusted lock.json is read as none: removed when old and its pid is gone, its simulators untouched
    assert not mine_name_but_foreign_lock.exists()
    assert marker_lie.exists() and no_simctl.deleted == []                   # young


def test_liveness_ignores_locale_and_time_zone(monkeypatch):
    seen = []

    def capture(argv, **kw):
        seen.append(argv)
        return 0, "Thu Dec  3 01:02:03 2026\n", ""

    monkeypatch.setattr(proc, "capture", capture)
    assert wd._proc_start(os.getpid()) == "Thu Dec  3 01:02:03 2026"
    assert seen[0][:3] == ["env", "LC_ALL=C", "TZ=UTC"] and seen[0][3:5] == ["ps", "-o"]
    assert wd._alive(os.getpid(), "Thu Dec  3 01:02:03 2026")
    assert not wd._alive(os.getpid(), "another start")
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (1, "", "ps: failed"))
    assert wd._alive(os.getpid(), "anything")                                # cannot tell: alive
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (0, "", ""))
    assert wd._alive(os.getpid(), "anything")
    assert not wd._alive(999999, "anything")


def test_an_interrupt_during_cleanup_still_removes_everything(tmp_path, no_simctl, monkeypatch):
    work = wd.acquire(tmp_path / "W", KEY, "ios", 1)
    work.simulators[:] = ["S1", "S2"]
    saved = proc.trap_interrupts()
    try:
        def delete(udid):
            no_simctl.deleted.append(udid)
            if udid == "S1":
                os.kill(os.getpid(), signal.SIGINT)
        monkeypatch.setattr(wd, "_delete_simulator", delete)
        with pytest.raises(proc.Interrupted):
            work.close()
    finally:
        proc.restore_interrupts(saved)
    assert no_simctl.deleted == ["S1", "S2"] and not Path(work.path).exists()


def test_a_simulator_created_but_not_recorded_is_deleted_by_name(tmp_path, no_simctl):
    work = wd.acquire(tmp_path / "W", KEY, "ios", 1)
    no_simctl.names.update({"LOST": work.simulator_name, "OTHER": "jsonui-verify-mutate-1-ffffff"})
    work.close()
    assert no_simctl.deleted == ["LOST"]


def test_unusable_work_roots(tmp_path):
    app, base = tmp_path / "repo" / "app", tmp_path / "base"
    app.mkdir(parents=True)
    base.mkdir()
    assert wd.unusable_root(Path("/"), app, app, base) == "the filesystem root"
    assert wd.unusable_root(Path.home(), app, app, base) == "the home directory"
    assert wd.unusable_root(app / "work", app, app, base) == "inside the app or cloneRoot"
    assert wd.unusable_root(tmp_path / "repo", app, app, base) == "inside the app or cloneRoot"
    assert wd.unusable_root(tmp_path, app, tmp_path / "repo" / "other", base) == "inside the app or cloneRoot"
    assert wd.unusable_root(base, app, app, base) == "the verify store"
    assert wd.unusable_root(tmp_path / "W", app, app, base) is None


def test_the_processes_of_a_run_include_the_work_directory_and_its_group(tmp_path):
    work = tmp_path / "work"
    script = ("import subprocess, sys, time\n"
              "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
              "time.sleep(120)\n")
    lead = subprocess.Popen([sys.executable, "-c", script, "--config", f"{work}/web/x.mjs"], start_new_session=True)
    threading.Thread(target=lead.wait, daemon=True).start()
    try:
        time.sleep(1.0)
        assert lead.pid in wd._run_pids("jui.verify.mutate.run=zzzzzz", str(work))
        assert lead.pid not in wd._run_pids("jui.verify.mutate.run=zzzzzz", str(tmp_path / "other"))
        wd.kill_marked("jui.verify.mutate.run=zzzzzz", grace_s=5, work_path=str(work))
        time.sleep(0.5)
        assert lead.poll() is not None
        with pytest.raises(ProcessLookupError):
            os.killpg(lead.pid, 0)                                           # the worker went with its group
    finally:
        try:
            os.killpg(lead.pid, signal.SIGKILL)
        except OSError:
            pass


def test_kill_marked_and_s5(tmp_path, monkeypatch):
    """S5: a run killed hard leaves a marked process and a work directory; the next acquire removes both."""
    monkeypatch.setenv(wd.WORK_ENV, str(tmp_path / "W"))
    token = "fedcba"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", f"jui.verify.mutate.run={token}"],
                             start_new_session=True)                     # another run's process: another group
    threading.Thread(target=child.wait, daemon=True).start()   # reaped at once, as another run's process is
    try:
        stale = tmp_path / "W" / KEY / f"android-{child.pid}-{token}"
        _lock(stale, child.pid, token)
        work = wd.acquire(tmp_path / "W", KEY, "android", 1)
        time.sleep(0.5)
        assert child.poll() is not None
        assert not stale.exists()
        work.close()
    finally:
        if child.poll() is None:
            child.kill()


def test_links_inside_the_copy_and_the_write_check(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "work" / "clone"
    (src / "a").mkdir(parents=True)
    (src / "a" / "f.txt").write_text("x", encoding="utf-8")
    (src / "abs").symlink_to(src / "a" / "f.txt")                           # absolute, inside src
    (tmp_path / "shared.txt").write_text("s", encoding="utf-8")
    (src / "out").symlink_to(tmp_path / "shared.txt")                        # outside src
    dst.parent.mkdir()
    wd.clone_tree(src, dst, [], free_bytes=lambda: 10 ** 12)
    assert os.readlink(dst / "abs") == "a/f.txt"
    assert os.path.realpath(dst / "abs") == os.path.realpath(dst / "a" / "f.txt")
    assert os.readlink(dst / "out") == str(tmp_path / "shared.txt")
    cm = wd.CopyMap(src, dst, tmp_path)
    assert cm.to_copy("src/a/f.txt") == dst / "a" / "f.txt"
    from jsonui_test_cli.verify.mutate_types import JobFailed
    (src / "node_modules" / "pkg").mkdir(parents=True)                     # the copy links node_modules back
    (src / "node_modules" / "pkg" / "i.ts").write_text("x", encoding="utf-8")
    (dst / "node_modules").symlink_to(src / "node_modules")
    with pytest.raises(JobFailed) as e:
        cm.to_copy("src/node_modules/pkg/i.ts")
    assert e.value.code == "unsupported-config" and "resolves outside the copy" in e.value.text


def test_tree_digest(tmp_path):
    _tree(tmp_path / "t")
    d0 = wd.tree_digest(tmp_path / "t")
    assert wd.tree_digest(tmp_path / "t") == d0
    (tmp_path / "t" / ".git" / "HEAD").write_text("y", encoding="utf-8")
    assert wd.tree_digest(tmp_path / "t") != d0
