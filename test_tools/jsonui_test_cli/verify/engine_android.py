"""The Android engine of verify mutate (07 §7.4).

All mutants of a platform go behind the switch in a throwaway copy and are compiled once; each run then starts the
unit-test task with the control file saying which mutant is on. Every process is started through proc.run_native /
proc.capture; the user's tree is never written; the user's Gradle daemons are never stopped.

What it takes from the others (07 §1.2, agreed with workdir.py and mutate.py):
- workdir: `Workdir` (path, token, pid, marker, kill_marked(), close()), `clone_tree`, `CopyMap`, `check_inputs`.
- render(job, dropped) -> {record path: switched text}; recover(errors, attempt, dropped) -> new `dropped` or None
  (07 §7.6, mutator.py). `dropped` is theirs; this engine only hands it back.
"""
from __future__ import annotations

import math
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from . import mutant_switch as ms
from .mutate_types import CompileError, Job, JobFailed, RunResult, TestRef, Verdict

BUILD_TIMEOUT_S = 2700
LOG_TAIL = 4000
TIMEOUT_MARK = "org.junit.runners.model.TestTimedOutException"
#: 07 §7.4.1 step 3: an option of test.verify.android.gradleArgs that would move the copy's builds off their own daemon
DAEMON_IGNORED = ("verify mutate: [android] {arg} in test.verify.android.gradleArgs is ignored in the copy: its builds "
                  "use a Gradle daemon of their own, stopped at the end")
#: the daemon stops itself after this long without a build, should the run end without stopping it (ms)
DAEMON_IDLE_MS = 600_000
_DAEMON_KEYS = ("-Dorg.gradle.daemon=", "-Dorg.gradle.daemon.registry.base=", "-Dorg.gradle.daemon.idletimeout=")
KOTLIN_ERROR = re.compile(r"^e: (?:file://)?(?P<path>/.+?\.kt):(?P<line>\d+):(?P<col>\d+) (?P<msg>.*)$", re.M)
#: with allWarningsAsErrors the only e: line has no place; the w: lines are the errors then (07 §7.6)
KOTLIN_WERROR = "e: warnings found and -Werror specified"
KOTLIN_WARNING = re.compile(r"^w: (?:file://)?(?P<path>/.+?\.kt):(?P<line>\d+):(?P<col>\d+) (?P<msg>.*)$", re.M)
_XMX = re.compile(r"(?<!\S)-Xmx(\S+)")
_SIZE = re.compile(r"^(\d+)([kKmMgGtT]?)$")


# --- 07 §7.4.1 step 3: the common Gradle arguments ---

def _properties(text: str) -> dict[str, str]:
    """key=value / key: value lines of a .properties file (comments and blank lines skipped, `\\` continuations)."""
    out: dict[str, str] = {}
    logical: list[str] = []
    buf = ""
    for line in text.splitlines():
        s = line.strip() if not buf else line.lstrip()
        if not buf and (not s or s[0] in "#!"):
            continue
        if s.endswith("\\") and not s.endswith("\\\\"):
            buf += s[:-1]
            continue
        logical.append(buf + s)
        buf = ""
    if buf:
        logical.append(buf)
    for s in logical:
        m = re.match(r"^([^=:\s]+)\s*[=:\s]\s*(.*)$", s)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _bytes(size: str) -> int:
    m = _SIZE.match(size)
    if not m:
        return 0
    return int(m.group(1)) * {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}[m.group(2).lower()]


def jvm_args(gradle_properties: str, token: str) -> str:
    """<J>: the copy's org.gradle.jvmargs without -Xmx…, then -Xmx<M> (the larger -Xmx of org.gradle.jvmargs and
    kotlin.daemon.jvmargs, else 2g) and the run's process marker."""
    props = _properties(gradle_properties)
    gradle = props.get("org.gradle.jvmargs", "")
    sizes = [x for v in (gradle, props.get("kotlin.daemon.jvmargs", "")) for x in _XMX.findall(v)]
    biggest = max(sizes, key=_bytes) if sizes else "2g"
    rest = " ".join(_XMX.sub("", gradle).split())
    return " ".join(x for x in (rest, f"-Xmx{biggest}", f"-Djui.verify.mutate.run={token}") if x)


