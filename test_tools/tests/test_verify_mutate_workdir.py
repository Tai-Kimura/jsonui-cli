"""07 §7.2 and §15: the work directory, the sweep, the throwaway copy, the path map, S5 and S8."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jsonui_test_cli.verify import proc, workdir as wd
from jsonui_test_cli.verify.record import sha256_file
from tests._verify_mutate_safety import FAKE, REAL, dead_pid, never_marker, token, udid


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

    def __init__(self, table="", starts=None, comm=None):
        self.table, self.starts, self.calls = table, starts or {}, []
        self.comm = comm                     # pid -> executable path (default: the command's first word)

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[-2:] == ["-axo", "pid=,command="]:
            return 0, self.table, ""
        if argv[-2:] == ["-axo", "pid=,comm="]:
            comm = self.comm if self.comm is not None else {
                int(line.split()[0]): line.split()[1] for line in self.table.splitlines() if len(line.split()) > 1}
            return 0, "".join(f"{pid} {path}\n" for pid, path in comm.items()), ""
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
    mine, other = udid(), udid()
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
    own = udid()
    assert work.add_simulator(own) and not work.add_simulator("all") and not work.add_simulator("booted")
    assert json.loads((Path(work.path) / "lock.json").read_text())["simulators"] == [own]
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
    sim = udid()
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

def _stub_processes(monkeypatch, groups: dict, starts: dict, table: str = "", comm=None):
    """Fake pids: os-level reads (exists, group, start) answer from these tables; nothing real is touched."""
    me_group = wd._pgid(0)
    monkeypatch.setattr(wd, "_pid_exists", lambda pid: pid in groups)
    monkeypatch.setattr(wd, "_group_exists", lambda pgid: pgid in groups.values())
    monkeypatch.setattr(wd, "_pgid", lambda pid: me_group if pid == 0 else groups.get(pid))
    ps = PS(table=table, starts=starts, comm=comm)
    monkeypatch.setattr(proc, "capture", ps)
    return ps


def test_recorded_children_are_stopped_by_group_only_while_they_are_the_same_process(monkeypatch, no_real_kills):
    rec = no_real_kills
    _stub_processes(monkeypatch, groups={(FAKE + 1): (FAKE + 1), (FAKE + 2): (FAKE + 3), (FAKE + 4): (FAKE + 4), (FAKE + 5): (FAKE + 5)},
                    starts={(FAKE + 1): "S1", (FAKE + 2): "S2", (FAKE + 4): "changed", (FAKE + 5): ""})
    children = [{"pid": (FAKE + 1), "procStart": "S1"},            # the same process, leads its group: stopped
                {"pid": (FAKE + 2), "procStart": "S2"},            # no longer leads its own group
                {"pid": (FAKE + 4), "procStart": "S3"},            # another process took the pid
                {"pid": (FAKE + 5), "procStart": "S4"},            # ps cannot tell
                {"pid": (FAKE + 6), "procStart": "S5"},            # gone
                {"pid": 1, "procStart": "S6"}, {"pid": str(FAKE + 1), "procStart": "S1"}, {"pid": (FAKE + 7), "procStart": ""}]
    wd.stop(None, children, grace_s=0.2)
    assert rec.sends == [((FAKE + 1), signal.SIGTERM, True), ((FAKE + 1), signal.SIGKILL, True)]


def test_s6_r1_an_unrelated_process_with_a_file_of_the_work_directory_open_is_not_stopped(tmp_path, monkeypatch,
                                                                                       no_real_kills):
    work = wd.acquire(tmp_path / "W", KEY, "web", 1)
    work_dir = work.path
    table = (f"{FAKE + 11} tail -f {work_dir}/logs/1.out\n{FAKE + 12} less {work_dir}/web/out/1.json\n"
             f"{FAKE + 13} node vitest.mjs run --config {work_dir}/web/vitest.mutate.config.mjs\n")
    ps = _stub_processes(monkeypatch, groups={FAKE + 11: FAKE + 11, FAKE + 12: FAKE + 12, FAKE + 13: FAKE + 13},
                         starts={}, table=table)
    work.kill_marked()                                   # this run's own token and (no) children
    assert no_real_kills.sends == []
    assert ps.calls == [["ps", "-axo", "pid=,command="]]          # nothing carries the marker: no second look
    work.close()                                         # still with the stand-ins: nothing is sent


@pytest.mark.parametrize("bad", ["python", "java", "", "jui.verify.mutate.run=", "abcdef0", "ABCDEF", "abc de",
                                 "abcde", "jui.verify.mutate.run=abcdeg", "-Dpython", None, 123])
def test_b_a_bare_word_or_a_malformed_token_never_reaches_a_signal(monkeypatch, no_real_kills, bad):
    table = (f"{FAKE} python -Dpython\n{FAKE + 1} java -Djui.verify.mutate.run=\n{FAKE + 2} java -Djava\n"
             f"{FAKE + 3} bash\n")
    ps = _stub_processes(monkeypatch, groups={FAKE + i: FAKE + i for i in range(4)}, starts={}, table=table)
    wd.stop(bad, [], grace_s=0.1)
    wd.kill_marked(bad, grace_s=0.1)
    assert wd._marker_pids(bad if isinstance(bad, str) else "") == []
    assert wd._marker_pids(f"jui.verify.mutate.run={bad}") == [] or bad in ("",)
    assert no_real_kills.sends == [] and all("-axo" not in c for c in ps.calls)


def test_b_the_marker_is_an_argv_element_not_a_substring(monkeypatch, no_real_kills):
    tok = token()
    marker = f"-Djui.verify.mutate.run={tok}"
    F = FAKE
    table = (f"{F + 1} /usr/lib/jvm/bin/java -Xmx2g {marker} worker\n"     # the JVM: an element equals it
             f"{F + 2} java -Xmx2g {marker}\n"                             # the same, java by its bare name
             f"{F + 3} gradlew -Dorg.gradle.jvmargs=-Xmx1g{marker}\n"      # ends with it: not equal
             f"{F + 4} sh -c 'echo {marker}'\n"                            # a shell holding the text
             f"{F + 5} grep -- {marker}\n"                                  # not java
             f"{F + 6} java {marker}0\n"                                   # a longer token: not ours
             f"{F + 7} javac {marker}\n")                                  # not java either
    _stub_processes(monkeypatch, groups={F + i: F + i for i in range(1, 8)}, starts={}, table=table)
    assert wd._marker_pids(f"jui.verify.mutate.run={tok}") == [F + 1, F + 2]
    wd.stop(tok, [], grace_s=0.1)
    assert no_real_kills.sends == [(F + 1, signal.SIGTERM, False), (F + 2, signal.SIGTERM, False),
                                   (F + 1, signal.SIGKILL, False), (F + 2, signal.SIGKILL, False)]


def test_this_process_and_its_group_are_never_signalled(monkeypatch, no_real_kills):
    tok = token()
    own = wd._pgid(0)
    table = f"{os.getpid()} java -Djui.verify.mutate.run={tok}\n{FAKE + 1} java -Djui.verify.mutate.run={tok}\n"
    _stub_processes(monkeypatch, groups={os.getpid(): own, FAKE + 1: own}, starts={}, table=table)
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
    sims = [udid(), udid()]
    work.simulators[:] = sims
    rec.names.update({s: work.simulator_name for s in sims})
    rec.allowed.add(os.getpid())                               # the test signals itself, nothing else
    saved = proc.trap_interrupts()
    try:
        def delete(udid):
            rec.deleted.append(udid)
            rec.names.pop(udid, None)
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
    lost, other = udid(), udid()
    rec.names.update({lost: work.simulator_name, other: f"jsonui-verify-mutate-{os.getpid()}-{token()}"})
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
    child = FAKE + 1
    table = f"{FAKE + 2} java -Djui.verify.mutate.run={tok}\n{FAKE + 3} java -Djui.verify.mutate.run={token()}\n"
    _stub_processes(monkeypatch, groups={child: child, FAKE + 2: FAKE + 2, FAKE + 3: FAKE + 3}, starts={child: "C"},
                    table=table)
    monkeypatch.setattr(wd, "KILL_GRACE_S", 0.1)
    stale = tmp_path / "W" / KEY / f"android-{dead}-{tok}"
    _lock(stale, dead, tok, children=[{"pid": child, "procStart": "C"}])
    work = wd.acquire(tmp_path / "W", KEY, "android", 1)
    assert not stale.exists()
    assert (child, signal.SIGTERM, True) in rec.sends and (FAKE + 2, signal.SIGTERM, False) in rec.sends
    assert all(pid != FAKE + 3 for pid, _s, _g in rec.sends)
    work.close()


def _sleeping_java(tmp_path: Path) -> Path:
    """`tmp_path/bin/java`: a tiny executable built with cc that ignores its arguments and sleeps 120 s.

    It was a symlink to sys.executable. A framework build of Python (Homebrew's on macOS) re-executes itself as
    `…/Python.app/Contents/MacOS/Python`, so the child's comm stopped being `java`, `_marker_pids` rightly did not
    pick it, and the test timed out waiting for a kill that was never sent. Real JVMs keep `java` as comm (checked
    on /usr/bin/java and four JDKs), so the selection is unchanged; only the stand-in had to stop moving."""
    cc = shutil.which("cc")
    if cc is None:
        if os.environ.get("CI"):
            pytest.fail("no C compiler (cc) on PATH: under CI this test needs one to build its stand-in java")
        pytest.skip("no C compiler (cc) on PATH: cannot build the stand-in java this test signals")
    src = tmp_path / "sleep.c"
    src.write_text("#include <unistd.h>\nint main(void) { sleep(120); return 0; }\n", encoding="utf-8")
    java = tmp_path / "bin" / "java"
    java.parent.mkdir()
    subprocess.run([cc, "-o", str(java), str(src)], check=True, capture_output=True, timeout=120)
    return java


def test_the_real_kill_of_an_own_child(tmp_path, monkeypatch, no_real_kills):
    """The one test that sends real signals: only to a child this test started, checked to be its own."""
    rec = no_real_kills
    tok = token()
    java = _sleeping_java(tmp_path)                          # a process whose executable is named java
    child = subprocess.Popen([str(java), f"-Djui.verify.mutate.run={tok}"], start_new_session=True)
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


# --- S1: the simulators (07 §7.2.2): one guarded path, nothing but this command's own devices ---

def test_s1_simulator_deletion_checks_its_target(tmp_path, no_real_kills):
    rec = no_real_kills
    work = wd.acquire(tmp_path / "W", KEY, "ios", 1)
    own, user, live, stale, lower = udid(), udid(), udid(), udid(), udid().lower()
    rec.names.update({own: work.simulator_name, user: f"iPhone 17 {token()}",
                      live: f"jsonui-verify-mutate-{os.getpid()}-{token()}",
                      stale: f"jsonui-verify-mutate-{dead_pid()}-{token()}", lower: work.simulator_name})
    for target in ("all", "booted", "ALL", "", "1234", f"{own} ", f"x{own}", own.replace("-", ""), None):
        if target is None:
            continue
        assert work.delete_simulator(target) is False and rec.deleted == [], target
    assert work.delete_simulator(user) is False                          # another name
    assert work.delete_simulator(live) is False                          # a live run's device
    assert work.delete_simulator(udid()) is False                        # not listed
    assert rec.deleted == []
    assert work.delete_simulator(own) is True and rec.deleted == [own]
    assert work.delete_simulator(stale) is True and rec.deleted == [own, stale]
    assert work.delete_simulator(lower) is True                         # lower-case hex is a UDID too
    work.close()


def test_s1_the_single_simctl_site_refuses_a_non_udid(monkeypatch, no_real_kills):
    calls = []
    monkeypatch.setattr(proc, "capture", lambda argv, **kw: calls.append(argv) or (0, "", ""))
    for bad in ("all", "booted", "", None, "ABC", f" {udid()}"):
        REAL["_delete_simulator"](bad)
    assert calls == []
    good = udid()
    REAL["_delete_simulator"](good)
    assert calls == [["xcrun", "simctl", "shutdown", good], ["xcrun", "simctl", "delete", good]]


def test_s1_the_sweep_rereads_the_list_and_checks_each_device(tmp_path, no_real_kills):
    rec = no_real_kills
    root = tmp_path / "W"
    pid, tok = dead_pid(), token()
    dead = root / KEY / f"ios-{pid}-{tok}"
    recorded_renamed, recorded_ok = udid(), udid()
    _lock(dead, pid, tok, simulators=["all", "booted", recorded_renamed, recorded_ok])
    abandoned, live_one = udid(), udid()
    rec.names.update({recorded_renamed: f"My iPhone {token()}", recorded_ok: f"jsonui-verify-mutate-{pid}-{tok}",
                      abandoned: f"jsonui-verify-mutate-{dead_pid() + 3}-{token()}",
                      live_one: f"jsonui-verify-mutate-{os.getpid()}-{token()}"})
    wd.sweep(root)
    assert sorted(rec.deleted) == sorted([recorded_ok, abandoned])


# --- recheck 3: X1, X2 ---

def test_x2_the_executable_is_read_from_comm_and_may_hold_spaces(monkeypatch, no_real_kills):
    tok = token()
    marker = f"-Djui.verify.mutate.run={tok}"
    F = FAKE
    studio = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/java"
    table = (f"{F + 1} {studio} -Xmx2g {marker}\n{F + 2} /usr/bin/javac {marker}\n{F + 3} ./gradlew {marker}\n"
             f"{F + 4} /bin/sh -c x {marker}\n{F + 5} grep {marker}\n{F + 6} java -Xmx1g {marker}\n")
    comm = {F + 1: studio, F + 2: "/usr/bin/javac", F + 3: "./gradlew", F + 4: "/bin/sh", F + 5: "grep", F + 6: "java"}
    _stub_processes(monkeypatch, groups={F + i: F + i for i in range(1, 7)}, starts={}, table=table, comm=comm)
    assert wd._marker_pids(f"jui.verify.mutate.run={tok}") == [F + 1, F + 6]


class _Groups:
    """os.killpg stand-in (over the net's guard): which groups exist, and every signal recorded."""

    def __init__(self, existing):
        self.existing, self.calls = set(existing), []

    def __call__(self, pgid, sig):
        self.calls.append((pgid, sig))
        if pgid not in self.existing:
            raise ProcessLookupError(pgid)


def test_x1_sigkill_reaches_a_verified_group_whose_leader_is_gone(monkeypatch, no_real_kills):
    groups = _Groups({FAKE + 1, FAKE + 2, os.getpgrp()})
    monkeypatch.setattr(os, "killpg", groups)
    send = REAL["_send"]
    verified = frozenset({FAKE + 1, os.getpgrp(), 1})
    send(FAKE + 1, signal.SIGKILL, True, verified)               # leader reaped: getpgid would fail; group is left
    send(FAKE + 2, signal.SIGKILL, True, verified)               # a group not seen at SIGTERM
    send(os.getpgrp(), signal.SIGKILL, True, verified)           # our own group
    send(1, signal.SIGKILL, True, verified)                      # pgid 1
    send(FAKE + 3, signal.SIGKILL, True, frozenset({FAKE + 3}))  # gone
    assert [c for c in groups.calls if c[1] != 0] == [(FAKE + 1, signal.SIGKILL)]


def test_x1_stop_sends_sigkill_to_the_group_after_its_leader_ended(monkeypatch, no_real_kills):
    rec = no_real_kills
    child = FAKE + 1
    _stub_processes(monkeypatch, groups={child: child}, starts={child: "S"})
    alive = {"leader": True}
    monkeypatch.setattr(wd, "_pid_exists", lambda pid: pid == child and alive["leader"])
    monkeypatch.setattr(wd, "_group_exists", lambda pgid: pgid == child)       # a member is left

    def send(pid, sig, group, verified=None):
        rec.sends.append((pid, sig, group, verified))
        alive["leader"] = False                                                 # the leader goes on SIGTERM
    monkeypatch.setattr(wd, "_send", send)
    wd.stop(None, [{"pid": child, "procStart": "S"}], grace_s=0.2)
    assert rec.sends == [(child, signal.SIGTERM, True, None), (child, signal.SIGKILL, True, frozenset({child}))]


def test_a_group_seen_gone_while_waiting_gets_no_sigkill(monkeypatch, no_real_kills):
    """A group that was empty once during the wait is not signalled again, even if its number exists again by
    the deadline (it could be an unrelated group reusing the id)."""
    rec = no_real_kills
    gone_once, stays = FAKE + 11, FAKE + 12
    _stub_processes(monkeypatch, groups={gone_once: gone_once, stays: stays},
                    starts={gone_once: "S", stays: "S"})
    checks = {gone_once: 0}

    def group_exists(pgid):
        if pgid == gone_once:
            checks[gone_once] += 1
            return checks[gone_once] != 1                       # gone at the first look, back afterwards
        return pgid == stays
    monkeypatch.setattr(wd, "_group_exists", group_exists)

    def send(pid, sig, group, verified=None):
        rec.sends.append((pid, sig, group, verified))
    monkeypatch.setattr(wd, "_send", send)
    wd.stop(None, [{"pid": gone_once, "procStart": "S"}, {"pid": stays, "procStart": "S"}], grace_s=0.5)
    kills = [s for s in rec.sends if s[1] == signal.SIGKILL]
    assert kills == [(stays, signal.SIGKILL, True, frozenset({stays}))]


def test_remove_inside_only_in_the_directory_acquire_made(tmp_path, no_real_kills):
    work = wd.acquire(tmp_path / "W", KEY, "web", 1)
    (Path(work.path) / "clone").mkdir()
    assert work.remove_inside("clone") and not (Path(work.path) / "clone").exists()
    for bad in ("", ".", "..", "a/b"):
        assert work.remove_inside(bad) is False
    real = work.path
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "clone").mkdir(parents=True)
    work.path = elsewhere                                      # not the directory acquire made
    assert work.remove_inside("clone") is False and (elsewhere / "clone").exists()
    link = tmp_path / "W" / KEY / f"web-{os.getpid()}-{token()}"
    link.symlink_to(elsewhere)
    work.path = link                                           # a link of the right form
    assert work.remove_inside("clone") is False and (elsewhere / "clone").exists()
    link.unlink()
    work.path = real
    work.close()


def test_the_net_refuses_killpg_of_this_process_group(no_real_kills):
    for target in (os.getpgrp(), os.getpid()):
        with pytest.raises(AssertionError):
            os.killpg(target, signal.SIGCONT)
    with pytest.raises(AssertionError):
        os.kill(os.getpid(), signal.SIGCONT)                    # not one of the interrupt signals
    assert len(no_real_kills.refused) == 3
    no_real_kills.refused.clear()


# --- (3) the Android builds' own Gradle daemon (07 §7.4.1 step 3, 7.4.3) ---

STUDIO_JAVA = "/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/java"


def _lstart(epoch: float) -> str:
    return time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(epoch))


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _daemon_log(work: Path, pid: int, version: str = "9.6.0") -> Path:
    log = work / wd.DAEMON_DIR / version / f"daemon-{pid}.out.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("daemon log\n", encoding="utf-8")
    return log


