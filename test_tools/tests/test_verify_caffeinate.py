"""06 §16.4: verify run and verify mutate keep the machine awake with a caffeinate child while they go.

subprocess.Popen is replaced: a call for caffeinate gets a fake process (a random PID that names no process here,
a record of the signals sent to it); every other call goes to the real Popen. No real caffeinate starts, and
nothing of the machine is searched or stopped (the 07 §15.4 net of tests/conftest.py is on for this file too).
"""
from __future__ import annotations

import json
import os
import random
import shutil
import signal
import subprocess
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, run, runners
from tests._verify_project import FakeWebRunner, coverage_b, isolate, make_project, raw_results

REAL_POPEN = subprocess.Popen
REAL_WHICH = shutil.which
LINE = "could not keep the machine awake"


class FakeCaffeinate:
    def __init__(self, argv, **kw):
        self.argv, self.kw = list(argv), kw
        self.pid = random.randrange(10_000_000, 20_000_000)   # past any PID this machine hands out
        self.signals: list[tuple[int, int]] = []
        self.returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append((self.pid, sig))
        self.returncode = -sig

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.send_signal(signal.SIGKILL)


@pytest.fixture
def started(monkeypatch):
    """Keep-awake on, as outside the tests; caffeinate found on PATH; the fakes it started, in order."""
    made: list[FakeCaffeinate] = []

    def popen(argv, *a, **kw):
        if isinstance(argv, (list, tuple)) and argv and argv[0] == "caffeinate":
            made.append(FakeCaffeinate(argv, **kw))
            return made[-1]
        return REAL_POPEN(argv, *a, **kw)

    monkeypatch.setattr(proc, "KEEP_AWAKE", True)
    monkeypatch.setattr(proc.subprocess, "Popen", popen)
    monkeypatch.setattr(proc.shutil, "which", lambda name, *a, **kw: "/usr/bin/caffeinate" if name == "caffeinate"
                        else REAL_WHICH(name, *a, **kw))
    monkeypatch.setattr(proc, "_on_macos", lambda: True)
    return made


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = make_project(tmp_path / "app")
    monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
        root, results=lambda job: raw_results(root, statuses={}), exit_code=0, coverage=coverage_b(root)))
    return root


def _verify(app):
    return run.run_verify(app, screens=["register"], platforms=["web"], coverage=True, timeout=None, lock_wait=1,
                          keep_temp=False, progress=None)


def _awake_during_execute(started) -> list:
    """What was running when the pair ran: a fake started and not yet signalled."""
    seen = []
    runners.RUNNERS["web"].on_execute = lambda job: seen.append([(f.pid, f.signals[:]) for f in started])
    return seen


# --- (a) the argv, and when it starts ---

def test_a_on_macos_verify_run_starts_exactly_this_caffeinate_before_the_first_platform(app, started):
    seen = _awake_during_execute(started)
    assert _verify(app).exit == 0
    assert len(started) == 1
    assert started[0].argv == ["caffeinate", "-i", "-s", "-w", str(os.getpid())]
    assert "-d" not in started[0].argv and "-u" not in started[0].argv
    assert seen == [[(started[0].pid, [])]]          # running while the pair ran


# --- (b) stopped: SIGTERM to that PID only, at a normal end and at an interrupt ---

def test_b_a_normal_end_sends_sigterm_to_that_pid_only(app, started):
    assert _verify(app).exit == 0
    assert started[0].signals == [(started[0].pid, signal.SIGTERM)]
    assert proc._AWAKE is None


