"""07 §10 / §11.2 as pure functions with a fake engine (07 §17.5, the strategy table and its variants)."""
from __future__ import annotations

from jsonui_test_cli.verify.mutant_switch import Reach
from jsonui_test_cli.verify.mutate import Budget, Cand, Item, Strategy, classify
from jsonui_test_cli.verify.mutate_types import RunResult, TestRef, Verdict


def ref(branch, also=None):
    return TestRef(("row", "onSubmit", branch, also), "method:onSubmit", "t.ts", (), "c", f"r{branch}{also or ''}")


R1, R2, R2A, R3 = ref(1), ref(2), ref(2, "429"), ref(3)
REACH = {1: {R1, R2, R2A, R3}, 2: {R1, R2, R2A, R3}, 3: {R2, R2A}, 4: {R2A}, 5: {R3}}
FAILS = {2: {R2, R2A, R3}, 3: {R2}, 4: {R2A}, 5: {R3}}
OPS = {1: ("guard_off", 10), 2: ("cond_negate", 10), 3: ("field_drop", 20), 4: ("literal", 30), 5: ("call_drop", 40)}


class FakeEngine:
    def __init__(self, fails=None, missing=None):
        self.fails = fails if fails is not None else FAILS
        self.missing = missing or {}       # (k, ref) -> how many times it has no result
        self.calls: list[tuple[int, tuple]] = []

    def run(self, job, tests, mutant, reach, timeout_s):
        self.calls.append((mutant, tuple(t.name for t in tests)))
        verdicts = {}
        for t in tests:
            left = self.missing.get((mutant, t), 0)
            if left:
                self.missing[(mutant, t)] = left - 1
                verdicts[t] = Verdict("none", 0.0, "")
            elif t in self.fails.get(mutant, set()):
                verdicts[t] = Verdict("failed", 0.1, "boom")
            else:
                verdicts[t] = Verdict("passed", 0.1, "")
        return RunResult("ok", verdicts, 1.0, None, "")


class Unlimited:
    def allows(self, limit_s, closing_s):
        return True


class Runs:
    """Allows `n` mutant runs."""

    def __init__(self, engine, n):
        self.engine, self.n = engine, n

    def allows(self, limit_s, closing_s):
        return len(self.engine.calls) < self.n


def items(reach=None):
    out = []
    for r in (R1, R2, R2A, R3):
        rr = Reach({k for k, refs in REACH.items() if r in refs}, set())
        out.append(Item(r.key, r.unit, [r], r.name, True, (reach or {}).get(r, rr)))
    return out


def cands(status=None):
    return [Cand(f"m{k}", k, {"method:onSubmit": 0}, op, "a.ts", start, (status or {}).get(k), k)
            for k, (op, start) in OPS.items()]


def strategy(engine, budget=None, its=None, cs=None):
    return Strategy(engine, None, its if its is not None else items(), cs if cs is not None else cands(), {},
                    1.0, budget or Unlimited(), 1.0)


def detected(s, closing=False):
    return {it.label: s.detected(it, closing) for it in s.items}


def test_the_table():
    e = FakeEngine()
    s = strategy(e)
    assert [[c.id for c in s.order(it)] for it in s.items] == [
        ["m1", "m2"], ["m3", "m1", "m2"], ["m3", "m4", "m1", "m2"], ["m5", "m1", "m2"]]
    assert [s.families(c) for c in s.cands] == [3, 3, 1, 1, 1]
    s.run_a()
    no = {it.key for it in s.items if s.detected(it, False)[0] == "no"}
    s.run_b(no)
    assert e.calls == [(1, ("r1",)), (2, ("r1",)), (3, ("r2", "r2429")), (4, ("r2429",)), (5, ("r3",)),
                       (1, ("r2", "r2429", "r3")), (2, ("r2", "r2429", "r3"))]
    assert detected(s) == {"r1": ("no", None, 2), "r2": ("yes", "m3", 1), "r2429": ("yes", "m4", 2),
                           "r3": ("yes", "m5", 1)}
    assert [s.status_of(c) for c in s.cands] == ["survived", "killed", "killed", "killed", "killed"]
    assert s.killed_by(s.cands[1]) == [R2.key, R2A.key, R3.key]
    assert not s.untried_left()


