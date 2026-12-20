"""The end of a row on Android: the calls its view model left on OkHttp end,
and what they put on Main runs, before `Dispatchers.resetMain()` — the
emitted runtime compiled whole and RUN against MockWebServer.

Before (2.6.22): `runBranchTest`'s `finally` retired the server and reset
Main at once. A call the row did not wait for was still running; its
return to Main (an OkHttp thread resuming the view model's coroutine)
could meet `resetMain()` or the next row's `setMain()`, and
kotlinx-coroutines-test threw "Dispatchers.Main is used concurrently with
setting it" — on a busy machine, now and then.

Now the harness builds its client on `BranchHttp.dispatcher`, and the end
of the row cancels its calls, waits until none runs (at most
`BranchHttp.DRAIN_MS`), runs the row's Main until idle, then retires the
server and resets Main. A call still running past DRAIN_MS is named, and
the test's outcome stands.

Pinned jars from a Gradle cache (no Gradle run): in no CI job;
run-suites.sh's Android leg owns this file.
"""
from __future__ import annotations

import subprocess

import pytest

from jsonui_test_cli import branch_tests as bt
from tests import _android_runtime as android
from tests import _toolchain as tc

RACE = "Dispatchers.Main is used concurrently with setting it"

_PROBE = '''package probe

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.test.TestDispatcher
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.atomic.AtomicInteger
import kotlin.coroutines.resume

class ProbeHarness(vm: Any, dispatcher: TestDispatcher) : BaseBranchHarness(vm, dispatcher) {
  override fun expectTransition(destination: String) {}
  override fun resolveString(key: String): String = key
}

/** The harness's client, on the runtime's dispatcher (the README's line). */
val client: OkHttpClient = OkHttpClient.Builder().dispatcher(BranchHttp.dispatcher).build()
/** Continuations that came back to Main and ran. */
val resumed = AtomicInteger()

/** A suspending call the way an adapter makes one: enqueue, and resume the
 * caller's coroutine from the OkHttp thread. */
suspend fun fetch(url: String, holdMs: Long): String = suspendCancellableCoroutine { c ->
  client.newCall(Request.Builder().url(url).build()).enqueue(object : Callback {
    override fun onFailure(call: Call, e: IOException) { c.resume("failed") }
    override fun onResponse(call: Call, response: Response) {
      response.close()
      if (holdMs > 0) Thread.sleep(holdMs)
      c.resume(response.code.toString())
    }
  })
}

/** The row the load test is in (-1 before the first, -2 after the last). */
@Volatile var currentRow = -1
/** Returns to Main that ran outside the row whose view model made the call. */
val misplaced = AtomicInteger()

class VM(private val base: String, private val row: Int = 0) {
  @Volatile var outcome = ""
  fun load(holdMs: Long = 0L) {
    CoroutineScope(Dispatchers.Main).launch {
      outcome = fetch(base + "items", holdMs)
      resumed.incrementAndGet()
      if (currentRow >= 0 && currentRow != row) misplaced.incrementAndGet()
    }
  }
}

fun routes(delayMs: Long) = listOf(RouteSpec("listItems", "GET", Regex("^/items$"), "ok",
  mapOf("ok" to Triple(200, "[]", "application/json")),
  delays = if (delayMs > 0) mapOf("ok" to delayMs) else emptyMap()))

/** Start the load and end the row once the request reached the server,
 * without waiting for its answer. */
fun startAndLeave(h: BranchHarness, rec: Recorder, main: TestDispatcher, holdMs: Long = 0L) {
  (h.vm as VM).load(holdMs)
  main.scheduler.runCurrent()
  val until = System.currentTimeMillis() + 3000
  while (rec.countFor("listItems") == 0 && System.currentTimeMillis() < until) Thread.sleep(2)
}

fun leftRunningRow() {
  var main: TestDispatcher? = null
  runBranchTest(routes(3000L), emptyMap(), { url, d -> main = d; ProbeHarness(VM(url), d) }) { h, rec ->
    startAndLeave(h, rec, main!!)
    println("SENT " + rec.countFor("listItems"))
  }
  println("RUNNING " + BranchHttp.dispatcher.runningCallsCount())
  val inRow = resumed.get()
  main!!.scheduler.advanceUntilIdle()
  println("RESUMED_IN_ROW " + inRow)
  println("LEFT_ON_MAIN " + (resumed.get() - inRow))
}

fun stuckCallbackRow() {
  var main: TestDispatcher? = null
  try {
    runBranchTest(routes(0L), emptyMap(), { url, d -> main = d; ProbeHarness(VM(url), d) }) { h, rec ->
      startAndLeave(h, rec, main!!, holdMs = 8000L)
      Thread.sleep(200)                         // the callback is running
      throw AssertionError("the row's own failure")
    }
  } catch (e: AssertionError) {
    println("THROWN " + e.message)
  }
}

fun load(rows: Int, perRow: Int) {
  val races = AtomicInteger()
  val mainMisuse = AtomicInteger()       // any failure naming Dispatchers.Main (the race among them)
  fun count(t: Throwable?) {
    var c = t
    var named = false
    while (c != null) {
      if (c.message?.contains("__RACE__") == true) races.incrementAndGet()
      if (c.message?.contains("Dispatchers.Main") == true) named = true
      c = c.cause
    }
    if (named) mainMisuse.incrementAndGet()
  }
  Thread.setDefaultUncaughtExceptionHandler { _, t -> count(t) }
  val spin = (1..Runtime.getRuntime().availableProcessors() * 2).map {
    Thread { var x = 0L; while (true) x += System.nanoTime() % 7 }.apply { isDaemon = true; start() }
  }
  for (i in 0 until rows) {
    var main: TestDispatcher? = null
    try {
      runBranchTest(routes(0L), emptyMap(), { url, d -> main = d; ProbeHarness(VM(url, i), d) }) { h, rec ->
        currentRow = i
        // perRow calls whose returns to Main are spread over the row's end
        for (j in 0 until perRow) (h.vm as VM).load(holdMs = j * 3L)
        main!!.scheduler.runCurrent()
        val until = System.currentTimeMillis() + 3000
        while (rec.countFor("listItems") < perRow && System.currentTimeMillis() < until) Thread.sleep(1)
        Thread.sleep((i % 5) * 3L)
      }
    } catch (t: Throwable) {
      count(t)
    }
  }
  currentRow = -2
  Thread.sleep(500)
  println("SPIN " + spin.size)
  println("ROWS " + rows)
  println("CALLS " + resumed.get())
  println("RACES " + races.get())
  println("MAIN_MISUSE " + mainMisuse.get())
  println("MISPLACED " + misplaced.get())
}

fun main(args: Array<String>) {
  when (args[0]) {
    "left-running" -> leftRunningRow()
    "stuck" -> stuckCallbackRow()
    "load" -> load(args[1].toInt(), args[2].toInt())
  }
  System.out.flush()
  System.exit(0)
}
'''.replace("__RACE__", RACE)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return android.build(tmp_path_factory.mktemp("okhttp-drain-android"), bt.KOTLIN_RUNTIME, _PROBE)


