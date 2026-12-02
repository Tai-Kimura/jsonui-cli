"""The safety net of the tests that reach verify mutate's clean-up (07 §15.4).

Import `no_real_kills` into a test module and it is autouse there: for every test of the module
- workdir._send (the one place verify mutate sends a signal), _delete_simulator and _simulator_names are recorders;
- os.kill / os.killpg refuse any real signal (anything but 0) to a pid that is neither in `allowed` (children the
  test started itself and checked) nor a live child of proc.run_native — they raise AssertionError instead.
A broken safety check therefore turns a test red; it never stops a process of the machine.

Fixture values come from `token()` / `never_marker()`: per-test random, so they cannot name a real process,
device or another test's child.
"""
from __future__ import annotations

import os
import secrets
import uuid
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import proc
from jsonui_test_cli.verify import workdir as wd

REAL = {"_send": wd._send, "_delete_simulator": wd._delete_simulator, "_simulator_names": wd._simulator_names,
        "kill": os.kill, "killpg": os.killpg}


def token() -> str:
    """A run token (6 hex digits, the form the work folders use), random per call."""
    return secrets.token_hex(3)


def never_marker() -> str:
    """A process marker that is not of the token form (so it can select nothing), random per call."""
    return f"jui.verify.mutate.run=never-{uuid.uuid4().hex}"


def dead_pid() -> int:
    """A pid no process has now."""
    for pid in range(4_000_000, 4_100_000, 7919):
        try:
            REAL["kill"](pid, 0)
        except ProcessLookupError:
            return pid
        except (PermissionError, OverflowError):
            continue
    raise RuntimeError("no free pid found")


def _live_children() -> set[int]:
    return {p.pid for p in list(proc._LIVE)}


@pytest.fixture(autouse=True)
def no_real_kills(monkeypatch):
    rec = SimpleNamespace(sends=[], deleted=[], names={}, allowed=set(), refused=[])
    monkeypatch.setattr(wd, "_send", lambda pid, sig, group: rec.sends.append((pid, sig, group)))
    monkeypatch.setattr(wd, "_delete_simulator", rec.deleted.append)
    monkeypatch.setattr(wd, "_simulator_names", lambda: dict(rec.names))

    def guard(real, name):
        def call(pid, sig):
            if sig != 0 and pid not in rec.allowed and pid not in _live_children():
                rec.refused.append((name, pid, sig))
                raise AssertionError(f"un-patched {name}({pid}, {sig}) during a verify mutate test")
            return real(pid, sig)
        return call

    monkeypatch.setattr(os, "kill", guard(REAL["kill"], "os.kill"))
    monkeypatch.setattr(os, "killpg", guard(REAL["killpg"], "os.killpg"))
    yield rec
    assert rec.refused == [], rec.refused
