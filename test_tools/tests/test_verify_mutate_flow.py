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
#: a second unit (s4): its one row reaches m6 only
RO = TestRef(("row", "onOther", 1, None), "method:onOther", "t.test.ts", ("s.onOther", "branch 1"), "s.onOther",
             "branch 1")
REACH = {1: {R1, R2, R2A, R3}, 2: {R1, R2, R2A, R3}, 3: {R2, R2A}, 4: {R2A}, 5: {R3}, 6: {RO}}
FAILS = {2: {R2, R2A, R3}, 3: {R2}, 4: {R2A}, 5: {R3}, 6: {RO}}
OPS = {1: ("guard_off", 10), 2: ("cond_negate", 10), 3: ("field_drop", 20), 4: ("literal", 30), 5: ("call_drop", 40),
       6: ("call_drop", 50)}
NAME = {R1: "r1", R2: "r2", R2A: "r2a", R3: "r3", RO: "ro"}


class Engine:
    """closing_fails: the tests that fail the closing baseline. no_kill: every mutant run passes (nothing killed)."""

    def __init__(self, closing_fails=frozenset(), reach=None, no_kill=False):
        self.calls: list[tuple] = []
        self.closing_fails = closing_fails
        self.reach = reach or REACH
        self.no_kill = no_kill
        self.copy_map = None

    def run(self, job, tests, mutant, reach, timeout_s):
        self.calls.append((mutant, tuple(NAME[t] for t in tests), reach))
        verdicts = {}
        for t in tests:
            if mutant:
                fail = not self.no_kill and t in FAILS.get(mutant, set())
            else:
                fail = not reach and t in self.closing_fails
            verdicts[t] = Verdict("failed" if fail else "passed", 0.1, "x" if fail else "")
        got = {t: Reach({k for k, refs in self.reach.items() if t in refs}, set()) for t in tests} if reach else None
        return RunResult("ok", verdicts, 1.0, got, "", raw=[] if reach else None)

    def unmarked_refs(self, tests):
        return frozenset()


def _world(tmp_path, options=None, engine=None, other=False, afters=None, unbuilt=()):
    """afters: k -> another `after` for that mutant (07 §12.2 rule 1); unbuilt: the k that did not build."""
    rows = ROWS + ([RO] if other else [])
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / PATH).write_text(SOURCE, encoding="utf-8")
    files = [{"path": PATH, "role": "implementation", "sha256": hashlib.sha256(SOURCE.encode()).hexdigest()}]
    run = {"inputs": {"hash": record.combined_hash(files), "files": files}, "run": {"durationMs": 1000},
           "expected": [{"method": r.key[1], "branch": r.key[2], "also": r.key[3]} for r in rows],
           "tests": [{"method": r.key[1], "branch": r.key[2], "also": r.key[3], "status": "passed"} for r in rows],
           "unit": []}
    plan = M.ScopePlan()
    plan.units = ["method:onSubmit"] + (["method:onOther"] if other else [])
    mutants = []
    for k, (op, start) in OPS.items():
        if k == 6 and not other:
            continue
        owner = "onOther" if k == 6 else "onSubmit"
        site = M.Site(PATH, start, start + 1, op, f"b{k}", (afters or {}).get(k, f"a{k}"))
        mutants.append(M.Mutant(site, f"{k:040d}", {"kind": "method", "name": owner}, {f"method:{owner}": 0},
                                1, start + 1, 1, start + 2))
    board = SimpleNamespace(pairs={"s": M.PairMutants(plan, mutants, False)}, files={PATH: SimpleNamespace(source=SOURCE)},
                            n_of={}, switched=[],
                            k=lambda site: next(0 if k in unbuilt else k for k, (_o, s) in OPS.items()
                                                if s == site.start and OPS[k][0] == site.operator))
    store = SimpleNamespace(dir=str(tmp_path / "store"), repo_root=str(repo), key="0" * 16)
    Path(store.dir).mkdir()
    runner = mt._Run(repo, options or mt.MutateOptions(budget=0, screen_budget=0), lines := [], None)
    runner.say = lines.append
    runner.store = store
    runner.mcfg = SimpleNamespace(budget_minutes=0, screen_budget_minutes={"web": 0})
    pair = mt.Pair("s", "web", mt.PairReport("s", "web"), run=run)
    job = Job("s", "web", None, {"branchContracts": {"methods": {"onSubmit": {}}}}, run, rows=list(rows))
    return SimpleNamespace(runner=runner, pair=pair, job=job, engine=engine or Engine(), board=board, lines=lines,
                           store=store)


