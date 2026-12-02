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
_WORK_NAME = re.compile(r"^(web|android|ios)-(\d+)-([0-9a-f]{6})$")
ORPHAN_AGE_S = 600
KILL_GRACE_S = 10
MAX_FILES = 300_000
SPARE_BYTES = 15 * 10 ** 9
EXCLUDED_NAMES = {".git", ".gradle", ".kotlin", ".idea", "xcuserdata", "DerivedData", ".build"}
GRADLE_FILES = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")


def work_root() -> Path:
    """W (07 §7.2.1)."""
    value = os.environ.get(WORK_ENV)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / ".local" / "state" / "jsonui-test" / "verify-work"


def _utc() -> str:
    return proc.utc_now()


def _proc_start(pid: int) -> str:
    code, out, _err = proc.capture(["ps", "-o", "lstart=", "-p", str(pid)])
    return out.strip() if code == 0 else ""


def _alive(pid: int, started: str | None) -> bool:
    """A lock's owner is alive: the pid answers and (when recorded) started at the same time."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except (OverflowError, ValueError):
        return False
    return started is None or _proc_start(pid) == started


def _marked_pids(marker: str) -> list[int]:
    code, out, _err = proc.capture(["ps", "-axo", "pid=,command="])
    if code != 0:
        return []
    me = os.getpid()
    pids = []
    for line in out.splitlines():
        line = line.strip()
        pid_text, _sp, command = line.partition(" ")
        if marker in command and pid_text.isdigit() and int(pid_text) != me:
            pids.append(int(pid_text))
    return pids


def kill_marked(marker: str, grace_s: float = KILL_GRACE_S) -> None:
    """SIGTERM every process whose command line holds `marker`, SIGKILL what is left after `grace_s` (7.4.3)."""
    pids = _marked_pids(marker)
    if not pids:
        return
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
    deadline = time.monotonic() + grace_s
    left = pids
    while time.monotonic() < deadline:
        left = [p for p in left if _pid_exists(p)]
        if not left:
            return
        time.sleep(0.2)
    for pid in _marked_pids(marker):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _delete_simulator(udid: str) -> None:
    proc.capture(["xcrun", "simctl", "shutdown", udid])
    proc.capture(["xcrun", "simctl", "delete", udid])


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


def sweep(root: Path) -> None:
    """Steps 1-4 of 07 §7.2.2: what dead runs left under W (their marked processes, simulators, directories)."""
    root = Path(root)
    try:
        keys = [e for e in os.scandir(root) if e.is_dir(follow_symlinks=False)]
    except OSError:
        keys = []
    names = None
    for key in keys:
        try:
            works = [e for e in os.scandir(key.path) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for w in works:
            path = Path(w.path)
            lock = path / "lock.json"
            try:
                doc = json.loads(lock.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                doc = None
            if not isinstance(doc, dict):
                try:
                    age = time.time() - path.stat().st_mtime
                except OSError:
                    continue
                if age >= ORPHAN_AGE_S:
                    _remove(path)
                continue
            pid = doc.get("pid")
            if isinstance(pid, int) and _alive(pid, doc.get("procStart") if isinstance(doc.get("procStart"), str)
                                                else None):
                continue
            marker = doc.get("processMarker")
            if isinstance(marker, str) and marker:
                kill_marked(marker)
            sims = [u for u in (doc.get("simulators") or []) if isinstance(u, str)]
            if sims:
                if names is None:
                    names = _simulator_names()
                expected = f"{SIMULATOR_PREFIX}{pid}-{doc.get('token')}"
                for udid in sims:
                    if names.get(udid) == expected:
                        _delete_simulator(udid)
            _remove(path)
    if names is None:
        names = _simulator_names()
    for udid, name in names.items():
        m = _SIMULATOR_NAME.match(name)
        if m and not _pid_exists(int(m.group(1))):
            _delete_simulator(udid)


@dataclass
class Workdir:
    path: Path
    token: str
    pid: int
    platform: str
    simulators: list = field(default_factory=list)
    keep: bool = False
    _lock_cm: object = None
    _closed: bool = False

    @property
    def marker(self) -> str:
        return f"{MARKER_KEY}={self.token}"

    @property
    def simulator_name(self) -> str:
        return f"{SIMULATOR_PREFIX}{self.pid}-{self.token}"

    def _write_lock(self) -> None:
        from .. import __version__
        doc = {"pid": self.pid, "procStart": _proc_start(self.pid), "token": self.token, "platform": self.platform,
               "startedAt": _utc(), "tool": __version__, "processMarker": self.marker,
               "simulators": list(self.simulators)}
        tmp = self.path / f".lock.json.{self.pid}.tmp"
        tmp.write_text(json.dumps(doc) + "\n", encoding="utf-8")
        os.replace(tmp, self.path / "lock.json")

    def add_simulator(self, udid: str) -> None:
        """Record a simulator this run created (lock.json's `simulators`), so a later run can delete it."""
        if udid not in self.simulators:
            self.simulators.append(udid)
            self._write_lock()

    def kill_marked(self) -> None:
        """SIGTERM the processes whose command line holds this run's marker, SIGKILL after 10 s (7.4.3)."""
        kill_marked(self.marker)

    def close(self, out=None) -> None:
        """07 §15.2, in order; may be called more than once."""
        if self._closed:
            return
        self._closed = True
        out = out if out is not None else sys.stderr
        try:
            proc.kill_live()
            self.kill_marked()
            for udid in list(self.simulators):
                _delete_simulator(udid)
        finally:
            cm, self._lock_cm = self._lock_cm, None
            if cm is not None:
                cm.__exit__(None, None, None)
            if self.keep:
                print(f"verify mutate: kept {self.path}", file=out)
            elif not _remove(self.path):
                print(f"verify mutate: could not remove {self.path} — the next run removes it", file=out)


def acquire(root: Path, store_key: str, platform: str, lock_wait: int, *, base: Path | None = None,
            lock_name: str | None = None) -> Workdir:
    """07 §7.2.2: sweep W, take the tree lock (when `base` and `lock_name` are given; proc.LockBusy when another
    verify holds it), make the work directory and its lock.json."""
    root = Path(root)
    sweep(root)
    cm = None
    if base is not None and lock_name:
        cm = proc.lock(base, lock_name, lock_wait)
        cm.__enter__()
    try:
        parent = root / store_key
        os.makedirs(parent, mode=0o700, exist_ok=True)
        while True:
            token = secrets.token_hex(3)
            path = parent / f"{platform}-{os.getpid()}-{token}"
            try:
                os.mkdir(path, 0o700)
                break
            except FileExistsError:
                continue
        work = Workdir(path, token, os.getpid(), platform, _lock_cm=cm)
        work._write_lock()
        for d in ("logs", "tmp", "reach", "switch"):
            (path / d).mkdir(mode=0o700, exist_ok=True)
        return work
    except BaseException:
        if cm is not None:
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
                os.symlink(os.readlink(e.path), target)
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

    def to_copy(self, record_path: str) -> Path | None:
        """The file of the copy that stands for `record_path`; None when it is outside the copy."""
        a = os.path.realpath(self.original(record_path))
        src = os.path.realpath(self.src)
        if not (a == src or a.startswith(src + os.sep)):
            return None
        return self.clone / os.path.relpath(a, src)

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
        target = copy_map.to_copy(p) if copy_map is not None else None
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
