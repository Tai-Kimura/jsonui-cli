"""07 §9.3: a run whose wall time and monotonic time differ by more than SLEEP_GAP_S (the machine slept during it, or
the wall clock was moved) is dropped — nothing of it goes into K, `tried`, the reach or the state file — and done
again at once with the same tests; 6a: each drop is one line and one {at, gapS} in the state's sleepDropped, and
nothing of it in mutation.json. A fake wall clock moved apart from the real monotonic one; 17.5's fake Engine
(test_verify_mutate_flow's table) for a whole pair, a fake clock for the budget."""
from __future__ import annotations

import json
import re
import signal
from pathlib import Path

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, record
from jsonui_test_cli.verify.mutate_types import RunResult, TestRef, Verdict

from tests import test_verify_mutate_flow as FL

LINE = "the machine slept for about {}s during a run — its results are dropped and the run is done again"
AT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


class Skew:
    """The wall clock: the real one plus `offset`, which a run moves to make its wall time differ."""

    def __init__(self):
        self.offset = 0.0


@pytest.fixture
def skew(monkeypatch):
    s = Skew()
    real = mt.time.time
    monkeypatch.setattr(mt, "_wall_clock", lambda: real() + s.offset)
    return s


class Sleeper(FL.Engine):
    """FL.Engine, but the n-th engine call (0-based, every call counted, baselines too) in `gaps` moves the wall
    clock by that many seconds and fails every test it runs — results that must not be kept. `stop_at`: the
    1-based mutant run (dropped ones not counted) inside which a signal arrives (as test_verify_mutate_partial)."""

    def __init__(self, skew, gaps, stop_at=None, **kw):
        super().__init__(**kw)
        self.skew, self.gaps, self.stop_at = skew, dict(gaps), stop_at
        self.n = 0
        self.kept_mutant_runs = 0

    def run(self, job, tests, mutant, reach, timeout_s):
        i = self.n
        self.n += 1
        if i in self.gaps:
            self.calls.append((mutant, tuple(FL.NAME[t] for t in tests), reach))
            self.skew.offset += self.gaps[i]
            got = {t: FL.Reach(set(), set()) for t in tests} if reach else None
            return RunResult("ok", {t: Verdict("failed", 0.1, "slept") for t in tests}, 1.0, got, "",
                             raw=[] if reach else None)
        if mutant and self.stop_at is not None:
            self.kept_mutant_runs += 1
            if self.kept_mutant_runs == self.stop_at:
                raise proc.Interrupted(signal.SIGINT)
        return super().run(job, tests, mutant, reach, timeout_s)


def _through(tmp_path):
    return FL._go(FL._world(tmp_path / "through"))


def _same_record(a, b):
    """The same mutation.json but for run.at and run.durationMs."""
    a, b = json.loads(json.dumps(a)), json.loads(json.dumps(b))
    for d in (a, b):
        d["run"].pop("at")
        d["run"].pop("durationMs")
    assert a == b


def _found(state) -> dict:
    out = {}
    for t in state["tests"]:
        for mid, v in {**t["tried"], **t["settled"]}.items():
            out[(mid, tuple(t["key"]))] = v["k"]
    return out


def _slept(lines):
    """07 §9.3 step 5's line, whole: "verify mutate: [<platform>] <screen>: …"."""
    pre = "verify mutate: [web] s: "
    got = [x for x in lines if "slept" in x]
    assert all(x.startswith(pre) for x in got), got
    return [x[len(pre):] for x in got]