def _go(w):
    w.runner._pair(w.pair, w.job, w.engine, w.board, "web")
    doc = json.loads(Path(w.pair.report.record).read_text(encoding="utf-8")) if w.pair.report.record else None
    state = mt.read_state(mt.state_path(w.store.dir, "s", "web"))
    return doc, state


def _rows(doc):
    """Every field of every row; `method` is onSubmit for the table's rows (checked here, then left out)."""
    assert all(set(r) == {"method", "branch", "also", "detected", "killer", "mutantsTried"} for r in doc["rows"])
    assert [r["method"] for r in doc["rows"]][:4] == ["onSubmit"] * 4
    return [(r["branch"], r["also"], r["detected"], r["killer"], r["mutantsTried"]) for r in doc["rows"]
            if r["method"] == "onSubmit"]


def _id(k):
    return f"{k:040d}"


def _ks(d: dict) -> dict:
    """K by mutant id of a state file's tried / settled (07 §12.3: each entry is {"k", "key"})."""
    return {m: v["k"] for m, v in d.items()}


BASE = (0, ("r1", "r2", "r2a", "r3"), True)
#: 07 §8: the closing baseline runs only the tests that killed in this run (r1 killed nothing), each as its own test
CLOSE = (0, ("r2", "r2a", "r3"), False)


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
    assert _ks(tests[R2.key]["tried"]) == {_id(3): "killed"}
    assert _ks(tests[R2.key]["settled"]) == {_id(1): "alive", _id(2): "killed"}
    assert _ks(tests[R1.key]["tried"]) == {_id(1): "alive", _id(2): "alive"} and _ks(tests[R1.key]["settled"]) == {}
    assert _ks(tests[R2A.key]["tried"]) == {_id(3): "alive", _id(4): "killed"}
    assert _ks(tests[R2A.key]["settled"]) == {_id(1): "alive", _id(2): "killed"}
    assert _ks(tests[R3.key]["tried"]) == {_id(5): "killed"} and _ks(tests[R3.key]["settled"]) == {_id(1): "alive",
                                                                                       _id(2): "killed"}
    assert state["mutants"] == {_id(1): "survived", _id(2): "killed", _id(3): "killed", _id(4): "killed",
                                _id(5): "killed"}
    by = {m["id"]: [(k["branch"], k["also"]) for k in m["killedBy"]] for m in doc["mutants"]}
    assert by == {_id(1): [], _id(2): [(2, None), (2, "429"), (3, None)], _id(3): [(2, None)],
                  _id(4): [(2, "429")], _id(5): [(3, None)]}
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
    assert {m["id"]: m["status"] for m in doc["mutants"]} == {_id(3): "killed", _id(4): "killed", _id(5): "killed"}
    assert w.pair.report.exit == 1 == doc["run"]["exit"]
    assert mt.to_json(mt.MutateReport(pairs=[w.pair.report]))["pairs"][0]["baselineUnstable"] is False
    assert state["mutants"] == {_id(3): "killed", _id(4): "killed", _id(5): "killed"}
    assert all(t["settled"] == {} for t in state["tests"])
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
    assert w.engine.calls == [BASE, (1, ("r1",), False), (2, ("r1",), False)]   # no killed yet: no closing (§8)
    assert any("closing baseline skipped — no test killed a mutant in this run" in x for x in w.lines)
    assert doc["complete"] is False and w.pair.report.incomplete == ["budget"]
    assert doc["mutants"] == []
    assert _rows(doc) == [(1, None, "no", None, 2), (2, None, "unknown", None, 0), (2, "429", "unknown", None, 0),
                          (3, None, "unknown", None, 0)]
    assert w.pair.report.exit == 1 and state["rowsDone"] is False
    assert mt.to_json(mt.MutateReport(pairs=[w.pair.report]))["pairs"][0]["baselineUnstable"] is False
    assert state["mutants"] == {} and all(t["settled"] == {} for t in state["tests"])


