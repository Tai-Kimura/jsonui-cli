"""The work directory, the owner record, the throwaway copy and the clean-up of `verify mutate` (07 §7.2, §15).

- `work_root()`: W, the root of the work directories (JSONUI_TEST_VERIFY_WORK_DIR, else ~/.local/state/...).
- `acquire(W, store_key, platform, lock_wait, *, base, lock_name)`: sweeps what dead runs left under W, takes the
  tree lock (06 §15.2) and makes `W/<store key>/<platform>-<pid>-<token>/` with its `lock.json` (7.2.2).
- `Workdir`: `path`, `token`, `pid`, `marker`, `simulator_name`; `add_simulator`, `kill_marked`, `close`.
- `clone_tree(src, dst, exclude)`: the throwaway copy (7.2.3); `CopyMap` / `check_inputs`: the paths and the hashes
  of the copy (7.2.4).
- `tree_digest(root)`: the digest of a tree, byte for byte (15.1 S1).

Every process goes through proc.run_native / proc.capture. Only W and the given destination are written.
"""
from __future__ import annotations

import calendar
import ctypes
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import proc

WORK_ENV = "JSONUI_TEST_VERIFY_WORK_DIR"
MARKER_KEY = "jui.verify.mutate.run"
SIMULATOR_PREFIX = "jsonui-verify-mutate-"
_SIMULATOR_NAME = re.compile(r"^jsonui-verify-mutate-(\d+)-([0-9a-f]{6})$")
UDID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
_WORK_NAME = re.compile(r"^(web|android|ios)-(\d+)-([0-9a-f]{6})$")
ORPHAN_AGE_S = 600
KILL_GRACE_S = 10
MAX_FILES = 300_000
SPARE_BYTES = 15 * 10 ** 9
EXCLUDED_NAMES = {".git", ".gradle", ".kotlin", ".idea", "xcuserdata", "DerivedData", ".build"}
GRADLE_FILES = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
#: <work>/gradle-daemon: the registry of the Android builds' own Gradle daemon (engine_android.gradle_base); each
#: daemon writes <version>/daemon-<pid>.out.log there
DAEMON_DIR = "gradle-daemon"
_DAEMON_LOG = re.compile(r"^daemon-([1-9][0-9]{0,9})\.out\.log$")
#: ps prints whole seconds: a daemon may show a start up to this long after its log was made
DAEMON_START_SLACK_S = 2


def work_root() -> Path:
    """W (07 §7.2.1)."""
    value = os.environ.get(WORK_ENV)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / ".local" / "state" / "jsonui-test" / "verify-work"


def _inside(child: str, parent: str) -> bool:
    return child == parent or child.startswith(os.path.join(parent, ""))


def unusable_root(root: Path, app_dir: Path, clone_root: Path, base: Path) -> str | None:
    """Why W cannot be the work directory (07 §7.2.2), or None."""
    w = os.path.realpath(root)
    if w == os.path.realpath(os.sep):
        return "the filesystem root"
    if w == os.path.realpath(Path.home()):
        return "the home directory"
    for d in (app_dir, clone_root):
        d = os.path.realpath(d)
        if _inside(w, d) or _inside(d, w):
            return "inside the app or cloneRoot"
    b = os.path.realpath(base)
    if _inside(b, w):
        return "the verify store"
    return None


def _utc() -> str:
    return proc.utc_now()


#: ps's lstart text depends on the locale and the time zone: written and checked under these (07 §7.2.2 step 1).
PS_ENV = ["env", "LC_ALL=C", "TZ=UTC"]


def _proc_start(pid: int) -> str:
    """The process's start time as ps prints it under C / UTC; "" when ps cannot tell."""
    code, out, _err = proc.capture([*PS_ENV, "ps", "-o", "lstart=", "-p", str(int(pid))])
    return out.strip() if code == 0 else ""


def _alive(pid: int, started: str | None) -> bool:
    """A lock's owner is alive: the pid answers and (when recorded) started at the same time. A pid that answers
    but whose start ps cannot tell (ps failed or printed nothing) counts as alive; an empty or missing recorded
    start is no start (7.2.2)."""
    if not _pid_exists(pid):
        return False
    if not started:
        return True
    now = _proc_start(pid)
    return now == "" or now == started