def gradle_base(gradlew: Path, gradle_args: list[str], jvmargs: str, registry: Path, warn=None) -> list[str]:
    """G (07 §7.4.1 step 3). The copy's builds share one Gradle daemon of their own: its registry (and its logs,
    daemon-<pid>.out.log, by which the run finds and stops it — workdir.stop) is `registry`, under the work
    directory, so no build of the user's reaches it and it reaches none of theirs; it stops itself after
    DAEMON_IDLE_MS without a build. `--daemon` / `--no-daemon` and the daemon properties of `gradle_args` are left
    out; `warn` gets one line for each such option other than `--daemon`."""
    kept = []
    for a in gradle_args:
        if a == "--daemon":
            continue
        if a == "--no-daemon" or a.startswith(_DAEMON_KEYS):
            if warn is not None:
                warn(DAEMON_IGNORED.format(arg=a))
            continue
        kept.append(a)
    return [str(gradlew), "--daemon", f"-Dorg.gradle.daemon.registry.base={registry}",
            f"-Dorg.gradle.daemon.idletimeout={DAEMON_IDLE_MS}", "--offline", "--no-watch-fs", "--no-build-cache",
            f"-Dorg.gradle.jvmargs={jvmargs}", "-Pkotlin.compiler.execution.strategy=in-process", *kept]


def compile_task(task: str) -> str:
    """<projectPath>:compile<Variant>UnitTestKotlin (07 §7.4.1 step 6)."""
    from .config import android_task
    t = android_task(task)
    return f"{'' if t.project_path == ':' else t.project_path}:compile{t.variant_cap}UnitTestKotlin"


def run_argv(base: list[str], task: str, selectors: list[str], rerun: bool = True) -> list[str]:
    """G + [<task>, --rerun] + --tests per selector (07 §7.4.2 step 3)."""
    argv = [*base, task]
    if rerun:
        argv.append("--rerun")
    for s in selectors:
        argv += ["--tests", s]
    return argv


# --- reading ---

def compile_errors(text: str, to_record) -> list[CompileError]:
    """The Kotlin error lines of a build's output (07 §7.6), and the warning lines too when warnings are errors.
    to_record(real path) -> record path or None."""
    out = []
    for m in KOTLIN_ERROR.finditer(text):
        real = os.path.realpath(m.group("path"))
        out.append(CompileError(to_record(real), int(m.group("line")), int(m.group("col")), m.group("msg"), real))
    if KOTLIN_WERROR in text:   # only a switched file's warnings are errors; other modules' own warnings are not ours
        for m in KOTLIN_WARNING.finditer(text):
            real = os.path.realpath(m.group("path"))
            rec = to_record(real)
            if rec is not None:
                out.append(CompileError(rec, int(m.group("line")), int(m.group("col")), m.group("msg"), real))
    return out


def last_error_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        if ln.startswith("e: ") or "error" in ln.lower() or ln.startswith("* What went wrong"):
            return ln
    return lines[-1] if lines else ""


def timed_out_cases(path: Path) -> set[tuple[str, str]]:
    """(classname, name) of the testcases whose failure says JUnit's own time-out (07 §9.2): the failure element's
    message attribute and its text (the `type` attribute is read too: it names the exception class)."""
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return set()
    out = set()
    for case in root.iter("testcase"):
        for f in case:
            if f.tag in ("failure", "error") and TIMEOUT_MARK in " ".join(
                    x for x in (f.get("message"), f.get("type"), f.text) if x):
                out.add((case.get("classname") or "", re.sub(r"\[\d+\]$", "", case.get("name") or "")))
    return out


def tail(*paths: Path, limit: int = LOG_TAIL) -> str:
    text = ""
    for p in paths:
        try:
            text += Path(p).read_bytes().decode("utf-8", errors="replace")
        except OSError:
            pass
    return text[-limit:]


def classify(timed_out: bool, logs: str, xml_found: bool) -> str:
    """process (07 §7.4.2 step 5)."""
    if timed_out:
        return "timeout"
    if KOTLIN_ERROR.search(logs) or (KOTLIN_WERROR in logs and KOTLIN_WARNING.search(logs)):
        return "build_error"
    if not xml_found:
        return "crash"
    return "ok"


