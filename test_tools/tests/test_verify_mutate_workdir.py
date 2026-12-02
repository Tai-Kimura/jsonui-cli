"""07 §7.2 and §15: the work directory, the sweep, the throwaway copy, the path map, S5 and S8."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jsonui_test_cli.verify import proc, workdir as wd
from jsonui_test_cli.verify.record import sha256_file
from tests._verify_mutate_safety import REAL, dead_pid, never_marker, no_real_kills, token  # noqa: F401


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


def _lock(path: Path, pid: int, tok: str, **extra) -> None:
    path.mkdir(parents=True, exist_ok=True)
    doc = {"pid": pid, "procStart": "Thu Jan  1 00:00:00 1970", "token": tok,
           "processMarker": f"jui.verify.mutate.run={tok}", "simulators": [], "children": [], **extra}
    (path / "lock.json").write_text(json.dumps(doc), encoding="utf-8")


def _old(path: Path) -> None:
    os.utime(path, (time.time() - 3600, time.time() - 3600))


class PS:
    """A stand-in for proc.capture: `ps -axo pid=,command=` prints `table`, `ps -o lstart=` prints `starts[pid]`;
    every argv is recorded."""

    def __init__(self, table="", starts=None):
        self.table, self.starts, self.calls = table, starts or {}, []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[-2:] == ["-axo", "pid=,command="] or argv[1:3] == ["-axo", "pid=,command="]:
            return 0, self.table, ""
        if "lstart=" in argv:
            return 0, self.starts.get(int(argv[-1]), "") + "\n", ""
        return 1, "", "not stubbed"


def test_acquire_close_and_the_sweep(tmp_path, monkeypatch, no_real_kills):
    rec = no_real_kills
    monkeypatch.setenv(wd.WORK_ENV, str(tmp_path / "W"))
    root = wd.work_root()
    assert root == tmp_path / "W"
    pid, tok = dead_pid(), token()
    dead = root / KEY / f"ios-{pid}-{tok}"
    mine, other = f"SIM-{token()}", f"SIM-{token()}"
    _lock(dead, pid, tok, simulators=[mine, other])
    rec.names.update({mine: f"jsonui-verify-mutate-{pid}-{tok}", other: f"device-{token()}"})
    old = root / KEY / f"web-{dead_pid() + 1}-{token()}"
    old.mkdir()
    _old(old)
    young = root / KEY / f"web-{dead_pid()}-{token()}"
    young.mkdir()
    work = wd.acquire(root, KEY, "web", 5, base=tmp_path / "base", lock_name=f"tree-{token()}-web.lock")
    assert not dead.exists() and not old.exists() and young.exists()
    assert rec.deleted == [mine] and rec.sends == []
    assert work.marker == f"jui.verify.mutate.run={work.token}" and re.fullmatch(r"[0-9a-f]{6}", work.token)
    assert work.simulator_name == f"jsonui-verify-mutate-{os.getpid()}-{work.token}"
    doc = json.loads((Path(work.path) / "lock.json").read_text())
    assert doc["pid"] == os.getpid() and doc["processMarker"] == work.marker and doc["simulators"] == []
    assert doc["children"] == []
    udid = f"UDID-{token()}"
    work.add_simulator(udid)
    assert json.loads((Path(work.path) / "lock.json").read_text())["simulators"] == [udid]
    work.simulators.clear()
    lock_name = work._lock_cm and f"tree-{token()}-web.lock"
    work.close()
    work.close()
    assert not Path(work.path).exists() and rec.sends == []
    again = wd.acquire(root, KEY, "web", 1)
    again.keep = True
    again.close()
    assert Path(again.path).exists()
    assert lock_name


def test_s8_the_tree_lock_is_held_while_the_work_directory_lives(tmp_path, no_real_kills):
    name = f"tree-{token()}-web.lock"
    work = wd.acquire(tmp_path / "W", KEY, "web", 5, base=tmp_path / "base", lock_name=name)
    with pytest.raises(proc.LockBusy) as e:
        wd.acquire(tmp_path / "W", KEY, "web", 1, base=tmp_path / "base", lock_name=name)
    assert str(e.value) == f"another verify holds {name} (pid {os.getpid()})"
    work.close()


def test_s1_the_sweep_leaves_what_is_not_its_own(tmp_path, monkeypatch, no_real_kills):
    rec = no_real_kills
    ps = PS(table="")
    monkeypatch.setattr(proc, "capture", ps)
    root = tmp_path / "W"
    tok = token()
    foreign_token = root / KEY / f"web-{dead_pid()}-{tok}"
    _lock(foreign_token, dead_pid(), token())                              # token differs from the name
    _old(foreign_token)
    lie = root / KEY / f"android-{dead_pid()}-{token()}"
    sim = f"SIM-{token()}"
    _lock(lie, int(lie.name.split("-")[1]), lie.name.rsplit("-", 1)[1], processMarker=never_marker(),
          simulators=[sim])
    rec.names[sim] = f"device-{token()}"
    others = [root / "notes", root / KEY / "_ios-packages", root / "abcd" / f"web-{dead_pid()}-{token()}",
              root / KEY / f"web-{dead_pid()}-{token()}x"]
    for o in others:
        o.mkdir(parents=True)
        _old(o)
    (root / KEY / "keep.txt").write_text("x", encoding="utf-8")
    wd.sweep(root)
    assert all(o.exists() for o in others) and (root / KEY / "keep.txt").exists()
    assert not foreign_token.exists()                       # untrusted lock.json: an old folder of a dead pid
    assert lie.exists() and rec.deleted == []               # young: nothing done
    assert rec.sends == []
    assert all("-axo" not in c for c in ps.calls)           # neither folder's marker was ever searched for


def test_liveness_ignores_locale_and_time_zone(monkeypatch):
    ps = PS(starts={os.getpid(): "Thu Dec  3 01:02:03 2026"})
    monkeypatch.setattr(proc, "capture", ps)
    assert wd._proc_start(os.getpid()) == "Thu Dec  3 01:02:03 2026"
    assert ps.calls[0][:5] == ["env", "LC_ALL=C", "TZ=UTC", "ps", "-o"]
    assert wd._alive(os.getpid(), "Thu Dec  3 01:02:03 2026")
    assert not wd._alive(os.getpid(), "another start")
    assert wd._alive(os.getpid(), "") and wd._alive(os.getpid(), None)     # r6: empty = no recorded start
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (1, "", "ps: failed"))
    assert wd._alive(os.getpid(), "anything")                                # cannot tell: alive
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (0, "", ""))
    assert wd._alive(os.getpid(), "anything")
    assert not wd._alive(dead_pid(), "anything")


def test_r6_a_lock_json_with_an_empty_start_is_a_live_owner(tmp_path, monkeypatch, no_real_kills):
    monkeypatch.setattr(proc, "capture", PS(starts={os.getpid(): "now"}))
    root = tmp_path / "W"
    tok = token()
    live = root / KEY / f"web-{os.getpid()}-{tok}"
    _lock(live, os.getpid(), tok, procStart="")
    _old(live)
    wd.sweep(root)
    assert live.exists() and no_real_kills.sends == []


def test_r6_null_is_written_when_ps_cannot_tell(tmp_path, monkeypatch, no_real_kills):
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: (1, "", "ps: failed"))
    work = wd.acquire(tmp_path / "W", KEY, "web", 1)
    assert json.loads((Path(work.path) / "lock.json").read_text())["procStart"] is None
    work.close()


# --- what may be stopped (07 §7.2.2 step 2; the orchestrator's rules A and B) ---

def _stub_processes(monkeypatch, groups: dict, starts: dict, table: str = ""):
    """Fake pids: os-level reads (exists, group, start) answer from these tables; nothing real is touched."""
    me_group = wd._pgid(0)
    monkeypatch.setattr(wd, "_pid_exists", lambda pid: pid in groups)
    monkeypatch.setattr(wd, "_pgid", lambda pid: me_group if pid == 0 else groups.get(pid))
    ps = PS(table=table, starts=starts)
    monkeypatch.setattr(proc, "capture", ps)
    return ps


def test_recorded_children_are_stopped_by_group_only_while_they_are_the_same_process(monkeypatch, no_real_kills):
    rec = no_real_kills
    _stub_processes(monkeypatch, groups={4242: 4242, 4343: 4300, 4444: 4444, 4545: 4545},
                    starts={4242: "S1", 4343: "S2", 4444: "changed", 4545: ""})
    children = [{"pid": 4242, "procStart": "S1"},            # the same process, leads its group: stopped
                {"pid": 4343, "procStart": "S2"},            # no longer leads its own group
                {"pid": 4444, "procStart": "S3"},            # another process took the pid
                {"pid": 4545, "procStart": "S4"},            # ps cannot tell
                {"pid": 4646, "procStart": "S5"},            # gone
                {"pid": 1, "procStart": "S6"}, {"pid": "4242", "procStart": "S1"}, {"pid": 4747, "procStart": ""}]
    wd.stop(None, children, grace_s=0.2)
    assert rec.sends == [(4242, signal.SIGTERM, True), (4242, signal.SIGKILL, True)]


def test_s6_r1_an_unrelated_process_with_a_file_of_the_work_directory_open_is_not_stopped(tmp_path, monkeypatch,
                                                                                       no_real_kills):
    work_dir = tmp_path / "W" / KEY / f"web-{os.getpid()}-{token()}"
    tok = token()
    table = (f"5555 tail -f {work_dir}/logs/1.out\n5556 less {work_dir}/web/out/1.json\n"
             f"5557 node vitest.mjs run --config {work_dir}/web/vitest.mutate.config.mjs\n")
    ps = _stub_processes(monkeypatch, groups={5555: 5555, 5556: 5556, 5557: 5557}, starts={}, table=table)
    wd.stop(tok, [], grace_s=0.2)
    assert no_real_kills.sends == []
    assert ps.calls == [["ps", "-axo", "pid=,command="]]


@pytest.mark.parametrize("bad", ["python", "java", "", "jui.verify.mutate.run=", "abcdef0", "ABCDEF", "abc de",
                                 "abcde", "jui.verify.mutate.run=abcdeg", "-Dpython", None, 123])
def test_b_a_bare_word_or_a_malformed_token_never_reaches_a_signal(monkeypatch, no_real_kills, bad):
    table = "6000 python -Dpython\n6001 java -Djui.verify.mutate.run=\n6002 java -Djava\n6003 bash\n"
    ps = _stub_processes(monkeypatch, groups={6000: 6000, 6001: 6001, 6002: 6002, 6003: 6003}, starts={}, table=table)
    wd.stop(bad, [], grace_s=0.1)
    wd.kill_marked(bad, grace_s=0.1)
    assert wd._marker_pids(bad if isinstance(bad, str) else "") == []
    assert wd._marker_pids(f"jui.verify.mutate.run={bad}") == [] or bad in ("",)
    assert no_real_kills.sends == [] and all("-axo" not in c for c in ps.calls)


def test_b_the_marker_is_an_argv_element_not_a_substring(monkeypatch, no_real_kills):
    tok = token()
    marker = f"-Djui.verify.mutate.run={tok}"
    table = (f"7001 java -Xmx2g {marker} worker\n"                        # the JVM: an element equals it
             f"7002 gradlew -Dorg.gradle.jvmargs=-Xmx1g{marker}\n"        # ends with it (the client's jvmargs)
             f"7003 java {marker}0\n"                                     # a longer token: not ours
             f"7004 grep jui.verify.mutate.run={tok}\n"                    # no -D element
             f"7005 echo x{marker}y\n")                                    # a substring only
    _stub_processes(monkeypatch, groups={p: p for p in range(7001, 7006)}, starts={}, table=table)
    assert wd._marker_pids(f"jui.verify.mutate.run={tok}") == [7001, 7002]
    wd.stop(tok, [], grace_s=0.1)
    assert no_real_kills.sends == [(7001, signal.SIGTERM, False), (7002, signal.SIGTERM, False),
                                   (7001, signal.SIGKILL, False), (7002, signal.SIGKILL, False)]


def test_this_process_and_its_group_are_never_signalled(monkeypatch, no_real_kills):
    tok = token()
    own = wd._pgid(0)
    table = f"{os.getpid()} me -Djui.verify.mutate.run={tok}\n8001 sibling -Djui.verify.mutate.run={tok}\n"
    _stub_processes(monkeypatch, groups={os.getpid(): own, 8001: own}, starts={}, table=table)
    wd.stop(tok, [{"pid": os.getpid(), "procStart": "x"}], grace_s=0.1)
    assert no_real_kills.sends == []


def test_the_real_send_refuses_without_signalling(monkeypatch, no_real_kills):
    for pid in (0, 1, os.getpid(), -5, True, "123"):
        REAL["_send"](pid, signal.SIGTERM, True)
        REAL["_send"](pid, signal.SIGTERM, False)
    assert no_real_kills.refused == []


def test_children_are_recorded_while_they_run(tmp_path, no_real_kills):
    work = wd.acquire(tmp_path / "W", KEY, "web", 1)
    snapshots = []
    real_write = work._write_lock

    def write():
        real_write()
        snapshots.append(json.loads((Path(work.path) / "lock.json").read_text())["children"])

    work._write_lock = write
    res = proc.run_native(["sleep", "0.2"], cwd=tmp_path, env=dict(os.environ), timeout_sec=30,
                          stdout_path=tmp_path / "o", stderr_path=tmp_path / "e")
    assert res.exit == 0
    assert len(snapshots) == 2 and [c["pid"] for c in snapshots[0]] and snapshots[0][0]["procStart"]
    assert snapshots[1] == []
    work.close()
    assert proc.child_observer() is None


def test_an_interrupt_during_cleanup_still_removes_everything(tmp_path, monkeypatch, no_real_kills):
    rec = no_real_kills
    work = wd.acquire(tmp_path / "W", KEY, "ios", 1)
    sims = [f"SIM-{token()}", f"SIM-{token()}"]
    work.simulators[:] = sims
    rec.allowed.add(os.getpid())                               # the test signals itself, nothing else
    saved = proc.trap_interrupts()
    try:
        def delete(udid):
            rec.deleted.append(udid)
            if udid == sims[0]:
                os.kill(os.getpid(), signal.SIGINT)
        monkeypatch.setattr(wd, "_delete_simulator", delete)
        with pytest.raises(proc.Interrupted):
            work.close()
    finally:
        proc.restore_interrupts(saved)
    assert rec.deleted == sims and not Path(work.path).exists()


def test_r7_acquire_keeps_the_signals_held_for_the_caller(tmp_path, no_real_kills):
    work = wd.acquire(tmp_path / "W", KEY, "web", 1, keep_held=True)
    import signal as sg
    held = sg.pthread_sigmask(sg.SIG_BLOCK, [])
    assert sg.SIGINT in held and sg.SIGTERM in held and sg.SIGHUP in held
    work.release()
    assert sg.SIGINT not in sg.pthread_sigmask(sg.SIG_BLOCK, [])
    work.close()


def test_r7_an_interrupt_inside_acquire_leaves_no_work_directory(tmp_path, monkeypatch, no_real_kills):
    def boom(observer):
        if observer is not None:
            raise proc.Interrupted(2)
    monkeypatch.setattr(proc, "set_child_observer", boom)
    with pytest.raises(proc.Interrupted):
        wd.acquire(tmp_path / "W", KEY, "web", 1)
    assert not [p for p in (tmp_path / "W" / KEY).iterdir()]


def test_a_simulator_created_but_not_recorded_is_deleted_by_name(tmp_path, no_real_kills):
    rec = no_real_kills
    work = wd.acquire(tmp_path / "W", KEY, "ios", 1)
    lost, other = f"LOST-{token()}", f"OTHER-{token()}"
    rec.names.update({lost: work.simulator_name, other: f"jsonui-verify-mutate-{dead_pid()}-{token()}"})
    work.close()
    assert rec.deleted == [lost]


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


def test_s5_a_run_killed_hard_is_cleaned_by_the_next(tmp_path, monkeypatch, no_real_kills):
    """S5 with the signals recorded: the dead run's recorded child (same start, leads its group) and its marked
    JVM are stopped; the folder goes."""
    rec = no_real_kills
    dead, tok = dead_pid(), token()
    child = 9101
    table = f"9102 java -Djui.verify.mutate.run={tok}\n9103 java -Djui.verify.mutate.run={token()}\n"
    _stub_processes(monkeypatch, groups={child: child, 9102: 9102, 9103: 9103}, starts={child: "C"}, table=table)
    monkeypatch.setattr(wd, "KILL_GRACE_S", 0.1)
    stale = tmp_path / "W" / KEY / f"android-{dead}-{tok}"
    _lock(stale, dead, tok, children=[{"pid": child, "procStart": "C"}])
    work = wd.acquire(tmp_path / "W", KEY, "android", 1)
    assert not stale.exists()
    assert (child, signal.SIGTERM, True) in rec.sends and (9102, signal.SIGTERM, False) in rec.sends
    assert all(pid != 9103 for pid, _s, _g in rec.sends)
    work.close()


def test_the_real_kill_of_an_own_child(tmp_path, monkeypatch, no_real_kills):
    """The one test that sends real signals: only to a child this test started, checked to be its own."""
    rec = no_real_kills
    tok = token()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)",
                              f"-Djui.verify.mutate.run={tok}"], start_new_session=True)
    mine = {child.pid}
    try:
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(child.pid)], capture_output=True, text=True).stdout
        assert int(out.strip()) == os.getpid()

        def checked_send(pid, sig, group):
            assert pid in mine, pid                          # never anything but this test's own child
            rec.allowed.add(pid)
            REAL["_send"](pid, sig, group)

        monkeypatch.setattr(wd, "_send", checked_send)
        wd.kill_marked(tok, grace_s=5)
        assert child.wait(timeout=10) is not None
    finally:
        if child.poll() is None:
            rec.allowed.add(child.pid)
            child.kill()
            child.wait()


def test_links_inside_the_copy_and_the_write_check(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "work" / "clone"
    (src / "a").mkdir(parents=True)
    (src / "a" / "f.txt").write_text("x", encoding="utf-8")
    (src / "abs").symlink_to(src / "a" / "f.txt")                           # absolute, inside src
    (tmp_path / "shared.txt").write_text("s", encoding="utf-8")
    (src / "out").symlink_to(tmp_path / "shared.txt")                        # absolute, outside src
    (src / "rel_out").symlink_to("../shared.txt")                            # relative, outside src
    (src / "broken").symlink_to("../nowhere/x")                              # a broken link keeps its text
    dst.parent.mkdir()
    wd.clone_tree(src, dst, [], free_bytes=lambda: 10 ** 12)
    assert os.readlink(dst / "abs") == "a/f.txt"
    assert os.path.realpath(dst / "abs") == os.path.realpath(dst / "a" / "f.txt")
    assert os.readlink(dst / "out") == os.path.realpath(tmp_path / "shared.txt")
    assert os.readlink(dst / "rel_out") == os.path.realpath(tmp_path / "shared.txt")
    assert os.readlink(dst / "broken") == "../nowhere/x"
    cm = wd.CopyMap(src, dst, tmp_path)
    assert cm.to_copy("src/a/f.txt") == dst / "a" / "f.txt"
    from jsonui_test_cli.verify.mutate_types import JobFailed
    (src / "node_modules" / "pkg").mkdir(parents=True)                     # the copy links node_modules back
    (src / "node_modules" / "pkg" / "i.ts").write_text("x", encoding="utf-8")
    (dst / "node_modules").symlink_to(src / "node_modules")
    with pytest.raises(JobFailed) as e:
        cm.to_copy("src/node_modules/pkg/i.ts", screen="register")
    assert (e.value.screen, e.value.code) == ("register", "unsupported-config")
    assert "resolves outside the copy" in e.value.text


def test_tree_digest(tmp_path):
    _tree(tmp_path / "t")
    d0 = wd.tree_digest(tmp_path / "t")
    assert wd.tree_digest(tmp_path / "t") == d0
    (tmp_path / "t" / ".git" / "HEAD").write_text("y", encoding="utf-8")
    assert wd.tree_digest(tmp_path / "t") != d0