def test_rows_only_stops_after_a():
    e = FakeEngine()
    s = strategy(e)
    s.run_a()
    assert len(e.calls) == 5
    assert [s.status_of(c) for c in s.cands] == [None, None, "killed", "killed", "killed"]
    assert detected(s)["r1"] == ("no", None, 2)


def test_the_budget_after_run_2():
    e = FakeEngine()
    s = strategy(e)
    s.budget = Runs(e, 2)
    s.run_a()
    assert s.cut and len(e.calls) == 2
    assert detected(s) == {"r1": ("no", None, 2), "r2": ("unknown", None, 0), "r2429": ("unknown", None, 0),
                           "r3": ("unknown", None, 0)}
    assert [s.status_of(c) for c in s.cands] == [None, None, None, None, None]
    assert s.untried_left()


def test_a_failed_closing_baseline_makes_everything_unknown():
    s = strategy(FakeEngine())
    s.run_a()
    assert {d[0] for d in detected(s, closing=True).values()} == {"unknown"}
    assert detected(s, closing=True)["r2429"] == ("unknown", None, 2)


def test_not_applicable_and_unknown():
    s = strategy(FakeEngine(), cs=[])
    s.run_a()
    assert {d for d, _k, _t in detected(s).values()} == {"not_applicable"}
    for status in ("build_error", "skipped_equivalent", "no_coverage"):
        s = strategy(FakeEngine(), cs=cands({k: status for k in OPS}))
        s.run_a()
        assert {d for d, _k, _t in detected(s).values()} == {"unknown"}, status
    outside = items({r: Reach(set(), set()) for r in (R1, R2, R2A, R3)})
    s = strategy(FakeEngine(), its=outside)
    s.run_a()
    assert {d for d, _k, _t in detected(s).values()} == {"unknown"}


def test_unknown_reach_takes_every_mutant_of_the_unit():
    its = items({R1: None})
    s = strategy(FakeEngine(), its=its)
    assert [c.id for c in s.cand(its[0])] == ["m1", "m2", "m3", "m4", "m5"]


def test_nine_tests_with_the_same_next_mutant_run_as_eight_and_one():
    refs = [ref(b) for b in range(1, 10)]
    its = [Item(r.key, r.unit, [r], r.name, True, Reach({1}, set())) for r in refs]
    e = FakeEngine(fails={})
    s = strategy(e, its=its, cs=[Cand("m1", 1, {"method:onSubmit": 0}, "guard_off", "a.ts", 1)])
    s.run_a()
    assert [len(names) for _k, names in e.calls] == [8, 1]


def test_no_result_reruns_alone_then_noverdict():
    e = FakeEngine(fails={}, missing={(1, R1): 2})
    its = [Item(R1.key, R1.unit, [R1], "r1", True, Reach({1}, set())),
           Item(R2.key, R2.unit, [R2], "r2", True, Reach({1}, set()))]
    s = strategy(e, its=its, cs=[Cand("m1", 1, {"method:onSubmit": 0}, "guard_off", "a.ts", 1)])
    s.run_a()
    assert e.calls == [(1, ("r1", "r2")), (1, ("r1",))]
    assert s.K[("m1", R1.key)] == "noverdict" and s.K[("m1", R2.key)] == "alive"
    assert detected(s)["r1"] == ("unknown", None, 0)
    assert s.status_of(s.cands[0]) == "timeout"


def test_classify():
    assert classify(Verdict("passed", 0, "")) == "alive"
    assert classify(Verdict("failed", 0, "AssertionError")) == "killed"
    assert classify(Verdict("timeout", 0, "")) == "noverdict"
    assert classify(Verdict("none", 0, "")) is None and classify(None) is None


def test_the_budget_clock():
    now = [0.0]
    b = Budget(1, 0, 0.0, clock=lambda: now[0])
    b.pair_started = 0.0
    # elapsed + R(T) + W against the budget (07 §13: the estimate itself, no longer a third of the run timeout)
    assert b.allows(30, 20) and b.allows(30, 30) and not b.allows(30, 31)
    now[0] = 70
    assert not b.total_left()
    assert Budget(0, 0, 0.0, clock=lambda: 10 ** 9).allows(10 ** 6, 10 ** 6)
