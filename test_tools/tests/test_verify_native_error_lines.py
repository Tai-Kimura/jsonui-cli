"""06 §14.4: when xcodebuild or gradlew leaves no result, the first error line of its output goes into the reason
(06 §14.3) and the error lines (or the last 40) to standard error; 07 picks the same line for `the build of the copy
failed` (7.4.1, 7.5.1) and for a first baseline that left no result (8 step 4). Web is left as it was."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import run, runners
from jsonui_test_cli.verify.mutate_types import JobFailed, RunResult, Verdict

METAL = "error: cannot execute tool 'metal' due to missing Metal Toolchain; use: xcodebuild -downloadComponent MetalToolchain"


def _logs(tmp_path: Path, stdout: str, stderr: str = "") -> Path:
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    (out / "stdout.log").write_text(stdout, encoding="utf-8")
    (out / "stderr.log").write_text(stderr, encoding="utf-8")
    return out


# --- native_error_lines ---

def test_the_ios_error_lines():
    so = ("Build settings from command line:\n    note: x\n" + METAL + "\n"
          "/tmp/a/A.swift:3:5: error: cannot find 'x' in scope\n"
          "    error: indented, not at the line start\n"
          "warning: not an error\n** BUILD FAILED **\n")
    se = "2026-12-15 xcodebuild[1:2] error: not at the line start either\nerror: from stderr\n"
    assert runners.native_error_lines("ios", so, se) == [
        METAL, "/tmp/a/A.swift:3:5: error: cannot find 'x' in scope", "error: from stderr"]


def test_the_android_error_lines():
    so = ("> Task :app:compileDebugKotlin FAILED\n"
          "e: file:///p/A.kt:3:5 Unresolved reference 'x'.\n"
          "FAILURE: Build failed with an exception.\n\n* What went wrong:\n\n"
          "Execution failed for task ':app:compileDebugKotlin'.\n> Compilation error.\n"
          "  e: indented, not taken\n")
    assert runners.native_error_lines("android", so, "") == [
        "e: file:///p/A.kt:3:5 Unresolved reference 'x'.", "FAILURE: Build failed with an exception.",
        "Execution failed for task ':app:compileDebugKotlin'."]


def test_web_has_no_error_lines():
    assert runners.native_error_lines("web", METAL + "\n", "") == []


# --- <line> ---

def test_the_line_is_the_first_error_line_else_the_last_solid_line():
    assert runners.native_line("ios", "a\n" + METAL + "\nerror: second\n", "") == METAL
    assert runners.native_line("ios", "first\nlast out\n\n", "  last err  \n\n") == "last err"
    assert runners.native_line("ios", "only out\n", "") == "only out"
    assert runners.native_line("ios", "", "") is None and runners.native_line("ios", "\n  \n", "\n") is None


def test_the_line_is_cut_at_200_code_points():
    long = "error: " + "あ" * 300
    got = runners.native_line("ios", long, "")
    assert got == long[:200] + "…" and len(got) == 201
    exact = "error: " + "x" * 193
    assert runners.native_line("ios", exact, "") == exact


# --- the standard-error block ---

def test_the_block_holds_the_error_lines_without_repeats_at_most_20():
    lines = [f"error: e{i % 25}" for i in range(60)]
    block = runners.native_block("ios", "register", 65, "\n".join(lines), "")
    assert block[0] == "verify run: [ios] register: xcodebuild exit 65:"
    assert block[1:] == [f"  error: e{i}" for i in range(20)]


def test_the_block_without_error_lines_is_the_last_40_lines():
    so = "\n".join(f"line {i}" for i in range(50)) + "\n\n"
    block = runners.native_block("android", "register", 1, so, "tail of stderr")
    assert block[0] == "verify run: [android] register: gradlew exit 1:"
    body = (so.splitlines() + ["tail of stderr"])[-40:]
    assert block[1:] == ["  " + x for x in body] and "  " in block   # an empty line stays


def test_a_block_line_is_cut_at_300_and_an_empty_output_has_no_block():
    block = runners.native_block("ios", "s", 65, "error: " + "x" * 400, "")
    assert block[1] == "  " + ("error: " + "x" * 400)[:300] + "…"
    assert runners.native_block("ios", "s", 65, "", "\n") == []


# --- 06 §14.3: the reason, and the block on standard error ---

def test_the_reason_and_the_block_of_an_ios_run_that_left_no_result(tmp_path, capsys):
    out = _logs(tmp_path, "Command line invocation:\n" + METAL + "\n** TEST FAILED **\n")
    reason = run._no_result_reason("ios", "register", SimpleNamespace(exit=65), out)
    assert reason == "the test command produced no result (exit 65): " + METAL
    assert capsys.readouterr().err.splitlines() == ["verify run: [ios] register: xcodebuild exit 65:", "  " + METAL]


def test_the_reason_of_an_android_run_names_what_went_wrong(tmp_path, capsys):
    out = _logs(tmp_path, "", "\n* What went wrong:\nCould not resolve all files.\n")
    reason = run._no_result_reason("android", "register", SimpleNamespace(exit=1), out)
    assert reason == "the test command produced no result (exit 1): Could not resolve all files."
    assert "verify run: [android] register: gradlew exit 1:" in capsys.readouterr().err


def test_an_empty_output_keeps_the_plain_reason_and_web_is_unchanged(tmp_path, capsys):
    out = _logs(tmp_path, "", "")
    assert run._no_result_reason("ios", "register", SimpleNamespace(exit=65), out) == \
        "the test command produced no result (exit 65)"
    out = _logs(tmp_path, METAL + "\n")
    assert run._no_result_reason("web", "register", SimpleNamespace(exit=1), out) == \
        "the test command produced no result (exit 1)"
    assert capsys.readouterr().err == ""


def test_missing_log_files_read_as_empty(tmp_path, capsys):
    assert run._no_result_reason("ios", "register", SimpleNamespace(exit=65), tmp_path / "none") == \
        "the test command produced no result (exit 65)"


# --- 07: the build of the copy, and the first baseline ---

def test_the_build_failed_text_picks_the_first_error_line(tmp_path):
    out = _logs(tmp_path, "x\n" + METAL + "\nerror: later\n")
    assert runners.build_failed_text("ios", 65, out / "stdout.log", out / "stderr.log") == \
        "the build of the copy failed (exit 65): " + METAL
    out = _logs(tmp_path / "a", "", "FAILURE: Build failed with an exception.\n")
    assert runners.build_failed_text("android", 1, out / "stdout.log", out / "stderr.log") == \
        "the build of the copy failed (exit 1): FAILURE: Build failed with an exception."
    out = _logs(tmp_path / "e", "", "")
    assert runners.build_failed_text("ios", 65, out / "stdout.log", out / "stderr.log") == \
        "the build of the copy failed (exit 65)"


@pytest.mark.parametrize("platform,line,tail", [
    ("ios", METAL, ": the test command produced no result (exit 65): " + METAL),
    ("ios", None, ": the test command produced no result (exit 65)"),
    ("web", METAL, ""),
])
def test_a_first_baseline_that_left_no_result_says_why(tmp_path, platform, line, tail):
    from tests import test_verify_mutate_flow as FL

    class Empty(FL.Engine):
        def run(self, job, tests, mutant, reach, timeout_s):
            self.calls.append((mutant, tuple(FL.NAME[t] for t in tests), reach))
            return RunResult("ok", {t: Verdict("none", 0, "") for t in tests}, 1.0, {} if reach else None, "",
                             raw=[] if reach else None, exit=65, error_line=line)
    w = FL._world(tmp_path, engine=Empty())
    with pytest.raises(JobFailed) as e:
        w.runner._pair(w.pair, w.job, w.engine, w.board, platform)
    assert e.value.code == "baseline-diverged"
    assert e.value.text == "no test that passed in the run record passed with every mutant off" + tail