class DaemonPS:
    """proc.capture for (3): `ps -o comm=` / `ps -o lstart=` from `comm` / `starts`, `lsof … -p <pid> -Fn` from
    `opened` (pid -> paths); the -axo tables are empty. Every argv is recorded."""

    def __init__(self, comm=None, starts=None, opened=None, lsof_code=0):
        self.comm, self.starts, self.opened = comm or {}, starts or {}, opened or {}
        self.lsof_code, self.calls = lsof_code, []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[-2:] in (["-axo", "pid=,command="], ["-axo", "pid=,comm="]):
            return 0, "", ""
        pid = int(argv[-1]) if argv[-1].isdigit() else int(argv[argv.index("-p") + 1])
        if "comm=" in argv:
            return (0, self.comm[pid] + "\n", "") if pid in self.comm else (1, "", "")
        if "lstart=" in argv:
            return 0, self.starts.get(pid, "") + "\n", ""
        if argv[0] == "lsof":
            if self.lsof_code:
                return self.lsof_code, "", ""
            return 0, f"p{pid}\n" + "".join(f"n{p}\n" for p in self.opened.get(pid, [])), ""
        return 1, "", "not stubbed"


def _stub_daemons(monkeypatch, alive: set, **ps):
    me_group = wd._pgid(0)
    monkeypatch.setattr(wd, "_pid_exists", lambda pid: pid in alive)
    monkeypatch.setattr(wd, "_group_exists", lambda pgid: False)
    monkeypatch.setattr(wd, "_pgid", lambda pid: me_group if pid == 0 else pid)
    stub = DaemonPS(**ps)
    monkeypatch.setattr(proc, "capture", stub)
    return stub


