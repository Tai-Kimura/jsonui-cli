"""13 §4.2 on iOS: `settleBeforeAct(h)`, the wait before the act — measured by RUNNING the emitted runtime (swiftc).

A row whose test has seen no request begin waits SETUP_QUIET_MS (100) before the act instead of QUIET_MS (400),
but only in a test class whose first row in the process waited the full QUIET_MS and saw none begin. A request
that begins during the wait brings QUIET_MS back from that moment; a row that saw one begin puts its class back on
QUIET_MS for the rest of the process. The wait goes through `h.settle()`, so a harness's own override runs, and
the shorter quiet is handed to it through `BranchDeliveries.quietOverrideMs`, put back after it.

`BranchDeliveries.lastBeforeActQuietMs` says which quiet each wait ended with; the wall time is a looser second
witness (at least QUIET_MS for a full wait). Each arm runs its rows in one process, as XCTest runs a class. The
controls take a part out and must turn their own case: without the class memory a screen whose view model sends
while it starts gets the short wait.

The "mid" row's premise — its timer fired in time to start the request inside the SETUP_QUIET_MS window — is
checked, not assumed: the row prints when its timer fired (the premise) and when the runtime recorded the request
(what is judged, printed for diagnosis), a run whose timer was late is run again (MID_TRIES), and a driver that
keeps being late is named as the test's, not the runtime's (ticket
jui-test-branch-settle-before-act-ios-mid-row-takes-short-wait-on-ci; the release-check runner fired a default
`asyncAfter` of 50 ms past 100 ms, reproduced under `taskpolicy -b`).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli import branch_tests as bt

from tests import _toolchain as tc
from tests import test_branch_settle_quiescence as sq

QUIET = 400
SETUP = 100
#: A request the "view model" sends this long after the wait began: past SETUP, before QUIET.
MID_MS = 50
#: A request the "view model" would send after the SETUP window has closed.
LATE_MS = SETUP + 150

_MAIN = """import Foundation
let ok = ["ok": (200, "{}", "application/json")]
let routes = [RouteSpec(op: "load", method: "GET", pattern: "^/load$", defaultScenario: "ok", scenarios: ok)]
let args = Array(CommandLine.arguments.dropFirst())
let dummy = NSObject()

final class Overriding: BaseBranchHarness {
  var calls = 0
  var seen: [String] = []
  override func settle() {
    calls += 1
    seen.append(BranchDeliveries.shared.quietOverrideMs.map(String.init) ?? "nil")
    super.settle()
  }
}

/// When the "mid" request's timer fired and when the runtime recorded the request (its startLoading), so the
/// test can tell a late driver from a late runtime. Written from the timer's thread, read by the row.
final class Witness {
  private let lock = NSLock()
  private var open = true
  private var firedAt: Date?
  private var begunAt: Date?
  /// The timer fired: `send` runs only while the row is open, under the lock `close` takes, so the row's session
  /// is not invalidated between the check and the task (a task made on an invalidated session throws).
  func fire(_ send: () -> Void) -> Bool {
    lock.lock(); defer { lock.unlock() }; firedAt = Date(); if open { send() }; return open
  }
  func begin() { lock.lock(); defer { lock.unlock() }; if open { begunAt = Date() } }
  var isOpen: Bool { lock.lock(); defer { lock.unlock() }; return open }
  /// Close the row: ms from `started` to the timer and to the request, or -1 for what had not happened yet.
  func close(_ started: Date) -> (Int, Int) {
    lock.lock(); defer { lock.unlock() }; open = false
    func ms(_ d: Date?) -> Int { d.map { Int($0.timeIntervalSince(started) * 1000) } ?? -1 }
    return (ms(firedAt), ms(begunAt))
  }
}