def _group_exists(pgid: int) -> bool:
    """Signal 0 to a process group: whether any of it is left (nothing is sent)."""
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OverflowError, ValueError, TypeError, OSError):
        return False


def _pid_exists(pid: int) -> bool:
    """Signal 0: whether the pid answers (nothing is sent)."""
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OverflowError, ValueError, TypeError):
        return False


# --- stopping processes (07 §7.2.2 step 2, 7.4.3) ---
#
# Only two kinds of process are ever signalled, each checked at the kill site itself, whatever called it:
#  (1) a child that this run (or a dead run of this command) started through proc.run_native and recorded in
#      lock.json `children` with its start time: signalled by its process group, only while its pid still answers,
#      its start time (ps under C / UTC) still equals the non-empty recorded one and it still leads its own group;
#  (2) the Android build JVMs, which Gradle starts (they cannot be recorded): selected only when the marker
#      `jui.verify.mutate.run=<token>` fullmatches the 6-hex token form, their executable (ps comm, after the last
#      "/") is `java`, and an element of their ps command line split on whitespace equals
#      `-Djui.verify.mutate.run=<token>`. The token is the caller's own Workdir token or the token in a work
#      folder's name — never text read from a file.
#  (3) the Android builds' own Gradle daemon (07 §7.4.1 step 3): its pid is the one in the name of a log
#      <work>/gradle-daemon/<version>/daemon-<pid>.out.log (a regular file, no link on the way) of this run's work
#      directory or of a dead run's. Gradle hands the daemon its -D options outside its argv, so neither the
#      marker nor the work directory shows on its command line: the pid (which the system may have given to
#      another process since) is signalled only while, checked right before each signal, it answers, its
#      executable (ps comm, after the last "/") is `java`, it started (ps lstart, C / UTC) no earlier than the
#      run's lock.json `startedAt` and no later than its log was made (+ DAEMON_START_SLACK_S), and it holds that
#      very log open (lsof). A live pid that fails a check is left running, with one line on standard error.
# This process, its own group, pid 0 and pid 1 are never signalled. `_send` is the one place a signal leaves.

MARKER = re.compile(re.escape(MARKER_KEY) + r"=([0-9a-f]{6})")


def _pgid(pid: int) -> int | None:
    try:
        return os.getpgid(pid)
    except (OSError, OverflowError, ValueError, TypeError):
        return None


def _never(pid) -> bool:
    """Never signalled: not an int, pid 0 / 1, this process, a process of this process's group, or a pid whose
    group cannot be read."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1 or pid == os.getpid():
        return True
    group = _pgid(pid)
    return group is None or group == _pgid(0)


def _send(pid: int, sig: int, group: bool, verified: frozenset | None = None) -> None:
    """The only place a signal is sent: to `pid`'s group (`group`) or to `pid`. Refuses this process, its group,
    pid 0 / 1 and anything that is not an int.

    `verified` (the SIGKILL after the grace, 07 §7.2.2): the group ids checked at SIGTERM time. The group is then
    signalled even when its leader is gone (a member that ignored SIGTERM is left), checking the group id only:
    an int > 1, not this process's group, one of `verified`, and the group still exists."""
    if group and verified is not None:
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1 or pid == os.getpid():
            return
        if pid == os.getpgrp() or pid not in verified or not _group_exists(pid):
            return
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        return
    if _never(pid):
        return
    try:
        if group:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _marker_pids(marker: str) -> list[int]:
    """(2): the processes whose executable is `java` — `ps -axo pid=,comm=`: comm is everything after the pid, and
    its part after the last "/" is `java` (a path may hold spaces) — and whose `ps -axo pid=,command=` line, split
    on whitespace, has an element EQUAL to "-D" + marker. A marker that does not fullmatch
    jui.verify.mutate.run=<6 hex> selects nothing (ps is not even run)."""
    if not isinstance(marker, str) or not MARKER.fullmatch(marker):
        return []
    want = "-D" + marker
    code, out, _err = proc.capture(["ps", "-axo", "pid=,command="])
    if code != 0:
        return []
    marked = []
    for line in out.splitlines():
        pid_text, _sp, command = line.strip().partition(" ")
        if pid_text.isdigit() and want in command.split() and not _never(int(pid_text)):
            marked.append(int(pid_text))
    if not marked:
        return []
    code, out, _err = proc.capture(["ps", "-axo", "pid=,comm="])
    if code != 0:
        return []
    java = set()
    for line in out.splitlines():
        pid_text, _sp, comm = line.strip().partition(" ")
        if pid_text.isdigit() and comm.strip().rsplit("/", 1)[-1] == "java":
            java.add(int(pid_text))
    return [p for p in marked if p in java]