def test_d1_the_pid_comes_from_the_name_of_a_regular_log_in_the_daemon_folder(tmp_path):
    work = tmp_path / f"android-1-{token()}"
    a = _daemon_log(work, FAKE + 1)
    b = _daemon_log(work, FAKE + 2, version="9.7.0")
    for name in ("daemon-0.out.log", "daemon-12x.out.log", f"daemon-{FAKE + 3}.out.log.bak", f"daemon-{FAKE + 4}.log",
                 "daemon--5.out.log", f"x-daemon-{FAKE + 6}.out.log"):
        (a.parent / name).write_text("", encoding="utf-8")
    (a.parent / f"daemon-{FAKE + 7}.out.log").symlink_to(a)                      # a link: not a log
    (a.parent / f"daemon-{FAKE + 8}.out.log").mkdir()                            # a folder: not a log
    (work / wd.DAEMON_DIR / "9.8.0").symlink_to(a.parent)                         # a linked version folder
    assert wd._daemon_logs(work) == [(FAKE + 1, a), (FAKE + 2, b)]
    linked = tmp_path / f"android-2-{token()}"
    linked.mkdir()
    (linked / wd.DAEMON_DIR).symlink_to(work / wd.DAEMON_DIR)                    # gradle-daemon itself a link
    assert wd._daemon_logs(linked) == [] and wd._daemon_logs(tmp_path / "none") == []


