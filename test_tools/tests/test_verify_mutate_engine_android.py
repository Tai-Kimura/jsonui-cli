"""The Android engine of verify mutate (07 §7.4), without Gradle.

The pure parts are checked directly. The engine is driven end to end against a stand-in `gradlew` (a Python script
in the copy) that does what the chapter relies on: the compile task prints Kotlin's `e:` lines for a source marked
BROKEN, and the test task reads the control file, writes TEST-<class>.xml for the --tests it was given and appends
the reach record. workdir.py is replaced by a small stand-in with the agreed names (clone_tree, CopyMap,
check_inputs, Workdir.kill_marked). The real Gradle run is the chapter's trial A (07 §7.4.4).
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import _verify_mutate_safety as _safety
from jsonui_test_cli.verify import engine_android as ea
from jsonui_test_cli.verify.mutate_types import CompileError, Job, JobFailed, TestRef


# --- pure parts ---

TOKEN = secrets.token_hex(3)   # random per run (07 15.4)


@pytest.mark.parametrize("props,expected", [
    ("", "-Xmx2g -Djui.verify.mutate.run=a1b2c3"),
    ("org.gradle.jvmargs=-Xmx4g -XX:MaxMetaspaceSize=1g -Dfile.encoding=UTF-8\n",
     "-XX:MaxMetaspaceSize=1g -Dfile.encoding=UTF-8 -Xmx4g -Djui.verify.mutate.run=a1b2c3"),
    ("org.gradle.jvmargs=-Xmx2048m\nkotlin.daemon.jvmargs=-Xmx3g\n", "-Xmx3g -Djui.verify.mutate.run=a1b2c3"),
    ("# org.gradle.jvmargs=-Xmx9g\norg.gradle.jvmargs = -Xmx1g \\\n   -XX:+UseParallelGC\n",
     "-XX:+UseParallelGC -Xmx1g -Djui.verify.mutate.run=a1b2c3"),
])
def test_the_jvm_arguments(props, expected):
    assert ea.jvm_args(props, TOKEN) == expected.replace("a1b2c3", TOKEN)


def test_the_common_gradle_arguments():
    lines = []
    reg = Path("/w/gradle-daemon")
    g = ea.gradle_base(Path("/c/gradlew"), ["--daemon", "-Pa=b", "--no-daemon", "-Dorg.gradle.daemon=false",
                                            "-Dorg.gradle.daemon.registry.base=/elsewhere",
                                            "-Dorg.gradle.daemon.idletimeout=1", "-Dorg.gradle.daemonx=1"],
                       "-Xmx2g", reg, warn=lines.append)
    assert g == ["/c/gradlew", "--daemon", "-Dorg.gradle.daemon.registry.base=/w/gradle-daemon",
                 "-Dorg.gradle.daemon.idletimeout=600000", "--offline", "--no-watch-fs", "--no-build-cache",
                 "-Dorg.gradle.jvmargs=-Xmx2g", "-Pkotlin.compiler.execution.strategy=in-process", "-Pa=b",
                 "-Dorg.gradle.daemonx=1"]
    assert "--no-daemon" not in g
    # --daemon is what the copy does anyway: no line; each option that would move the builds off it: one line
    assert lines == [ea.DAEMON_IGNORED.format(arg=a) for a in
                     ("--no-daemon", "-Dorg.gradle.daemon=false", "-Dorg.gradle.daemon.registry.base=/elsewhere",
                      "-Dorg.gradle.daemon.idletimeout=1")]
    assert ea.gradle_base(Path("/c/gradlew"), [], "x", reg, warn=lines.append) and len(lines) == 4
    assert "--stop" not in g
    assert ea.compile_task(":app:testDevDebugUnitTest") == ":app:compileDevDebugUnitTestKotlin"
    assert ea.compile_task(":testDebugUnitTest") == ":compileDebugUnitTestKotlin"
    assert ea.run_argv(["G"], ":app:testDebugUnitTest", ["p.A.onSubmit branch 3"]) == \
        ["G", ":app:testDebugUnitTest", "--rerun", "--tests", "p.A.onSubmit branch 3"]


def test_selectors():
    a = TestRef(("row", "m", 1, None), "method:m", "f", (), "p.ABranchesTest", "onSubmit branch 1")
    b = TestRef(("row", "m", 2, None), "method:m", "f", (), "p.ABranchesTest", "onSubmit branch 2")
    assert ea.selectors([a, b], True, ["p.UnitTest", "p.ABranchesTest"]) == ["p.ABranchesTest", "p.UnitTest"]
    assert ea.selectors([a, b, a], False, ["p.UnitTest"]) == ["p.ABranchesTest.onSubmit branch 1",
                                                             "p.ABranchesTest.onSubmit branch 2"]


def test_compile_errors_and_classification():
    text = ("w: /c/A.kt:1:1 unused\n"
            "e: file:///c/app/src/main/java/A.kt:12:7 Unresolved reference 'x'.\n"
            "e: /c/app/src/main/java/B.kt:3:1 Type mismatch\n")
    errs = ea.compile_errors(text, lambda real: "A.kt" if real.endswith("A.kt") else None)
    assert [(e.path, e.line, e.col, e.msg) for e in errs] == [("A.kt", 12, 7, "Unresolved reference 'x'."),
                                                               (None, 3, 1, "Type mismatch")]
    assert ea.classify(True, text, True) == "timeout"
    assert ea.classify(False, text, True) == "build_error"
    assert ea.classify(False, "BUILD FAILED", False) == "crash"
    assert ea.classify(False, "1 test failed", True) == "ok"
    assert ea.last_error_line("x\n* What went wrong:\nsomething\n") == "* What went wrong:"


def test_junits_own_time_out_is_read_from_the_failure(tmp_path):
    p = tmp_path / "TEST-p.A.xml"
    p.write_text('<testsuite><testcase classname="p.A" name="slow[35]"><failure message="test timed out after 100 '
                 'milliseconds" type="org.junit.runners.model.TestTimedOutException">trace</failure></testcase>'
                 '<testcase classname="p.A" name="bad"><failure message="expected 1">x</failure></testcase>'
                 '</testsuite>', encoding="utf-8")
    assert ea.timed_out_cases(p) == {("p.A", "slow")}
    assert ea.timed_out_cases(tmp_path / "none.xml") == set()


# --- the engine against a stand-in gradlew ---

FAKE_GRADLEW = r'''#!PYTHON
import os, sys, time
args = sys.argv[1:]
work = os.environ["GIT_CEILING_DIRECTORIES"]
log = os.path.join(work, "gradlew-calls.txt")
with open(log, "a") as f:
    f.write("\t".join(args) + "\n")
assert "--daemon" in args and "--no-daemon" not in args and "--offline" in args and "--stop" not in args
assert "-Dorg.gradle.daemon.registry.base=" + os.path.join(work, "gradle-daemon") in args
assert "-Dorg.gradle.daemon.idletimeout=600000" in args
src = os.path.join(os.getcwd(), "app", "src", "main", "java", "A.kt")
if any(a.endswith("UnitTestKotlin") for a in args):
    if "BROKEN" in open(src).read():
        print("e: file://" + os.path.realpath(src) + ":3:5 Unresolved reference 'x'.")
        sys.exit(1)
    if "OUTSIDE" in open(src).read():
        print("e: " + os.path.realpath(os.path.join(os.getcwd(), "app", "Other.kt")) + ":1:1 nope")
        sys.exit(1)
    sys.exit(0)
control = open(os.path.join(work, "switch", "control")).read().split("\n")
k = int(control[0] or 0)
reach = control[1] if len(control) > 1 else ""
tests = [args[i + 1] for i, a in enumerate(args) if a == "--tests"]
if k == 9:
    time.sleep(60)
results = os.path.join(os.getcwd(), "app", "build", "test-results")
os.makedirs(results, exist_ok=True)
by_class = {}
for t in tests:
    cls, _, name = t.partition(".onSubmit") if ".onSubmit" in t else (t, "", "")
    names = ["onSubmit" + name] if name else ["onSubmit branch 1", "onSubmit branch 2"]
    if t == "p.UnitTest":
        cls, names = "p.UnitTest", ["empty_is_none"]
    by_class.setdefault(cls, []).extend(names)
for cls, names in by_class.items():
    cases = []
    for n in names:
        if reach:
            with open(reach, "a") as f:
                f.write(cls.rsplit(".", 1)[-1] + "#" + n + "\t-1\n")
                if k:
                    f.write(cls.rsplit(".", 1)[-1] + "#" + n + "\t" + str(k) + "\n")
        if k == 8 and n != "onSubmit branch 1":
            continue   # a partial report: only the first test has a result
        if k == 11 and n == "onSubmit branch 1":
            cases.append('<testcase classname="%s" name="%s[28]" time="0.1"></testcase>' % (cls, n))
            cases.append('<testcase classname="%s" name="%s[33]" time="0.1"><failure message="sdk 33">t</failure>'
                         '</testcase>' % (cls, n))
            continue
        body = ""
        if k == 2 and n == "onSubmit branch 1":
            body = '<failure message="expected true">trace</failure>'
        if k == 3 and n == "onSubmit branch 1":
            body = ('<failure message="test timed out after 100 milliseconds" '
                    'type="org.junit.runners.model.TestTimedOutException">t</failure>')
        cases.append('<testcase classname="%s" name="%s" time="0.25">%s</testcase>' % (cls, n, body))
    path = os.path.join(results, "TEST-%s.xml" % cls)
    with open(path, "w") as f:
        f.write("<testsuite>" + "".join(cases) + "</testsuite>")
    if k == 7:
        os.utime(path, (1000, 1000))   # an old report: not this run's
print("BUILD SUCCESSFUL")
'''

BRANCHES = """package p

