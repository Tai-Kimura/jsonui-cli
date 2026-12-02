"""Process starts for `jsonui-test verify`.

The one place under verify/ that starts a process is the `subprocess.Popen`
inside `run_native`; every other module (record.py included) calls
`run_native` or `capture`. No shell is involved: argv goes through as a list,
so spaces and quotes inside an argument arrive unchanged.

The per-run temporary directory, the locks and the per-platform environment
are added to this module by `verify run` (the names and shapes below stay).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path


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


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGTERM the child's process group, wait up to 10 s, then SIGKILL it."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=10)
        return
    except subprocess.TimeoutExpired:
        pass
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
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, start_new_session=True)
        _LIVE.add(proc)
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
    duration_ms = int((time.monotonic() - started) * 1000)
    if timed_out:
        code = 124
    else:
        code = proc.returncode
        if code < 0:
            code = 128 - code
    return NativeResult(argv=list(argv), exit=code, duration_ms=duration_ms, timed_out=timed_out,
                        stdout_path=Path(stdout_path), stderr_path=Path(stderr_path))


def _capture_env() -> dict[str, str]:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    env.pop("FORCE_COLOR", None)
    return env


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
