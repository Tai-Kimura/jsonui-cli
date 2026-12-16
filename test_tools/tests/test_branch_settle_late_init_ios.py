"""13 §4.4, the watch for a false green, on iOS: the fixture `settle-late-init` RUN as XCTest runs a class.

The fixture's screen (`feed`) has a view model that loads the feed once by itself startDelayMs (250) after it is made
— past SETUP_QUIET_MS (100), before QUIET_MS (400) — with the same request its `onRefresh` sends. If the wait before
the act took the short quiet, that start-up request would land after `rec.mark()` and be read as the act's: a
"not-called" row goes red for nothing, and a "called" row stays green though the act sent nothing. The per-class guard
of `settleBeforeAct` (the class's first row waits QUIET_MS, sees the request begin, and keeps the class on QUIET_MS)
is what stops it.

The generated test file, the runtime it was generated with, the fixture's harness and view model are built as a local
Swift package (Swift 6, MainActor default isolation, as verify-app's ios/Package.swift) and run with `swift test` on
this Mac — the real BranchDeliveries, the real clock, the class's rows in one process, no simulator; nothing of the
generated files is changed. The harness writes, for each row, the quiet its wait before the act ended with
(`lastBeforeActQuietMs`) and how many loadFeed calls its window counted: every row waits QUIET_MS, and a "called" row
counts exactly the act's one. The controls take the class memory out of the runtime, and the request out of the act,
and must turn their cases.

The fixture's folder is shared with Android (13 §4.4): spec, API, mocks at the top, `ios/` here, `android/` beside it.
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

from tests import _toolchain as tc

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "settle-late-init"
TESTS = "ios/Tests/Generated"
VM = "ios/Sources/LateFeed/FeedViewModel.swift"
GENERATED = [f"{TESTS}/FeedBranchesTest.swift", f"{TESTS}/JsonuiBranchRuntime.swift"]
GENERATE = ["generate", "branch-tests", "feed", "--platform", "ios", "--module", "LateFeed",
            "--out-dir", TESTS, "--harness-dir", TESTS]
NOT_CALLED = {"test_onRefresh_branch_2", "test_onRefresh_branch_4"}
CALLED = {"test_onRefresh_branch_1", "test_onRefresh_branch_3"}
ROWS = sorted(NOT_CALLED | CALLED)

PACKAGE = """// swift-tools-version:6.2
import PackageDescription