def _child_ok(child) -> bool:
    """(1): a recorded child that is still the same process and still leads its own group."""
    if not isinstance(child, dict):
        return False
    pid, start = child.get("pid"), child.get("procStart")
    if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(start, str) or not start:
        return False
    if _never(pid) or not _pid_exists(pid) or _pgid(pid) != pid:
        return False
    return _proc_start(pid) == start


def _daemon_logs(work) -> list[tuple[int, Path]]:
    """(3): (pid, log) of each daemon-<pid>.out.log in <work>/gradle-daemon/<version>/; nothing when the work
    directory, gradle-daemon or a version folder is a link, and no log that is not a regular file."""
    out: list[tuple[int, Path]] = []
    try:
        work = Path(work)
        base = work / DAEMON_DIR
        if os.path.islink(work) or os.path.islink(base) or not base.is_dir():
            return []
        for version in sorted(os.scandir(base), key=lambda e: e.name):
            if not version.is_dir(follow_symlinks=False):
                continue
            for log in sorted(os.scandir(version.path), key=lambda e: e.name):
                m = _DAEMON_LOG.fullmatch(log.name)
                if m and log.is_file(follow_symlinks=False):
                    out.append((int(m.group(1)), Path(log.path)))
    except (OSError, TypeError, ValueError):
        return out
    return out