def test_d2_a_daemon_that_stays_gets_sigterm_then_sigkill_each_after_the_checks(tmp_path, monkeypatch, no_real_kills):
    work = tmp_path / "w"
    now = time.time()
    pid = FAKE + 21
    log = _daemon_log(work, pid)
    ps = _stub_daemons(monkeypatch, {pid}, comm={pid: STUDIO_JAVA}, starts={pid: _lstart(now - 30)},
                       opened={pid: ["/dev/null", str(log)]})
    wd.stop(token(), [], grace_s=0.3, daemons=(work, _iso(now - 60)))
    assert no_real_kills.sends == [(pid, signal.SIGTERM, False), (pid, signal.SIGKILL, False)]
    # the checks ran again before SIGKILL: lsof twice
    assert sum(1 for c in ps.calls if c[0] == "lsof") == 2


def test_d3_a_daemon_gone_after_sigterm_gets_no_sigkill(tmp_path, monkeypatch, no_real_kills):
    work = tmp_path / "w"
    now = time.time()
    pid = FAKE + 31
    log = _daemon_log(work, pid)
    alive = {pid}
    _stub_daemons(monkeypatch, alive, comm={pid: "java"}, starts={pid: _lstart(now - 5)}, opened={pid: [str(log)]})

    def send(p, sig, group, verified=None):
        no_real_kills.sends.append((p, sig, group))
        alive.discard(p)
    monkeypatch.setattr(wd, "_send", send)
    wd.stop(token(), [], grace_s=0.5, daemons=(work, _iso(now - 60)))
    assert no_real_kills.sends == [(pid, signal.SIGTERM, False)]