def test_a_failed_closing_baseline(tmp_path):
    w = _world(tmp_path, engine=Engine(closing_fails={R3}))
    doc, state = _go(w)
    assert _rows(doc) == [(1, None, "unknown", None, 2), (2, None, "unknown", None, 1), (2, "429", "unknown", None, 2),
                          (3, None, "unknown", None, 1)]
    assert doc["complete"] is True and w.pair.report.incomplete == []
    assert w.pair.report.exit == 3 == doc["run"]["exit"]
    assert mt.to_json(mt.MutateReport(pairs=[w.pair.report]))["pairs"][0]["baselineUnstable"] is True
    assert state["baselineUnstable"] is True and state["tests"] == [] and state["mutants"] == {}
    assert {m["id"]: m["status"] for m in doc["mutants"]} == {_id(1): "survived", _id(2): "killed", _id(3): "killed",
                                                               _id(4): "killed", _id(5): "killed"}
    assert any("closing baseline failed — onSubmit#3 did not pass" in x for x in w.lines)
    assert not any(" not detected " in x for x in w.lines)


def test_the_closing_baseline_leaves_out_a_test_that_killed_nothing(tmp_path):
    """07 §8 / §17.5: r1 killed nothing, so its failing the closing baseline does not make the pair unstable."""
    w = _world(tmp_path / "r1fails", engine=Engine(closing_fails={R1}))
    doc, state = _go(w)
    assert w.engine.calls[-1] == CLOSE
    assert any("closing baseline ok" in x for x in w.lines) and not any("closing baseline failed" in x for x in w.lines)
    assert state["baselineUnstable"] is False
    through, _ = _go(_world(tmp_path / "through"))
    for k in ("mutants", "rows", "unit", "complete"):
        assert doc[k] == through[k], k


def test_no_closing_baseline_when_everything_was_carried(tmp_path):
    """07 §8: a second run that carries every result from the end state runs no mutant and no closing baseline;
    its record is the first one's but for run.at and run.durationMs."""
    w = _world(tmp_path)
    doc1, _ = _go(w)
    w2 = _world(tmp_path / "second")
    w2.store.dir = w.store.dir
    w2.runner.store = w2.store
    doc2, state2 = _go(w2)
    assert w2.engine.calls == [BASE]                    # the first baseline only
    assert any("closing baseline skipped — no test killed a mutant in this run" in x for x in w2.lines)
    assert state2["baselineUnstable"] is False and state2["partial"] is False
    strip = lambda d: {**d, "run": {k: v for k, v in d["run"].items() if k not in ("at", "durationMs")}}
    assert strip(doc1) == strip(doc2)


def test_no_closing_baseline_when_no_mutant_was_killed(tmp_path):
    """07 §8: every mutant run passed, so no test killed: the closing baseline's Engine.run is called 0 times."""
    w = _world(tmp_path, engine=Engine(no_kill=True))
    doc, state = _go(w)
    assert [c for c in w.engine.calls if c[0] == 0] == [BASE]
    assert any("closing baseline skipped — no test killed a mutant in this run" in x for x in w.lines)
    assert all(r["detected"] == "no" for r in doc["rows"]) and state["baselineUnstable"] is False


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
    # the candidates that stayed were carried: neither (m4, r2a) nor (m5, r3) ran again
    assert (4, ("r2a",), False) not in w2.engine.calls and (5, ("r3",), False) not in w2.engine.calls
    assert not any(c[0] in (1, 2, 4, 5) for c in w2.engine.calls)
    # r2 loses m3 (no longer a candidate): its carried settled kill by m2 decides it; the others keep theirs
    assert _rows(doc) == [(1, None, "no", None, 2), (2, None, "yes", _id(2), 0), (2, "429", "yes", _id(4), 1),
                          (3, None, "yes", _id(5), 1)]
    m3 = next(m for m in doc["mutants"] if m["id"] == _id(3))
    assert m3["status"] == "no_coverage" and m3["killedBy"] == []


