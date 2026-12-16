"""13 §4.2 on Android: `settleBeforeAct(h)`, the wait before the act — measured by RUNNING the emitted runtime
(compiled whole with the pinned jars, run on the JVM; tests/_android_runtime).

A row whose test has seen no request begin waits SETUP_QUIET_MS (100) before the act instead of QUIET_MS (400),
but only in a test class whose first row in the process waited the full QUIET_MS and saw none begin. A request
that begins during the wait brings QUIET_MS back from that moment; a row that saw one begin puts its class back on
QUIET_MS for the rest of the process. The wait goes through `h.settle()`, so a harness's own override runs, and
the shorter quiet is handed to it through `BranchDeliveries.quietOverrideMs`, put back after it — after an
exception too. The class is the caller's when none is named (the generated test file's class).

The same arms as the iOS file (test_branch_settle_before_act_ios.py), so the two faces are held to one behaviour.
`BranchDeliveries.lastBeforeActQuietMs` says which quiet each wait ended with; the wall time is a looser second
witness (at least QUIET_MS for a full wait). Each arm runs its rows in one process, as JUnit runs a class. The
controls take a part out and must turn their own case.
"""
from __future__ import annotations

import pytest

from jsonui_test_cli import branch_tests as bt

from tests import _android_runtime as android

QUIET = 400
SETUP = 100
#: A request the "view model" sends this long after the wait began: past SETUP, before QUIET.
MID_MS = 50

_PROBE = '''package probe

import kotlinx.coroutines.test.TestDispatcher
import okhttp3.OkHttpClient
import okhttp3.Request

open class ProbeHarness(vm: Any, dispatcher: TestDispatcher) : BaseBranchHarness(vm, dispatcher) {
  override fun expectTransition(destination: String) {}
  override fun resolveString(key: String): String = key
}

class Overriding(vm: Any, dispatcher: TestDispatcher) : ProbeHarness(vm, dispatcher) {
  var calls = 0
  val seen = mutableListOf<String>()
  var fail = false
  override fun settle() {
    calls += 1
    seen.add(BranchDeliveries.quietOverrideMs?.toString() ?: "null")
    if (fail) throw IllegalStateException("override failed")
    super.settle()
  }
}

val client = OkHttpClient()
val routes = listOf(RouteSpec("load", "GET", Regex("^/load$"), "ok", mapOf("ok" to Triple(200, "{}", "application/json"))))
var base = ""
val dummy = Any()

fun load() {
  try { client.newCall(Request.Builder().url(base + "load").build()).execute().close() } catch (_: Exception) {}
}

/** One row of `testClass`: `send` is "none", "init" (a request before the wait) or "mid" (MID_MS into it). */
fun row(testClass: String?, send: String, make: (String, TestDispatcher) -> BranchHarness = { u, d -> base = u; ProbeHarness(dummy, d) }) {
  runBranchTest(routes, emptyMap(), { u: String, d: TestDispatcher -> base = u; make(u, d) }) { h, rec ->
    if (send == "init") { val t = Thread { load() }; t.start(); t.join() }
    if (send == "mid") Thread { Thread.sleep(MID_MS); load() }.apply { isDaemon = true }.start()
    val started = System.currentTimeMillis()
    if (testClass == null) settleBeforeAct(h) else settleBeforeAct(h, testClass)
    val waited = System.currentTimeMillis() - started
    println("ROW " + (testClass ?: "-") + " " + send + " " + BranchDeliveries.lastBeforeActQuietMs + " " + waited +
      " " + rec.countFor("load"))
  }
}

/** As a generated test class: the row's block, and so its settleBeforeAct(h), is inside the class. */
class CallerA {
  fun go() = runBranchTest(routes, emptyMap(), { u: String, d: TestDispatcher -> base = u; ProbeHarness(dummy, d) }) { h, _ ->
    settleBeforeAct(h)
    println("ROW A none " + BranchDeliveries.lastBeforeActQuietMs + " 0 0")
  }
}
class CallerB {
  fun go() = runBranchTest(routes, emptyMap(), { u: String, d: TestDispatcher -> base = u; ProbeHarness(dummy, d) }) { h, _ ->
    settleBeforeAct(h)
    println("ROW B none " + BranchDeliveries.lastBeforeActQuietMs + " 0 0")
  }
}

fun main(args: Array<String>) {
  when (args[0]) {
    "none" -> { row("C", "none"); row("C", "none"); row("C", "none") }
    "mid" -> { row("C", "none"); row("C", "mid"); row("C", "none") }
    "init" -> { row("C", "init"); row("C", "none"); row("C", "none") }
    "classes" -> { row("A", "init"); row("B", "none"); row("B", "none"); row("A", "none") }
    "override" -> {
      row("C", "none")
      var h: Overriding? = null
      row("C", "none", { _, d -> Overriding(dummy, d).also { h = it } })
      println("OVERRIDE " + h!!.calls + " " + h!!.seen.joinToString(",") + " " + BranchDeliveries.quietOverrideMs)
      var thrown = ""
      try {
        row("C", "none", { _, d -> Overriding(dummy, d).also { it.fail = true } })
      } catch (e: IllegalStateException) { thrown = e.message ?: "" }
      println("THROWN " + thrown.replace(' ', '_') + " " + BranchDeliveries.quietOverrideMs)
    }
    "caller" -> {
      CallerA().go(); CallerA().go(); CallerB().go()
      println("KEYS " + BranchDeliveries.fastPath("probe.CallerA") + " " + BranchDeliveries.fastPath("probe.CallerB"))
    }
    else -> error(args[0])
  }
  System.exit(0)
}
'''.replace("MID_MS", f"{MID_MS}L")