@pytest.mark.parametrize("case", ["gone", "javac", "gradlew", "before_run", "after_log", "not_open", "lsof_fails",
                                  "no_start", "no_run_start", "own_group"])
def test_d4_a_pid_that_is_not_this_daemon_any_more_is_never_signalled(tmp_path, monkeypatch, no_real_kills, capsys,
                                                                      case):
    work = tmp_path / "w"
    now = time.time()
    pid = FAKE + 41
    log = _daemon_log(work, pid)
    comm = {pid: {"javac": "/usr/bin/javac", "gradlew": "./gradlew"}.get(case, STUDIO_JAVA)}
    start = {"before_run": now - 120, "after_log": now + 60}.get(case, now - 30)
    starts = {pid: "" if case == "no_start" else _lstart(start)}
    opened = {pid: ["/dev/null"] if case == "not_open" else [str(log)]}
    _stub_daemons(monkeypatch, set() if case == "gone" else {pid}, comm=comm, starts=starts, opened=opened,
                  lsof_code=1 if case == "lsof_fails" else 0)
    if case == "own_group":
        monkeypatch.setattr(wd, "_pgid", lambda p: os.getpgrp())
    since = None if case == "no_run_start" else _iso(now - 60)
    wd.stop(token(), [], grace_s=0.2, daemons=(work, since))
    assert no_real_kills.sends == []
    err = capsys.readouterr().err
    if case == "gone":
        assert err == ""                                      # a daemon that ended by itself: nothing to say
    else:
        assert err.startswith(f"verify mutate: left process {pid} running (a Gradle daemon pid of {work}): ")