@pytest.mark.parametrize("sig,code", [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_b_an_interrupt_sends_sigterm_to_that_pid_only(app, started, sig, code):
    runners.RUNNERS["web"].on_execute = lambda job: os.kill(os.getpid(), sig)
    assert _verify(app).exit == code
    assert [f.signals for f in started] == [[(started[0].pid, signal.SIGTERM)]]
    assert proc._AWAKE is None


def test_b_one_that_ended_by_itself_is_not_signalled(app, started):
    def end(job):
        started[0].returncode = 0
    runners.RUNNERS["web"].on_execute = end
    assert _verify(app).exit == 0
    assert started[0].signals == []


# --- (c) off macOS: nothing ---

def test_c_off_macos_nothing_starts_and_nothing_is_said(app, started, monkeypatch, capsys):
    monkeypatch.setattr(proc, "_on_macos", lambda: False)
    assert _verify(app).exit == 0
    assert started == [] and LINE not in capsys.readouterr().err


# --- (d) cannot start: one line, the same exit and record ---

def _record(app) -> dict:
    found = sorted(app.parent.rglob("*.run.json"))
    assert len(found) == 1, found
    doc = json.loads(found[0].read_text(encoding="utf-8"))
    found[0].unlink()
    return doc


def _without_times(doc):
    if isinstance(doc, dict):
        return {k: _without_times(v) for k, v in doc.items()
                if k not in ("at", "startedAt", "finishedAt", "durationMs", "ms", "phases", "timings")}
    if isinstance(doc, list):
        return [_without_times(v) for v in doc]
    return doc


@pytest.mark.parametrize("why", ["not on PATH", "start fails"])
def test_d_when_it_cannot_start_one_line_and_the_run_goes_on_unchanged(app, started, monkeypatch, capsys, why):
    monkeypatch.setattr(proc, "KEEP_AWAKE", False)
    plain = _verify(app)
    plain_doc, plain_json = _record(app), run.to_json(plain)
    capsys.readouterr()

    monkeypatch.setattr(proc, "KEEP_AWAKE", True)
    if why == "not on PATH":
        monkeypatch.setattr(proc.shutil, "which", lambda name, *a, **kw: None if name == "caffeinate"
                            else REAL_WHICH(name, *a, **kw))
        reason = "caffeinate is not on PATH"
    else:
        def popen(argv, *a, **kw):
            if argv and argv[0] == "caffeinate":
                raise OSError(13, "Permission denied")
            return REAL_POPEN(argv, *a, **kw)
        monkeypatch.setattr(proc.subprocess, "Popen", popen)
        reason = "Permission denied"
    summary = _verify(app)
    err = capsys.readouterr().err
    said = [x for x in err.splitlines() if LINE in x]
    assert len(said) == 1 and said[0].startswith("verify run: could not keep the machine awake (")
    assert reason in said[0] and said[0].endswith(") — going on")
    assert summary.exit == plain.exit == 0
    assert _without_times(run.to_json(summary)) == _without_times(plain_json)
    assert _without_times(_record(app)) == _without_times(plain_doc)
    assert "caffeinate" not in json.dumps(run.to_json(summary)) and proc._AWAKE is None


# --- (e) verify mutate too ---

def _mutate(tmp_path, monkeypatch, on_platform):
    """run_mutate up to the platforms (test_verify_mutate_flow's _main_world), the platform step replaced."""
    def start(self):
        self.store = SimpleNamespace(dir=str(tmp_path), repo_root=str(tmp_path), key="0" * 16)
        self.mcfg = SimpleNamespace(budget_minutes=1, screen_budget_minutes={"web": 0})
        self.plan = SimpleNamespace(platforms=["web"])

    def pairs(self):
        p = mt.Pair("s", "web", mt.PairReport("s", "web"), cfg=object())
        p.report.state = "ready"
        return [p]

    monkeypatch.setattr(mt._Run, "start", start)
    monkeypatch.setattr(mt._Run, "pairs", pairs)
    monkeypatch.setattr(mt.vconfig, "load", lambda app, p: object())
    monkeypatch.setattr(mt, "check_preconditions", lambda pair, store, o, app: None)
    monkeypatch.setattr(mt._Run, "_budget_left", lambda self: True)
    monkeypatch.setattr(mt._Run, "_platform", lambda self, name, ready: on_platform())
    return mt.run_mutate(tmp_path, mt.MutateOptions(screens=["s"]), progress=lambda line: None)


def test_e_verify_mutate_starts_it_before_the_first_pair_and_stops_it(tmp_path, monkeypatch, started):
    seen = []
    _mutate(tmp_path, monkeypatch, lambda: seen.append([(f.argv, f.signals[:]) for f in started]))
    assert seen == [[(["caffeinate", "-i", "-s", "-w", str(os.getpid())], [])]]
    assert started[0].signals == [(started[0].pid, signal.SIGTERM)] and proc._AWAKE is None


def test_e_verify_mutate_interrupted_stops_it(tmp_path, monkeypatch, started):
    report = _mutate(tmp_path, monkeypatch, lambda: os.kill(os.getpid(), signal.SIGINT))
    assert report.exit == 130
    assert [f.signals for f in started] == [[(started[0].pid, signal.SIGTERM)]] and proc._AWAKE is None


def test_e_verify_mutate_says_its_own_line_when_it_cannot_start(tmp_path, monkeypatch, started, capsys):
    monkeypatch.setattr(proc.shutil, "which", lambda name, *a, **kw: None if name == "caffeinate"
                        else REAL_WHICH(name, *a, **kw))
    _mutate(tmp_path, monkeypatch, lambda: None)
    said = [x for x in capsys.readouterr().err.splitlines() if LINE in x]
    assert said == ["verify mutate: could not keep the machine awake (caffeinate is not on PATH) — going on"]
    assert started == []
