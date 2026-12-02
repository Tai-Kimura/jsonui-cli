"""The safety net of the tests that reach verify mutate's clean-up (07 §15.4).

tests/conftest.py applies it (autouse `no_real_kills`) to every test of a module whose name holds `verify`,
`mutate` or `cli`; only a test marked `real_processes` (the end-to-end tests that run the real tools) is left
out. For every other such test
- workdir._send (the one place verify mutate sends a signal), _delete_simulator and _simulator_names are recorders;
- os.kill / os.killpg refuse any real signal (anything but 0) unless the target is a process whose parent is this
  process (checked with ps at that moment), a live child of proc.run_native, or in `allowed`; os.kill may send this
  process SIGINT / SIGTERM / SIGHUP; os.killpg never signals this process's own group or pid. Anything else raises
  AssertionError.
A broken safety check therefore turns a test red; it never stops a process of the machine.

Fixture values come from `token()` / `never_marker()`: per-test random, so they cannot name a real process,
device or another test's child.
"""
from __future__ import annotations

import os
import secrets
import signal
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


#: The signals a test may send to itself with os.kill (the interrupts the clean-up tests simulate).
SELF_SIGNALS = {signal.SIGINT, signal.SIGTERM, signal.SIGHUP}


def _child_of_this(pid) -> bool:
    """A process (or group leader) whose parent is this process, other than this process's own group — checked
    with ps right now, so only what the test started itself can be signalled."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1 or pid == os.getpid() or pid == os.getpgrp():
        return False
    import subprocess
    out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return out.isdigit() and int(out) == os.getpid()


def install(monkeypatch):
    """Put the net in place for one test (conftest.py's autouse `no_real_kills` calls this)."""
    rec = SimpleNamespace(sends=[], deleted=[], names={}, allowed=set(), refused=[])
    monkeypatch.setattr(wd, "_send", lambda pid, sig, group, verified=None: rec.sends.append((pid, sig, group)))
    def deleted(udid):
        rec.deleted.append(udid)
        rec.names.pop(udid, None)               # a deleted device leaves the list, as with simctl
    monkeypatch.setattr(wd, "_delete_simulator", deleted)
    monkeypatch.setattr(wd, "_simulator_names", lambda: dict(rec.names))

    def refuse(name, pid, sig):
        rec.refused.append((name, pid, sig))
        raise AssertionError(f"un-patched {name}({pid}, {sig}) during a verify mutate test")

    def kill(pid, sig):
        if sig == 0 or pid in rec.allowed or pid in _live_children() or _child_of_this(pid) \
                or (pid == os.getpid() and sig in SELF_SIGNALS):
            return REAL["kill"](pid, sig)
        refuse("os.kill", pid, sig)

    def killpg(pgid, sig):
        if sig != 0 and (pgid == os.getpgrp() or pgid == os.getpid()):
            refuse("os.killpg", pgid, sig)            # this process's own group: never
        if sig == 0 or pgid in rec.allowed or pgid in _live_children() or _child_of_this(pgid):
            return REAL["killpg"](pgid, sig)
        refuse("os.killpg", pgid, sig)

    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(os, "killpg", killpg)
    return rec