def test_m4_rows_done_is_false_after_a_narrowed_run(tmp_path):
    w = _world(tmp_path, mt.MutateOptions(budget=0, screen_budget=0, targets=["Other"]))
    _doc, state = _go(w)
    assert state["rowsDone"] is False


def test_s4_rows_done_with_two_units_and_one_run(tmp_path):
    w = _world(tmp_path, mt.MutateOptions(budget=0, screen_budget=0, methods=["onSubmit"]), other=True)
    doc, state = _go(w)
    assert all(c[0] != 6 for c in w.engine.calls)              # onOther's row was not run
    assert state["rowsDone"] is False
    assert w.pair.report.incomplete == ["selection"] and doc["complete"] is False
    w2 = _world(tmp_path / "all", other=True)
    _doc, state2 = _go(w2)
    assert state2["rowsDone"] is True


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
    assert pj["incomplete"] == [] and pj["carriedUnits"] == [] and pj["complete"] is None
    assert doc is None and state is None


def test_r5_a_carried_b_kill_finishes_a_row_without_rerunning_it():
    """§10.3 step 1 and rowsDone are one rule: a settled (B) kill carried over finishes the row, its killer is the
    first killed mutant in order(t), A does not run it, and mutantsTried counts only `tried` (0 here)."""
    items = [mt.Item(r.key, r.unit, [r], NAME[r], True, Reach({k for k, refs in REACH.items() if r in refs}, set()))
             for r in ROWS]
    cands = [mt.Cand(_id(k), k, {"method:onSubmit": 0}, op, PATH, start, None, k) for k, (op, start) in OPS.items()
             if k <= 5]
    engine = Engine()
    s = mt.Strategy(engine, None, items, cands, {}, 1.0, SimpleNamespace(allows=lambda a, b: True), 1.0)
    s.K[(_id(2), R1.key)] = "killed"                          # carried from a B run: not in tried
    s.K[(_id(5), R1.key)] = "killed"
    assert s.done(items[0]) and s.killer[R1.key] == _id(2)    # order(r1) = m1, m2: m2 is the first killed
    s.run_a()
    assert all(NAME[R1] not in c[1] for c in engine.calls)
    assert s.detected(items[0], False) == ("yes", _id(2), 0)


def test_r11_a_state_with_odd_keys_is_no_state(tmp_path):
    path = mt.state_path(tmp_path, "s", "web")
    base = {"format": mt.STATE_FORMAT, "version": mt.STATE_VERSION, "verdictVersion": mt.verdict_version(),
            "inputsHash": "x"}
    for key in (["row", ["m"], 1, None], ["row", "m", "1", None], ["row", "m", True, None], ["unit", "t", 3],
                ["row", "m", 1], ["unit", {"a": 1}, "c"], ["x", "m", 1, None]):
        mt._write_state(path, {**base, "tests": [{"key": key, "tried": {}, "settled": {}, "killer": None}]})
        assert mt.read_state(path) is None, key
    mt._write_state(path, {**base, "tests": [{"key": ["row", "m", 1, None], "tried": {}, "settled": {},
                                             "killer": None}]})
    assert mt.read_state(path) is not None


def test_m4_a_worst_of_timeout_does_not_rerun():
    a, b = ref(1), ref(2)
    item = mt.Item(("unit", "T", "c"), "helper:T", [a, b], "T.c", True, None)
    res = RunResult("ok", {a: Verdict("timeout", 1, ""), b: Verdict("none", 0, "")}, 1.0, None, "")
    assert mt.Strategy._item_k(item, res) == "noverdict"
    res = RunResult("ok", {a: Verdict("passed", 1, ""), b: Verdict("none", 0, "")}, 1.0, None, "")
    assert mt.Strategy._item_k(item, res) is None