# -- (a) (g) (i) a mutant run --
def test_a_mutant_run_31_seconds_apart_is_dropped_and_done_again(tmp_path, skew):
    w = FL._world(tmp_path / "slept", engine=Sleeper(skew, {1: 31}))
    doc, state = FL._go(w)
    calls = list(w.engine.calls)
    assert calls[:3] == [FL.BASE, (1, ("r1",), False), (1, ("r1",), False)]    # the same tests, at once
    want_doc, want_state = _through(tmp_path)
    assert [c for i, c in enumerate(calls) if i != 1] == [FL.BASE, (1, ("r1",), False), (2, ("r1",), False),
                                                          (3, ("r2", "r2a"), False), (4, ("r2a",), False),
                                                          (5, ("r3",), False), (1, ("r2", "r2a", "r3"), False),
                                                          (2, ("r2", "r2a", "r3"), False), FL.CLOSE]
    # the second run's result is the one kept: m1 does not kill r1 (the dropped run failed it)
    _same_record(doc, want_doc)
    assert _found(state) == _found(want_state)
    assert w.pair.report.runs == 7                  # the dropped run is not counted
    assert _slept(w.lines) == [LINE.format(31)]     # (g)
    # (i): mutation.json says nothing of it and passes 01's check
    assert record.validate_record(doc, strict=True) is None
    assert "slept" not in json.dumps(doc) and "sleep" not in json.dumps(doc)


# -- (b) --
def test_29_seconds_apart_is_kept(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: 29}))
    doc, state = FL._go(w)
    # not done again, and its result kept: m1 killed r1, so m2 is never tried on it
    assert w.engine.calls[1:3] == [(1, ("r1",), False), (3, ("r2", "r2a"), False)]
    assert _found(state)[(FL._id(1), ("row", "onSubmit", 1, None))] == "killed"
    assert _slept(w.lines) == [] and state["sleepDropped"] == []


# -- (c) --
def test_a_wall_clock_moved_back_31_seconds_is_dropped_too(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: -31}))
    doc, state = FL._go(w)
    assert w.engine.calls[1:3] == [(1, ("r1",), False), (1, ("r1",), False)]
    _same_record(doc, _through(tmp_path)[0])
    assert _slept(w.lines) == [LINE.format(-31)] and [d["gapS"] for d in state["sleepDropped"]] == [-31]


# -- (d) both baselines --
def test_the_first_baseline_is_dropped_and_done_again(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {0: 45}))
    doc, state = FL._go(w)
    assert w.engine.calls[:2] == [FL.BASE, FL.BASE]   # never a baseline-diverged from the dropped one
    _same_record(doc, _through(tmp_path)[0])
    assert [d["gapS"] for d in state["sleepDropped"]] == [45]


def test_the_closing_baseline_is_dropped_and_done_again(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {8: 40}))      # call 8 is the closing baseline
    doc, state = FL._go(w)
    assert len(w.engine.calls) == 10 and w.engine.calls[-2:] == [FL.CLOSE, FL.CLOSE]
    assert doc["complete"] is True and state["baselineUnstable"] is False   # the dropped one failed every test
    _same_record(doc, _through(tmp_path)[0])


def test_the_iOS_durations_of_a_dropped_first_baseline_are_put_back(tmp_path, skew):
    class WithDurations(Sleeper):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.durations = {}

        def run(self, job, tests, mutant, reach, timeout_s):
            if reach and self.n == 0:
                self.durations[("C", "slow")] = 1048.0          # the dropped baseline's test held the sleep
            elif reach:
                self.durations[("C", "slow")] = max(self.durations.get(("C", "slow"), 0.05), 2.0)
            return super().run(job, tests, mutant, reach, timeout_s)
    e = WithDurations(skew, {0: 1000})
    FL._go(FL._world(tmp_path / "w", engine=e))
    assert e.durations == {("C", "slow"): 2.0}


