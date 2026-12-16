"""06 §6.9: run.phases and --json's sharedMs — the clock of a pair, the native command split from its log and files."""
from __future__ import annotations

import ast
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from jsonui_test_cli.verify import record, run, run_timings, runners
from jsonui_test_cli.verify.run_timings import Clock, NativeSplit, phases

W0 = 1_800_000_000.0   # the wall time the native command started


def _clock(*, split=None, not_after_ms=0, native=True) -> Clock:
    c = Clock(started=100.0)
    if native:
        c.native_start, c.native_wall, c.native_end = 100.4, W0, 112.0
    c.split, c.not_after_ms = split, not_after_ms
    return c


def test_the_five_keys():
    c = _clock(split=NativeSplit(build_end=W0 + 9.1, test_start=W0 + 9.5, test_end=W0 + 11.0))
    assert phases(c, now=113.3) == {"prepareMs": 400, "buildMs": 9100, "launchMs": 400, "testMs": 1500,
                                    "afterMs": 1300}
    assert tuple(phases(c, now=113.3)) == run_timings.KEYS == tuple(record.KEYS["runPhases"])


def test_without_the_xctestrun_build_and_launch_are_in_build():
    c = _clock(split=NativeSplit(test_start=W0 + 9.5, test_end=W0 + 11.0))
    p = phases(c, now=113.3)
    assert p["buildMs"] == 9500 and p["launchMs"] is None and p["testMs"] == 1500


def test_a_negative_time_is_null():
    # the log's clock behind the command's start: build would be negative
    c = _clock(split=NativeSplit(test_start=W0 - 0.5, test_end=W0 + 1.0))
    p = phases(c, now=113.3)
    assert p["buildMs"] is None and p["launchMs"] is None and p["testMs"] == 1500
    # the .xctestrun after the first test: launch would be negative
    c = _clock(split=NativeSplit(build_end=W0 + 2, test_start=W0 + 1.5, test_end=W0 + 3.0))
    p = phases(c, now=113.3)
    assert p["buildMs"] == 2000 and p["launchMs"] is None and p["testMs"] == 1500


def test_no_test_ran_the_three_inside_are_null():
    for split in (None, NativeSplit(), NativeSplit(test_start=W0 + 1)):
        p = phases(_clock(split=split), now=113.3)
        assert p["buildMs"] is None and p["launchMs"] is None and p["testMs"] is None
        assert p["prepareMs"] == 400 and p["afterMs"] == 1300


def test_no_native_command_is_all_preparing():
    p = phases(_clock(native=False), now=100.25)
    assert p == {"prepareMs": 250, "buildMs": None, "launchMs": None, "testMs": None, "afterMs": None}


def test_the_launch_only_run_is_not_in_after():
    p = phases(_clock(not_after_ms=800), now=113.3)
    assert p["afterMs"] == 500


# --- the native command split from what it left ---