def _main_world(tmp_path, monkeypatch, *, budget_left=True, platform_raises=None):
    """run_mutate up to the platforms, with one ready pair and the platform step replaced."""
    def start(self):
        self.store = SimpleNamespace(dir=str(tmp_path), repo_root=str(tmp_path), key="0" * 16)
        self.mcfg = SimpleNamespace(budget_minutes=1, screen_budget_minutes={"web": 0})
        self.plan = SimpleNamespace(platforms=["web"])

    def pairs(self):
        p = mt.Pair("s", "web", mt.PairReport("s", "web"), cfg=object())
        p.report.state = "ready"
        return [p]

    calls = []

    def platform(self, name, ready):
        calls.append(name)
        if platform_raises:
            raise platform_raises

    monkeypatch.setattr(mt._Run, "start", start)
    monkeypatch.setattr(mt._Run, "pairs", pairs)
    monkeypatch.setattr(mt.vconfig, "load", lambda app, p: object())
    monkeypatch.setattr(mt, "check_preconditions", lambda pair, store, o, app: None)
    monkeypatch.setattr(mt._Run, "_budget_left", lambda self: budget_left)
    monkeypatch.setattr(mt._Run, "_platform", platform)
    lines = []
    report = mt.run_mutate(tmp_path, mt.MutateOptions(screens=["s"]), progress=lines.append)
    return report, calls, lines


def test_m6_the_overall_budget_is_checked_before_a_platform_is_prepared(tmp_path, monkeypatch):
    report, calls, lines = _main_world(tmp_path, monkeypatch, budget_left=False)
    assert calls == [] and report.pairs[0].state == "skipped" and report.pairs[0].reason == "budget"
    assert report.exit == 3
    assert "verify mutate: s [web] skipped — not started — the overall budget (1 min) was used up" in lines


def test_r12_an_unexpected_error_fails_the_open_pairs_and_ends_with_the_last_line(tmp_path, monkeypatch):
    report, calls, lines = _main_world(tmp_path, monkeypatch, platform_raises=RuntimeError("boom"))
    assert calls == ["web"] and report.exit == 2 and report.error == "RuntimeError: boom"
    pair = mt.to_json(report)["pairs"][0]
    assert (pair["state"], pair["exit"], pair["rows"]) == ("failed", 2, None)
    assert lines[-1].startswith("verify mutate: 1 pair(s) — 0 written, 0 cached, 0 skipped, 1 failed")
    assert "verify mutate: s [web] failed — RuntimeError: boom" in lines
    assert (pair["reason"], pair["incomplete"], pair["carriedUnits"], pair["record"]) == (None, [], [], None)


class _PrepEngine:
    def __init__(self, name, log, fail=None):
        self.name, self.log, self.fail = name, log, fail
        self.prepared = []

    def prepare(self, jobs):
        self.prepared.append([j.screen for j in jobs])
        self.log.append(("prepare", self.name, tuple(j.screen for j in jobs)))
        if self.fail is not None:
            raise self.fail

    def close(self):
        self.log.append(("close", self.name))


def test_a_per_pair_prepare_failure(tmp_path, monkeypatch):
    """07 §7.2.3 / §3: a JobFailed naming pairs (screens) fails those pairs only; the engine is closed, then the
    copy removed, signals held; a new engine — kept where _platform's finally closes it — prepares the rest."""
    from jsonui_test_cli.verify.mutate_types import JobFailed
    log = []
    failure = JobFailed("a", "unsupported-config", "web/src/x.ts resolves outside the copy (/r) — it is reached "
                                                   "through a link")
    failure.screens = ("a", "b")
    first = _PrepEngine("first", log, failure)
    second = _PrepEngine("second", log)
    runner = mt._Run(tmp_path, mt.MutateOptions(), (lines := []).append, None)
    runner.say = lines.append
    pairs = [mt.Pair(s, "web", mt.PairReport(s, "web"), run={}) for s in ("a", "b", "c")]
    jobs = {s: Job(s, "web", None, {}, {}) for s in ("a", "b", "c")}
    removed = []
    work = SimpleNamespace(path=tmp_path, remove_inside=lambda n: (removed.append(n), log.append(("remove", n))))
    monkeypatch.setattr(mt._Run, "_engine", lambda self, *a: second)
    held = []
    real_hold = mt.proc.hold_interrupts
    monkeypatch.setattr(mt.proc, "hold_interrupts", lambda: held.append(1) or real_hold())
    current = {"engine": first}
    live = runner._prepare(current, "web", pairs, jobs, work, None, SimpleNamespace())
    assert [p.screen for p in live] == ["c"] and current["engine"] is second
    assert [(p.report.state, p.report.reason) for p in pairs[:2]] == [("failed", "unsupported-config")] * 2
    assert log == [("prepare", "first", ("a", "b", "c")), ("close", "first"), ("remove", "clone"), ("remove", "web"),
                   ("prepare", "second", ("c",))]
    assert held == [1] and removed == ["clone", "web"]
    assert any(x.startswith("verify mutate: a [web] failed — web/src/x.ts resolves outside the copy") for x in lines)