import org.junit.Test

class ABranchesTest {
  @Test fun `onSubmit branch 1`() {
    assertTrue(true)
  }

  @Test fun `onSubmit branch 2`() {
    assertTrue(true)
  }
}
"""


@dataclass
class FakeWorkdir:
    """workdir.Workdir's stand-in: a token random per test (07 15.4), and kill_marked only counts — no test here
    signals anything by name or marker."""
    path: Path
    token: str = field(default_factory=lambda: secrets.token_hex(3))
    pid: int = field(default_factory=lambda: _safety.FAKE + secrets.randbelow(100_000))   # above macOS's pid range
    killed: int = 0

    @property
    def marker(self) -> str:
        return f"jui.verify.mutate.run={self.token}"

    @property
    def simulator_name(self) -> str:
        return f"jsonui-verify-mutate-{self.pid}-{self.token}"

    def kill_marked(self):
        self.killed += 1

    def delete_simulator(self, udid):
        """workdir.Workdir.delete_simulator's path: the real delete_simulator_guarded (its UDID form and name checks),
        whose device list and deletion are the safety net's (tests/_verify_mutate_safety.py)."""
        from jsonui_test_cli.verify import workdir as wd
        return wd.delete_simulator_guarded(udid, self.simulator_name)


class FakeCopyMap:
    def __init__(self, src, clone, repo_root):
        self.src, self.clone, self.repo_root = Path(src), Path(clone), Path(repo_root)

    def to_copy(self, record_path):
        a = os.path.normpath(self.repo_root / record_path)
        rel = os.path.relpath(a, self.src)
        return None if rel == os.pardir or rel.startswith(os.pardir + os.sep) else self.clone / rel


