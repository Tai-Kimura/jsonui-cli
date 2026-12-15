"""07 §13 R(T) and W: the budget keeps, for the next mutant run, what the pair's recent runs actually took (the
largest of the last five, scaled by the test set, × 1.5 + 5 s; before the first, 1.5 × size(T) + 5) and the first
baseline's wall time for the closing one. The 9.1 run timeout is no estimate. A fake clock throughout."""
from __future__ import annotations

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify.mutate_types import RunResult, TestRef, Verdict


def _ref(i: int) -> TestRef:
    return TestRef(("row", "m", i, None), "method:m", "t.kt", (), "C", f"branch {i}")


class Clock:
    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class Engine:
    """Every run takes `wall` seconds on the fake clock (or `walls` in turn) and every test passes (no kill)."""

    def __init__(self, clock: Clock, wall: float = 8.0, walls=None, process: str = "ok"):
        self.clock, self.wall, self.walls, self.process = clock, wall, list(walls or []), process
        self.calls: list[tuple] = []

    def run(self, job, tests, mutant, reach, timeout_s):
        self.calls.append((mutant, len(tests), timeout_s))
        self.clock.now += self.walls.pop(0) if self.walls else self.wall
        return RunResult(self.process, {t: Verdict("passed", 0.1, "") for t in tests}, 1.0, None, "")


def _strategy(clock, engine, *, n_cands=80, n_tests=1, pair_min=5.0, total_min=0.0, S=16.6, W=16.7):
    refs = [_ref(i) for i in range(n_tests)]
    items = [mt.Item(("row", "m", i, None), "method:m", [r], f"r{i}", True, None) for i, r in enumerate(refs)]
    cands = [mt.Cand(f"{k:040d}", k, {"method:m": 0}, "call_drop", "a.kt", k, None, k) for k in range(1, n_cands + 1)]
    budget = mt.Budget(total_min, pair_min, 0.0, clock=clock)
    budget.pair_started = 0.0
    clock.now = W                                     # the first baseline is over
    return mt.Strategy(engine, None, items, cands, {r: 0.1 for r in refs}, S, budget, W), refs


def test_before_any_run_it_is_1_5_times_size_plus_5():
    clock = Clock()
    strat, refs = _strategy(clock, Engine(clock))
    assert strat.size(refs) == 16.6 + 0.1
    assert abs(strat.need(refs) - (1.5 * 16.7 + 5)) < 1e-9


def test_after_three_runs_of_8_seconds_the_same_set_needs_17():
    clock = Clock()
    strat, refs = _strategy(clock, Engine(clock))
    for _ in range(3):
        strat._engine_run(refs, 1)
    assert strat.need(refs) == pytest.approx(1.5 * 8 + 5) == 17


def test_a_bigger_set_scales_up_and_a_smaller_one_does_not_go_below_the_last_runs():
    clock = Clock()
    strat, refs = _strategy(clock, Engine(clock), n_tests=4, S=1.0)
    strat._engine_run(refs[:2], 1)                    # size 1.2, 8 s
    assert abs(strat.need(refs) - (1.5 * 8 * (1.4 / 1.2) + 5)) < 1e-9
    assert strat.need(refs[:1]) == pytest.approx(17)                 # size 1.1 < 1.2: still the 8 s


def test_only_the_last_five_runs_count():
    clock = Clock()
    strat, refs = _strategy(clock, Engine(clock, walls=[60, 8, 8, 8, 8, 8]))
    for i in range(5):
        strat._engine_run(refs, 1)
    assert strat.need(refs) == pytest.approx(1.5 * 60 + 5)           # the 60 s run is still among the last five
    strat._engine_run(refs, 1)
    assert strat.need(refs) == pytest.approx(17)      # six runs back: no longer


def test_a_run_the_timeout_stopped_is_not_counted():
    clock = Clock()
    strat, refs = _strategy(clock, Engine(clock, wall=900, process="timeout"))
    strat._engine_run(refs, 1)
    assert strat.done_runs == []
    assert abs(strat.need(refs) - (1.5 * 16.7 + 5)) < 1e-9


def _runs(monkeypatch=None, timeout=None, **kw) -> int:
    clock = Clock()
    engine = Engine(clock)
    if timeout is not None:
        monkeypatch.setattr(mt, "run_timeout", lambda S, b, tests: timeout)
    strat, _refs = _strategy(clock, engine, **kw)
    strat.run_a()
    assert strat.cut                                  # stopped by the budget, not out of candidates
    assert clock.now + strat.closing_s <= 300 + 1e-9  # the closing baseline still fits
    return len(engine.calls)


def test_a_5_minute_pair_runs_well_over_15_mutants_after_the_baseline():
    # 2026-12-15 Android: baseline 16.7 s, each mutant run 8 s: 30 s before the first, then 17 s; W 16.7
    # the first at 16.7 s (30 + 16.7 fit), then one every 8 s while elapsed + 17 + 16.7 <= 300: 1 + 31 runs
    n = _runs()
    assert n >= 15
    assert n == 32


def test_however_long_the_timeout_the_estimate_is_the_same(monkeypatch):
    assert _runs(monkeypatch, timeout=10.0) == _runs(monkeypatch, timeout=10_000.0) == 32


def test_the_overall_budget_uses_the_same_estimate():
    assert _runs(pair_min=0.0, total_min=5.0) == 32
