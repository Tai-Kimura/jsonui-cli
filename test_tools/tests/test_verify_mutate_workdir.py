"""07 §7.2 and §15: the work directory, the sweep, the throwaway copy, the path map, S5 and S8."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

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


def test_acquire_close_and_the_sweep(tmp_path, monkeypatch):
    monkeypatch.setenv(wd.WORK_ENV, str(tmp_path / "W"))
    root = wd.work_root()
    assert root == tmp_path / "W"
    # a dead run's directory with a lock.json, an old one without, a young one without
    dead = root / "key" / "web-999999-abcdef"
    dead.mkdir(parents=True)
    (dead / "lock.json").write_text(json.dumps({"pid": 999999, "procStart": "x", "token": "abcdef",
                                                "processMarker": "jui.verify.mutate.run=abcdef",
                                                "simulators": []}), encoding="utf-8")
    old = root / "key" / "web-1-000000"
    old.mkdir()
    os.utime(old, (time.time() - 3600, time.time() - 3600))
    young = root / "key" / "web-2-111111"
    young.mkdir()
    work = wd.acquire(root, "key", "web", 5, base=tmp_path / "base", lock_name="tree-x-web.lock")
    assert not dead.exists() and not old.exists() and young.exists()
    assert work.marker == f"jui.verify.mutate.run={work.token}"
    assert work.simulator_name == f"jsonui-verify-mutate-{os.getpid()}-{work.token}"
    doc = json.loads((Path(work.path) / "lock.json").read_text())
    assert doc["pid"] == os.getpid() and doc["processMarker"] == work.marker and doc["simulators"] == []
    work.add_simulator("UDID-1")
    assert json.loads((Path(work.path) / "lock.json").read_text())["simulators"] == ["UDID-1"]
    work.simulators.clear()
    # S8: the tree lock is held while the work directory lives
    with pytest.raises(proc.LockBusy) as e:
        wd.acquire(root, "key", "web", 1, base=tmp_path / "base", lock_name="tree-x-web.lock")
    assert str(e.value) == f"another verify holds tree-x-web.lock (pid {os.getpid()})"
    work.close()
    work.close()
    assert not Path(work.path).exists()
    again = wd.acquire(root, "key", "web", 1, base=tmp_path / "base", lock_name="tree-x-web.lock")
    again.keep = True
    again.close()
    assert Path(again.path).exists()


def test_kill_marked_and_s5(tmp_path, monkeypatch):
    """S5: a run killed hard leaves a marked process and a work directory; the next acquire removes both."""
    monkeypatch.setenv(wd.WORK_ENV, str(tmp_path / "W"))
    marker = "jui.verify.mutate.run=fedcba"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", marker])
    threading.Thread(target=child.wait, daemon=True).start()   # reaped at once, as another run's process is
    try:
        stale = tmp_path / "W" / "key" / f"android-{child.pid}-fedcba"
        stale.mkdir(parents=True)
        (stale / "lock.json").write_text(json.dumps({"pid": child.pid, "procStart": "not the same start",
                                                     "token": "fedcba", "processMarker": marker,
                                                     "simulators": []}), encoding="utf-8")
        work = wd.acquire(tmp_path / "W", "key", "android", 1)
        time.sleep(0.5)
        assert child.poll() is not None
        assert not stale.exists()
        work.close()
    finally:
        if child.poll() is None:
            child.kill()


def test_tree_digest(tmp_path):
    _tree(tmp_path / "t")
    d0 = wd.tree_digest(tmp_path / "t")
    assert wd.tree_digest(tmp_path / "t") == d0
    (tmp_path / "t" / ".git" / "HEAD").write_text("y", encoding="utf-8")
    assert wd.tree_digest(tmp_path / "t") != d0