def selectors(tests: list[TestRef], baseline: bool, unit_classes: list[str]) -> list[str]:
    """--tests values: per class for a baseline (the rows' classes and the unit sites'), else one per test."""
    out: list[str] = []
    if baseline:
        for c in [t.container for t in tests] + unit_classes:
            if c and c not in out:
                out.append(c)
        return out
    for t in tests:
        s = f"{t.container}.{t.name}"
        if s not in out:
            out.append(s)
    return out


# --- the copy's paths (07 §7.2.3, §7.2.4) ---

def real_existing(path: str) -> str:
    """realpath of the part of path that exists, with the rest appended as it is (07 §7.2.4: compared on real paths)."""
    head, rest = os.path.normpath(path), []
    while not os.path.lexists(head) and os.path.dirname(head) != head:
        head, tail_ = os.path.split(head)
        rest.append(tail_)
    return os.path.join(os.path.realpath(head), *reversed(rest))


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def config_path(cfg_cwd: Path, value: str, clone_root: Path, clone: Path, platform: str, key: str) -> Path:
    """A path of the config (relative to cfg.cwd, or absolute) mapped into the copy (07 §7.2.4): A = normpath(cfg.cwd /
    value) (the value itself when absolute), made real as far as it exists and compared with src's real path; outside is
    unsupported-config. Never Path(copy cwd) / value: an absolute value would drop the copy and point at the user's
    tree. After mapping, the copy's path must stay in the copy on its real path too (a directory on the way may be a
    link out of the tree)."""
    a = real_existing(value if os.path.isabs(value) else os.path.join(os.path.realpath(cfg_cwd), value))
    root = os.path.realpath(clone_root)
    if not _under(a, root):
        raise JobFailed(None, "unsupported-config", f"test.verify.{platform}.{key} {value} is outside "
                                                    f"test.verify.mutate.cloneRoot ({root}) — widen cloneRoot")
    mapped = Path(clone) / os.path.relpath(a, root)
    real = real_existing(str(mapped))
    if not _under(real, os.path.realpath(clone)):
        raise JobFailed(None, "unsupported-config", f"{value} resolves outside the copy ({real}) — it is reached "
                                                    "through a link")
    return mapped


def checked_target(target: Path, inside: Path, shown: str) -> Path:
    """target when its real path is under inside (the copy); else unsupported-config (a link leads out, 07 §7.2.3)."""
    real = os.path.realpath(target)
    root = os.path.realpath(inside)
    if not (real == root or real.startswith(root + os.sep)):
        raise JobFailed(None, "unsupported-config", f"{shown} resolves outside the copy ({real}) — it is reached "
                                                    "through a link")
    return Path(target)


def worst_hit(rows: list, status_of) -> tuple:
    """The worst of several results of one test (Robolectric's name[28], name[33]...; 07 §7.1):
    failed > timeout > none > passed. status_of(row) -> status. Returns (row, status)."""
    order = {"failed": 3, "timeout": 2, "none": 1, "passed": 0}
    best = None
    for r in rows:
        st = status_of(r)
        if best is None or order.get(st, 3) > order.get(best[1], 3):
            best = (r, st)
    return best


def _simple(container: str) -> str:
    return container.replace("$", ".")


