"""The safety net of the tests that reach verify mutate's clean-up (07 §15.4).

tests/conftest.py applies it (autouse `no_real_kills`) to every test of a module whose name holds `verify`,
`mutate` or `cli`; only a test marked `real_processes` (the end-to-end tests that run the real tools) is left
out. For every other such test
- workdir._send (the one place verify mutate sends a signal), _delete_simulator and _simulator_names are recorders;
- os.kill / os.killpg refuse any real signal (anything but 0) unless the target is this process, a process whose
  parent is this process (checked with ps at that moment), a live child of proc.run_native, or in `allowed` —
  they raise AssertionError instead.
A broken safety check therefore turns a test red; it never stops a process of the machine.

Fixture values come from `token()` / `never_marker()`: per-test random, so they cannot name a real process,
device or another test's child.
"""
from __future__ import annotations

import os
import secrets
import uuid
from types import SimpleNamespace

from jsonui_test_cli.verify import proc
from jsonui_test_cli.verify import workdir as wd

REAL = {"_send": wd._send, "_delete_simulator": wd._delete_simulator, "_simulator_names": wd._simulator_names,
        "kill": os.kill, "killpg": os.killpg}


def token() -> str:
    """A run token (6 hex digits, the form the work folders use), random per call."""
    return secrets.token_hex(3)


def udid() -> str:
    """A simulator UDID (8-4-4-4-12 hex), random per call."""
    return str(uuid.uuid4()).upper()


#: Fake pids for stubbed process tables: above macOS's pid range, so a broken stub can only meet ESRCH.
FAKE = 4_200_000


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


def _own(pid) -> bool:
    """This test process itself, or a process (or group leader) whose parent is this process — checked with ps
    right now, so only what the test started itself can be signalled."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    if pid == os.getpid():
        return True
    import subprocess
    out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return out.isdigit() and int(out) == os.getpid()


def install(monkeypatch):
    """Put the net in place for one test (conftest.py's autouse `no_real_kills` calls this)."""
    rec = SimpleNamespace(sends=[], deleted=[], names={}, allowed=set(), refused=[])
    monkeypatch.setattr(wd, "_send", lambda pid, sig, group: rec.sends.append((pid, sig, group)))
    def deleted(udid):
        rec.deleted.append(udid)
        rec.names.pop(udid, None)               # a deleted device leaves the list, as with simctl
    monkeypatch.setattr(wd, "_delete_simulator", deleted)
    monkeypatch.setattr(wd, "_simulator_names", lambda: dict(rec.names))

    def guard(real, name):
        def call(pid, sig):
            if sig != 0 and pid not in rec.allowed and pid not in _live_children() and not _own(pid):
                rec.refused.append((name, pid, sig))
                raise AssertionError(f"un-patched {name}({pid}, {sig}) during a verify mutate test")
            return real(pid, sig)
        return call

    monkeypatch.setattr(os, "kill", guard(REAL["kill"], "os.kill"))
    monkeypatch.setattr(os, "killpg", guard(REAL["killpg"], "os.killpg"))
    return rec
