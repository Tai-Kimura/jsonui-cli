"""07 §17.5's strategy table through the whole pair flow with a fake engine (review item t1): the engine calls in
order (both baselines included), the mutation.json written (complete, reasons, mutants, rows), the exit, --json's
baselineUnstable and the state file (settled); the three variants (--rows-only, the budget after run 2, a failed
closing baseline); carried results only for present candidates (M5); rowsDone with a selection (M4); a record
the strict check refuses (record-rejected, no state)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace


from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify import record
from jsonui_test_cli.verify.mutant_switch import Reach
from jsonui_test_cli.verify.mutate_types import Job, RunResult, TestRef, Verdict

PATH = "src/a.ts"
SOURCE = "x" * 100 + "\n"


def ref(branch, also=None):
    return TestRef(("row", "onSubmit", branch, also), "method:onSubmit", "t.test.ts",
                   ("s.onSubmit", f"branch {branch}{' also ' + also if also else ''}"), "s.onSubmit",
                   f"branch {branch}{' also ' + also if also else ''}")


R1, R2, R2A, R3 = ref(1), ref(2), ref(2, "429"), ref(3)
ROWS = [R1, R2, R2A, R3]
REACH = {1: {R1, R2, R2A, R3}, 2: {R1, R2, R2A, R3}, 3: {R2, R2A}, 4: {R2A}, 5: {R3}}
FAILS = {2: {R2, R2A, R3}, 3: {R2}, 4: {R2A}, 5: {R3}}
OPS = {1: ("guard_off", 10), 2: ("cond_negate", 10), 3: ("field_drop", 20), 4: ("literal", 30), 5: ("call_drop", 40)}
NAME = {R1: "r1", R2: "r2", R2A: "r2a", R3: "r3"}


class Engine:
    def __init__(self, closing_fails=frozenset(), reach=None):
        self.calls: list[tuple] = []
        self.closing_fails = closing_fails
        self.reach = reach or REACH
        self.copy_map = None

    def run(self, job, tests, mutant, reach, timeout_s):
        self.calls.append((mutant, tuple(NAME[t] for t in tests), reach))
        verdicts = {}
        for t in tests:
            fail = t in FAILS.get(mutant, set()) if mutant else (not reach and t in self.closing_fails)
            verdicts[t] = Verdict("failed" if fail else "passed", 0.1, "x" if fail else "")
        got = {t: Reach({k for k, refs in self.reach.items() if t in refs}, set()) for t in tests} if reach else None
        return RunResult("ok", verdicts, 1.0, got, "", raw=[] if reach else None)

    def unmarked_refs(self, tests):
        return frozenset()


def _world(tmp_path, options=None, engine=None):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / PATH).write_text(SOURCE, encoding="utf-8")
    files = [{"path": PATH, "role": "implementation", "sha256": hashlib.sha256(SOURCE.encode()).hexdigest()}]
    run = {"inputs": {"hash": record.combined_hash(files), "files": files}, "run": {"durationMs": 1000},
           "expected": [{"method": "onSubmit", "branch": r.key[2], "also": r.key[3]} for r in ROWS],
           "tests": [{"method": "onSubmit", "branch": r.key[2], "also": r.key[3], "status": "passed"} for r in ROWS],
           "unit": []}
    plan = M.ScopePlan()
    plan.units = ["method:onSubmit"]
    mutants = []
    for k, (op, start) in OPS.items():
        site = M.Site(PATH, start, start + 1, op, f"b{k}", f"a{k}")
        mutants.append(M.Mutant(site, f"{k:040d}", {"kind": "method", "name": "onSubmit"}, {"method:onSubmit": 0},
                                1, start + 1, 1, start + 2))
    board = SimpleNamespace(pairs={"s": M.PairMutants(plan, mutants, False)}, files={}, n_of={}, switched=[],
                            k=lambda site: next(k for k, (_o, s) in OPS.items() if s == site.start
                                                and OPS[k][0] == site.operator))
    store = SimpleNamespace(dir=str(tmp_path / "store"), repo_root=str(repo), key="0" * 16)
    Path(store.dir).mkdir()
    runner = mt._Run(repo, options or mt.MutateOptions(budget=0, screen_budget=0), lines := [], None)
    runner.say = lines.append
    runner.store = store
    runner.mcfg = SimpleNamespace(budget_minutes=0, screen_budget_minutes={"web": 0})
    pair = mt.Pair("s", "web", mt.PairReport("s", "web"), run=run)
    job = Job("s", "web", None, {"branchContracts": {"methods": {"onSubmit": {}}}}, run, rows=list(ROWS))
    return SimpleNamespace(runner=runner, pair=pair, job=job, engine=engine or Engine(), board=board, lines=lines,
                           store=store)


def _go(w):
    w.runner._pair(w.pair, w.job, w.engine, w.board, "web")
    doc = json.loads(Path(w.pair.report.record).read_text(encoding="utf-8")) if w.pair.report.record else None
    state = mt.read_state(mt.state_path(w.store.dir, "s", "web"))
    return doc, state


def _rows(doc):
    return [(r["branch"], r["also"], r["detected"], r["killer"], r["mutantsTried"]) for r in doc["rows"]]


def _id(k):
    return f"{k:040d}"


BASE = (0, ("r1", "r2", "r2a", "r3"), True)
CLOSE = (0, ("r1", "r2", "r2a", "r3"), False)


def test_the_table(tmp_path):
    w = _world(tmp_path)
    doc, state = _go(w)
    assert w.engine.calls == [BASE, (1, ("r1",), False), (2, ("r1",), False), (3, ("r2", "r2a"), False),
                              (4, ("r2a",), False), (5, ("r3",), False), (1, ("r2", "r2a", "r3"), False),
                              (2, ("r2", "r2a", "r3"), False), CLOSE]
    assert record.validate_record(doc, strict=True) is None
    assert doc["complete"] is True and w.pair.report.incomplete == []
    assert _rows(doc) == [(1, None, "no", None, 2), (2, None, "yes", _id(3), 1), (2, "429", "yes", _id(4), 2),
                          (3, None, "yes", _id(5), 1)]
    assert {m["id"]: m["status"] for m in doc["mutants"]} == {_id(1): "survived", _id(2): "killed", _id(3): "killed",
                                                               _id(4): "killed", _id(5): "killed"}
    m2 = next(m for m in doc["mutants"] if m["id"] == _id(2))
    assert [(k["branch"], k["also"]) for k in m2["killedBy"]] == [(2, None), (2, "429"), (3, None)]
    assert w.pair.report.exit == 1 == doc["run"]["exit"]
    assert mt.to_json(mt.MutateReport(pairs=[w.pair.report]))["pairs"][0]["baselineUnstable"] is False
    tests = {tuple(t["key"]): t for t in state["tests"]}
    assert tests[R2.key]["tried"] == {_id(3): "killed"}
    assert tests[R2.key]["settled"] == {_id(1): "alive", _id(2): "killed"}
    assert state["rowsDone"] is True
    lines = [x for x in w.lines if " not detected " in x or "closing baseline" in x or x.split("] ")[1].startswith("rows ")]
    assert [x.split("] ")[1].split(" —")[0].split(" (")[0] for x in lines] == [
        "closing baseline ok", "onSubmit#1 not detected", "rows 3/4 detected, unit 0/0 detected"]


def test_rows_only(tmp_path):
    w = _world(tmp_path, mt.MutateOptions(budget=0, screen_budget=0, rows_only=True))
    doc, state = _go(w)
    assert w.engine.calls == [BASE, (1, ("r1",), False), (2, ("r1",), False), (3, ("r2", "r2a"), False),
                              (4, ("r2a",), False), (5, ("r3",), False), CLOSE]
    assert doc["complete"] is False and w.pair.report.incomplete == ["rows-only"]
    assert sorted(m["id"] for m in doc["mutants"]) == [_id(3), _id(4), _id(5)]
    assert _rows(doc) == [(1, None, "no", None, 2), (2, None, "yes", _id(3), 1), (2, "429", "yes", _id(4), 2),
                          (3, None, "yes", _id(5), 1)]
    assert state["rowsDone"] is True


def test_the_budget_after_run_2(tmp_path, monkeypatch):
    w = _world(tmp_path)

    class TwoRuns:
        def __init__(self, *a, **k):
            self.pair_started = None

        def allows(self, limit_s, closing_s):
            return sum(1 for c in w.engine.calls if c[0]) < 2

    monkeypatch.setattr(mt, "Budget", TwoRuns)
    doc, state = _go(w)
    assert w.engine.calls == [BASE, (1, ("r1",), False), (2, ("r1",), False), CLOSE]
    assert doc["complete"] is False and w.pair.report.incomplete == ["budget"]
    assert doc["mutants"] == []
    assert _rows(doc) == [(1, None, "no", None, 2), (2, None, "unknown", None, 0), (2, "429", "unknown", None, 0),
                          (3, None, "unknown", None, 0)]
    assert w.pair.report.exit == 1 and state["rowsDone"] is False


def test_a_failed_closing_baseline(tmp_path):
    w = _world(tmp_path, engine=Engine(closing_fails={R3}))
    doc, state = _go(w)
    assert {r[2] for r in _rows(doc)} == {"unknown"} and doc["complete"] is True
    assert [r[4] for r in _rows(doc)] == [2, 1, 2, 1]
    assert w.pair.report.exit == 3 == doc["run"]["exit"]
    assert mt.to_json(mt.MutateReport(pairs=[w.pair.report]))["pairs"][0]["baselineUnstable"] is True
    assert state["baselineUnstable"] is True and state["tests"] == [] and state["mutants"] == {}
    assert any("closing baseline failed — onSubmit#3 did not pass" in x for x in w.lines)
    assert not any(" not detected " in x for x in w.lines)


def test_m5_carried_results_only_for_present_candidates(tmp_path):
    w = _world(tmp_path)
    _go(w)
    # the next run: m3 no longer reaches r2 / r2a (it reaches nothing: no_coverage)
    reach = dict(REACH)
    reach[3] = set()
    w2 = _world(tmp_path / "second", engine=Engine(reach=reach))
    w2.store.dir = w.store.dir
    w2.runner.store = w2.store
    doc, _state = _go(w2)
    assert record.validate_record(doc, strict=True) is None
    r2 = next(r for r in doc["rows"] if (r["branch"], r["also"]) == (2, None))
    assert r2["killer"] != _id(3)
    m3 = next(m for m in doc["mutants"] if m["id"] == _id(3))
    assert m3["status"] == "no_coverage" and m3["killedBy"] == []


def test_m4_rows_done_is_false_after_a_narrowed_run(tmp_path):
    w = _world(tmp_path, mt.MutateOptions(budget=0, screen_budget=0, targets=["Other"]))
    _doc, state = _go(w)
    assert state["rowsDone"] is False


def test_m5_a_record_the_strict_check_refuses(tmp_path, monkeypatch):
    w = _world(tmp_path)

    def refuse(store_dir, doc):
        raise record.VerifyRecordError("strict:rows[0].killer")

    monkeypatch.setattr(record, "write_record", refuse)
    doc, state = _go(w)
    rep = w.pair.report
    assert (rep.state, rep.reason, rep.exit) == ("failed", "record-rejected", 2)
    assert rep.text == "the record was not written (strict:rows[0].killer)"
    pj = mt.to_json(mt.MutateReport(pairs=[rep]))["pairs"][0]
    assert pj["rows"] is None and pj["unit"] is None and pj["mutants"] is None
    assert doc is None and state is None
