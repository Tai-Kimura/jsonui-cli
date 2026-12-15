"""verify run / verify mutate write each progress line flushed: with stdout on a file or a pipe (block-buffered),
a screen's line shows when it ends, not when the whole run does."""
from __future__ import annotations

import select
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from jsonui_test_cli import cli

ROOT = Path(__file__).resolve().parents[1]


class _Stream:
    def __init__(self):
        self.parts: list[str] = []
        self.flushes = 0

    def write(self, s):
        self.parts.append(s)
        return len(s)

    def flush(self):
        self.flushes += 1


def _capture(monkeypatch, module_path, func_name, result):
    seen = {}

    def fake(*args, progress=None, **kwargs):
        seen["progress"] = progress
        return result

    monkeypatch.setattr(f"{module_path}.{func_name}", fake)
    return seen


def _flushes(monkeypatch, progress, attr):
    stream = _Stream()
    monkeypatch.setattr(sys, attr, stream)
    progress("screen_a  passed")
    return stream


def test_verify_run_and_mutate_progress_flush_each_line(monkeypatch):
    from jsonui_test_cli.verify import mutate, run
    seen_run = _capture(monkeypatch, "jsonui_test_cli.verify.run", "run_verify", SimpleNamespace(exit=0))
    monkeypatch.setattr(run, "format_text", lambda s: [])
    cli.cmd_verify_run(SimpleNamespace(screens=None, platform=None, no_coverage=False, timeout=None, lock_wait=None,
                                       keep_temp=False, as_json=False))
    out = _flushes(monkeypatch, seen_run["progress"], "stdout")
    assert out.parts[0] == "screen_a  passed" and out.flushes >= 1

    seen_mut = _capture(monkeypatch, "jsonui_test_cli.verify.mutate", "run_mutate", SimpleNamespace(exit=0))
    monkeypatch.setattr(mutate.MutateOptions, "from_args", classmethod(lambda cls, a: None))
    cli.cmd_verify_mutate(SimpleNamespace(as_json=False))
    out = _flushes(monkeypatch, seen_mut["progress"], "stdout")
    assert out.parts[0] == "screen_a  passed" and out.flushes >= 1

    monkeypatch.setattr(mutate, "to_json", lambda r: {})
    monkeypatch.setattr(sys, "stdout", _Stream())          # the JSON goes here; the progress to stderr
    cli.cmd_verify_mutate(SimpleNamespace(as_json=True))
    err = _flushes(monkeypatch, seen_mut["progress"], "stderr")
    assert err.parts[0] == "screen_a  passed" and err.flushes >= 1


def test_a_progress_line_reaches_a_pipe_before_the_process_goes_on():
    """The child writes one line and then waits on its stdin: the line must be readable from the pipe while it
    waits (unflushed, it would sit in the child's buffer until it exits)."""
    code = ("import sys; from jsonui_test_cli import cli; cli._progress_out('screen_a  passed'); "
            "sys.stdin.readline()")
    child = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([child.stdout], [], [], 20)
        assert ready, "no progress line on the pipe while the process is still running"
        assert child.stdout.readline() == "screen_a  passed\n"
    finally:
        child.stdin.close()            # lets the child finish; only this test's own child is waited on
        child.wait(timeout=20)
