"""07 §9.2 and S6: what counts as killed. Per-test time-outs of the three runners (samples of their failure text)
are noverdict; other failures are killed; time-outs, crashes, build errors and no result never make a row yes."""
from __future__ import annotations

import pytest

from jsonui_test_cli.verify import engine_android as ea
from jsonui_test_cli.verify import engine_ios as ei
from jsonui_test_cli.verify import engine_web as ew
from jsonui_test_cli.verify.mutant_switch import Reach
from jsonui_test_cli.verify.mutate import Cand, Item, Strategy, classify
from jsonui_test_cli.verify.mutate_types import RunResult, TestRef, Verdict


def test_the_table():
    assert classify(Verdict("failed", 1, "AssertionError: expected 1")) == "killed"
    assert classify(Verdict("timeout", 67, "")) == "noverdict"
    assert classify(Verdict("passed", 1, "")) == "alive"
    assert classify(Verdict("none", 0, "")) is None


def test_the_runners_per_test_time_out_samples(tmp_path):
    def a(title, message):
        return {"ancestorTitles": ["d"], "title": title, "status": "failed", "failureMessages": [message]}
    doc = {"testResults": [{"name": "/x/a.test.ts", "assertionResults": [
        a("test", "Error: Test timed out in 67000ms.\nIf this is a long-running test, pass a timeout value ..."),
        a("hook", "Error: Hook timed out in 10000ms.\nIf this is a long-running hook, ..."),
        # vitest 4.1.11: the hung row of trial W (07 §7.3.4 (f)), as written
        a("placeholder", "Error: STACK_TRACE_ERROR\n    at task (file:///x/node_modules/@vitest/runner/dist/"
                         "chunk-artifact.js:1784:27)\n    at /x/a.test.ts:75:3"),
        a("assertion", "AssertionError: expected '' to deeply equal '@register_email_required'"),
        a("error", "Error: boom")]}]}
    assert ew.timeouts(doc) == {("/x/a.test.ts", ("d", t)) for t in ("test", "hook", "placeholder")}
    xml = tmp_path / "TEST-a.B.xml"
    xml.write_text('<testsuite><testcase classname="a.B" name="t1"><failure message="test timed out after 70000 '
                   'milliseconds" type="org.junit.runners.model.TestTimedOutException">org.junit.runners.model.'
                   'TestTimedOutException: test timed out</failure></testcase><testcase classname="a.B" name="t2">'
                   '<failure message="expected:&lt;1&gt;" type="java.lang.AssertionError">x</failure></testcase>'
                   '</testsuite>', encoding="utf-8")
    assert ea.timed_out_cases(xml) == {("a.B", "t1")}
    assert "Test exceeded execution time allowance of 2 minutes".startswith(ei.TIMEOUT_MARK)


R = TestRef(("row", "m", 1, None), "method:m", "f", (), "c", "r1")


class Engine:
    def __init__(self, result):
        self.result = result

    def run(self, job, tests, mutant, reach, timeout_s):
        return RunResult(self.result[0], {t: Verdict(self.result[1], 0, "") for t in tests}, 1, None, "")


class Always:
    def allows(self, limit_s, closing_s):
        return True


@pytest.mark.parametrize("result", [("timeout", "none"), ("crash", "none"), ("build_error", "none"),
                                    ("ok", "none"), ("ok", "timeout")])
def test_s6_nothing_but_no_verdicts_is_never_yes(result):
    item = Item(R.key, R.unit, [R], "m#1", True, Reach({1}, set()))
    s = Strategy(Engine(result), None, [item], [Cand("m1", 1, {"method:m": 0}, "guard_off", "a", 1)], {}, 1.0,
                 Always(), 1.0)
    s.run_a()
    det, killer, tried = s.detected(item, False)
    assert det == "unknown" and killer is None and tried == 0
    assert s.status_of(s.cands[0]) == "timeout"