def fake_workdir_module(changed=()):
    return SimpleNamespace(
        clone_tree=lambda src, dst, exclude: shutil.copytree(src, dst, symlinks=True),
        CopyMap=FakeCopyMap,
        check_inputs=lambda run, cm: list(changed))


@dataclass
class World:
    app: Path
    work: FakeWorkdir
    job: Job
    rows: list
    renders: list = field(default_factory=list)


def make_world(tmp_path, source="class A { fun f() = 1 }\n", gradle_args=()):
    app = tmp_path / "app"
    a = app / "android"
    (a / "app" / "src" / "main" / "java").mkdir(parents=True)
    (a / "app" / "src" / "main" / "java" / "A.kt").write_text("class A { fun f() = 1 }\n", encoding="utf-8")
    tests = a / "app" / "src" / "test" / "java" / "p"
    tests.mkdir(parents=True)
    (tests / "ABranchesTest.kt").write_text(BRANCHES, encoding="utf-8")
    (a / "gradle.properties").write_text("org.gradle.jvmargs=-Xmx1g\n", encoding="utf-8")
    gw = a / "gradlew"
    gw.write_text(FAKE_GRADLEW.replace("#!PYTHON", "#!" + sys.executable), encoding="utf-8")
    gw.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir()
    cfg = SimpleNamespace(cwd=a, raw={"task": ":app:testDebugUnitTest", "resultsDir": "app/build/test-results",
                                      "gradleArgs": list(gradle_args)})
    file = "android/app/src/test/java/p/ABranchesTest.kt"
    rows = [TestRef(("row", "onSubmit", n, None), "method:onSubmit", file, (), "p.ABranchesTest", f"onSubmit branch {n}")
            for n in (1, 2)]
    job = Job("register", "android", cfg, {}, {"inputs": {"files": []}}, rows=rows)
    return World(app, FakeWorkdir(work), job, rows)