/// One row of `testClass`: `send` is "none", "init" (a request before the wait), "mid" (MID_MS into the wait) or
/// "late" (LATE_MS in, after the SETUP_QUIET_MS window).
/// The "mid" timer is strict, with no leeway, on a high QoS: a default `asyncAfter` was coalesced past the
/// SETUP_QUIET_MS window on a slow runner (measured under `taskpolicy -b`: +104 to +172 ms for 50).
func row(_ testClass: String, _ send: String, _ make: () -> BranchHarness = { BaseBranchHarness(vm: dummy) }) {
  runBranchTest(routes: routes, overrides: [:], harnessFactory: make) { h, rec in
    let session = URLSession(configuration: .default)
    func load() { session.dataTask(with: URL(string: "https://example.test/load")!) { _, _, _ in }.resume() }
    let witness = Witness()
    var timer: DispatchSourceTimer? = nil
    if send == "init" { load() }
    let started = Date()
    if send == "mid" || send == "late" {
      let t = DispatchSource.makeTimerSource(flags: .strict, queue: DispatchQueue.global(qos: .userInteractive))
      t.schedule(deadline: .now() + .milliseconds(send == "mid" ? MID : LATE), leeway: .nanoseconds(0))
      t.setEventHandler {
        t.cancel()
        guard witness.fire({ load() }) else { return }
        while witness.isOpen && rec.countFor("load") == 0 { usleep(500) }
        if rec.countFor("load") > 0 { witness.begin() }
      }
      t.resume()
      timer = t
    }
    settleBeforeAct(h, testClass)
    let waited = Int(Date().timeIntervalSince(started) * 1000)
    let q = BranchDeliveries.shared.lastBeforeActQuietMs.map(String.init) ?? "nil"
    let n = rec.countFor("load")
    let (fired, begun) = witness.close(started)
    timer?.cancel()
    print("ROW \\(testClass) \\(send) \\(q) \\(waited) \\(n) \\(fired) \\(begun)")
    session.invalidateAndCancel()
  }
}

let MID = Int(args[1])!
let LATE = Int(args[2])!
switch args[0] {
case "none":
  row("C", "none"); row("C", "none"); row("C", "none")
case "mid":
  row("C", "none"); row("C", "mid"); row("C", "none")
case "late":
  row("C", "none"); row("C", "late")
case "init":
  row("C", "init"); row("C", "none"); row("C", "none")
case "classes":
  row("A", "init"); row("B", "none"); row("B", "none"); row("A", "none")
case "override":
  row("C", "none")
  let h = Overriding(vm: dummy)
  row("C", "none", { h })
  print("OVERRIDE \\(h.calls) \\(h.seen.joined(separator: ",")) " +
        (BranchDeliveries.shared.quietOverrideMs.map(String.init) ?? "nil"))
default:
  fatalError(args[0])
}
"""


def _build(work: Path, runtime: str) -> Path:
    tc.tool("swiftc")
    work.mkdir(parents=True, exist_ok=True)
    (work / "shim.swift").write_text(sq._SWIFT_SHIM, encoding="utf-8")
    (work / "runtime.swift").write_text(runtime, encoding="utf-8")
    (work / "main.swift").write_text(_MAIN, encoding="utf-8")
    binary = work / "prog"
    build = subprocess.run(["swiftc", "-Onone", "-o", str(binary), str(work / "shim.swift"),
                            str(work / "runtime.swift"), str(work / "main.swift")],
                           capture_output=True, text=True, timeout=600)
    assert build.returncode == 0, f"emitted runtime did not compile:\n{build.stderr[:4000]}"
    return binary


def _rows(binary: Path, arm: str) -> tuple[list[tuple[str, str, int, int, int, int, int]], list[str]]:
    """(class, send, quiet the wait ended with, ms waited, load calls seen, ms to the "mid" timer, ms to its request
    being recorded — both -1 when not before the row ended) per row, and the other lines."""
    run = subprocess.run([str(binary), arm, str(MID_MS), str(LATE_MS)], capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stderr[:3000]
    lines = run.stdout.strip().splitlines()
    assert not [x for x in lines if x.startswith("XCTFail")], lines
    rows = []
    for x in lines:
        if x.startswith("ROW "):
            c, send, q, waited, n, fired, begun = x.split()[1:]
            rows.append((c, send, int(q), int(waited), int(n), int(fired), int(begun)))
    return rows, [x for x in lines if not x.startswith("ROW ")]


#: How many times a "mid" arm is run before a driver that keeps missing the window is named.
MID_TRIES = 3
#: How late the "mid" timer may fire and still start its request inside the window: the time from resume to the
#: runtime's startLoading, which no URLProtocol sees (measured up to about 26 ms under `taskpolicy -b`), is left
#: inside SETUP_QUIET_MS.
MID_SLACK_MS = 25


def _mid_rows(binary: Path) -> list[tuple[str, str, int, int, int, int, int]]:
    """The "mid" arm's rows from a run whose timer fired in time to start its request inside the SETUP_QUIET_MS
    window (by MID_MS + MID_SLACK_MS) — the premise of every assertion on that row, checked rather than assumed.
    Only the test's own side is the premise: when the runtime recorded the request (row[6]) is what the row
    judges, so it is printed for diagnosis and never excuses a run. A run whose timer fired late says nothing
    about the runtime, so it is run again, up to MID_TRIES times; then the test's own driver is named as late."""
    tries = []
    for _ in range(MID_TRIES):
        rows, _ = _rows(binary, "mid")
        if 0 <= rows[1][5] <= MID_MS + MID_SLACK_MS:
            return rows
        tries.append(rows)
    pytest.fail(f"the test's driver was late, not the runtime: in {MID_TRIES} runs the mid timer never fired by "
                f"{MID_MS + MID_SLACK_MS} ms (ms to the timer, ms to the request recorded: "
                f"{[(r[1][5], r[1][6]) for r in tries]}); rows {tries}")