def _run(built, arm: str) -> tuple[list[tuple[str, str, int, int, int]], list[str]]:
    """(class, send, quiet the wait ended with, ms waited, load calls seen) per row, and the other lines."""
    import subprocess
    from tests import _toolchain as tc
    target_cp, out = built
    done = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.ProbeKt", arm],
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    lines = done.stdout.strip().splitlines()
    rows = []
    for x in lines:
        if x.startswith("ROW "):
            c, send, q, waited, n = x.split()[1:]
            rows.append((c, send, int(q), int(waited), int(n)))
    return rows, [x for x in lines if not x.startswith("ROW ")]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return android.build(tmp_path_factory.mktemp("before-act-android"), bt.KOTLIN_RUNTIME, _PROBE)


def test_the_declared_values():
    runtime = bt.KOTLIN_RUNTIME
    assert f"  const val QUIET_MS = {QUIET}L\n" in runtime and f"  const val SETUP_QUIET_MS = {SETUP}L\n" in runtime
    assert "fun settleBeforeAct(h: BranchHarness, testClass: String = callerTestClass()) {" in runtime


def test_a_class_with_no_request_waits_the_full_quiet_once_then_the_setup_quiet(built):
    rows, _ = _run(built, "none")
    assert [r[2] for r in rows] == [QUIET, SETUP, SETUP], rows
    assert rows[0][3] >= QUIET and all(r[3] < QUIET for r in rows[1:]), rows


def test_a_request_that_begins_during_the_wait_brings_back_the_full_quiet_for_good(built):
    rows, _ = _run(built, "mid")
    first, mid, after = rows
    assert first[2] == QUIET
    # the request began MID_MS in: QUIET_MS from then, and it was seen before the act
    assert mid[2] == QUIET and mid[3] >= MID_MS + QUIET and mid[4] == 1, rows
    assert after[2] == QUIET and after[3] >= QUIET, rows   # the class stays on QUIET_MS


def test_a_class_whose_first_row_sends_while_it_starts_never_takes_the_short_wait(built):
    rows, _ = _run(built, "init")
    assert [r[2] for r in rows] == [QUIET, QUIET, QUIET] and all(r[3] >= QUIET for r in rows), rows
    assert rows[0][4] == 1                                  # the start's request landed before the act


def test_each_class_keeps_its_own_memory(built):
    rows, _ = _run(built, "classes")
    assert [(r[0], r[2]) for r in rows] == [("A", QUIET), ("B", QUIET), ("B", SETUP), ("A", QUIET)], rows


def test_a_harness_override_of_settle_runs_with_the_shorter_quiet_handed_to_it_and_put_back(built):
    rows, other = _run(built, "override")
    assert [r[2] for r in rows] == [QUIET, SETUP], rows
    calls, seen, after = next(x for x in other if x.startswith("OVERRIDE ")).split()[1:]
    assert (calls, seen, after) == ("1", str(SETUP), "null"), other
    # an override that throws: the exception reaches the row, and the override is put back
    thrown, after = next(x for x in other if x.startswith("THROWN ")).split()[1:]
    assert (thrown, after) == ("override_failed", "null"), other


def test_the_class_is_the_callers_when_none_is_named(built):
    rows, other = _run(built, "caller")
    assert [r[2] for r in rows] == [QUIET, SETUP, QUIET], rows
    assert next(x for x in other if x.startswith("KEYS ")) == "KEYS true true", other


def test_control_without_the_class_memory_a_screen_that_sends_while_it_starts_gets_the_short_wait(tmp_path):
    runtime = bt.KOTLIN_RUNTIME
    old = "    null -> BranchDeliveries.setFastPath(testClass, !sawRequest)\n"
    assert runtime.count(old) == 1
    built = android.build(tmp_path / "nomemory", runtime.replace(old, "    null -> BranchDeliveries.setFastPath(testClass, true)\n"),
                          _PROBE)
    rows, _ = _run(built, "init")
    assert [r[2] for r in rows] == [QUIET, SETUP, SETUP], rows


def test_control_without_the_switch_a_request_during_the_short_wait_is_cut_off(tmp_path):
    runtime = bt.KOTLIN_RUNTIME
    old = "    return if (override != null && begunCount == 0 && deliveries.none { it.due > now }) override else QUIET_MS\n"
    assert runtime.count(old) == 1
    built = android.build(tmp_path / "noswitch", runtime.replace(old, "    return override ?: QUIET_MS\n"), _PROBE)
    rows, _ = _run(built, "mid")
    assert rows[1][3] < MID_MS + QUIET, rows                # it no longer waited QUIET_MS after the request