def engine(world, render, recover=None, changed=()):
    store = SimpleNamespace(repo_root=world.app, key="k", dir=world.app / ".store")
    mcfg = SimpleNamespace(clone_root=None, clone_exclude=[])
    return ea.AndroidEngine(world.app, store, world.work, mcfg, render, out=io.StringIO(), recover=recover,
                            workdir_mod=fake_workdir_module(changed))


SRC = "android/app/src/main/java/A.kt"


def test_prepare_writes_the_copy_only_and_runs_with_the_control_file(tmp_path):
    w = make_world(tmp_path)
    before = {p: p.read_bytes() for p in w.app.rglob("*") if p.is_file()}
    e = engine(w, lambda job, dropped: {SRC: "class A { fun f() = JuiMutant_x.pick(1, 1, 2) }\n"})
    e.prepare([w.job])
    clone = w.work.path / "clone"
    assert (clone / SRC).read_text() == "class A { fun f() = JuiMutant_x.pick(1, 1, 2) }\n"
    marked = (clone / w.rows[0].file).read_text()
    assert 'System.setProperty("jui.mutant.row", "ABranchesTest#onSubmit branch 1");' in marked
    calls = (w.work.path / "gradlew-calls.txt").read_text().splitlines()
    assert calls[0].split("\t")[-1] == ":app:compileDebugUnitTestKotlin"
    assert f"-Dorg.gradle.jvmargs=-Xmx1g -Djui.verify.mutate.run={w.work.token}" in calls[0].split("\t")

    base = e.run(w.job, w.rows, 0, True, 60)
    assert base.process == "ok" and {v.status for v in base.verdicts.values()} == {"passed"}
    assert base.raw and len(base.raw) == 2 and base.verdicts[w.rows[0]].duration_s == 0.25
    assert base.reach[w.rows[0]].entries == {1} and base.reach[w.rows[0]].mutants == set()
    assert "--tests\tp.ABranchesTest" in (w.work.path / "gradlew-calls.txt").read_text().splitlines()[-1]

    killed = e.run(w.job, [w.rows[0]], 2, False, 60)
    assert killed.process == "ok" and killed.verdicts[w.rows[0]].status == "failed"
    assert killed.verdicts[w.rows[0]].message == "expected true" and killed.reach is None and killed.raw is None
    assert "--tests\tp.ABranchesTest.onSubmit branch 1" in (w.work.path / "gradlew-calls.txt").read_text()

    slow = e.run(w.job, [w.rows[0]], 3, False, 60)
    assert slow.verdicts[w.rows[0]].status == "timeout"
    again = e.run(w.job, [w.rows[0]], 0, False, 60)
    assert again.verdicts[w.rows[0]].status == "passed"
    assert {p: p.read_bytes() for p in w.app.rglob("*") if p.is_file()} == before   # the user's tree


def test_a_run_past_its_time_is_timeout_and_the_marked_jvms_are_swept(tmp_path):
    w = make_world(tmp_path)
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    r = e.run(w.job, [w.rows[0]], 9, False, 1)
    assert r.process == "timeout" and r.verdicts[w.rows[0]].status == "none" and w.work.killed == 1
    e.close()
    e.close()
    assert w.work.killed == 2


def test_compile_errors_go_to_recover_and_the_sources_are_rendered_again(tmp_path):
    w = make_world(tmp_path)
    seen = []

    def render(job, dropped):
        return {SRC: "class A\n" if dropped else "BROKEN\n"}

    def recover(errors, attempt, dropped):
        seen.append((errors, attempt, dropped))
        return {7}
    e = engine(w, render, recover)
    e.prepare([w.job])
    ((errors, attempt, dropped),) = seen
    assert errors == [CompileError(SRC, 3, 5, "Unresolved reference 'x'.", errors[0].real)] and attempt == 1
    assert dropped is None and (w.work.path / "clone" / SRC).read_text() == "class A\n"