# -- (d) the rerun of a test without a result (9.2), (f) the budget --
def _ref(i: int) -> TestRef:
    return TestRef(("row", "m", i, None), "method:m", "t.kt", (), "C", f"branch {i}")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TwoClocks:
    """Each run takes `wall` seconds on both clocks, and `gaps[i]` more on the wall clock only (the i-th call). The
    i-th result: `results[i]` (a status per test) when given, else passed."""

    def __init__(self, mono: Clock, wall: Clock, gaps=None, results=None, run_s=8.0):
        self.mono, self.wall, self.gaps, self.results, self.run_s = mono, wall, dict(gaps or {}), dict(results or {}), run_s
        self.calls: list[tuple] = []

    def run(self, job, tests, mutant, reach, timeout_s):
        i = len(self.calls)
        self.calls.append((mutant, tuple(t.name for t in tests)))
        self.mono.now += self.run_s
        self.wall.now += self.run_s + self.gaps.get(i, 0)
        status = self.results.get(i, {})
        verdicts = {t: Verdict(status.get(t.name, "passed"), 0.1, "") for t in tests if status.get(t.name) != "gone"}
        return RunResult("ok", verdicts, self.run_s, None, "")


def _strategy(engine, mono, wall, *, n_cands=3, n_tests=2, pair_min=0.0):
    refs = [_ref(i) for i in range(n_tests)]
    items = [mt.Item(("row", "m", i, None), "method:m", [r], f"r{i}", True, None) for i, r in enumerate(refs)]
    cands = [mt.Cand(f"{k:040d}", k, {"method:m": 0}, "call_drop", "a.kt", k, None, k) for k in range(1, n_cands + 1)]
    budget = mt.Budget(0.0, pair_min, 0.0, clock=mono)
    budget.pair_started = 0.0
    lines = []
    guard = mt.SleepGuard(lines.append, wall=wall, mono=mono)
    s = mt.Strategy(engine, None, items, cands, {r: 0.1 for r in refs}, 1.0, budget, 1.0, guard=guard)
    s.keys = {c.id: c.id for c in cands}
    return s, refs, lines


def test_the_rerun_of_a_test_without_a_result_is_dropped_and_done_again_without_counting(tmp_path):
    mono, wall = Clock(), Clock()
    # call 0: m1 on r0 and r1, r1 has no result; call 1: r1 alone (9.2) spans a sleep; call 2: r1 alone again
    e = TwoClocks(mono, wall, gaps={1: 60}, results={0: {"branch 1": "gone"}, 1: {"branch 1": "failed"}})
    s, refs, lines = _strategy(e, mono, wall, n_cands=1)
    got = s._run(s.cands[0], s.items)
    assert e.calls == [(1, ("branch 0", "branch 1")), (1, ("branch 1",)), (1, ("branch 1",))]
    assert got == {("row", "m", 0, None): "alive", ("row", "m", 1, None): "alive"}   # not the dropped "failed"
    assert s.runs == 2                                  # one run and one rerun: the dropped one is not counted
    assert [d["gapS"] for d in s.guard.dropped] == [60] and lines == [LINE.format(60)]


def test_when_the_budget_has_no_room_for_the_run_again_the_pair_ends_as_13_says(tmp_path):
    mono, wall = Clock(), Clock()
    # pair budget 0.5 min = 30 s; each run 8 s of monotonic time; R(T) before the first is 1.5 × 1.2 + 5 = 6.8 s,
    # then 1.5 × 8 + 5 = 17 s: after the second run (16 s) one more does not fit with the closing 1 s
    e = TwoClocks(mono, wall, gaps={1: 900})
    s, refs, lines = _strategy(e, mono, wall, n_cands=3, n_tests=1, pair_min=0.5)
    s.run_a()
    assert len(e.calls) == 2 and s.cut is True          # the dropped run is not done again: no room
    assert (s.cands[1].id, ("row", "m", 0, None)) not in s.K   # nothing of the dropped run is kept
    assert s.K == {(s.cands[0].id, ("row", "m", 0, None)): "alive"}
    assert s.done_runs == [(8.0, 1.1)]                  # its time is not an R(T) sample
    assert [d["gapS"] for d in s.guard.dropped] == [900]


