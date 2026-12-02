"""`verify status`: the records against the current tree (06 §17, §21.7)."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from jsonui_test_cli.contract_declarations import UnreachedOp, parse_declarations
from jsonui_test_cli.verify import record, run, runners, status
from tests._verify_project import SPEC, FakeWebRunner, coverage_b, isolate, make_project, raw_results

VM = "src/viewmodels/RegisterViewModel.ts"


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = make_project(tmp_path / "app")
    monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
        root, results=lambda job: raw_results(root, statuses={}), exit_code=0, coverage=coverage_b(root)))
    summary = run.run_verify(root, screens=["register"], platforms=["web"], coverage=True, timeout=None,
                             lock_wait=1, keep_temp=False, progress=None)
    assert summary.exit == 0
    return root


def _status(app, capsys):
    st = status.read_status(app, screens=["register"], platforms=["web"])
    lines = status.format_text(st)
    capsys.readouterr()
    return st, lines


def _run_doc(app) -> tuple[Path, dict]:
    store = record.locate_store(app)
    path = store.dir / "register.web.run.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


def _put_mutation(app, rows=None, units=None):
    """The mutation record of §21.7 1: rows / units map index -> detected (default "yes")."""
    path, run_doc = _run_doc(app)
    m1 = record.mutant_id(VM, "method", "onSubmit", "guard_off", "if (this.submitting) return;", 0)
    m2 = record.mutant_id(VM, "method", "onSubmit", "cond_negate", "if (this.submitting) return;", 0)
    rows = rows or {}
    units = units or {}

    def det(value):
        return {"detected": value, "killer": m1 if value == "yes" else None, "mutantsTried": 2}

    row_docs = [{**k, **det(rows.get(i, "yes"))} for i, k in enumerate(run_doc["expected"])]
    unit_docs = [{"target": u["target"], "case": u["case"], **det(units.get(i, "yes"))}
                 for i, u in enumerate(run_doc["unit"])]
    killed_by = [{"method": r["method"], "branch": r["branch"], "also": r["also"]}
                 for r in row_docs if r["detected"] == "yes"] + \
                [{"target": u["target"], "case": u["case"]} for u in unit_docs if u["detected"] == "yes"]
    mutant = {"path": VM, "line": 7, "column": 5, "endLine": 7, "endColumn": 33,
              "owner": {"kind": "method", "name": "onSubmit"}, "before": "if (this.submitting) return;",
              "after": "if (false) return;"}
    doc = {"format": record.FORMAT, "version": record.VERSION, "kind": "mutation", "screen": "register",
           "platform": "web", "tool": run_doc["tool"],
           "run": {"at": "2026-12-02T01:20:11Z", "durationMs": 1000,
                   "command": ["jsonui-test", "verify", "mutate", "register", "--platform", "web"], "exit": 1},
           "inputs": run_doc["inputs"], "complete": True,
           "mutants": [{"id": m2, **mutant, "operator": "cond_negate", "status": "survived", "killedBy": []},
                       {"id": m1, **mutant, "operator": "guard_off", "status": "killed", "killedBy": killed_by}],
           "rows": row_docs, "unit": unit_docs}
    assert record.validate_record(doc, strict=True) is None
    record.write_record(path.parent, doc)


def _clean_run(app):
    path, doc = _run_doc(app)
    doc["unexecuted"]["branches"] = []
    for e in doc["extents"]:
        e["armsUnexecuted"] = 0
    record.write_record(path.parent, doc)


def test_1_no_mutation_record(app, capsys):
    st, lines = _status(app, capsys)
    assert st.exit == 1
    assert lines[0] == f"verify status: store {st.store}"
    assert re.fullmatch(r"\[web\] register: run \S+ hash [0-9a-f]{7} fresh; mutation none", lines[1])
    assert lines[2:] == [
        "[web] register: rows verified 0, ineffective 0, unmeasured 5, broken 0, excluded 2; unit verified 0, "
        "ineffective 0, unmeasured 2, broken 0; unspecified 4",
        "[web] register:   unmeasured onSubmit branch 1 (no mutation record)",
        "[web] register:   unmeasured onSubmit branch 3 (no mutation record)",
        "[web] register:   unmeasured onSubmit branch 4 (no mutation record)",
        "[web] register:   unmeasured onSubmit branch 5 (no mutation record)",
        "[web] register:   unmeasured onSubmit branch 5 also 422 (no mutation record)",
        "[web] register:   unmeasured unit PasswordStrength empty_is_none (no mutation record)",
        "[web] register:   unmeasured unit PasswordStrength letters_only_is_weak (no mutation record)",
        "[web] register:   unspecified src/viewmodels/RegisterViewModel.ts:7 if-then in onSubmit",
        "[web] register:   unspecified src/viewmodels/RegisterViewModel.ts:17 if-then in onSubmit",
        "[web] register:   unspecified src/viewmodels/RegisterViewModel.ts:29 ternary-then in onEmailChanged",
        "[web] register:   unspecified src/viewmodels/RegisterViewModel.ts:29 ternary-else in onEmailChanged",
        "[web] exit 1 (not_verified)",
        "verify status: exit 1"]


def test_2_ineffective(app, capsys):
    _put_mutation(app, rows={1: "no"})
    st, lines = _status(app, capsys)
    assert st.exit == 1
    assert lines[2].startswith("[web] register: rows verified 4, ineffective 1, unmeasured 0, broken 0, excluded 2; "
                               "unit verified 2, ")
    assert "[web] register:   ineffective onSubmit branch 3" in lines


def test_3_all_verified(app, capsys):
    _clean_run(app)
    _put_mutation(app)
    st, lines = _status(app, capsys)
    assert st.exit == 0
    assert lines[2].endswith("unspecified 0")
    assert all(i["state"] == "verified" for i in st.platforms[0].screens[0].items)


def test_4_stale(app, capsys):
    _clean_run(app)
    _put_mutation(app)
    vm = app / VM
    vm.write_text(vm.read_text() + "\n", encoding="utf-8")
    st, lines = _status(app, capsys)
    assert st.exit == 3
    assert re.fullmatch(r"\[web\] register: run \S+ hash [0-9a-f]{7} stale \(1 changed: "
                        r"src/viewmodels/RegisterViewModel\.ts\); mutation \S+ stale", lines[1])
    assert lines[2].endswith("unspecified unmeasured")
    assert "[web] register:   unmeasured onSubmit branch 1 (run record is stale)" in lines


def test_5_test_removed_from_the_generated_file(app, capsys):
    _clean_run(app)
    _put_mutation(app)
    gen = app / "tests/unit/generated/register.branches.test.ts"
    text = gen.read_text()
    start = text.index('  it("branch 4: ')
    end = text.index('\n  it("', start + 1)
    gen.write_text(text[:start] + text[end + 1:], encoding="utf-8")
    st, lines = _status(app, capsys)
    assert st.exit == 1
    assert "[web] register:   broken onSubmit branch 4 (no test in the generated file)" in lines


def test_6_unreadable(app, capsys):
    path, _doc = _run_doc(app)
    path.write_text("{", encoding="utf-8")
    st, lines = _status(app, capsys)
    assert st.exit == 3
    assert lines[1] == "[web] register: run unreadable (not-json); mutation none"
    assert "[web] register:   unmeasured onSubmit branch 1 (run record is unreadable (not-json))" in lines
    run_json = status.to_json(st)["platforms"][0]["screens"][0]["run"]
    assert run_json["present"] is False and run_json["invalid"] == "not-json"


def test_7_orphans(app, capsys):
    path, _doc = _run_doc(app)
    (path.parent / "old_screen.web.run.json").write_text("{}", encoding="utf-8")
    st, lines = _status(app, capsys)
    assert lines[-2] == "verify status: 1 record file(s) belong to no current screen (not deleted)"
    assert st.orphans == ["old_screen.web.run.json"]
    assert (path.parent / "old_screen.web.run.json").exists()


def test_8_not_applicable_and_unknown_are_unmeasured(app, capsys):
    _clean_run(app)
    _put_mutation(app, rows={0: "not_applicable", 2: "unknown"})
    st, lines = _status(app, capsys)
    assert st.exit == 3
    assert lines[2].startswith("[web] register: rows verified 3, ineffective 0, unmeasured 2, broken 0, excluded 2")
    assert "[web] register:   unmeasured onSubmit branch 1 (no applicable mutation)" in lines
    assert "[web] register:   unmeasured onSubmit branch 4 (mutation not run)" in lines


def test_9_skipped_is_unmeasured(app, capsys):
    _clean_run(app)
    _put_mutation(app)
    path, doc = _run_doc(app)
    doc["tests"][0]["status"] = "skipped"
    record.write_record(path.parent, doc)
    st, lines = _status(app, capsys)
    assert st.exit == 3
    assert "[web] register:   unmeasured onSubmit branch 1 (skipped)" in lines


def test_11_unit_not_applicable(app, capsys):
    _clean_run(app)
    _put_mutation(app, units={0: "not_applicable"})
    st, lines = _status(app, capsys)
    assert st.exit == 3
    assert "unit verified 1, ineffective 0, unmeasured 1, broken 0" in lines[2]
    assert "[web] register:   unmeasured unit PasswordStrength empty_is_none (no applicable mutation)" in lines


def test_json(app, capsys):
    _put_mutation(app, rows={3: "no"})
    st, _lines = _status(app, capsys)
    js = status.to_json(st)
    assert js["format"] == "jsonui-verify-status" and js["version"] == 1 and js["error"] is None
    s = js["platforms"][0]["screens"][0]
    assert s["mutation"] == {"present": True, "invalid": None, "at": "2026-12-02T01:20:11Z", "fresh": True,
                             "complete": True, "changed": []}
    assert len(s["run"]["hash"]) == 64
    assert s["rows"] == {"verified": 4, "ineffective": 1, "unmeasured": 0, "broken": 0, "excluded": 2, "byUnit": 0}
    assert s["items"][3]["checks"] == {"spec": True, "test": True, "detected": False, "latest": True}
    assert s["items"][-1]["kind"] == "unit"


def test_cannot_start_without_config(tmp_path, monkeypatch, capsys):
    isolate(monkeypatch, tmp_path / "base")
    st = status.read_status(tmp_path, screens=[], platforms=["web"])
    assert st.exit == 2 and status.format_text(st) == ["verify status: exit 2"]
    assert capsys.readouterr().err.strip() == f"verify status: cannot start — no jui.config.json in {tmp_path}"


# --- 10: excluded_count ---


def test_10_excluded_count():
    spec = copy.deepcopy(SPEC)
    decl = parse_declarations(spec)
    assert status.excluded_count(spec, decl, "web", ["web"]) == (2, 0)
    spec["branchContracts"]["methods"]["onSubmit"]["branches"].append(
        {"when": {"data.email": "x"}, "then": {"api": "none"}, "platforms": ["ios"]})
    decl = parse_declarations(spec)
    assert status.excluded_count(spec, decl, "web", ["web"]) == (3, 0)
    assert status.excluded_count(spec, decl, "web", ["web", "ios"]) == (2, 0)
    spec["metadata"]["platforms"] = ["web"]
    decl = parse_declarations(spec)
    assert status.excluded_count(spec, decl, "web", ["web", "ios"]) == (3, 0)
    decl.unreached_ops.append(UnreachedOp("deleteUser", "この画面からは呼ばない", None))
    assert status.excluded_count(spec, decl, "web", ["web", "ios"]) == (4, 0)
    decl.unreached_ops.append(UnreachedOp("deleteUser", "x", ("android",)))
    assert status.excluded_count(spec, decl, "web", ["web", "ios"]) == (4, 0)
    spec2 = copy.deepcopy(SPEC)
    spec2["branchContracts"]["methods"]["onSubmit"]["excludedOutcomes"]["api.createUser"]["500"]["by"] = "unit"
    assert status.excluded_count(spec2, parse_declarations(spec2), "web", ["web"]) == (1, 1)


def test_no_record(tmp_path, monkeypatch, capsys):
    isolate(monkeypatch, tmp_path / "base")
    root = make_project(tmp_path / "app")
    st, lines = _status(root, capsys)
    assert st.exit == 3
    assert lines[1] == "[web] register: run none; mutation none"
    assert "[web] register:   unmeasured onSubmit branch 1 (no run record)" in lines
    assert lines[2].endswith("unspecified unmeasured")


def test_an_unreadable_generated_file_is_unmeasured(app, capsys):
    gen = app / "tests/unit/generated/register.branches.test.ts"
    gen.write_bytes(b"\xff\xfe not utf-8")
    st, lines = _status(app, capsys)
    assert "[web] register:   unmeasured onSubmit branch 1 (generated test file is unreadable)" in lines
    item = st.platforms[0].screens[0].items[0]
    assert item["checks"]["test"] is None and item["state"] == "unmeasured"


def test_unit_cases_for_other_platforms_only_are_excluded():
    spec = copy.deepcopy(SPEC)
    spec["unitContracts"][0]["cases"].append({"name": "ios_only", "platforms": ["ios"]})
    assert status.excluded_count(spec, parse_declarations(spec), "web", ["web"]) == (3, 0)
    assert status.excluded_count(spec, parse_declarations(spec), "web", ["web", "ios"]) == (2, 0)


def test_a_generated_file_behind_a_closed_folder_is_unreadable(app, capsys):
    """§17.1 step 4: a permission error on the parent folder is "unreadable", not a crash."""
    import stat
    folder = app / "tests/unit/generated"
    mode = folder.stat().st_mode
    folder.chmod(0)
    try:
        st, lines = _status(app, capsys)
    finally:
        folder.chmod(stat.S_IMODE(mode))
    assert "[web] register:   unmeasured onSubmit branch 1 (generated test file is unreadable)" in lines