def _prep_world(tmp_path, monkeypatch, engines):
    log = []
    for e in engines:
        e.log = log
    runner = mt._Run(tmp_path, mt.MutateOptions(), (lines := []).append, None)
    runner.say = lines.append
    runner.store = SimpleNamespace(repo_root=str(tmp_path), dir=str(tmp_path), key="0" * 16)
    pairs = [mt.Pair(s, "web", mt.PairReport(s, "web"), run={"inputs": {"files": []}}) for s in ("a", "b", "c")]
    jobs = {s: Job(s, "web", None, {}, {}) for s in ("a", "b", "c")}
    work = SimpleNamespace(path=tmp_path, remove_inside=lambda n: log.append(("remove", n)))
    rest = list(engines[1:])
    monkeypatch.setattr(mt._Run, "_engine", lambda self, *a: rest.pop(0))
    return runner, pairs, jobs, work, log, lines


def test_e3_a_failure_in_the_second_prepare_then_a_third_succeeds(tmp_path, monkeypatch):
    from jsonui_test_cli.verify.mutate_types import JobFailed
    e1 = _PrepEngine("e1", None, JobFailed("a", "unsupported-config", "x"))
    e2 = _PrepEngine("e2", None, JobFailed("b", "inputs-changed", "web/src/b.ts changed after the run record"))
    e3 = _PrepEngine("e3", None)
    runner, pairs, jobs, work, log, lines = _prep_world(tmp_path, monkeypatch, [e1, e2, e3])
    current = {"engine": e1}
    live = runner._prepare(current, "web", pairs, jobs, work, None, SimpleNamespace())
    assert [p.screen for p in live] == ["c"] and current["engine"] is e3
    assert [(p.report.state, p.report.reason) for p in pairs[:2]] == [("failed", "unsupported-config"),
                                                                       ("skipped", "inputs-changed")]
    assert pairs[1].report.text.startswith("inputs changed during the run (") and \
        pairs[1].report.text.endswith(") — nothing written")
    assert log == [("prepare", "e1", ("a", "b", "c")), ("close", "e1"), ("remove", "clone"), ("remove", "web"),
                   ("prepare", "e2", ("b", "c")), ("close", "e2"), ("remove", "clone"), ("remove", "web"),
                   ("prepare", "e3", ("c",))]


def test_e3_a_failure_naming_no_pair_after_a_recovery_fails_the_rest(tmp_path, monkeypatch):
    from jsonui_test_cli.verify.mutate_types import JobFailed
    e1 = _PrepEngine("e1", None, JobFailed("a", "unsupported-config", "x"))
    e2 = _PrepEngine("e2", None, JobFailed(None, "build-failed", "the build of the copy failed (exit 1): e"))
    runner, pairs, jobs, work, log, lines = _prep_world(tmp_path, monkeypatch, [e1, e2])
    current = {"engine": e1}
    assert runner._prepare(current, "web", pairs, jobs, work, None, SimpleNamespace()) == []
    assert current["engine"] is e2                         # the replacement: _platform's finally closes it
    assert [(p.report.state, p.report.reason) for p in pairs] == [("failed", "unsupported-config"),
                                                                   ("failed", "build-failed"),
                                                                   ("failed", "build-failed")]