@pytest.fixture(scope="module")
def binary(tmp_path_factory) -> Path:
    return _build(tmp_path_factory.mktemp("before-act-ios"), sq._swift_runtime())


def test_the_declared_values():
    runtime = bt.SWIFT_RUNTIME
    assert f"  let quietMs = {QUIET}\n" in runtime and f"  let setupQuietMs = {SETUP}\n" in runtime
    assert "func settleBeforeAct(_ h: BranchHarness, _ testClass: String = #fileID) {" in runtime


def test_a_class_with_no_request_waits_the_full_quiet_once_then_the_setup_quiet(binary):
    rows, _ = _rows(binary, "none")
    assert [r[2] for r in rows] == [QUIET, SETUP, SETUP], rows
    assert rows[0][3] >= QUIET and all(r[3] < QUIET for r in rows[1:]), rows


def test_a_request_that_begins_during_the_wait_brings_back_the_full_quiet_for_good(binary):
    rows = _mid_rows(binary)
    first, mid, after = rows
    assert first[2] == QUIET
    # the request began MID_MS in: QUIET_MS from then, and it was seen before the act
    assert mid[2] == QUIET and mid[3] >= MID_MS + QUIET and mid[4] == 1, rows
    assert after[2] == QUIET and after[3] >= QUIET, rows   # the class stays on QUIET_MS


def test_a_request_that_would_begin_after_the_window_does_not_lengthen_the_short_wait(binary):
    # The other side of the mid row: only a request that begins inside the window brings QUIET_MS back.
    rows, _ = _rows(binary, "late")
    first, late = rows
    assert first[2] == QUIET, rows
    assert late[2] == SETUP and late[3] < QUIET and late[4] == 0, rows
    # its timer fired outside the window, if at all before the row ended (a slow wait can outlast LATE_MS)
    assert all(t == -1 or t >= SETUP for t in late[5:7]), rows


def test_a_class_whose_first_row_sends_while_it_starts_never_takes_the_short_wait(binary):
    rows, _ = _rows(binary, "init")
    assert [r[2] for r in rows] == [QUIET, QUIET, QUIET] and all(r[3] >= QUIET for r in rows), rows
    assert rows[0][4] == 1                                  # the start's request landed before the act


def test_each_class_keeps_its_own_memory(binary):
    rows, _ = _rows(binary, "classes")
    assert [(r[0], r[2]) for r in rows] == [("A", QUIET), ("B", QUIET), ("B", SETUP), ("A", QUIET)], rows


def test_a_harness_override_of_settle_runs_with_the_shorter_quiet_handed_to_it_and_put_back(binary):
    rows, other = _rows(binary, "override")
    assert [r[2] for r in rows] == [QUIET, SETUP], rows
    calls, seen, after = next(x for x in other if x.startswith("OVERRIDE ")).split()[1:]
    assert (calls, seen, after) == ("1", str(SETUP), "nil"), other


def test_control_without_the_class_memory_a_screen_that_sends_while_it_starts_gets_the_short_wait(tmp_path):
    runtime = sq._swift_runtime()
    old = "    deliveries.setFastPath(testClass, none)\n"
    assert runtime.count(old) == 1
    rows, _ = _rows(_build(tmp_path / "nomemory", runtime.replace(old, "    deliveries.setFastPath(testClass, true)\n")),
                    "init")
    assert [r[2] for r in rows] == [QUIET, SETUP, SETUP], rows


def test_control_without_the_switch_a_request_during_the_short_wait_is_cut_off(tmp_path):
    runtime = sq._swift_runtime()
    old = "    if let o = overrideMs, begunSinceReset == 0, count == 0 { return o }\n"
    assert runtime.count(old) == 1
    rows = _mid_rows(_build(tmp_path / "noswitch", runtime.replace(old, "    if let o = overrideMs { return o }\n")))
    assert rows[1][3] < MID_MS + QUIET, rows                # it no longer waited QUIET_MS after the request