def test_d5_a_pid_taken_by_another_process_during_the_grace_gets_no_sigkill(tmp_path, monkeypatch, no_real_kills,
                                                                            capsys):
    work = tmp_path / "w"
    now = time.time()
    pid = FAKE + 51
    log = _daemon_log(work, pid)
    ps = _stub_daemons(monkeypatch, {pid}, comm={pid: "java"}, starts={pid: _lstart(now - 30)},
                       opened={pid: [str(log)]})

    def send(p, sig, group, verified=None):
        no_real_kills.sends.append((p, sig, group))
        ps.starts[p] = _lstart(now + 90)                     # the daemon went; a new process took its pid
        ps.opened[p] = []
    monkeypatch.setattr(wd, "_send", send)
    wd.stop(token(), [], grace_s=0.3, daemons=(work, _iso(now - 60)))
    assert no_real_kills.sends == [(pid, signal.SIGTERM, False)]
    assert "it started after its log was made" in capsys.readouterr().err


def test_d6_the_run_stops_its_daemon_at_kill_marked_and_close_and_starts_at_is_written_once(tmp_path, monkeypatch,
                                                                                           no_real_kills):
    work = wd.acquire(tmp_path / "W", KEY, "android", 1)
    try:
        doc = json.loads((Path(work.path) / "lock.json").read_text())
        first = doc["startedAt"]
        monkeypatch.setattr(wd, "_utc", lambda: "2099-01-01T00:00:00Z")
        assert work.add_simulator(udid())
        assert json.loads((Path(work.path) / "lock.json").read_text())["startedAt"] == first
        work.simulators.clear()
        pid = FAKE + 61
        log = _daemon_log(Path(work.path), pid)
        since = wd._utc_epoch(first)
        alive = {pid}
        _stub_daemons(monkeypatch, alive, comm={pid: "java"}, starts={pid: _lstart(since + 1)},
                      opened={pid: [str(log)]})

        def send(p, sig, group, verified=None):
            no_real_kills.sends.append((p, sig, group))
            alive.discard(p)
        monkeypatch.setattr(wd, "_send", send)
        work.kill_marked()                                         # what the engine does after a run's timeout
        assert no_real_kills.sends == [(pid, signal.SIGTERM, False)]
        alive.add(pid)                                             # a daemon up again for the next run
        work.close()                                               # the end of the run, and an interrupt's path
        assert no_real_kills.sends == [(pid, signal.SIGTERM, False)] * 2
        assert not Path(work.path).exists()
    finally:
        work.close()                                           # a failed check leaves no observer behind