def _lstart_epoch(text: str) -> float | None:
    """ps's lstart under C / UTC ("Thu Dec 17 16:53:22 2026") in seconds since the epoch."""
    try:
        return float(calendar.timegm(time.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y")))
    except (ValueError, AttributeError, TypeError):
        return None


def _utc_epoch(text) -> float | None:
    """lock.json's startedAt ("2026-12-17T16:53:22Z") in seconds since the epoch."""
    try:
        return float(calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ")))
    except (ValueError, TypeError):
        return None


def _comm_tail(pid: int) -> str:
    """The part after the last "/" of the process's executable (ps comm, which may hold spaces)."""
    code, out, _err = proc.capture(["ps", "-o", "comm=", "-p", str(int(pid))])
    return out.strip().rsplit("/", 1)[-1] if code == 0 else ""


def _holds_open(pid: int, path: Path) -> bool:
    """lsof: the process has `path` open."""
    code, out, _err = proc.capture(["lsof", "-n", "-P", "-a", "-p", str(int(pid)), "-Fn"])
    if code != 0:
        return False
    want = os.path.realpath(path)
    return any(line[:1] == "n" and os.path.realpath(line[1:]) == want for line in out.splitlines())


def _daemon_refusal(pid: int, log: Path, since) -> str | None:
    """(3), right before a signal: None when `pid` is still this daemon, else why not ("" when it is gone).
    A gone pid is told apart before _never: the group of a pid that has ended cannot be read, and _never would
    call it a process this command may not signal although nothing is left running (signal 0 is sent only to a
    pid above 1)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return "not a process this command may signal"
    if not _pid_exists(pid):
        return ""
    if _never(pid):
        # it may have ended between the two checks: its group is unreadable then, and nothing is left running
        return "" if not _pid_exists(pid) else "not a process this command may signal"
    if _comm_tail(pid) != "java":
        return "it is not java"
    started = _lstart_epoch(_proc_start(pid))
    if started is None:
        return "its start time cannot be read"
    if since is None:
        return "the run's start time is unknown"
    if started < since:
        return "it started before the run"
    try:
        st = os.stat(log, follow_symlinks=False)
    except OSError:
        return "its log is gone"
    made = getattr(st, "st_birthtime", None) or st.st_mtime
    if started > made + DAEMON_START_SLACK_S:
        return "it started after its log was made"
    if not _holds_open(pid, log):
        return "it does not hold the run's daemon log open"
    return None


def _say_left(work, pid: int, why: str) -> None:
    print(f"verify mutate: left process {pid} running (a Gradle daemon pid of {work}): {why}", file=sys.stderr)


def stop(token: str | None, children: list, grace_s: float = KILL_GRACE_S, daemons: tuple | None = None) -> None:
    """SIGTERM a run's processes — its recorded children (by group), the JVMs carrying its marker and, given
    `daemons` = (work directory, lock.json startedAt), the Gradle daemons of (3) — and SIGKILL what is left after
    `grace_s`. Every check is made again right before each signal."""
    marker = f"{MARKER_KEY}={token}" if isinstance(token, str) else ""
    logs: dict[int, Path] = {}
    since = None
    if daemons is not None:
        logs = dict(_daemon_logs(daemons[0]))
        since = _utc_epoch(daemons[1])

    def daemon_ok(pid) -> bool:
        why = _daemon_refusal(pid, logs[pid], since)
        if why:
            _say_left(daemons[0], pid, why)
        return why is None

    def targets():
        return [("child", c["pid"]) for c in children if _child_ok(c)] + \
            [("marker", p) for p in _marker_pids(marker)] + \
            [("daemon", p) for p in sorted(logs) if daemon_ok(p)]

    first = targets()
    if not first:
        return
    sent: list[tuple[str, int]] = []
    for kind, pid in first:
        if kind == "child" and not _child_ok(next(c for c in children if c.get("pid") == pid)):
            continue
        _send(pid, signal.SIGTERM, group=(kind == "child"))
        sent.append((kind, pid))

    def remaining(kind, pid):
        # a child's group, verified above, while it exists; a JVM or a daemon by its pid
        return _group_exists(pid) if kind == "child" else _pid_exists(pid)

    # A group seen gone even once while waiting leaves the SIGKILL set for good: its number could be reused by
    # an unrelated group before the deadline, and the last existence check alone would not tell them apart.
    # A daemon seen gone is dropped the same way.
    live = list(sent)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        live = [(kind, pid) for kind, pid in live if remaining(kind, pid)]
        if not live:
            return
        time.sleep(0.2)
    verified = frozenset(pid for kind, pid in live if kind == "child")
    for pid in sorted(verified):
        _send(pid, signal.SIGKILL, group=True, verified=verified)
    for pid in _marker_pids(marker):
        _send(pid, signal.SIGKILL, group=False)
    for pid in [p for kind, p in live if kind == "daemon"]:
        if daemon_ok(pid):
            _send(pid, signal.SIGKILL, group=False)


def kill_marked(token: str, grace_s: float = KILL_GRACE_S) -> None:
    """The JVMs carrying this run's marker (7.4.3)."""
    stop(token, [], grace_s)


def _delete_simulator(udid: str) -> None:
    """The only `simctl shutdown` / `simctl delete` of verify mutate. Called only by delete_simulator_guarded,
    and refuses anything that is not a UDID itself (simctl reads `all` / `booted` in that place)."""
    if not isinstance(udid, str) or not UDID.fullmatch(udid):
        return
    proc.capture(["xcrun", "simctl", "shutdown", udid])
    proc.capture(["xcrun", "simctl", "delete", udid])


def delete_simulator_guarded(udid: str | None, own_name: str | None) -> bool:
    """07 §7.2.2: shut down and delete one simulator this command created. `udid` must fullmatch the
    8-4-4-4-12 hex form (None: look the device up by `own_name`). The device list is read again right now; the
    device is deleted only when its name has the form jsonui-verify-mutate-<pid>-<token> and equals `own_name` or
    names a pid that is not alive. True when it was deleted."""
    if udid is not None and (not isinstance(udid, str) or not UDID.fullmatch(udid)):
        return False
    names = _simulator_names()
    if udid is None:
        if not own_name:
            return False
        udid = next((u for u, n in names.items() if n == own_name), None)
        if udid is None or not UDID.fullmatch(udid):
            return False
    name = names.get(udid)
    m = _SIMULATOR_NAME.fullmatch(name or "")
    if m is None:
        return False
    if name != own_name and _pid_exists(int(m.group(1))):
        return False
    _delete_simulator(udid)
    return True


def _simulator_names() -> dict[str, str]:
    """udid -> name of every simulator `xcrun simctl list devices -j` lists ({} without xcrun)."""
    if shutil.which("xcrun") is None:
        return {}
    code, out, _err = proc.capture(["xcrun", "simctl", "list", "devices", "-j"])
    if code != 0:
        return {}
    try:
        doc = json.loads(out)
    except ValueError:
        return {}
    names = {}
    for devices in (doc.get("devices") or {}).values():
        for d in devices or []:
            if isinstance(d, dict) and isinstance(d.get("udid"), str):
                names[d["udid"]] = str(d.get("name") or "")
    return names


def _remove(path: Path) -> bool:
    shutil.rmtree(path, ignore_errors=True)
    return not os.path.lexists(path)


def _remove_work(path: Path, root: Path) -> bool:
    """Remove a work directory: only W/<16 hex>/<platform>-<pid>-<token> itself, a real directory (not a link)
    whose real path is two levels under W's real path."""
    path = Path(path)
    if os.path.islink(path) or not path.is_dir() or not _WORK_NAME.fullmatch(path.name) \
            or not _STORE_KEY.fullmatch(path.parent.name):
        return False
    if os.path.realpath(path.parent.parent) != os.path.realpath(root):
        return False
    return _remove(path)


_STORE_KEY = re.compile(r"^[0-9a-f]{16}$")


def _trusted(doc, pid: int, token: str) -> bool:
    """A lock.json this run can act on: its pid and token are the directory's, its marker exactly the token's."""
    return isinstance(doc, dict) and doc.get("pid") == pid and doc.get("token") == token \
        and doc.get("processMarker") == f"{MARKER_KEY}={token}"


def sweep(root: Path) -> None:
    """Steps 1-4 of 07 §7.2.2: what dead runs of this command left under W (their processes, simulators,
    directories). Only W/<16 hex>/<platform>-<pid>-<token> directories are read or removed."""
    root = Path(root)
    try:
        keys = [e for e in os.scandir(root) if e.is_dir(follow_symlinks=False) and _STORE_KEY.match(e.name)]
    except OSError:
        keys = []
    for key in keys:
        try:
            works = [e for e in os.scandir(key.path) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for w in works:
            m = _WORK_NAME.match(w.name)
            if m is None:
                continue
            path = Path(w.path)
            pid, token = int(m.group(2)), m.group(3)
            try:
                doc = json.loads((path / "lock.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                doc = None
            if not _trusted(doc, pid, token):
                try:
                    age = time.time() - path.stat().st_mtime
                except OSError:
                    continue
                if age >= ORPHAN_AGE_S and not _pid_exists(pid):
                    _remove_work(path, root)
                continue
            if _alive(pid, doc.get("procStart") if isinstance(doc.get("procStart"), str) else None):
                continue
            # the token is the folder name's (checked by _WORK_NAME), never text from the file
            stop(token, [c for c in (doc.get("children") or []) if isinstance(c, dict)],
                 daemons=(path, doc.get("startedAt")))
            run_name = f"{SIMULATOR_PREFIX}{pid}-{token}"
            for udid in [u for u in (doc.get("simulators") or []) if isinstance(u, str)]:
                delete_simulator_guarded(udid, run_name)
            _remove_work(path, root)
    # step 4: devices of this command whose run is gone (the guarded path re-reads the list for each)
    for udid, name in _simulator_names().items():
        m = _SIMULATOR_NAME.fullmatch(name)
        if m and not _pid_exists(int(m.group(1))):
            delete_simulator_guarded(udid, None)


@dataclass
class Workdir:
    path: Path
    token: str
    pid: int
    platform: str
    simulators: list = field(default_factory=list)
    children: list = field(default_factory=list)   # [{"pid", "procStart"}] of run_native children not yet done
    keep: bool = False
    _lock_cm: object = None
    _closed: bool = False
    _observing: bool = False
    _held: object = None
    _start: object = False                          # this process's procStart, read once (None when ps failed)
    _real: str | None = None                        # the real path of the directory acquire made
    _started_at: str | None = None                  # lock.json startedAt: written once, at the first write

    @property
    def marker(self) -> str:
        return f"{MARKER_KEY}={self.token}"

    @property
    def simulator_name(self) -> str:
        return f"{SIMULATOR_PREFIX}{self.pid}-{self.token}"

    def _write_lock(self) -> None:
        from .. import __version__
        if self._start is False:
            self._start = _proc_start(self.pid) or None      # null when ps cannot tell (7.2.2)
        if self._started_at is None:
            self._started_at = _utc()
        doc = {"pid": self.pid, "procStart": self._start, "token": self.token, "platform": self.platform,
               "startedAt": self._started_at, "tool": __version__, "processMarker": self.marker,
               "simulators": list(self.simulators), "children": list(self.children)}
        tmp = self.path / f".lock.json.{self.pid}.tmp"
        tmp.write_text(json.dumps(doc) + "\n", encoding="utf-8")
        os.replace(tmp, self.path / "lock.json")

    def add_simulator(self, udid: str) -> bool:
        """Record a simulator this run created (lock.json's `simulators`), so a later run can delete it. A string
        that is not a UDID (8-4-4-4-12 hex) is not recorded (07 §7.2.2); False then."""
        if not isinstance(udid, str) or not UDID.fullmatch(udid):
            return False
        if udid not in self.simulators:
            self.simulators.append(udid)
            self._write_lock()
        return True

    def delete_simulator(self, udid: str | None) -> bool:
        """Shut down and delete this run's simulator `udid` (None: the device named this run's simulator_name),
        through the guarded path (07 §7.2.2). True when deleted."""
        return delete_simulator_guarded(udid, self.simulator_name)

    def remove_inside(self, name: str) -> bool:
        """Remove <work>/<name> (a direct child of this work directory, e.g. clone / web) and nothing else. This
        work directory must still be the one acquire made: a real directory (not a link) of the work-directory
        name form whose real path is the one recorded then."""
        if not name or "/" in name or name in (".", ".."):
            return False
        here = Path(self.path)
        if os.path.islink(here) or not here.is_dir() or not _WORK_NAME.fullmatch(here.name):
            return False
        if self._real is None or os.path.realpath(here) != self._real:
            return False
        target = here / name
        if os.path.islink(target):
            os.unlink(target)
            return True
        return _remove(target) if target.exists() else True

    def observe(self, event: str, pid: int) -> None:
        """proc.run_native's child hook: record a child at its start, drop it at its end (lock.json `children`).
        A child whose start ps cannot tell is not recorded (7.2.2)."""
        if self._observing or self._closed:
            return
        self._observing = True
        try:
            if event == "start":
                start = _proc_start(pid)
                if start:
                    self.children.append({"pid": pid, "procStart": start})
                    self._write_lock()
            elif event == "end":
                before = len(self.children)
                self.children = [c for c in self.children if c["pid"] != pid]
                if len(self.children) != before:
                    self._write_lock()
        finally:
            self._observing = False

    def release(self) -> None:
        """Give back the signals acquire(keep_held=True) left held; the caller calls it inside its try."""
        held, self._held = self._held, None
        proc.release_interrupts(held)

    def kill_marked(self) -> None:
        """SIGTERM this run's processes (its recorded children by group, the JVMs carrying its marker, its own
        Gradle daemons), SIGKILL after 10 s (7.2.2 step 2, 7.4.3)."""
        stop(self.token, list(self.children), daemons=(self.path, self._started_at))

    def close(self, out=None) -> None:
        """07 §15.2, in order, with the three signals held (7.2.2); may be called more than once."""
        if self._closed:
            return
        self._closed = True
        out = out if out is not None else sys.stderr
        held = proc.hold_interrupts()
        try:
            try:
                if proc.child_observer() == self.observe:
                    proc.set_child_observer(None)
                proc.kill_live()
                self.kill_marked()
                for udid in list(self.simulators):
                    self.delete_simulator(udid)
                if self.platform == "ios":
                    # a `simctl create` that ended before its UDID was recorded leaves a device by our name
                    self.delete_simulator(None)
            finally:
                cm, self._lock_cm = self._lock_cm, None
                if cm is not None:
                    cm.__exit__(None, None, None)
                if self.keep:
                    print(f"verify mutate: kept {self.path}", file=out)
                elif not _remove(self.path):   # this run's own directory, made by acquire
                    print(f"verify mutate: could not remove {self.path} — the next run removes it", file=out)
        finally:
            proc.release_interrupts(held)


def acquire(root: Path, store_key: str, platform: str, lock_wait: int, *, base: Path | None = None,
            lock_name: str | None = None, keep_held: bool = False) -> Workdir:
    """07 §7.2.2: sweep W, take the tree lock (when `base` and `lock_name` are given; proc.LockBusy when another
    verify holds it), make the work directory and its lock.json."""
    root = Path(root)
    sweep(root)
    cm = None
    work = None
    if base is not None and lock_name:
        cm = proc.lock(base, lock_name, lock_wait)
        cm.__enter__()
    try:
        parent = root / store_key
        os.makedirs(parent, mode=0o700, exist_ok=True)
        held = proc.hold_interrupts()   # from mkdir until lock.json is written (07 §7.2.2)
        try:
            while True:
                token = secrets.token_hex(3)
                path = parent / f"{platform}-{os.getpid()}-{token}"
                try:
                    os.mkdir(path, 0o700)
                    break
                except FileExistsError:
                    continue
            work = Workdir(path, token, os.getpid(), platform, _lock_cm=cm)
            work._real = os.path.realpath(path)
            work._write_lock()
            for d in ("logs", "tmp", "reach", "switch"):
                (path / d).mkdir(mode=0o700, exist_ok=True)
            proc.set_child_observer(work.observe)
        except BaseException:
            proc.release_interrupts(held)
            raise
        if keep_held:
            work._held = held        # still held: the caller releases inside its try (work.release(), 7.2.2)
        else:
            proc.release_interrupts(held)
        return work
    except BaseException:
        if work is not None:
            work.close(out=sys.stderr)   # an interrupt here leaves no work directory
        elif cm is not None:
            cm.__exit__(None, None, None)
        raise


# --- 07 §7.2.3 the throwaway copy ---


@dataclass
class CloneStats:
    files: int = 0
    copied_bytes: int = 0       # what shutil.copy2 wrote (not cloned)
    cloned: bool = True         # clonefile(2) was used for every file


class CloneFailed(Exception):
    code = "clone-failed"


def _clonefile():
    try:
        return ctypes.CDLL(None, use_errno=True).clonefile
    except (AttributeError, OSError):
        return None


def _excluded(entry: os.DirEntry, rel: str, siblings: set[str], extra: list[str]) -> bool:
    name = entry.name
    if name in EXCLUDED_NAMES or name.endswith(".xcresult"):
        return True
    if name == "build" and any(g in siblings for g in GRADLE_FILES):
        return True
    return any(x == name or x.strip("/") == rel for x in extra)


def _link_text(link: str, src: Path, dst: Path, target: str) -> str:
    """A link whose destination's real path is inside src points, relatively, at the same place in the copy; one
    pointing outside src points at its destination's real path; a broken one keeps its text (07 §7.2.3 step 2)."""
    text = os.readlink(link)
    real = os.path.realpath(link)
    if not os.path.lexists(real) or not os.path.exists(link):
        return text                       # a broken link keeps its text
    src_real = os.path.realpath(src)
    if _inside(real, src_real):
        mapped = os.path.join(str(dst), os.path.relpath(real, src_real))
        return os.path.relpath(mapped, os.path.dirname(target))
    return real                           # outside src: the destination's real (absolute) path


def clone_tree(src: Path, dst: Path, exclude: list[str], *, free_bytes=None) -> CloneStats:
    """The copy of `src` at `dst` (07 §7.2.3). Raises CloneFailed(text)."""
    src, dst = Path(src), Path(dst)
    stats = CloneStats()
    clone = _clonefile()
    use_clone = clone is not None
    stats.cloned = use_clone
    os.mkdir(dst, 0o700)

    def copy(a: str, b: str) -> None:
        nonlocal use_clone
        if use_clone:
            rc = clone(os.fsencode(a), os.fsencode(b), 0)
            if rc == 0:
                return
            err = ctypes.get_errno()
            if err in (errno.ENOTSUP, errno.EXDEV, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP)):
                use_clone = False
                stats.cloned = False
            else:
                raise OSError(err, os.strerror(err), a)
        shutil.copy2(a, b, follow_symlinks=False)
        stats.copied_bytes += os.lstat(b).st_size

    stack = [(src, dst, "")]
    while stack:
        here, there, rel = stack.pop()
        with os.scandir(here) as it:
            entries = sorted(it, key=lambda e: e.name)
        siblings = {e.name for e in entries}
        for e in entries:
            r = f"{rel}/{e.name}" if rel else e.name
            if _excluded(e, r, siblings, exclude):
                continue
            target = os.path.join(there, e.name)
            if e.name == "node_modules":
                os.symlink(os.path.abspath(e.path), target)
                continue
            if e.is_symlink():
                os.symlink(_link_text(e.path, src, dst, target), target)
            elif e.is_dir(follow_symlinks=False):
                os.mkdir(target)
                stack.append((Path(e.path), Path(target), r))
                continue
            elif e.is_file(follow_symlinks=False):
                stats.files += 1
                if stats.files > MAX_FILES:
                    raise CloneFailed(f"the copy would hold more than {MAX_FILES} files — add "
                                      "test.verify.mutate.cloneExclude")
                copy(e.path, target)
    free = free_bytes() if free_bytes is not None else shutil.disk_usage(dst).free
    need = stats.copied_bytes + SPARE_BYTES if stats.copied_bytes > 0 else SPARE_BYTES
    if free < need:
        raise CloneFailed(f"less than {need / 10 ** 9:.1f} GB free at {dst.parent} ({free / 10 ** 9:.1f} GB) — "
                          "the copy and its build need room")
    return stats


# --- 07 §7.2.4 paths and hashes of the copy ---


class CopyMap:
    """Record paths to the files of the copy. `src`: the copied directory (cloneRoot's real path)."""

    def __init__(self, src: Path, clone: Path, repo_root: Path):
        self.src, self.clone, self.repo_root = Path(src), Path(clone), Path(repo_root)

    def original(self, record_path: str) -> Path:
        """A(p) = normpath(repo_root / p)."""
        return Path(os.path.normpath(os.path.join(self.repo_root, record_path)))

    def _copy_path(self, record_path: str) -> Path | None:
        a = os.path.realpath(self.original(record_path))
        src = os.path.realpath(self.src)
        if not (a == src or a.startswith(src + os.sep)):
            return None
        return self.clone / os.path.relpath(a, src)

    def to_copy(self, record_path: str, screen: str | None = None) -> Path | None:
        """The file of the copy that stands for `record_path` (to write into); None when it is outside the copy.
        A file of the copy whose real path leaves the copy (through a link) raises JobFailed unsupported-config
        (07 §7.2.3, the check before writing)."""
        target = self._copy_path(record_path)
        if target is not None:
            real = os.path.realpath(target)
            if not _inside(real, os.path.realpath(self.clone)):
                from .mutate_types import JobFailed
                raise JobFailed(screen, "unsupported-config",
                                f"{record_path} resolves outside the copy ({real}) — it is reached through a link")
        return target

    def map_dir(self, path: Path) -> Path | None:
        """A directory of the tree (cfg.cwd) in the copy; None outside it."""
        a = os.path.realpath(path)
        src = os.path.realpath(self.src)
        if not (a == src or a.startswith(src + os.sep)):
            return None
        return self.clone / os.path.relpath(a, src)


def _sha(path) -> str | None:
    from .record import sha256_file
    try:
        return sha256_file(path)
    except OSError:
        return None


def check_inputs(run: dict, copy_map: CopyMap | None, repo_root: Path | None = None) -> list[str]:
    """The record paths of `run.inputs.files` whose file differs from the record (07 §7.2.4 steps 1-2): inside the
    copy the copy's file, outside it (or without a copy: web) the original. Byte order."""
    root = Path(repo_root) if repo_root is not None else (copy_map.repo_root if copy_map is not None else None)
    changed = []
    for f in ((run or {}).get("inputs") or {}).get("files") or []:
        p = f.get("path")
        target = copy_map._copy_path(p) if copy_map is not None else None
        if target is None:
            target = Path(os.path.normpath(os.path.join(root, p)))
        if _sha(target) != f.get("sha256"):
            changed.append(p)
    return sorted(changed, key=lambda s: s.encode("utf-8"))


# --- 15.1 S1 ---


def tree_digest(root: Path) -> str:
    """sha256 of (relative path, kind, size, st_mtime_ns, content sha256) of every entry under root, in path order;
    symbolic links are not followed (their target text counts)."""
    root = Path(root)
    rows = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            rel = os.path.relpath(p, root)
            if stat.S_ISLNK(st.st_mode):
                rows.append((rel, "link", os.readlink(p)))
            elif stat.S_ISDIR(st.st_mode):
                rows.append((rel, "dir", st.st_mtime_ns))
            else:
                with open(p, "rb") as f:
                    digest = hashlib.sha256(f.read()).hexdigest()
                rows.append((rel, "file", st.st_size, st.st_mtime_ns, digest))
    h = hashlib.sha256()
    for row in sorted(rows, key=lambda r: r[0].encode("utf-8", "surrogateescape")):
        h.update(repr(row).encode("utf-8", "surrogateescape") + b"\n")
    return h.hexdigest()