def test_build_failures_name_their_kind(tmp_path):
    w = make_world(tmp_path)
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "BROKEN\n"}, lambda *a: None).prepare([w.job])
    assert (e.value.screen, e.value.code) == (None, "build-failed")
    assert e.value.text.startswith("the switched sources could not be made to build after 3 passes: "
                                   f"{SRC}:3: Unresolved reference")
    w2 = make_world(tmp_path / "2")
    with pytest.raises(JobFailed) as e:
        engine(w2, lambda job, dropped: {SRC: "OUTSIDE\n"}).prepare([w2.job])
    assert e.value.text.startswith("the build failed outside the switched sources: ") and "Other.kt:1: nope" in \
        e.value.text
    w3 = make_world(tmp_path / "3")
    with pytest.raises(JobFailed) as e:
        engine(w3, lambda job, dropped: {SRC: "x"}, changed=[SRC]).prepare([w3.job])
    assert (e.value.screen, e.value.code) == ("register", "inputs-changed")


def test_the_daemon_options_are_dropped_and_no_daemon_with_one_line(tmp_path):
    w = make_world(tmp_path, gradle_args=["--daemon", "--no-daemon"])
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    assert e.out.getvalue() == ea.DAEMON_IGNORED.format(arg="--no-daemon") + "\n"
    (call,) = (w.work.path / "gradlew-calls.txt").read_text().splitlines()
    args = call.split("\t")
    assert args.count("--daemon") == 1 and "--no-daemon" not in args
    assert f"-Dorg.gradle.daemon.registry.base={w.work.path / 'gradle-daemon'}" in args


def test_the_env_cwd_and_log_files_of_each_run(tmp_path, monkeypatch):
    from jsonui_test_cli.verify import proc
    w = make_world(tmp_path)
    monkeypatch.setenv("FORCE_COLOR", "1")
    seen = []
    real = proc.run_native

    def spy(argv, **kw):
        seen.append((argv, kw))
        return real(argv, **kw)
    monkeypatch.setattr(proc, "run_native", spy)
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    e.run(w.job, [w.rows[0]], 0, False, 30.2)
    (build, build_kw), (test, test_kw) = seen
    work = w.work.path
    for i, kw in enumerate((build_kw, test_kw), start=1):
        assert kw["cwd"] == work / "clone" / "android"
        assert (kw["stdout_path"], kw["stderr_path"]) == (work / "logs" / f"{i}.out", work / "logs" / f"{i}.err")
        env = kw["env"]
        assert env["GIT_CEILING_DIRECTORIES"] == str(work) and env["TMPDIR"] == f"{work / 'tmp'}/"
        assert env["NO_COLOR"] == "1" and "FORCE_COLOR" not in env
    assert build_kw["timeout_sec"] == ea.BUILD_TIMEOUT_S and test_kw["timeout_sec"] == 31
    assert build[0] == str(work / "clone" / "android" / "gradlew") and test[-2:] == ["--tests",
                                                                                     "p.ABranchesTest.onSubmit branch 1"]
    assert not str(w.app) in " ".join(build + test)   # S4: nothing points into the user's tree


def test_an_old_report_and_a_partial_one(tmp_path):
    w = make_world(tmp_path)
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    old = e.run(w.job, w.rows, 7, False, 60)
    assert old.process == "crash" and {v.status for v in old.verdicts.values()} == {"none"}
    part = e.run(w.job, w.rows, 8, False, 60)
    assert part.process == "ok"
    assert [part.verdicts[t].status for t in w.rows] == ["passed", "none"]


# --- the review of 76effbcb9 (B4, N2, n1, n3, n5, the write check) ---

def test_an_absolute_results_dir_is_mapped_into_the_copy(tmp_path):
    """B4: an absolute resultsDir under the app is the copy's folder; the user's own TEST-*.xml stays as it was."""
    w = make_world(tmp_path)
    user_results = w.app / "android" / "app" / "build" / "test-results"
    user_results.mkdir(parents=True)
    keep = user_results / "TEST-p.ABranchesTest.xml"
    keep.write_text("<testsuite>the user's</testsuite>", encoding="utf-8")
    w.job.cfg.raw["resultsDir"] = str(user_results)
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    assert e.results == w.work.path / "clone" / "android" / "app" / "build" / "test-results"
    r = e.run(w.job, w.rows, 0, False, 60)
    assert r.process == "ok" and keep.read_text(encoding="utf-8") == "<testsuite>the user's</testsuite>"