def test_a_dropped_run_that_the_timeout_stopped_is_dropped_before_its_timeout_counts(tmp_path):
    mono, wall = Clock(), Clock()

    class TimesOut(TwoClocks):
        def run(self, job, tests, mutant, reach, timeout_s):
            res = super().run(job, tests, mutant, reach, timeout_s)
            if len(self.calls) == 1:
                return RunResult("timeout", {}, res.wall_s, None, "")
            return res
    e = TimesOut(mono, wall, gaps={0: 120})
    s, refs, lines = _strategy(e, mono, wall, n_cands=1, n_tests=1)
    got = s._run(s.cands[0], s.items)
    assert got == {("row", "m", 0, None): "alive"} and len(e.calls) == 2   # not a timeout, not a rerun
    assert s.done_runs == [(8.0, 1.1)]


# -- (e) (h) the state file --
def test_a_dropped_run_is_never_in_a_state_written_midway_or_at_the_end(tmp_path, skew, monkeypatch):
    written = []
    real = mt._write_state

    def keep(path, doc):
        written.append(json.loads(json.dumps(doc)))
        real(path, doc)
    monkeypatch.setattr(mt, "_write_state", keep)
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: 31, 4: 33}))   # m1 on r1, then m3 on r2 and r2a
    FL._go(w)
    assert len(written) >= 2 and written[-1]["partial"] is False
    r1 = ("row", "onSubmit", 1, None)
    for doc in written:                                  # each partial write and the end one
        assert _found(doc).get((FL._id(1), r1)) in (None, "alive")
    gaps = [[d["gapS"] for d in doc["sleepDropped"]] for doc in written]
    assert gaps[0] == [31] and gaps[-1] == [31, 33]      # in the order they came, midway and at the end
    assert all(AT.match(d["at"]) for d in written[-1]["sleepDropped"])


def test_picking_up_a_partial_state_adds_after_its_drops(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: 31}, stop_at=3))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    raw = json.loads(mt.state_path(w.store.dir, "s", "web").read_text(encoding="utf-8"))
    assert raw["partial"] is True and [d["gapS"] for d in raw["sleepDropped"]] == [31]
    w2 = FL._world(tmp_path / "again", engine=Sleeper(skew, {0: 50}))
    w2.store.dir = w.store.dir
    w2.runner.store = w2.store
    doc, state = FL._go(w2)
    assert state["partial"] is False and [d["gapS"] for d in state["sleepDropped"]] == [31, 50]


def test_a_new_pair_starts_from_none_and_a_state_without_the_key_still_reads(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: 31}, stop_at=3))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    path = mt.state_path(w.store.dir, "s", "web")
    raw = json.loads(path.read_text(encoding="utf-8"))
    del raw["sleepDropped"]                              # a state from before 2.6.20
    mt._write_state(path, raw)
    assert mt.read_state(path) is not None
    w2 = FL._world(tmp_path / "again")
    w2.store.dir = w.store.dir
    w2.runner.store = w2.store
    doc, state = FL._go(w2)
    assert w2.pair.report.carried_units == ["method:onSubmit"] and state["sleepDropped"] == []
    # a finished state (partial: false) is not picked up: the next pair starts from none
    w3 = FL._world(tmp_path / "third", options=mt.MutateOptions(budget=0, screen_budget=0, force=True))
    w3.store.dir = w.store.dir
    w3.runner.store = w3.store
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["sleepDropped"] = [{"at": "2026-12-17T00:00:00Z", "gapS": 99}]
    mt._write_state(path, raw)
    assert FL._go(w3)[1]["sleepDropped"] == []


def test_the_key_is_never_part_of_the_carry_or_the_cached_check(tmp_path, skew):
    w = FL._world(tmp_path / "w", engine=Sleeper(skew, {1: 31}))
    FL._go(w)
    path = mt.state_path(w.store.dir, "s", "web")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["sleepDropped"] = "not a list"                   # a broken key does not throw the state away
    mt._write_state(path, raw)
    assert mt.read_state(path) is not None and mt._sleep_dropped_of(mt.read_state(path)) == []
