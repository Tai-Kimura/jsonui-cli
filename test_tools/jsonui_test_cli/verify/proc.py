"""Process starts for `jsonui-test verify`.

The one place under verify/ that starts a process is the `subprocess.Popen`
inside `run_native`; every other module (record.py included) calls
`run_native` or `capture`. No shell is involved: argv goes through as a list,
so spaces and quotes inside an argument arrive unchanged.

This module also holds the per-run temporary directory (`new_run_dir`,
`sweep_stale`), the file locks (`lock`), the child environment (`child_env`)
and the interruption handling of `verify run` / `verify status` (06 §6, §15,
§16).
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


@dataclass
class NativeResult:
    argv: list[str]
    exit: int              # exit code; 124 on time-out, 128 + N when signal N ended it
    duration_ms: int
    timed_out: bool
    stdout_path: Path
    stderr_path: Path


#: Children still running, so an interrupted run can stop them.
_LIVE: set[subprocess.Popen] = set()

#: Told of each child run_native starts and finishes: observer("start" | "end", pid). verify mutate's work directory
#: records them in its lock.json so a later run can stop exactly them (07 §7.2.2).
_CHILD_OBSERVER = None


def set_child_observer(observer) -> None:
    global _CHILD_OBSERVER
    _CHILD_OBSERVER = observer


def child_observer():
    return _CHILD_OBSERVER


def _tell(event: str, pid: int) -> None:
    observer = _CHILD_OBSERVER
    if observer is not None:
        try:
            observer(event, pid)
        except Exception:   # the record is a help for the next run's clean-up; never fail the run for it
            pass

#: Where `capture` writes the outputs of its commands: <run dir>/capture once
#: `set_run_dir` was called, None otherwise (a fresh temporary folder per call).
CAPTURE_DIR: Path | None = None

_capture_count = 0


def set_run_dir(path: Path) -> None:
    """Point `capture` at <path>/capture (created 0o700) for the rest of the run."""
    global CAPTURE_DIR
    target = Path(path) / "capture"
    os.makedirs(target, mode=0o700, exist_ok=True)
    CAPTURE_DIR = target


def _group_left(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGTERM the child's process group, wait up to 10 s while the GROUP is left (the leader may end first while
    a member ignores SIGTERM), then SIGKILL the group. The group is this run's own child's (start_new_session):
    its id cannot be reused while any of it exists."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if proc.poll() is not None and not _group_left(proc.pid):
            return
        time.sleep(0.1)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()


def run_native(argv: list[str], *, cwd: Path, env: dict[str, str], timeout_sec: int,
               stdout_path: Path, stderr_path: Path) -> NativeResult:
    """Run argv in its own session with stdout / stderr written to the two files."""
    started = time.monotonic()
    timed_out = False
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        # No signal between starting the child and recording it in _LIVE (06 §16.1); the
        # child itself starts with the signals unblocked.
        held = hold_interrupts()
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, start_new_session=True,
                                    preexec_fn=_unblock_in_child if held is not None else None)
            _LIVE.add(proc)
            _tell("start", proc.pid)
        finally:
            release_interrupts(held)
        try:
            try:
                proc.wait(timeout=timeout_sec)
            except subprocess.TimeoutExpired:
                _kill_group(proc)
                timed_out = True
        finally:
            if proc.poll() is None:
                _kill_group(proc)
            _LIVE.discard(proc)
            _tell("end", proc.pid)
    duration_ms = int((time.monotonic() - started) * 1000)
    if timed_out:
        code = 124
    else:
        code = proc.returncode
        if code < 0:
            code = 128 - code
    return NativeResult(argv=list(argv), exit=code, duration_ms=duration_ms, timed_out=timed_out,
                        stdout_path=Path(stdout_path), stderr_path=Path(stderr_path))


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """A copy of os.environ with NO_COLOR=1, without FORCE_COLOR, and `extra` on top."""
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env.pop("FORCE_COLOR", None)
    if extra:
        env.update(extra)
    return env


def _capture_env() -> dict[str, str]:
    return child_env()


def _read_back(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def capture(argv: list[str], *, cwd: Path | None = None, timeout_sec: int = 120) -> tuple[int, str, str]:
    """Run a helper command (git, xcrun) through `run_native` and read its output back.

    Without a run directory each call writes 0.out / 0.err into its own
    `tempfile.mkdtemp(prefix="jsonui-verify-capture-")` folder and removes the
    folder afterwards; nothing is created under the record store. With one
    (`set_run_dir`), the call writes <CAPTURE_DIR>/<n>.out / <n>.err, n counting
    the calls of this process from 1, and leaves them for the run's cleanup.
    Returns (exit, stdout, stderr), decoded as UTF-8 with errors replaced.
    """
    global _capture_count
    run_cwd = Path(cwd) if cwd is not None else Path(os.curdir)
    if CAPTURE_DIR is None:
        folder = Path(tempfile.mkdtemp(prefix="jsonui-verify-capture-"))
        try:
            out, err = folder / "0.out", folder / "0.err"
            result = run_native(list(argv), cwd=run_cwd, env=_capture_env(), timeout_sec=timeout_sec,
                                stdout_path=out, stderr_path=err)
            return result.exit, _read_back(out), _read_back(err)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    _capture_count += 1
    out = CAPTURE_DIR / f"{_capture_count}.out"
    err = CAPTURE_DIR / f"{_capture_count}.err"
    result = run_native(list(argv), cwd=run_cwd, env=_capture_env(), timeout_sec=timeout_sec,
                        stdout_path=out, stderr_path=err)
    return result.exit, _read_back(out), _read_back(err)


# --- the per-run temporary directory (06 §6.1, §16.2) ---

_RUN_DIR_NAME = re.compile(r"^(run|status)-(\d+)-[0-9a-f]{6}$")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_dirs(*paths: Path) -> None:
    """Create each path in turn with mode 0o700, parents first; existing ones keep their mode.

    os.makedirs applies `mode` to the last component only, so the chain is
    walked one level at a time by the caller naming every level.
    """
    for path in paths:
        os.makedirs(path, mode=0o700, exist_ok=True)


def new_run_dir(base: Path, prefix: str) -> Path:
    """<base>/_tmp/<prefix>-<pid>-<6 hex>/ (0o700) with owner.json; prefix is "run" or "status"."""
    if prefix not in ("run", "status"):
        raise ValueError(f"not a run directory prefix: {prefix!r}")
    base = Path(base)
    make_dirs(base, base / "_tmp")
    while True:
        path = base / "_tmp" / f"{prefix}-{os.getpid()}-{secrets.token_hex(3)}"
        try:
            os.mkdir(path, mode=0o700)
            break
        except FileExistsError:
            continue
    argv = [os.path.basename(sys.argv[0]) if sys.argv else "jsonui-test", *sys.argv[1:]]
    (path / "owner.json").write_text(
        json.dumps({"pid": os.getpid(), "startedAt": utc_now(), "argv": argv}) + "\n",
        encoding="utf-8")
    return path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OverflowError:
        return False
    return True


def sweep_stale(base: Path, command: str) -> None:
    """Remove <base>/_tmp/{run,status}-<pid>-<hex> folders whose process is gone."""
    tmp = Path(base) / "_tmp"
    try:
        entries = sorted(os.scandir(tmp), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        m = _RUN_DIR_NAME.match(entry.name)
        if m is None or not entry.is_dir(follow_symlinks=False):
            continue
        if _alive(int(m.group(2))):
            continue
        try:
            shutil.rmtree(entry.path)
            print(f"{command}: removed a stale temporary directory ({entry.name})", file=sys.stderr)
        except OSError as e:
            print(f"{command}: could not remove {entry.path}: {e.strerror or e}", file=sys.stderr)


def clear_run_dir() -> None:
    """Point `capture` back at a temporary folder per call (the run directory is gone)."""
    global CAPTURE_DIR
    CAPTURE_DIR = None


# --- locks (06 §15.2) ---


class LockBusy(Exception):
    """Another verify holds the lock. args = (file name, pid or "unknown")."""

    def __init__(self, name: str, pid: str):
        super().__init__(name, pid)
        self.name = name
        self.pid = pid

    def __str__(self) -> str:
        return f"another verify holds {self.name} (pid {self.pid})"


def tree_id(app_dir) -> str:
    """06 §15.2 / §6.8: the first 16 hex digits of sha256(the app directory's real path) — the tree lock's name and
    the kept iOS DerivedData's folder."""
    import hashlib
    return hashlib.sha256(os.fsencode(os.path.realpath(app_dir))).hexdigest()[:16]


@contextmanager
def lock(base: Path, name: str, wait_sec: int) -> Iterator[None]:
    """An exclusive flock on <base>/_locks/<name>, tried once a second for wait_sec seconds."""
    base = Path(base)
    make_dirs(base, base / "_locks")
    path = base / "_locks" / name
    f = open(path, "a+", encoding="utf-8")
    try:
        deadline = time.monotonic() + max(0, wait_sec)
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockBusy(name, _lock_holder(path)) from None
                time.sleep(min(1.0, max(0.0, deadline - time.monotonic())) or 0.01)
        f.seek(0)
        f.truncate()
        f.write(json.dumps({"pid": os.getpid(), "startedAt": utc_now()}) + "\n")
        f.flush()
        yield
    finally:
        f.close()   # closing the descriptor releases the flock; the file stays


def _lock_holder(path: Path) -> str:
    try:
        pid = json.loads(path.read_text(encoding="utf-8")).get("pid")
    except (OSError, ValueError, AttributeError):
        return "unknown"
    return str(pid) if isinstance(pid, int) and not isinstance(pid, bool) else "unknown"


# --- interruption (06 §16.1) ---


class Interrupted(BaseException):
    """SIGINT / SIGTERM / SIGHUP arrived. args[0] is the signal number."""


_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


_INTERRUPTED = False


def _raise_interrupted(signum, _frame):
    """Raise Interrupted for the first of the three signals only: a second one (another kind, held and delivered
    together, or during the clean-up) does nothing, so one Interrupted ends the command with 128 + the first
    signal (07 §7.2.2)."""
    global _INTERRUPTED
    if _INTERRUPTED:
        return
    _INTERRUPTED = True
    raise Interrupted(signum)


def trap_interrupts() -> dict | None:
    """Raise Interrupted on the three signals (once). Returns the handlers to restore,
    or None off the main thread (where signal handlers cannot be set)."""
    global _INTERRUPTED
    _INTERRUPTED = False
    try:
        return {sig: signal.signal(sig, _raise_interrupted) for sig in _SIGNALS}
    except ValueError:
        return None


def ignore_interrupts(saved: dict | None) -> None:
    """During cleanup: a second signal must not leave half-removed folders."""
    if saved is None:
        return
    for sig in _SIGNALS:
        signal.signal(sig, signal.SIG_IGN)


def restore_interrupts(saved: dict | None) -> None:
    if saved is None:
        return
    for sig, handler in saved.items():
        signal.signal(sig, handler if handler is not None else signal.SIG_DFL)


def kill_live() -> None:
    """Stop every child still running (06 §16.1 step 1)."""
    for proc in list(_LIVE):
        if proc.poll() is None:
            _kill_group(proc)
        _LIVE.discard(proc)


# --- keeping the machine awake while a run goes (06 §16.4) ---

#: False only in this package's tests (tests/conftest.py), so a test of verify run / mutate starts no caffeinate;
#: test_verify_caffeinate.py turns it back on with Popen replaced.
KEEP_AWAKE = True
#: The caffeinate this process started, or None. Held apart from _LIVE: it is not in its own session (kill_live
#: signals groups), and it is never recorded for the sweep of a stale run (its -w ends it with this process).
_AWAKE: subprocess.Popen | None = None


def caffeinate_argv() -> list[str]:
    """Exactly this (06 §16.4): -i idle sleep, -s system sleep (on power), -w this process. No -d, no -u."""
    return ["caffeinate", "-i", "-s", "-w", str(os.getpid())]


def _on_macos() -> bool:
    """Where caffeinate exists. A test replaces this, not sys.platform (which other code reads)."""
    return sys.platform == "darwin"


def keep_awake(command: str) -> None:
    """Start caffeinate as a child, once, on macOS when it is on PATH. One stderr line and go on when it cannot
    start; off macOS nothing at all. Nothing of it goes into a record or --json."""
    global _AWAKE
    if not KEEP_AWAKE or not _on_macos() or _AWAKE is not None:
        return
    if shutil.which("caffeinate") is None:
        print(f"{command}: could not keep the machine awake (caffeinate is not on PATH) — going on", file=sys.stderr)
        return
    held = hold_interrupts()   # no signal between the start and holding it in _AWAKE (06 §16.1)
    try:
        try:
            _AWAKE = subprocess.Popen(caffeinate_argv(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL,
                                      preexec_fn=_unblock_in_child if held is not None else None)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"{command}: could not keep the machine awake ({e}) — going on", file=sys.stderr)
    finally:
        release_interrupts(held)


def stop_awake() -> None:
    """SIGTERM to that one PID (never a name or a group), and wait; SIGKILL to it after 5 s."""
    global _AWAKE
    p, _AWAKE = _AWAKE, None
    if p is None:
        return
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


_HELD = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def hold_interrupts():
    """Block the three signals (they stay pending); returns the mask to give back to
    `release_interrupts`. For the short windows of 06 §16.1."""
    try:
        return signal.pthread_sigmask(signal.SIG_BLOCK, _HELD)
    except (AttributeError, ValueError, OSError):
        return None


def release_interrupts(previous) -> None:
    if previous is None:
        return
    try:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    except (AttributeError, ValueError, OSError):
        pass


def _unblock_in_child() -> None:
    signal.pthread_sigmask(signal.SIG_UNBLOCK, _HELD)