@pytest.mark.parametrize("value", ["../../outside/results", "/elsewhere/results"])
def test_a_results_dir_outside_the_copy_is_refused(tmp_path, value):
    w = make_world(tmp_path)
    w.job.cfg.raw["resultsDir"] = value
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job])
    assert e.value.code == "unsupported-config"
    assert e.value.text.startswith(f"test.verify.android.resultsDir {value} is outside test.verify.mutate.cloneRoot (")


def test_rows_without_a_mark_have_an_unknown_reach(tmp_path):
    """N2: a generated file whose heads were reformatted gets no mark; its rows' reach is unknown, not empty."""
    w = make_world(tmp_path)
    f = w.app / w.rows[0].file
    f.write_text(BRANCHES.replace("  @Test fun `", "  @Test\n  fun `"), encoding="utf-8")
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    base = e.run(w.job, w.rows, 0, True, 60)
    assert base.reach == {w.rows[0]: None, w.rows[1]: None}
    assert e.unmarked_refs(w.rows) == frozenset(w.rows)


def test_warnings_as_errors_are_read_from_the_warning_lines():
    """n1: with allWarningsAsErrors the only e: line has no place; the w: lines give the places."""
    text = ("w: file:///c/app/src/main/java/A.kt:7:9 Condition is always 'true'.\n"
            "e: warnings found and -Werror specified\n")
    errs = ea.compile_errors(text, lambda real: "A.kt")
    assert [(e.path, e.line, e.col) for e in errs] == [("A.kt", 7, 9)]
    assert ea.classify(False, text, True) == "build_error"
    assert ea.compile_errors("w: /c/A.kt:1:1 unused\n", lambda real: "A.kt") == []   # a warning alone is no error


def test_one_test_reported_twice_takes_the_worse(tmp_path):
    """n3: Robolectric reports name[28] and name[33]; one failed, so the test failed (07 §7.1)."""
    w = make_world(tmp_path)
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    r = e.run(w.job, [w.rows[0]], 11, False, 60)
    assert r.verdicts[w.rows[0]].status == "failed" and r.verdicts[w.rows[0]].message == "sdk 33"


@pytest.mark.parametrize("name", ["settings.gradle", "settings.gradle.kts"])
def test_a_build_with_modules_under_node_modules_is_refused(tmp_path, name):
    """n5: node_modules is a link to the original, so such a build would write there."""
    w = make_world(tmp_path)
    (w.app / "android" / name).write_text("include(\":rn\")\nproject(\":rn\").projectDir = "
                                          "file(\"../node_modules/rn/android\")\n", encoding="utf-8")
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job])
    assert (e.value.code, e.value.text) == ("unsupported-config", "the Gradle build includes modules under "
                                            "node_modules — verify mutate cannot run it without writing there")


def test_a_source_reached_through_a_link_is_not_written(tmp_path):
    """07 §7.2.3: a switched source whose copy is a link out of the copy is refused, and the target is untouched."""
    w = make_world(tmp_path)
    outside = tmp_path / "shared" / "A.kt"
    outside.parent.mkdir()
    outside.write_text("class A { fun f() = 1 }\n", encoding="utf-8")
    src = w.app / SRC
    src.unlink()
    src.symlink_to(outside)
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job])
    assert e.value.code == "unsupported-config" and "resolves outside the copy" in e.value.text
    assert e.value.screen == "register"          # that pair only, not every pair of the platform (07 §7.2.3)
    assert outside.read_text(encoding="utf-8") == "class A { fun f() = 1 }\n"


def test_warnings_of_files_without_a_switch_are_not_errors():
    """The review's Y2: under -Werror every module prints its own warnings; only a switched file's are errors."""
    text = ("w: file:///c/other/B.kt:3:1 Deprecated\n"
            "w: file:///c/app/src/main/java/A.kt:7:9 Unneeded !!\n"
            "e: warnings found and -Werror specified\n")
    errs = ea.compile_errors(text, lambda real: "A.kt" if real.endswith("/A.kt") else None)
    assert [(e.path, e.line) for e in errs] == [("A.kt", 7)]


