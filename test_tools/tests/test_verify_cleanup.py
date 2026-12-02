"""The per-run directory, its cleanup, interruption and the tree lock (06 §6.1, §15.2, §16, §21.9)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import signal

import pytest

from jsonui_test_cli.verify import proc, run, runners
from tests._verify_project import FakeWebRunner, coverage_b, isolate, make_project, raw_results


@pytest.fixture
def base(tmp_path, monkeypatch):
    b = tmp_path / "base"
    isolate(monkeypatch, b)
    return b


@pytest.fixture
def app(tmp_path, base, monkeypatch):
    root = make_project(tmp_path / "app")
    monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
        root, results=lambda job: raw_results(root, statuses={}), exit_code=0, coverage=coverage_b(root)))
    return root


def _verify(app, **kw):
    args = dict(screens=["register"], platforms=["web"], coverage=True, timeout=None, lock_wait=1,
                keep_temp=False, progress=None)
    args.update(kw)
    return run.run_verify(app, **args)


def _left(base):
    tmp = base / "_tmp"
    return sorted(p.name for p in tmp.iterdir()) if tmp.is_dir() else []


def test_stale_directories_are_swept(app, base, capsys):
    dead = base / "_tmp" / "run-999999-abcdef"
    mine = base / "_tmp" / f"run-{os.getpid()}-123456"
    status_dead = base / "_tmp" / "status-999998-abcdef"
    for d in (dead, mine, status_dead):
        d.mkdir(parents=True)
    assert _verify(app).exit == 0
    assert _left(base) == [mine.name]
    err = capsys.readouterr().err
    assert "verify run: removed a stale temporary directory (run-999999-abcdef)" in err
    assert "verify run: removed a stale temporary directory (status-999998-abcdef)" in err


def test_run_directory_layout_and_removal(app, base):
    seen = {}

    def look(job):
        seen["run"] = job.run_dir
        seen["owner"] = json.loads((job.run_dir / "owner.json").read_text())
        seen["mode"] = oct(os.stat(job.run_dir).st_mode & 0o777)
        seen["capture"] = proc.CAPTURE_DIR

    runners.RUNNERS["web"].on_execute = look
    assert _verify(app).exit == 0
    assert seen["run"].name.startswith(f"run-{os.getpid()}-")
    assert seen["owner"]["pid"] == os.getpid()
    assert seen["mode"] == "0o700"
    assert seen["capture"] == seen["run"] / "capture"
    assert _left(base) == []
    assert proc.CAPTURE_DIR is None


def test_removed_after_an_exception(app, base):
    def boom(job):
        raise RuntimeError("boom")

    runners.RUNNERS["web"].on_execute = boom
    with pytest.raises(RuntimeError):
        _verify(app)
    assert _left(base) == []


@pytest.mark.parametrize("sig,code", [(signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)])
def test_interrupt(app, base, sig, code):
    def stop(job):
        os.kill(os.getpid(), sig)

    runners.RUNNERS["web"].on_execute = stop
    summary = _verify(app)
    assert summary.exit == code
    assert _left(base) == []
    assert not any(p.name.endswith(".run.json") for p in base.rglob("*.run.json"))
    assert signal.getsignal(signal.SIGINT) is not proc._raise_interrupted


def test_keep_temp(app, base, capsys):
    assert _verify(app, keep_temp=True).exit == 0
    kept = _left(base)
    assert len(kept) == 1 and kept[0].startswith("run-")
    assert f"verify run: kept {base / '_tmp' / kept[0]}" in capsys.readouterr().err


def test_tree_lock_busy(app, base, capsys):
    digest = hashlib.sha256(os.fsencode(os.path.realpath(app))).hexdigest()[:16]
    (base / "_locks").mkdir(parents=True)
    path = base / "_locks" / f"tree-{digest}-web.lock"
    with open(path, "a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        summary = _verify(app)
    assert summary.exit == 2
    err = capsys.readouterr().err
    assert f"another verify holds tree-{digest}-web.lock" in err
    assert _left(base) == []


def test_lock_writes_its_holder(tmp_path):
    with proc.lock(tmp_path, "x.lock", 0):
        doc = json.loads((tmp_path / "_locks" / "x.lock").read_text())
        assert doc["pid"] == os.getpid()
        with pytest.raises(BlockingIOError):
            with open(tmp_path / "_locks" / "x.lock", "a+") as other:
                fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert (tmp_path / "_locks" / "x.lock").exists()


def test_lock_busy_names_the_pid(tmp_path):
    (tmp_path / "_locks").mkdir()
    path = tmp_path / "_locks" / "y.lock"
    path.write_text(json.dumps({"pid": 4242}))
    with open(path, "a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        with pytest.raises(proc.LockBusy) as e:
            with proc.lock(tmp_path, "y.lock", 0):
                pass
    assert str(e.value) == "another verify holds y.lock (pid 4242)"


def test_child_env():
    os.environ["FORCE_COLOR"] = "1"
    try:
        env = proc.child_env({"A": "b"})
    finally:
        del os.environ["FORCE_COLOR"]
    assert env["NO_COLOR"] == "1" and "FORCE_COLOR" not in env and env["A"] == "b"


def test_held_signals_wait_and_children_start_unblocked(tmp_path):
    """B4 (§16.1): a held signal is delivered on release; a child started meanwhile prints its own
    signal mask, and the three signals are not blocked in it."""
    import sys
    saved = proc.trap_interrupts()
    try:
        held = proc.hold_interrupts()
        try:
            os.kill(os.getpid(), signal.SIGTERM)       # pending, not raised yet
            out = tmp_path / "mask.txt"
            res = proc.run_native([sys.executable, "-c", "import signal; print(' '.join(str(int(s)) for s in "
                                   "signal.pthread_sigmask(signal.SIG_BLOCK, [])))"],
                                  cwd=tmp_path, env=proc.child_env(), timeout_sec=30, stdout_path=out,
                                  stderr_path=tmp_path / "err.txt")
            assert res.exit == 0
        except proc.Interrupted:
            raise AssertionError("the signal was not held")
        blocked = {int(x) for x in out.read_text().split()}
        assert not blocked & {int(signal.SIGINT), int(signal.SIGTERM), int(signal.SIGHUP)}, blocked
        with pytest.raises(proc.Interrupted) as e:
            proc.release_interrupts(held)
        assert e.value.args[0] == signal.SIGTERM
    finally:
        proc.restore_interrupts(saved)


def test_an_interrupt_inside_new_run_dir_leaves_no_directory(app, base, monkeypatch):
    real = proc.utc_now
    fired = []

    def now():
        if not fired:
            fired.append(1)
            os.kill(os.getpid(), signal.SIGINT)   # while new_run_dir writes owner.json
        return real()
    monkeypatch.setattr(proc, "utc_now", now)
    summary = _verify(app)
    assert fired and summary.exit == 130
    assert _left(base) == []


# --- the recheck's N4: a command of one pair that cannot be started is that pair's cannot_start ---

def test_a_pair_whose_command_cannot_start(app, base):
    def nope(job):
        raise runners.PairCannotStart("cannot start ./gradlew: Permission denied")

    runners.RUNNERS["web"].on_execute = nope
    summary = _verify(app)
    (plat,) = summary.platforms
    (pair,) = plat.screens
    assert (pair.verdict, pair.notes) == ("cannot_start", ["cannot start ./gradlew: Permission denied"])
    assert _left(base) == []


@pytest.mark.parametrize("cls", ["AndroidRunner", "IosRunner"])
def test_native_execute_makes_a_tool_that_cannot_start_the_pairs(monkeypatch, cls):
    runner = getattr(runners, cls)()

    def boom(job):
        raise runners.PlatformCannotStart("cannot start xcrun: No such file or directory")

    monkeypatch.setattr(runner, "_execute", boom)
    with pytest.raises(runners.PairCannotStart) as e:
        runner.execute(object())
    assert e.value.args[0] == "cannot start xcrun: No such file or directory"


# --- the recheck's N3: the simulator's shutdown holds SIGINT, SIGTERM and SIGHUP, and releases them ---

@pytest.mark.parametrize("fails", [None, OSError("no xcrun"), RuntimeError("x")])
def test_the_shutdown_holds_the_three_signals(monkeypatch, fails):
    seen = {}

    def capture(argv, **kw):
        seen["argv"] = argv
        seen["blocked"] = signal.pthread_sigmask(signal.SIG_BLOCK, [])
        if fails is not None:
            raise fails
        return 0, "", ""

    monkeypatch.setattr(runners, "_capture", capture)
    before = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    runners._shutdown_uninterrupted("U1")
    assert seen["argv"] == ["xcrun", "simctl", "shutdown", "U1"]
    assert {signal.SIGINT, signal.SIGTERM, signal.SIGHUP} <= set(seen["blocked"])
    assert signal.pthread_sigmask(signal.SIG_BLOCK, []) == before
    assert signal.getsignal(signal.SIGINT) is not signal.SIG_IGN


def test_a_signal_during_the_shutdown_is_not_lost(monkeypatch):
    got = []
    previous = signal.signal(signal.SIGHUP, lambda *a: got.append("hup"))
    try:
        def capture(argv, **kw):
            os.kill(os.getpid(), signal.SIGHUP)   # comes while held: pending, the shutdown goes on
            got.append("shutdown done")
            return 0, "", ""

        monkeypatch.setattr(runners, "_capture", capture)
        runners._shutdown_uninterrupted("U1")
        assert got == ["shutdown done", "hup"]
    finally:
        signal.signal(signal.SIGHUP, previous)