def _run(built, *args: str) -> tuple[dict, list[str]]:
    target_cp, out = built
    done = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.ProbeKt", *args],
                          capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    got = dict(line.split(" ", 1) for line in done.stdout.strip().splitlines() if " " in line)
    said = [line for line in done.stderr.splitlines() if line.startswith("jsonui-test branch test [")]
    return got, said


def test_a_call_the_row_left_running_ends_and_returns_to_main_before_the_row_ends(built):
    """A scenario's delayMs holds the answer 3 s; the row ends without
    waiting. Before: still running after runBranchTest (RUNNING 1), its
    return to Main due after Main was reset."""
    got, said = _run(built, "left-running")
    assert got["SENT"] == "1", got
    assert got["RUNNING"] == "0", got
    assert got["RESUMED_IN_ROW"] == "1", got       # cancelled, resumed with its failure, run on the row's Main
    assert got["LEFT_ON_MAIN"] == "0", got
    assert said == [], said


def test_a_call_still_running_past_the_drain_is_named_and_the_outcome_stands(built):
    """A callback that keeps its call running past DRAIN_MS: named with the
    count and the test, and the row's own failure is the one thrown."""
    got, said = _run(built, "stuck")
    assert got["THROWN"] == "the row's own failure", got
    assert len(said) == 1, said
    assert said[0].startswith("jsonui-test branch test [ProbeKt.stuckCallbackRow] http_still_running: "
                              "1 OkHttp call(s) still running 5000 ms after the row cancelled them"), said


def test_forty_rows_under_a_busy_cpu_never_meet_main_being_set(built):
    """Threads fill every CPU; 40 rows each leave 10 calls whose returns to
    Main are spread over 0..27 ms around the row's end. The race itself is
    a reader of Main caught inside setMain/resetMain, rarer than this test
    can count on (measured on the 2.6.22 runtime: 0 in 40 and in 400 rows);
    what makes it possible is a return to Main outside its own row — on the
    next row's Main, or on none — and that is counted too (the 2.6.22
    runtime: most of the late ones)."""
    got, _ = _run(built, "load", "40", "10")
    assert got["ROWS"] == "40" and int(got["SPIN"]) >= 2, got
    assert got["RACES"] == "0", got
    assert got["MAIN_MISUSE"] == "0", got
    assert got["MISPLACED"] == "0", got
    assert got["CALLS"] == "400", got            # every return ran, inside its own row
