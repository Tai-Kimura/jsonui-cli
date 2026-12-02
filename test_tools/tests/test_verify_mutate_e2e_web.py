"""`verify mutate` end to end on the shared app's web side (07 §17.4), EXECUTED with the pinned vitest.

The shared app (fixtures/verify-app) is copied into a throwaway git repository whose web/node_modules links to the
pinned vitest (fixtures/vitest-pin); records and work directories go under tmp_path. Without the pin the test
skips, naming why; with CI set it fails. Slow (a few minutes): every mutant is one vitest process.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, record, run, workdir
from tests._verify_native import copy_app
from tests._verify_project import git_env, isolate
from tests.test_verify_run_executes_web import _pin

GUARD = "this.data.isSubmitting"


@pytest.fixture
def app(tmp_path, monkeypatch):
    node_modules = _pin()
    isolate(monkeypatch, tmp_path / "base")
    monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(tmp_path / "work"))
    root = copy_app(tmp_path / "app")
    (root / "web" / "node_modules").symlink_to(node_modules, target_is_directory=True)
    return root


def _verify_run(app):
    s = run.run_verify(app, screens=["register"], platforms=["web"], coverage=True, timeout=None, lock_wait=60,
                       keep_temp=False, progress=None)
    assert s.exit == 0, run.to_json(s)
    return json.loads(Path(s.platforms[0].screens[0].record).read_text(encoding="utf-8"))


def _mutate(app, lines, **opts):
    o = mt.MutateOptions(screens=["register"], platforms=["web"], budget=0, screen_budget=0, **opts)
    return mt.run_mutate(app, o, progress=lines.append)


def _record(report):
    return json.loads(Path(report.pairs[0].record).read_text(encoding="utf-8"))


def _detected(doc):
    return ([(r["method"], r["branch"], r["detected"], r["killer"], r["mutantsTried"]) for r in doc["rows"]],
            [(u["target"], u["case"], u["detected"], u["killer"], u["mutantsTried"]) for u in doc["unit"]])


def _ps_marked(token: str) -> bool:
    out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True).stdout
    return any(f"jui.verify.mutate.run={token}" in line for line in out.splitlines())


def test_register_web(app, tmp_path, monkeypatch):
    run_doc = _verify_run(app)
    before = workdir.tree_digest(app)

    # --dry-run: the plan, nothing written
    lines: list[str] = []
    dry = _mutate(app, lines, dry_run=True)
    assert dry.exit == 0 and dry.pairs[0].state == "planned" and dry.pairs[0].plan
    assert lines[0].startswith("verify mutate: register [web] planned — ")
    assert not (tmp_path / "work").exists() or not any((tmp_path / "work").rglob("lock.json"))

    lines = []
    report = _mutate(app, lines)
    assert report.exit == 1, lines
    not_detected = [x for x in lines if " not detected " in x]
    assert not_detected == ["verify mutate: register [web] onSubmit#3 not detected (6 mutants tried)"]
    doc = _record(report)
    assert record.validate_record(doc, strict=True) is None
    assert doc["inputs"] == run_doc["inputs"] and doc["complete"] is True
    assert [(r["method"], r["branch"], r["also"]) for r in doc["rows"]] == \
        [(e["method"], e["branch"], e["also"]) for e in run_doc["expected"]]
    assert [(u["target"], u["case"]) for u in doc["unit"]] == [(u["target"], u["case"]) for u in run_doc["unit"]]
    by_id = {m["id"]: m for m in doc["mutants"]}
    for r in doc["rows"]:
        key = {"method": r["method"], "branch": r["branch"], "also": r["also"]}
        if (r["method"], r["branch"]) == ("onSubmit", 3):
            assert (r["detected"], r["killer"], r["mutantsTried"]) == ("no", None, 6)
        else:
            assert r["detected"] == "yes" and r["mutantsTried"] >= 1
            assert by_id[r["killer"]]["status"] == "killed" and key in by_id[r["killer"]]["killedBy"]
    for u in doc["unit"]:
        assert u["detected"] == "yes"
        assert by_id[u["killer"]]["owner"] == {"kind": "helper", "name": "PasswordStrength"}
    assert not [m for m in doc["mutants"] if m["status"] in ("build_error", "timeout", "no_coverage")]
    guard = [m for m in doc["mutants"] if m["before"] == GUARD and m["path"].endswith("RegisterViewModel.ts")]
    by_op = {m["operator"]: m for m in guard}
    assert by_op["guard_off"]["status"] == "survived"
    killers = by_op["cond_negate"]["killedBy"]
    assert by_op["cond_negate"]["status"] == "killed" and killers
    assert all(k["method"] == "onSubmit" and k["branch"] in (4, 5, 6, 7) for k in killers)
    for m in doc["mutants"]:
        assert bool(m["killedBy"]) == (m["status"] == "killed")
    assert doc["run"]["command"] == ["jsonui-test", "verify", "mutate", "register", "--platform", "web"]
    assert doc["run"]["exit"] == 1
    # S1, S2, S7
    assert workdir.tree_digest(app) == before
    assert not list((tmp_path / "work").rglob("lock.json"))
    first_rows, first_unit = _detected(doc)

    # 7: cached, and only locate_store's git ran
    calls = []
    real = proc.run_native

    def counting(argv, **kw):
        calls.append(argv)
        return real(argv, **kw)

    monkeypatch.setattr(proc, "run_native", counting)
    lines = []
    again = _mutate(app, lines)
    assert again.exit == 1
    h7 = run_doc["inputs"]["hash"][:7]
    assert f"verify mutate: register [web] cached — inputs {h7}, 14 rows, 4 unit cases" in lines
    assert len(calls) == 1 and "git" in calls[0]          # locate_store's one git (run through `env -u …`)
    monkeypatch.setattr(proc, "run_native", real)

    # 8: a comment line in onPasswordChanged's body; the others carry
    vm = app / "web" / "src" / "viewmodels" / "RegisterViewModel.ts"
    text = vm.read_text(encoding="utf-8")
    anchor = "  onPasswordChanged(value: string): void {\n"
    vm.write_text(text.replace(anchor, anchor + "    // unchanged behaviour\n"), encoding="utf-8")
    subprocess.run(["git", "-C", str(app), "commit", "-qam", "comment"], check=True, env=git_env())
    _verify_run(app)
    lines = []
    third = _mutate(app, lines, as_json=True)
    pair = mt.to_json(third)["pairs"][0]
    assert pair["carriedUnits"] == ["helper:PasswordStrength", "method:onEmailChanged", "method:onSubmit"]
    assert _detected(_record(third)) == (first_rows, first_unit) and third.exit == 1

    # 9: --force --method onSubmit
    lines = []
    fourth = _mutate(app, lines, force=True, methods=["onSubmit"], as_json=True)
    pair = mt.to_json(fourth)["pairs"][0]
    assert pair["carriedUnits"] == ["helper:PasswordStrength", "method:onEmailChanged", "method:onPasswordChanged"]
    assert pair["complete"] is True
    rows, unit = _detected(_record(fourth))
    assert [r[:3] for r in rows] == [r[:3] for r in first_rows] and [u[:3] for u in unit] == [u[:3] for u in first_unit]