def _local(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _ios_log(out: Path) -> None:
    out.mkdir(exist_ok=True)
    (out / "stdout.log").write_text("\n".join([
        "Test Suite 'Selected tests' started at " + _local(W0 + 9.5),
        "Test Suite 'AppTests.xctest' started at " + _local(W0 + 9.6),
        "Test Case '-[AppTests.ATests test_a]' passed (0.010 seconds).",
        "Test Suite 'AppTests.xctest' passed at " + _local(W0 + 10.9),
        "Test Suite 'Selected tests' failed at " + _local(W0 + 11.0),
    ]) + "\n", encoding="utf-8")


def test_ios_a_pair_that_built_ends_its_build_where_build_for_testing_ended(tmp_path):
    out = tmp_path / "out"
    _ios_log(out)
    ex = SimpleNamespace(state={"derivedData": tmp_path / "dd", "built": True, "buildEnd": W0 + 9.1})
    s = run_timings.split_native("ios", out, ex, None, since=W0)
    assert abs(s.test_start - (W0 + 9.5)) < 0.002 and abs(s.test_end - (W0 + 11.0)) < 0.002
    assert s.build_end == W0 + 9.1
    c = _clock(split=s)
    p = phases(c, now=113.3)
    assert p["buildMs"] == 9100 and 395 <= p["launchMs"] <= 405


def test_ios_a_pair_on_the_runs_earlier_build_has_build_0_and_its_launch(tmp_path):
    out = tmp_path / "out"
    _ios_log(out)
    ex = SimpleNamespace(state={"derivedData": tmp_path / "dd", "built": False, "buildEnd": None})
    s = run_timings.split_native("ios", out, ex, None, since=W0)
    assert s.build_end == W0
    p = phases(_clock(split=s), now=113.3)
    assert p["buildMs"] == 0 and 9495 <= p["launchMs"] <= 9505


def test_ios_without_the_runners_build_state_build_and_launch_stay_together(tmp_path):
    out = tmp_path / "out"
    _ios_log(out)
    s = run_timings.split_native("ios", out, SimpleNamespace(state={"derivedData": tmp_path / "dd"}), None, since=W0)
    assert s.build_end is None


def test_ios_without_a_suite_line_has_no_test(tmp_path):
    (tmp_path / "stdout.log").write_text("** TEST FAILED **\n", encoding="utf-8")
    s = run_timings.split_native("ios", tmp_path, SimpleNamespace(state={}), None, since=W0)
    assert s.test_start is None and s.test_end is None


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def test_android_from_the_classes_test_xml(tmp_path, monkeypatch):
    results = tmp_path / "build" / "test-results"
    results.mkdir(parents=True)
    now = time.time()
    since = float(int(now)) - 5
    for name, start, took in (("com.example.ATest", since + 3, "2.5"), ("com.example.BTest", since + 6, "0.75")):
        (results / f"TEST-{name}.xml").write_text(
            f'<testsuite name="{name}" tests="1" timestamp="{_utc(start)}" time="{took}"></testsuite>', "utf-8")
    # another class's file, not this pair's
    (results / "TEST-com.example.OtherTest.xml").write_text(
        f'<testsuite name="o" timestamp="{_utc(since - 100)}" time="1"></testsuite>', "utf-8")
    monkeypatch.setattr(runners, "android_classes",
                        lambda job: (["com.example.ATest", "com.example.BTest"], {}))
    job = SimpleNamespace(cfg=SimpleNamespace(cwd=str(tmp_path), raw={"resultsDir": "build/test-results"}))
    s = run_timings.split_native("android", tmp_path, SimpleNamespace(state={}), job, since=since)
    assert s.test_start == since + 3 and s.test_end == since + 6.75 and s.build_end is None


def test_the_gradle_stamp_in_both_forms():
    t = datetime(2026, 12, 16, 7, 59, 56, tzinfo=timezone.utc).timestamp()
    assert run_timings._gradle_stamp("2026-12-16T07:59:56") == t
    assert run_timings._gradle_stamp("2026-12-16T07:59:56.955Z") == t + 0.955


def test_web_from_vitest_json(tmp_path):
    (tmp_path / "vitest.json").write_text(json.dumps({"testResults": [
        {"name": "a", "startTime": (W0 + 4) * 1000, "endTime": (W0 + 5) * 1000},
        {"name": "b", "startTime": (W0 + 3.5) * 1000, "endTime": (W0 + 6.25) * 1000}]}), "utf-8")
    s = run_timings.split_native("web", tmp_path, SimpleNamespace(state={}), None, since=W0)
    assert s.test_start == W0 + 3.5 and s.test_end == W0 + 6.25 and s.build_end is None


def test_an_unreadable_file_leaves_the_split_out(tmp_path):
    (tmp_path / "vitest.json").write_text("{", "utf-8")
    assert run_timings.split_native("web", tmp_path, SimpleNamespace(state={}), None, since=W0) is None


# --- through verify run ---


def test_verify_run_writes_phases_and_shared_ms(tmp_path, monkeypatch):
    from tests._verify_project import FakeWebRunner, coverage_b, isolate, make_project, raw_results

    isolate(monkeypatch, tmp_path / "base")
    app = make_project(tmp_path / "app")

    def write_vitest(job):
        t = time.time()
        Path(job.out).mkdir(parents=True, exist_ok=True)
        (Path(job.out) / "vitest.json").write_text(json.dumps({"testResults": [
            {"startTime": t * 1000, "endTime": t * 1000 + 25}]}), "utf-8")

    monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
        app, results=lambda job: raw_results(app, statuses={}), exit_code=0, coverage=coverage_b(app),
        on_execute=write_vitest))
    summary = run.run_verify(app, screens=["register"], platforms=["web"], coverage=True, timeout=None,
                             lock_wait=1, keep_temp=False, progress=None)
    pair = summary.platforms[0].screens[0]
    doc = json.loads(Path(pair.record).read_text("utf-8"))
    p = doc["run"]["phases"]
    assert list(p) == list(run_timings.KEYS)
    assert p["testMs"] == 25 and p["launchMs"] is None
    assert all(isinstance(p[k], int) and p[k] >= 0 for k in ("prepareMs", "buildMs", "afterMs"))
    # 01: the record with run.phases passes the check, strict too
    assert record.validate_record(doc, strict=True) is None
    js = run.to_json(summary)
    assert js["platforms"][0]["screens"][0]["phases"] == p
    # sharedMs is the platform's and in no pair's phases
    assert js["platforms"][0]["sharedMs"] == {"launchOnlyMs": None, "coverageReportMs": None}
    assert not set(run_timings.SHARED_KEYS) & set(p)


def test_a_record_without_phases_still_passes_and_a_bad_one_does_not():
    good = {"prepareMs": 1, "buildMs": None, "launchMs": None, "testMs": 2, "afterMs": 0}
    for name, value in (("phases", good),):
        record._check_def("runPhases", value, "run.phases", True)
    import pytest
    for bad in ({**good, "testMs": -1}, {**good, "extra": 1}, {k: v for k, v in good.items() if k != "afterMs"}):
        with pytest.raises(Exception):
            record._check_def("runPhases", bad, "run.phases", True)


def test_mutation_records_have_no_phases():
    """06 §6.9: kind mutation does not write run.phases."""
    src = (Path(record.__file__).parent / "mutate.py").read_text("utf-8")
    found = 0
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Dict):
            keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
            values = dict(zip(keys, node.values))
            kind = values.get("kind")
            if isinstance(kind, ast.Constant) and kind.value == "mutation":
                found += 1
                run_dict = values["run"]
                assert isinstance(run_dict, ast.Dict)
                assert "phases" not in [k.value for k in run_dict.keys if isinstance(k, ast.Constant)]
    assert found == 2
