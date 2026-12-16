"""13 §4.4, the watch for a false green, on Android: the fixture `settle-late-init` RUN as JUnit runs a class.

The fixture's screen (`feed`) has a view model that loads the feed once by itself START_DELAY_MS (250) after it is
made — past SETUP_QUIET_MS (100), before QUIET_MS (400) — with the same request its `onRefresh` sends. If the wait
before the act took the short quiet, that start-up request would land after `rec.mark()` and be read as the act's:
a "not-called" row goes red for nothing, and a "called" row stays green though the act sent nothing. The per-class
guard of `settleBeforeAct` (the class's first row waits QUIET_MS, sees the request begin, and keeps the class on
QUIET_MS) is what stops it.

The generated test file, the runtime it was generated with, the fixture's harness and view model are compiled whole
with the pinned jars and run with JUnitCore — the real BranchDeliveries, the real clock, the class's rows in one
process. The only change to the generated file is the Robolectric runner line (the runtime uses no Android class).
The controls take the class memory out of the runtime, and the request out of the act, and must turn their cases.

Per row the run also reads (a) the quiet the wait before the act ended with (`BranchDeliveries.lastBeforeActQuietMs`,
read by a JUnit listener when the row ends) and (b) how many `loadFeed` calls the row's window counted
(`rec.countFor`, read right after the wait after the act by one line added to the compiled copy): a called row must
count exactly the act's one call, since a start-up request inside the window would leave its `> 0` green.

The fixture's folder is shared with iOS (13 §4.4): spec, API, mocks at the top, `android/` here, `ios/` beside it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from jsonui_test_cli import branch_tests as bt

from tests import _android_runtime as android
from tests import _toolchain as tc

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "settle-late-init"
TESTS = "android/app/src/test/java/com/example/branchtests"
VM = "android/app/src/main/java/com/example/latefeed/FeedViewModel.kt"
GENERATED = ["tests/mocks/generated/feed/loadFeed.mock.json", "tests/mocks/generated/feed/.mock.schema.json",
             f"{TESTS}/FeedBranchesTest.kt", f"{TESTS}/JsonuiBranchRuntime.kt"]
GENERATE = [["mock", "generate"],
            ["generate", "branch-tests", "feed", "--platform", "android", "--package", "com.example.branchtests",
             "--out-dir", "android/app/src/test/java", "--harness-dir", "android/app/src/test/java"]]
RUNNER = ("import org.junit.runner.RunWith\nimport org.robolectric.RobolectricTestRunner\n",
          "@RunWith(RobolectricTestRunner::class)\n")
NOT_CALLED = {"onRefresh branch 2", "onRefresh branch 4"}
CALLED = {"onRefresh branch 1", "onRefresh branch 3"}

#: the class memory taken out: every class gets the short wait from its second row on
NO_MEMORY = ("    null -> BranchDeliveries.setFastPath(testClass, !sawRequest)\n",
             "    null -> BranchDeliveries.setFastPath(testClass, true)\n")
#: the act's request taken out: onRefresh sends nothing when online
NO_REQUEST = ("        if (data.loading) return\n        Thread { load() }.apply { isDaemon = true }.start()\n",
              "        if (data.loading) return\n")


#: JUnitCore's own text output, and per row "ROW <method> <quiet before the act> <window count>".
_MAIN = """package com.example.branchtests

import org.junit.runner.Description
import org.junit.runner.JUnitCore
import org.junit.internal.TextListener
import org.junit.runner.notification.RunListener

object FixtureProbe { @Volatile var count: Int? = null }