def test_a_results_dir_through_a_link_out_of_the_tree_is_refused(tmp_path):
    """The review's X2: the copy keeps the link, so the results folder would be outside the copy: refused, and the
    file there stays."""
    w = make_world(tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    keep = outside / "TEST-p.ABranchesTest.xml"
    keep.write_text("theirs", encoding="utf-8")
    (w.app / "android" / "app" / "build").symlink_to(outside, target_is_directory=True)
    w.job.cfg.raw["resultsDir"] = "app/build"
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job])
    # A is made real first (07 §7.2.4), so the link's target is outside src: refused before anything is copied
    assert e.value.code == "unsupported-config" and e.value.text.startswith("test.verify.android.resultsDir app/build is outside")
    assert keep.read_text(encoding="utf-8") == "theirs"


def test_an_absolute_value_through_a_system_link_is_accepted(tmp_path):
    """The review's z1: /var is a link to /private/var on macOS; a value written through it is under src all the same."""
    w = make_world(tmp_path)
    real = str((w.app / "android" / "app" / "build" / "test-results").resolve().parent.parent.parent)
    alias = real.replace("/private/var/", "/var/", 1) if real.startswith("/private/var/") else real
    w.job.cfg.raw["resultsDir"] = alias + "/app/build/test-results"
    e = engine(w, lambda job, dropped: {SRC: "class A\n"})
    e.prepare([w.job])
    assert e.results == w.work.path / "clone" / "android" / "app" / "build" / "test-results"


def test_a_shared_file_out_of_the_copy_fails_every_pair_that_rendered_it(tmp_path):
    """The review's small item: two pairs render the same switched file; both are named in one failure."""
    w = make_world(tmp_path)
    outside = tmp_path / "shared" / "A.kt"
    outside.parent.mkdir()
    outside.write_text("class A\n", encoding="utf-8")
    src = w.app / SRC
    src.unlink()
    src.symlink_to(outside)
    other = Job("login", "android", w.job.cfg, {}, {"inputs": {"files": []}}, rows=[])
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job, other])
    assert e.value.code == "unsupported-config" and e.value.screens == ("register", "login")


def test_a_shared_test_file_out_of_the_copy_fails_every_pair_that_uses_it(tmp_path):
    """The designer's e-1: two pairs use one test file; the failure names both, in one preparation."""
    w = make_world(tmp_path)
    outside = tmp_path / "shared" / "ABranchesTest.kt"
    outside.parent.mkdir()
    outside.write_text(BRANCHES, encoding="utf-8")
    f = w.app / w.rows[0].file
    f.unlink()
    f.symlink_to(outside)
    other = Job("login", "android", w.job.cfg, {}, {"inputs": {"files": []}}, rows=list(w.rows))
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "class A\n"}).prepare([w.job, other])
    assert e.value.code == "unsupported-config" and e.value.screens == ("register", "login")


def test_every_pair_whose_inputs_changed_is_named_in_one_failure(tmp_path):
    """The designer's e-1: the input check gathers every changed pair before it fails."""
    w = make_world(tmp_path)
    other = Job("login", "android", w.job.cfg, {}, {"inputs": {"files": []}}, rows=[])
    with pytest.raises(JobFailed) as e:
        engine(w, lambda job, dropped: {SRC: "x"}, changed=[SRC]).prepare([w.job, other])
    assert e.value.code == "inputs-changed" and e.value.screens == ("register", "login")
    assert "register: " in e.value.text and "login: " in e.value.text


def test_a_folder_whose_name_starts_with_two_dots_is_inside(tmp_path):
    """The designer's f-1: "..mobile" is a folder of the copy, not its parent."""
    w = make_world(tmp_path)
    (w.app / "android").rename(w.app / "..mobile")
    w.job.cfg.cwd = w.app / "..mobile"
    rows = [TestRef(r.key, r.unit, r.file.replace("android/", "..mobile/", 1), r.titles, r.container, r.name)
            for r in w.rows]
    job = Job("register", "android", w.job.cfg, {}, {"inputs": {"files": []}}, rows=rows)
    e = engine(w, lambda job, dropped: {"..mobile/app/src/main/java/A.kt": "class A { fun f() = 1 }\n"})
    e.prepare([job])
    assert e.cwd == w.work.path / "clone" / "..mobile"
    e.close()