class AndroidEngine:
    platform = "android"

    def __init__(self, app_dir: Path, store, workdir, mcfg, render, out=None, *, recover=None, workdir_mod=None):
        self.app_dir, self.store, self.work, self.mcfg = Path(app_dir), store, workdir, mcfg
        self.render, self.recover = render, recover
        self.out = out if out is not None else sys.stderr
        if workdir_mod is None:
            from . import workdir as workdir_mod   # noqa: F811 (triage's module; tests hand in a stand-in)
        self.wd = workdir_mod
        self.jobs: list[Job] = []
        self.copy_map = None
        self.base: list[str] = []
        self.cwd: Path | None = None
        self.results: Path | None = None
        self.task = ""
        self.switched: dict[str, str] = {}
        self.marked: set[tuple[str, str]] = set()     # (simple class, name) of the tests that got a row mark
        self.unit_classes: dict[str, list[str]] = {}
        self.dropped = None
        self.i = 0
        self.closed = False

    # -- paths --
    def _work(self) -> Path:
        return Path(self.work.path)

    def _record(self, real: str) -> str | None:
        """The record path of a file in the copy, when it is one of the switched sources."""
        cm = self.copy_map
        clone = os.path.realpath(cm.clone)
        if not (real == clone or real.startswith(clone + os.sep)):
            return None
        original = os.path.join(os.path.realpath(cm.src), os.path.relpath(real, clone))
        rec = os.path.relpath(original, os.path.realpath(cm.repo_root)).replace(os.sep, "/")
        return rec if rec in self.switched else None

    def _env(self) -> dict[str, str]:
        from . import proc
        return proc.child_env({"GIT_CEILING_DIRECTORIES": str(self._work()), "TMPDIR": str(self._work() / "tmp") + "/"})

    def _logs(self, i: int) -> tuple[Path, Path]:
        d = self._work() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{i}.out", d / f"{i}.err"

    def _next(self) -> int:
        self.i += 1
        return self.i

    # -- 07 §7.4.1 --
    def prepare(self, jobs: list[Job]) -> None:
        from . import proc
        self.jobs = list(jobs)
        cfg = self.jobs[0].cfg
        mc = self.mcfg
        clone_root = Path(os.path.realpath(self.app_dir / (getattr(mc, "clone_root", None) or ".")))
        clone = self._work() / "clone"
        cwd_rel = os.path.relpath(os.path.realpath(cfg.cwd), clone_root)
        if cwd_rel == os.pardir or cwd_rel.startswith(os.pardir + os.sep):   # not a folder named "..x"
            raise JobFailed(None, "unsupported-config",
                            f"test.verify.android.cwd {cfg.cwd} is outside test.verify.mutate.cloneRoot ({clone_root})"
                            " — widen cloneRoot")
        try:
            self.wd.clone_tree(clone_root, clone, list(getattr(mc, "clone_exclude", None) or []))
        except Exception as e:   # the clone's own failure kinds (clone-failed) carry their text
            raise JobFailed(None, getattr(e, "code", "clone-failed"), str(e)) from e
        self.copy_map = self.wd.CopyMap(clone_root, clone, Path(self.store.repo_root))
        self.cwd = clone / cwd_rel
        if not _under(real_existing(str(self.cwd)), os.path.realpath(clone)):   # a directory on the way links out
            raise JobFailed(None, "unsupported-config", f"{cfg.cwd} resolves outside the copy "
                                                        f"({real_existing(str(self.cwd))}) — it is reached through a link")
        gradlew = self.cwd / "gradlew"
        if not (gradlew.is_file() and os.access(gradlew, os.X_OK)):
            raise JobFailed(None, "tool-missing", f"gradlew not found in {cfg.cwd}")
        for name in ("settings.gradle", "settings.gradle.kts"):
            try:
                settings = (self.cwd / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "node_modules" in settings:   # node_modules is a link to the original: the build would write there
                raise JobFailed(None, "unsupported-config", "the Gradle build includes modules under node_modules — "
                                                            "verify mutate cannot run it without writing there")
        stale = [(job.screen, changed[0]) for job in self.jobs
                 for changed in [self.wd.check_inputs(job.run, self.copy_map)] if changed]
        if stale:   # every pair whose inputs changed, in one failure (the others still run)
            raise JobFailed(stale[0][0], "inputs-changed",
                            "; ".join(f"{sc}: {f} changed after the run record" for sc, f in stale),
                            screens=tuple(sc for sc, _ in stale))
        raw = cfg.raw
        self.task = raw["task"]
        self.results = config_path(cfg.cwd, raw["resultsDir"], clone_root, clone, "android", "resultsDir")
        try:
            props = (self.cwd / "gradle.properties").read_text(encoding="utf-8", errors="replace")
        except OSError:
            props = ""
        from .workdir import DAEMON_DIR
        self.base = gradle_base(gradlew, list(raw.get("gradleArgs") or []), jvm_args(props, self.work.token),
                                self._work() / DAEMON_DIR, warn=lambda s: print(s, file=self.out))
        (self._work() / "tmp").mkdir(parents=True, exist_ok=True)
        (self._work() / "reach").mkdir(parents=True, exist_ok=True)
        self._mark_tests()
        ms.write_control(self._work(), 0, None)
        attempt = 0
        while True:
            self._write_switched()
            i = self._next()
            so, se = self._logs(i)
            res = proc.run_native([*self.base, compile_task(self.task)], cwd=self.cwd, env=self._env(),
                                  timeout_sec=BUILD_TIMEOUT_S, stdout_path=so, stderr_path=se)
            if res.timed_out:
                self.work.kill_marked()
            if res.exit == 0 and not res.timed_out:
                return
            logs = tail(so, se, limit=10 ** 9)
            errors = compile_errors(logs, self._record)
            if res.timed_out or not errors:
                from .native_results import build_failed_text
                raise JobFailed(None, "build-failed", build_failed_text("android", res.exit, so, se))
            outside = next((e for e in errors if e.path is None), None)
            if outside is not None:
                raise JobFailed(None, "build-failed", f"the build failed outside the switched sources: "
                                                      f"{outside.real}:{outside.line}: {outside.msg}")
            attempt += 1
            nxt = self.recover(errors, attempt, self.dropped) if self.recover is not None else None
            if nxt is None:
                e = errors[0]
                raise JobFailed(None, "build-failed", f"the switched sources could not be made to build after "
                                                      f"3 passes: {e.path}:{e.line}: {e.msg}")
            self.dropped = nxt

    def _in_copy(self, rec: str, screen: str | tuple[str, ...]) -> Path:
        """The copy's file of record path rec, checked to stay inside the copy (07 §7.2.3, §7.2.4). A path that
        leaves it fails the pairs it belongs to only (screen, or every screen that rendered it), not every pair."""
        screens = (screen,) if isinstance(screen, str) else tuple(screen)
        try:
            target = self.copy_map.to_copy(rec)
            if target is None:
                raise JobFailed(None, "unsupported-config",
                                f"{rec} is outside test.verify.mutate.cloneRoot ({self.copy_map.src}) — widen cloneRoot")
            return checked_target(Path(target), self.copy_map.clone, rec)
        except JobFailed as e:
            if e.screen is None:
                raise JobFailed(screens[0], e.code, e.text, screens=screens) from None
            raise

    def _write_switched(self) -> None:
        texts: dict[str, str] = {}
        owner: dict[str, list[str]] = {}
        for job in self.jobs:
            for path, text in (self.render(job, self.dropped) or {}).items():
                if path in texts and texts[path] != text:
                    raise JobFailed(None, "build-failed", f"{path} was rendered twice with different text")
                texts[path] = text
                if job.screen not in owner.setdefault(path, []):
                    owner[path].append(job.screen)
        for path, text in texts.items():
            self._in_copy(path, tuple(owner[path])).write_text(text, encoding="utf-8")
        self.switched = texts

    def _mark_tests(self) -> None:
        """Row marks in the copy's test files (07 §6.5): the generated branch tests and the unit-test sites."""
        from .native_results import _kotlin_nested, kotlin_package
        repo = os.path.realpath(self.store.repo_root)
        done: set[str] = set()
        users: dict[str, list[str]] = {}   # record path -> every pair (screen) that uses the file

        def unit_rec(file: str) -> str:
            return os.path.relpath(os.path.realpath(file), repo).replace(os.sep, "/")

        for job in self.jobs:
            recs = [t.file for t in job.rows] + [unit_rec(f) for u in job.unit_sites if u.implemented for f, _ in u.sites]
            for rec in recs:
                if job.screen not in users.setdefault(rec, []):
                    users[rec].append(job.screen)
        for job in self.jobs:
            for t in job.rows:
                if t.file in done:
                    continue
                target = self._in_copy(t.file, tuple(users[t.file]))
                text = target.read_text(encoding="utf-8")
                marked, got = ms.mark_generated_tests(text, "kotlin", t.file)
                target.write_text(marked, encoding="utf-8")
                self.marked |= got
                done.add(t.file)
            classes: list[str] = []
            for u in job.unit_sites:
                if not u.implemented:
                    continue
                for file, container in u.sites:
                    rec = unit_rec(file)
                    if container is not None:
                        pkg = kotlin_package(file)
                        prefix = f"{pkg}." if pkg else ""
                        value = f"{prefix}*${container}" if _kotlin_nested(file, container) else f"{prefix}{container}"
                        if value not in classes:
                            classes.append(value)
                    if rec in done:
                        continue
                    target = self._in_copy(rec, tuple(users[rec]))
                    text = target.read_text(encoding="utf-8")
                    marked, got = ms.mark_unit_tests(text, "kotlin", rec)
                    target.write_text(marked, encoding="utf-8")
                    self.marked |= got
                    done.add(rec)
            self.unit_classes[job.screen] = classes

    # -- 07 §7.4.2 --
    def run(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float) -> RunResult:
        import glob
        from . import proc
        from .native_results import read_gradle_xml
        baseline = reach   # the first baseline is the only run that records its reach (07 §8)
        i = self._next()
        reach_path = self._work() / "reach" / f"{i}.tsv" if reach else None
        if reach_path is not None:
            reach_path.write_text("", encoding="utf-8")
        ms.write_control(self._work(), mutant, reach_path)
        classes: list[str] = []
        for c in [t.container for t in tests] + (self.unit_classes.get(job.screen, []) if baseline else []):
            if c not in classes:
                classes.append(c)
        clone_real = os.path.realpath(self.copy_map.clone)
        for c in classes:
            for f in glob.glob(str(self.results / f"TEST-{glob.escape(c).replace('[*]', '*')}.xml")):
                if _under(os.path.realpath(f), clone_real):   # never a file outside the copy (07 §7.2.4)
                    Path(f).unlink(missing_ok=True)
        sel = selectors(tests, baseline, self.unit_classes.get(job.screen, []))
        so, se = self._logs(i)
        started = time.time()
        res = proc.run_native(run_argv(self.base, self.task, sel), cwd=self.cwd, env=self._env(),
                              timeout_sec=math.ceil(timeout_s), stdout_path=so, stderr_path=se)
        wall = res.duration_ms / 1000
        if not res.timed_out and "Unknown command-line option '--rerun'" in tail(se, limit=10 ** 9):
            res = proc.run_native(run_argv(self.base, self.task, sel, rerun=False), cwd=self.cwd, env=self._env(),
                                  timeout_sec=math.ceil(timeout_s), stdout_path=so, stderr_path=se)
            wall += res.duration_ms / 1000
        if res.timed_out:
            self.work.kill_marked()
        read = read_gradle_xml(self.results, classes, started)
        found = {fq: rows for fq, rows in read.items() if rows is not None}
        timeouts: set = set()
        for fq in found:
            for f in glob.glob(str(self.results / f"TEST-{glob.escape(fq).replace('[*]', '*')}.xml")):
                timeouts |= timed_out_cases(Path(f))
        raw = [r for rows in found.values() for r in rows]
        by_key = {}
        for r in raw:
            by_key.setdefault((_simple(r.container), r.name), []).append(r)
        verdicts = {}
        for t in tests:
            hits = by_key.get((_simple(t.container), t.name), [])
            if not hits:
                verdicts[t] = Verdict("none", 0.0, "")
                continue
            def status_of(r):
                if r.status == "passed":
                    return "passed"
                if r.status == "failed":
                    return "timeout" if (r.container, r.name) in timeouts else "failed"
                return "none"
            r, status = worst_hit(hits, status_of)
            verdicts[t] = Verdict(status, max((r.duration_ms or 0) / 1000, 0.0), (r.failure or "")[:500])
        logs = tail(so, se, limit=10 ** 9)
        process = classify(res.timed_out, logs, bool(found))
        errors = compile_errors(logs, self._record) if process == "build_error" else []
        got_reach = None
        if reach_path is not None:
            got_reach = ms.read_reach(reach_path, list(tests), "android", self.unmarked_refs(tests))
        from .native_results import native_line_of
        return RunResult(process, verdicts, wall, got_reach, tail(so, se), raw=raw if baseline else None,
                         errors=errors, reach_file=reach_path, exit=res.exit,
                         error_line=native_line_of("android", so, se) if not found else None)

    def unmarked_refs(self, tests: list[TestRef]) -> frozenset:
        """The tests that got no row mark: their reach is unknown, never empty (07 §6.5's last item)."""
        return frozenset(t for t in tests if (re.split(r"[.$]", t.container)[-1], t.name) not in self.marked)

    # -- 07 §7.4.3 --
    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.work.kill_marked()