fun main() {
  val core = JUnitCore()
  core.addListener(TextListener(System.out))
  core.addListener(object : RunListener() {
    override fun testStarted(d: Description) { FixtureProbe.count = null; BranchDeliveries.lastBeforeActQuietMs = null }
    override fun testFinished(d: Description) {
      println("ROW " + d.methodName.replace(' ', '_') + " " + BranchDeliveries.lastBeforeActQuietMs + " " + FixtureProbe.count)
    }
  })
  core.run(FeedBranchesTest::class.java)
  System.exit(0)
}
"""
#: after the wait that follows the act: the window's count, before any assert can end the row
_AFTER_ACT = re.compile(r'(      h\.invoke\("onRefresh"\)\n[^\n]*\n)')
_WINDOW = '      FixtureProbe.count = rec.countFor("loadFeed")\n'


def _cli(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, "-m", "jsonui_test_cli.cli", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=300)


def _replaced(text: str, pair: tuple[str, str]) -> str:
    old, new = pair
    assert text.count(old) == 1, old
    return text.replace(old, new)


def _build(work: Path, *, runtime: tuple[str, str] | None = None, vm: tuple[str, str] | None = None):
    compiler_cp, target_cp = android.classpath()
    src = work / "src"
    src.mkdir(parents=True)
    test = (FIXTURE / TESTS / "FeedBranchesTest.kt").read_text(encoding="utf-8")
    test = _replaced(_replaced(test, (RUNNER[0], "")), (RUNNER[1], ""))
    test, n = _AFTER_ACT.subn(lambda m: m.group(1) + _WINDOW, test)
    assert n == 4, test
    rt = (FIXTURE / TESTS / "JsonuiBranchRuntime.kt").read_text(encoding="utf-8")
    model = (FIXTURE / VM).read_text(encoding="utf-8")
    files = {"FeedBranchesTest.kt": test,
             "JsonuiBranchRuntime.kt": _replaced(rt, runtime) if runtime else rt,
             "FeedBranchHarness.kt": (FIXTURE / TESTS / "FeedBranchHarness.kt").read_text(encoding="utf-8"),
             "FeedViewModel.kt": _replaced(model, vm) if vm else model,
             "Main.kt": _MAIN}
    for name, text in files.items():
        (src / name).write_text(text, encoding="utf-8")
    out = work / "out"
    done = subprocess.run(
        [str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib",
         "-cp", target_cp, "-d", str(out), *(str(src / n) for n in files)],
        capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, f"the fixture did not compile:\n{(done.stdout + done.stderr)[-4000:]}"
    return target_cp, out


def _junit(built) -> tuple[int, set[str], dict[str, tuple[str, str]], str]:
    """(tests run, the rows that failed, {row: (quiet before the act, window count)}, the output) for the class,
    in one JVM."""
    target_cp, out = built
    done = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "com.example.branchtests.MainKt"],
                          capture_output=True, text=True, timeout=600)
    text = done.stdout + done.stderr
    assert done.returncode == 0, text[-3000:]
    rows = {m[0].replace("_", " "): (m[1], m[2]) for m in re.findall(r"ROW (\S+) (\S+) (\S+)$", text, re.M)}
    ok = re.search(r"^OK \((\d+) tests?\)", text, re.M)
    if ok:
        return int(ok.group(1)), set(), rows, text
    run = re.search(r"^Tests run: (\d+),\s+Failures: (\d+)", text, re.M)
    assert run, text[-3000:]
    failed = set(re.findall(r"^\d+\) (onRefresh branch \d+)\(com\.example\.branchtests\.FeedBranchesTest\)", text, re.M))
    assert len(failed) == int(run.group(2)), text[-3000:]
    return int(run.group(1)), failed, rows, text


@pytest.fixture(scope="module")
def guarded(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("late-init-guarded"))


def test_the_generated_files_are_current(tmp_path):
    app = tmp_path / "app"
    shutil.copytree(FIXTURE, app)
    for args in GENERATE:
        done = _cli(app, *args)
        assert done.returncode == 0, done.stdout + done.stderr
    for rel in GENERATED:
        assert (app / rel).read_bytes() == (FIXTURE / rel).read_bytes(), f"{rel}: regenerate the fixture ({GENERATE})"


def test_the_start_up_request_falls_between_the_two_quiets():
    assert "        const val START_DELAY_MS = 250L\n" in (FIXTURE / VM).read_text(encoding="utf-8")
    runtime = bt.KOTLIN_RUNTIME
    assert "  const val SETUP_QUIET_MS = 100L\n" in runtime and "  const val QUIET_MS = 400L\n" in runtime
    test = (FIXTURE / TESTS / "FeedBranchesTest.kt").read_text(encoding="utf-8")
    assert test.count("      settleBeforeAct(h)\n") == 4 and test.count("@Test fun") == 4


def test_with_the_class_guard_every_row_is_green(guarded):
    run, failed, rows, text = _junit(guarded)
    assert (run, failed) == (4, set()), text[-3000:]


def test_with_the_class_guard_every_row_waited_the_full_quiet_before_its_act(guarded):
    """(a) The class's first row saw the start-up request begin, so no row of it took SETUP_QUIET_MS."""
    _, _, rows, text = _junit(guarded)
    assert {r: q for r, (q, _) in rows.items()} == {r: "400" for r in CALLED | NOT_CALLED}, text[-3000:]


def test_with_the_class_guard_each_window_counts_only_the_acts_own_calls(guarded):
    """(b) A called row counts its act's one call, a not-called row none: the start-up request is outside."""
    _, _, rows, text = _junit(guarded)
    assert {r: n for r, (_, n) in rows.items()} == {**{r: "1" for r in CALLED}, **{r: "0" for r in NOT_CALLED}}, \
        text[-3000:]


def test_with_the_class_guard_an_act_that_sends_nothing_is_red_in_every_called_row(tmp_path):
    run, failed, rows, text = _junit(_build(tmp_path / "w", vm=NO_REQUEST))
    assert (run, failed) == (4, CALLED), text[-3000:]


def test_control_without_the_class_memory_a_and_b_turn_and_a_not_called_row_goes_red(tmp_path):
    run, failed, rows, text = _junit(_build(tmp_path / "w", runtime=NO_MEMORY))
    assert run == 4 and len(rows) == 4, text[-3000:]
    quiets = [q for q, _ in rows.values()]
    # (a) every row after the class's first took the short wait
    assert quiets.count("400") == 1 and quiets.count("100") == 3, rows
    # (b) the start-up request landed in a later row's window: a called row counted 2, its green kept
    later = {r for r, (q, _) in rows.items() if q == "100"}
    assert any(rows[r][1] == "2" for r in later & CALLED) and not (failed & CALLED), (rows, failed)
    assert failed and failed <= NOT_CALLED and all(rows[r][1] == "1" for r in later & NOT_CALLED), (rows, failed)
    assert "api.loadFeed: this row says not-called" in text or "offline" in text, text[-3000:]


def test_control_without_the_class_memory_an_act_that_sends_nothing_passes_a_called_row(tmp_path):
    """The false green itself: the start-up request is counted as the act's."""
    run, failed, rows, text = _junit(_build(tmp_path / "w", runtime=NO_MEMORY, vm=NO_REQUEST))
    assert run == 4 and CALLED - failed, text[-3000:]
    assert all(rows[r][1] == "1" for r in CALLED - failed), rows