def test_d7_the_sweep_stops_a_dead_run_s_daemon_by_its_lock_and_its_log(tmp_path, monkeypatch, no_real_kills):
    root = tmp_path / "W"
    now = time.time()
    owner, tok = dead_pid(), token()
    dead = root / KEY / f"android-{owner}-{tok}"
    _lock(dead, owner, tok, startedAt=_iso(now - 600))
    pid, reused = FAKE + 71, FAKE + 72
    log = _daemon_log(dead, pid)
    log2 = _daemon_log(dead, reused)
    alive = {pid, reused}
    _stub_daemons(monkeypatch, alive, comm={pid: "java", reused: "java"},
                  starts={pid: _lstart(now - 300), reused: _lstart(now + 120)},   # reused: started after its log
                  opened={pid: [str(log)], reused: [str(log2)]})
    real_exists = wd._pid_exists

    def exists(p):
        return p in alive if p >= FAKE else real_exists(p)
    monkeypatch.setattr(wd, "_pid_exists", exists)

    def send(p, sig, group, verified=None):
        no_real_kills.sends.append((p, sig, group))
        alive.discard(p)
    monkeypatch.setattr(wd, "_send", send)
    wd.sweep(root)
    assert no_real_kills.sends == [(pid, signal.SIGTERM, False)]
    assert not dead.exists()