def test_e3_platform_closes_every_engine_once(tmp_path, monkeypatch):
    """_platform with a fake work and engines: each engine is closed exactly once, the last by the finally."""
    from jsonui_test_cli.verify.mutate_types import JobFailed
    e1 = _PrepEngine("e1", None, JobFailed("a", "unsupported-config", "x"))
    e2 = _PrepEngine("e2", None, JobFailed(None, "build-failed", "boom"))
    log = []
    e1.log = e2.log = log
    engines = [e1, e2]
    monkeypatch.setattr(mt._Run, "_engine", lambda self, *a: engines.pop(0))

    class Work(SimpleNamespace):
        def release(self):
            pass

        def close(self, out=None):
            log.append(("work.close",))

        def remove_inside(self, n):
            log.append(("remove", n))

    work = Work(path=tmp_path, keep=False)
    monkeypatch.setattr("jsonui_test_cli.verify.workdir.acquire", lambda *a, **k: work)
    monkeypatch.setattr("jsonui_test_cli.verify.workdir.work_root", lambda: tmp_path)
    runner = mt._Run(tmp_path, mt.MutateOptions(), (lines := []).append, None)
    runner.say = lines.append
    runner.store = SimpleNamespace(key="0" * 16, repo_root=str(tmp_path), dir=str(tmp_path))
    pairs = [mt.Pair(s, "web", mt.PairReport(s, "web"), run={"expected": []}) for s in ("a", "b")]
    for p in pairs:
        p.report.state = "ready"
    monkeypatch.setattr(mt._Run, "_job", lambda self, pair: Job(pair.screen, "web", None, {}, {}))
    plan = M.ScopePlan()
    plan.units = ["method:m"]
    plan[PATH] = []
    monkeypatch.setattr(mt.mx, "plan_scopes", lambda job, **kw: plan)
    monkeypatch.setattr(mt.mx, "Board", lambda plans, orders, work=None: SimpleNamespace(
        pairs={s: SimpleNamespace(mutants=[]) for s in plans}, k=lambda site: 0,
        numbers_json=lambda ids: {}, render=lambda paths, dropped: {}, recover=None))
    runner._platform("web", pairs)
    closes = [x for x in log if x[0] in ("close", "work.close")]
    assert closes == [("close", "e1"), ("close", "e2"), ("work.close",)]


def test_d1_after_an_unexpected_error_later_platforms_still_print_their_pairs(tmp_path, monkeypatch):
    def start(self):
        self.store = SimpleNamespace(dir=str(tmp_path), repo_root=str(tmp_path), key="0" * 16)
        self.mcfg = SimpleNamespace(budget_minutes=0, screen_budget_minutes={"web": 0, "android": 0})
        self.plan = SimpleNamespace(platforms=["web", "android"])

    def pairs(self):
        web = mt.Pair("s", "web", mt.PairReport("s", "web"), cfg=object())
        android = mt.Pair("s", "android", mt.PairReport("s", "android"), cfg=object())
        return [web, android]

    def check(pair, store, o, app):
        if pair.platform == "android":
            pair.report.state, pair.report.reason = "skipped", "no-run-record"
            pair.report.text = "no run record (run `jsonui-test verify run s --platform android` first)"
        else:
            pair.report.state = "ready"

    def platform(self, name, ready):
        raise RuntimeError("boom")

    monkeypatch.setattr(mt._Run, "start", start)
    monkeypatch.setattr(mt._Run, "pairs", pairs)
    monkeypatch.setattr(mt.vconfig, "load", lambda app, p: object())
    monkeypatch.setattr(mt, "check_preconditions", check)
    monkeypatch.setattr(mt._Run, "_platform", platform)
    lines = []
    report = mt.run_mutate(tmp_path, mt.MutateOptions(screens=["s"]), progress=lines.append)
    assert report.exit == 2
    assert "verify mutate: s [android] skipped — no run record (run `jsonui-test verify run s --platform android` " \
           "first)" in lines
    android = next(p for p in report.pairs if p.platform == "android")
    assert android.exit == 3
    assert lines[-1].startswith("verify mutate: 2 pair(s) — 0 written, 0 cached, 1 skipped, 1 failed")
