"""07 §12.2: verify mutate reads a run record only through plan.run_view — inputs, expected, the tests' and unit's
status, run.durationMs. What verify run makes for its own coverage and display (extents, scope, unexecuted,
responses, notes, run.phases) never reaches the mutation record or the state file."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import plan, record
from tests.test_verify_mutate_flow import PATH, ROWS, SOURCE, _world

FILES = [{"path": PATH, "role": "implementation", "sha256": hashlib.sha256(SOURCE.encode()).hexdigest()}]


def _run_record() -> dict:
    return {
        "format": record.FORMAT, "version": record.VERSION, "kind": "run", "screen": "s", "platform": "web",
        "tool": {"name": "jsonui-test", "version": "0.0.0"},
        "run": {"at": "2026-12-16T00:00:00Z", "durationMs": 1000, "command": ["node", "vitest.mjs", "run"], "exit": 0,
                "phases": {"prepareMs": 10, "buildMs": 500, "launchMs": None, "testMs": 300, "afterMs": 190}},
        "inputs": {"hash": record.combined_hash(FILES), "files": FILES},
        "tests": [{"method": r.key[1], "branch": r.key[2], "also": r.key[3],
                   "name": f"s.{r.key[1]} branch {r.key[2]}" + (f" also {r.key[3]}" if r.key[3] else ""),
                   "status": "passed", "durationMs": 1, "failure": None} for r in ROWS],
        "expected": [{"method": r.key[1], "branch": r.key[2], "also": r.key[3]} for r in ROWS],
        "unit": [],
        "scope": {"measured": True, "real": [{"path": PATH, "executedLines": 1}], "mocked": []},
        "extents": [],
        "unexecuted": {"measured": True, "reason": None, "branches": []},
        "responses": {"measured": False, "openapi": [], "ops": []},
    }


def _run_side_changed(doc: dict) -> dict:
    """The same record with only what verify run makes for itself changed (inputs untouched)."""
    d = copy.deepcopy(doc)
    d["run"]["phases"] = {"prepareMs": 99, "buildMs": None, "launchMs": 7, "testMs": None, "afterMs": 1}
    d["scope"] = {"measured": False, "real": [{"path": PATH, "executedLines": None}], "mocked": []}
    d["extents"] = [{"path": PATH, "owner": {"kind": "method", "name": "onSubmit"}, "startLine": 1, "endLine": 1,
                     "contracted": True, "armsTotal": 2, "armsUnexecuted": 1}]
    d["unexecuted"] = {"measured": False, "reason": "coverage was not requested (--no-coverage)", "branches": []}
    d["responses"] = {"measured": True, "openapi": [], "ops": []}
    d["notes"] = ["a note verify run might write"]
    return d


def test_run_view_takes_only_the_keys_mutate_reads():
    doc = _run_record()
    view = plan.run_view(doc)
    assert set(view) == {"inputs", "expected", "tests", "unit", "run"}
    assert view["run"] == {"durationMs": 1000}
    assert view["inputs"] == {"hash": doc["inputs"]["hash"], "files": FILES}
    assert all(set(t) == {"method", "branch", "also", "status"} for t in view["tests"])
    assert view == plan.run_view(_run_side_changed(doc))
    # a change mutate does read shows
    other = copy.deepcopy(doc)
    other["tests"][0]["status"] = "failed"
    assert plan.run_view(other) != view


def _precondition_then_mutate(tmp_path: Path, doc: dict, write_strict: bool):
    w = _world(tmp_path)
    store = Path(w.store.dir)
    if write_strict:
        record.write_record(store, doc)
    else:
        # notes is no record key: written as a reader would meet it (an unknown key is ignored)
        (store / record.record_name("s", "web", "run")).write_text(json.dumps(doc), encoding="utf-8")
    pair = mt.Pair("s", "web", mt.PairReport("s", "web"))
    mt.check_preconditions(pair, w.store, mt.MutateOptions(budget=0, screen_budget=0), Path(w.store.repo_root))
    assert pair.report.state == "ready", (pair.report.reason, pair.report.text)
    w.pair = pair
    w.job.run = pair.run
    w.runner._pair(w.pair, w.job, w.engine, w.board, "web")
    out = json.loads(Path(pair.report.record).read_text(encoding="utf-8"))
    out["run"].pop("at")
    out["run"].pop("durationMs")
    state = mt.read_state(mt.state_path(w.store.dir, "s", "web"))
    return pair.run, out, state, w.engine.calls


def test_run_side_keys_do_not_reach_the_mutation_record_or_the_state(tmp_path):
    doc = _run_record()
    a = _precondition_then_mutate(tmp_path / "a", doc, True)
    b = _precondition_then_mutate(tmp_path / "b", _run_side_changed(doc), False)
    assert a[0] == b[0]          # what mutate holds of the run record
    assert a[1] == b[1]          # the mutation record, run.at and run.durationMs left out
    assert a[2] == b[2]          # the state file
    assert a[3] == b[3]          # the same runs, in the same order


def test_mutate_reads_the_run_record_in_one_place():
    """07 §12.2: check_preconditions is the one reader of the run record, and it keeps run_view's value."""
    src = (Path(mt.__file__)).read_text(encoding="utf-8")
    assert src.count("record.read_record(") == 2              # the run record and the mutation record
    assert src.count('record_name(screen, platform, "run")') == 1
    assert "vplan.run_view(doc)" in src