@pytest.mark.parametrize("case", ["gone", "gone_between_checks", "alive"])
def test_d8_a_daemon_already_gone_is_not_reported_as_left_running_and_a_live_one_is_still_stopped(
        tmp_path, monkeypatch, no_real_kills, capsys, case):
    # as on the system: the group of a pid that has ended cannot be read (getpgid raises), so _pgid is None for it
    work = tmp_path / "w"
    now = time.time()
    pid = FAKE + 81
    log = _daemon_log(work, pid)
    alive = set() if case == "gone" else {pid}
    _stub_daemons(monkeypatch, alive, comm={pid: "java"}, starts={pid: _lstart(now - 30)}, opened={pid: [str(log)]})
    me_group = os.getpgrp()

    def pgid(p):
        if p == 0:
            return me_group
        if case == "gone_between_checks":
            alive.discard(p)                                # it ends right as its group is read
        return p if p in alive else None
    monkeypatch.setattr(wd, "_pgid", pgid)
    wd.stop(token(), [], grace_s=0.2, daemons=(work, _iso(now - 60)))
    err = capsys.readouterr().err
    if case == "alive":
        assert no_real_kills.sends[0] == (pid, signal.SIGTERM, False)
        assert err == ""
    else:
        assert no_real_kills.sends == []
        assert err == ""                                    # gone: no "left process … running" line
