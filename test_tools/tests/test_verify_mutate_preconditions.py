"""07 §4: each precondition and the 07 §2.3 sentences, exactly."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli import __version__
from jsonui_test_cli.verify import record
from jsonui_test_cli.verify.mutate import MutateOptions, Pair, PairReport, _write_state, check_preconditions, \
    state_path, verdict_version

SAMPLE = Path(__file__).parent / "fixtures" / "verify-record" / "valid" / "register.web.run.json"
MUTATION = Path(__file__).parent / "fixtures" / "verify-record" / "valid" / "register.web.mutation.json"


@pytest.fixture
def world(tmp_path):
    repo, store = tmp_path / "repo", tmp_path / "store"
    store.mkdir()
    doc = json.loads(SAMPLE.read_text(encoding="utf-8"))
    for f in doc["inputs"]["files"]:
        p = repo / f["path"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f["path"], encoding="utf-8")
        f["sha256"] = hashlib.sha256(f["path"].encode()).hexdigest()
    doc["inputs"]["hash"] = record.combined_hash(doc["inputs"]["files"])
    return SimpleNamespace(repo=repo, store=SimpleNamespace(dir=str(store), repo_root=str(repo)), doc=doc,
                           store_dir=store)


def _write(world, doc=None):
    (world.store_dir / "register.web.run.json").write_text(json.dumps(doc or world.doc), encoding="utf-8")


def _check(world, **opts):
    pair = Pair("register", "web", PairReport("register", "web"))
    check_preconditions(pair, world.store, MutateOptions(**opts), world.repo)
    return pair.report


def test_no_run_record(world):
    rep = _check(world)
    assert (rep.state, rep.reason, rep.text) == (
        "skipped", "no-run-record", "no run record (run `jsonui-test verify run register --platform web` first)")


def test_a_record_that_cannot_be_read(world):
    (world.store_dir / "register.web.run.json").write_text("{", encoding="utf-8")
    rep = _check(world)
    assert (rep.state, rep.reason) == ("skipped", "bad-run-record")
    assert rep.text.startswith("run record cannot be read (") and rep.text.endswith(")")
    bad = copy.deepcopy(world.doc)
    bad["inputs"]["hash"] = "0" * 64
    _write(world, bad)
    assert _check(world).text == "run record cannot be read (inputs-hash)"


def test_stale(world):
    _write(world)
    (world.repo / "web/src/api/client.ts").write_text("changed", encoding="utf-8")
    (world.repo / "tests/mocks/generated/members/createUser.mock.json").unlink()
    rep = _check(world)
    assert (rep.state, rep.reason, rep.text) == (
        "skipped", "stale-run-record", "run record is stale (2 file(s) changed: "
        "tests/mocks/generated/members/createUser.mock.json, web/src/api/client.ts)")


def test_baseline_red(world):
    red = copy.deepcopy(world.doc)
    for t in red["tests"]:
        t["status"], t["failure"] = "failed", {"message": "x"}
    for u in red["unit"]:
        u["status"], u["failure"] = "failed", {"message": "x"}
    _write(world, red)
    rep = _check(world)
    assert (rep.state, rep.reason, rep.text) == ("skipped", "baseline-red", "no test passed in the run record")


def _mutation(world, complete=True):
    m = json.loads(MUTATION.read_text(encoding="utf-8"))
    m["inputs"] = world.doc["inputs"]
    m["tool"]["version"] = __version__
    m["complete"] = complete
    paths = {f["path"] for f in m["inputs"]["files"]}
    m["mutants"] = [x for x in m["mutants"] if x["path"] in paths]
    ids = {x["id"] for x in m["mutants"]}
    for r in m["rows"] + m["unit"]:
        if r["killer"] not in ids:
            r["detected"], r["killer"] = "unknown", None
    (world.store_dir / "register.web.mutation.json").write_text(json.dumps(m), encoding="utf-8")


def test_cached_ready_and_force(world):
    _write(world)
    assert _check(world).state == "ready"
    _mutation(world)
    rep = _check(world)
    assert rep.state == "cached"
    assert rep.text == f"inputs {world.doc['inputs']['hash'][:7]}, 14 rows, 4 unit cases"
    assert _check(world, force=True).state == "ready"
    _write_state(state_path(world.store_dir, "register", "web"),
                 {"format": "jsonui-verify-mutate-state", "version": 2, "verdictVersion": verdict_version(),
                  "baselineUnstable": True})
    assert _check(world).state == "ready"


def test_rows_only_cached_from_the_state(world):
    _write(world)
    _mutation(world, complete=False)
    assert _check(world, rows_only=True).state == "ready"
    _write_state(state_path(world.store_dir, "register", "web"),
                 {"format": "jsonui-verify-mutate-state", "version": 2, "verdictVersion": verdict_version(),
                  "inputsHash": world.doc["inputs"]["hash"], "rowsDone": True, "baselineUnstable": False})
    assert _check(world, rows_only=True).state == "cached"
    assert _check(world).state == "ready"