let package = Package(
    name: "LateFeed",
    platforms: [.macOS(.v14)],
    targets: [
        .target(name: "LateFeed", path: "Sources/LateFeed", swiftSettings: [.defaultIsolation(MainActor.self)]),
        .testTarget(name: "LateFeedTests", dependencies: ["LateFeed"], path: "Tests/Generated",
                    swiftSettings: [.defaultIsolation(MainActor.self)]),
    ]
)
"""

#: the class memory taken out: every class gets the short wait from its second row on
NO_MEMORY = ("    deliveries.setFastPath(testClass, none)\n", "    deliveries.setFastPath(testClass, true)\n")
#: the act's request taken out: onRefresh sends nothing when online
NO_REQUEST = ("    if data.loading { return }\n    Thread { [self] in load() }.start()\n",
              "    if data.loading { return }\n")


def _cli(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, "-m", "jsonui_test_cli.cli", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=300)


def _replaced(path: Path, pair: tuple[str, str]) -> None:
    old, new = pair
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1, old
    path.write_text(text.replace(old, new), encoding="utf-8")


def _run(work: Path, *, runtime: tuple[str, str] | None = None, vm: tuple[str, str] | None = None):
    """(rows run, rows failed, per row (quiet before the act, loadFeed calls in its window), output)."""
    tc.tool("swift")
    pkg = work / "pkg"
    shutil.copytree(FIXTURE / "ios", pkg)
    (pkg / "Package.swift").write_text(PACKAGE, encoding="utf-8")
    if runtime:
        _replaced(pkg / "Tests" / "Generated" / "JsonuiBranchRuntime.swift", runtime)
    if vm:
        _replaced(pkg / "Sources" / "LateFeed" / "FeedViewModel.swift", vm)
    probe = work / "probe.txt"
    probe.write_text("", encoding="utf-8")
    # no network: the runtime's protocol answers every request, and a package resolve has nothing to fetch
    env = dict(os.environ, JSONUI_SETTLE_PROBE=str(probe), http_proxy="http://127.0.0.1:9",
               https_proxy="http://127.0.0.1:9")
    done = subprocess.run(["swift", "test", "--scratch-path", str(work / "build")], cwd=pkg, capture_output=True,
                          text=True, timeout=1200, env=env)
    text = done.stdout + done.stderr
    # a build error, not a failed row (XCTest prints those as "<file>:<line>: error: -[Class test] : failed - …")
    assert "error:" not in re.sub(r"(?m)^.*(Test Case |error: -\[).*$", "", text), text[-4000:]
    ran = re.findall(r"Test Case '-\[LateFeedTests\.FeedBranchesTest (\w+)\]' (passed|failed)", text)
    assert [n for n, _ in ran] == ROWS, text[-4000:]       # one class, its rows in order, in one process
    assert (done.returncode == 0) == all(s == "passed" for _, s in ran), text[-4000:]
    rows = [tuple(int(x) for x in line.split()) for line in probe.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == len(ROWS), (rows, text[-3000:])
    return len(ran), {n for n, s in ran if s == "failed"}, dict(zip(ROWS, rows)), text


@pytest.fixture(scope="module")
def guarded(tmp_path_factory):
    return _run(tmp_path_factory.mktemp("late-init-ios"))


def test_the_generated_files_are_current(tmp_path):
    app = tmp_path / "app"
    shutil.copytree(FIXTURE, app)
    done = _cli(app, *GENERATE)
    assert done.returncode == 0, done.stdout + done.stderr
    for rel in GENERATED:
        assert (app / rel).read_bytes() == (FIXTURE / rel).read_bytes(), f"{rel}: regenerate the fixture ({GENERATE})"


def test_the_start_up_request_falls_between_the_two_quiets():
    assert "  public static let startDelayMs = 250\n" in (FIXTURE / VM).read_text(encoding="utf-8")
    runtime = bt.SWIFT_RUNTIME
    assert "  let setupQuietMs = 100\n" in runtime and "  let quietMs = 400\n" in runtime
    test = (FIXTURE / TESTS / "FeedBranchesTest.swift").read_text(encoding="utf-8")
    assert test.count("      settleBeforeAct(h)\n") == 4 and test.count("@MainActor func test_") == 4


def test_with_the_class_guard_every_row_is_green_and_never_takes_the_short_wait(guarded):
    run, failed, rows, text = guarded
    assert (run, failed) == (4, set()), text[-3000:]
    assert {r[0] for r in rows.values()} == {bt.QUIET_MS}, rows   # every row's wait before the act: QUIET_MS
    # the start-up request is not in any window: a called row counts the act's one, a not-called row none
    assert {n: r[1] for n, r in rows.items()} == {n: (1 if n in CALLED else 0) for n in ROWS}, rows


def test_with_the_class_guard_an_act_that_sends_nothing_is_red_in_every_called_row(tmp_path):
    run, failed, rows, text = _run(tmp_path / "w", vm=NO_REQUEST)
    assert (run, failed) == (4, CALLED), text[-3000:]
    assert {r[1] for r in rows.values()} == {0}, rows


def test_control_without_the_class_memory_the_start_up_request_reddens_a_not_called_row(tmp_path):
    run, failed, rows, text = _run(tmp_path / "w", runtime=NO_MEMORY)
    assert run == 4 and failed and failed <= NOT_CALLED, text[-3000:]
    # the first row waited QUIET_MS; the later ones took the short wait, and the called one counted the start-up
    # request with the act's
    assert [rows[n][0] for n in ROWS] == [bt.QUIET_MS, 100, 100, 100], rows
    assert rows["test_onRefresh_branch_3"][1] == 2, rows
    assert "api.loadFeed: this row says not-called" in text, text[-3000:]


def test_control_without_the_class_memory_an_act_that_sends_nothing_passes_a_called_row(tmp_path):
    """The false green itself: the start-up request is counted as the act's."""
    run, failed, rows, text = _run(tmp_path / "w", runtime=NO_MEMORY, vm=NO_REQUEST)
    assert run == 4 and CALLED - failed, text[-3000:]
