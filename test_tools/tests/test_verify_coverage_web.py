"""vitest's coverage into files, arms and extents (06 §8.1, §12.2, §21.3)."""
from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from jsonui_test_cli.verify import record
from jsonui_test_cli.verify.coverage import CoverageContext, read_web
from jsonui_test_cli.verify.unexecuted import ExtentInputs, collect_extents, finish, web_arms
from tests._verify_project import SPEC, write

FIXTURES = Path(__file__).parent / "fixtures" / "verify" / "web"
VM = "web/src/viewmodels/RegisterViewModel.ts"


def _setup(tmp_path, *, change=None, sources=None):
    root = tmp_path / "repo"
    web = root / "web"
    (web / "src/viewmodels").mkdir(parents=True)
    shutil.copy(FIXTURES / "RegisterViewModel.ts", web / "src/viewmodels/RegisterViewModel.ts")
    shutil.copy(FIXTURES / "ElseIf.ts", web / "src/ElseIf.ts")
    for rel, text in (sources or {}).items():
        write(web / rel, text)
    doc = json.loads((FIXTURES / "coverage-final.json").read_text().replace("<ROOT>", str(web)))
    if change:
        change(doc, web)
    out = tmp_path / "out"
    write(out / "coverage" / "coverage-final.json", doc)
    ctx = CoverageContext(record.canonical_path(root), ((web / "src").resolve(),),
                          [web / "src/viewmodels/RegisterViewModel.ts"], True)
    return root, web, out, ctx


def _extents(root, web, cov, *, screen="register", spec=None, app_targets=(), unit_targets=None):
    spec = spec or SPEC
    notes: list[str] = []
    ctx = ExtentInputs(
        screen=screen, platform="web", language="ts", repo_root=record.canonical_path(root),
        spec=spec if screen != "_app" else None,
        viewmodel_files=[web / "src/viewmodels/RegisterViewModel.ts"] if screen != "_app" else [],
        implementation_files=[fc.abs_path for fc in cov.files.values() if fc.executed_lines > 0],
        coverage_files=[fc.abs_path for fc in cov.files.values()], source_roots=((web / "src").resolve(),),
        unit_targets=list(unit_targets if unit_targets is not None else ["PasswordStrength"]),
        app_targets=list(app_targets), method_extents={})
    extents, sources = collect_extents(ctx, notes)
    by_rel = {fc.path: fc for fc in cov.files.values()}
    arms = []
    for rel in sorted({e.path for e in extents}):
        if rel in by_rel:
            arms += web_arms(rel, sources[rel], by_rel[rel].raw)
    rows, branches, more = finish(arms, extents, sources, "ts")
    return rows, branches, notes + more


def _owner(rows):
    return {(r["path"], r["owner"]["kind"], r["owner"]["name"]): (r["startLine"], r["endLine"], r["contracted"],
                                                                 r["armsTotal"], r["armsUnexecuted"]) for r in rows}


def test_read_web(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    cov = read_web(out, ctx)
    assert cov.measured and cov.reason is None
    fc = cov.files[os.path.realpath(web / "src/viewmodels/RegisterViewModel.ts")]
    assert (fc.path, fc.executed_lines) == (VM, 11)


def test_no_or_broken_report(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    (out / "coverage" / "coverage-final.json").write_text("{", encoding="utf-8")
    assert read_web(out, ctx).reason == "coverage-final.json is not valid JSON"
    shutil.rmtree(out / "coverage")
    got = read_web(out, ctx)
    assert (got.measured, got.reason, got.files) == (False, "vitest wrote no coverage-final.json", {})


def test_files_outside_the_source_roots_are_left_out(tmp_path):
    def outside(doc, web):
        doc[str(web.parent / "elsewhere.ts")] = doc[str(web / "src/ElseIf.ts")]
    root, web, out, ctx = _setup(tmp_path, change=outside)
    write(web.parent / "elsewhere.ts", "x\n")
    assert all(fc.path.startswith("web/src/") for fc in read_web(out, ctx).files.values())


def test_the_21_3_record(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    cov = read_web(out, ctx)
    rows, branches, notes = _extents(root, web, cov)
    got = _owner(rows)
    assert got[(VM, "method", "onSubmit")] == (6, 26, True, 8, 2)
    assert got[(VM, "method", "onEmailChanged")] == (28, 30, False, 2, 2)
    vm_branches = [b for b in branches if b["path"] == VM]
    assert [(b["start"]["line"], b["kind"], f'{b["start"]["line"]}:{b["start"]["column"]}',
             f'{b["end"]["line"]}:{b["end"]["column"]}', b["owner"]["name"], b["tags"],
             b["suppressed"]["rule"] if b["suppressed"] else None) for b in vm_branches] == [
        (7, "if-then", "7:5", "7:33", "onSubmit", ["early-exit"], None),
        (17, "if-then", "17:7", "17:53", "onSubmit", ["defensive"], None),
        (20, "if-else", "20:14", "22:8", "onSubmit", ["logging"], "logging"),
        (29, "ternary-then", "29:64", "29:74", "onEmailChanged", [], None),
        (29, "ternary-else", "29:77", "29:79", "onEmailChanged", [], None)]
    assert vm_branches[0]["excerpt"] == "if (this.submitting) return;"
    assert vm_branches[0]["id"] == "7e300142d79f1412d02c8c8fdda964cc4a624088"
    assert vm_branches[1]["id"] == "8a8e9aa31c292732ae987f45ab7e9e55b7b5bcad"


def _shift(doc, web, n, after_line=0):
    for value in doc.values():
        for group in ("statementMap", "fnMap", "branchMap"):
            for item in value[group].values():
                for loc in (item, item.get("loc"), item.get("decl"), *(item.get("locations") or [])):
                    for end in ("start", "end"):
                        p = (loc or {}).get(end) or {}
                        if isinstance(p.get("line"), int) and p["line"] > after_line:
                            p["line"] += n


def test_ids_survive_lines_added_above(tmp_path):
    root, web, out, ctx = _setup(tmp_path, change=lambda doc, web: _shift(doc, web, 3))
    vm = web / "src/viewmodels/RegisterViewModel.ts"
    vm.write_text("\n\n\n" + vm.read_text(), encoding="utf-8")
    rows, branches, _ = _extents(root, web, read_web(out, ctx))
    vm_branches = [b for b in branches if b["path"] == VM]
    assert [b["start"]["line"] for b in vm_branches] == [10, 20, 23, 32, 32]
    assert vm_branches[0]["id"] == "7e300142d79f1412d02c8c8fdda964cc4a624088"


def test_marker_above_line_17(tmp_path):
    root, web, out, ctx = _setup(tmp_path, change=lambda doc, web: _shift(doc, web, 1, after_line=16))
    vm = web / "src/viewmodels/RegisterViewModel.ts"
    vm.write_text(vm.read_text().replace(
        "      if (!(error instanceof ApiError)) throw error;",
        "      // jsonui-verify: ignore ApiError 以外は上位で処理する\n      if (!(error instanceof ApiError)) throw error;"),
        encoding="utf-8")
    rows, branches, _ = _extents(root, web, read_web(out, ctx))
    assert [b for b in branches if b["start"]["line"] == 18][0]["suppressed"] == {
        "rule": "marker", "reason": "ApiError 以外は上位で処理する"}
    assert _owner(rows)[(VM, "method", "onSubmit")][3:] == (6, 1)


def test_else_if(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    spec = copy.deepcopy(SPEC)
    spec["unitContracts"] = [{"target": "ElseIf", "cases": [{"name": "x"}]}]
    rows, branches, _ = _extents(root, web, read_web(out, ctx), spec=spec, unit_targets=["ElseIf"])
    assert _owner(rows)[("web/src/ElseIf.ts", "helper", "ElseIf")] == (1, 14, True, 3, 2)
    got = [(b["kind"], f'{b["start"]["line"]}:{b["start"]["column"]}', f'{b["end"]["line"]}:{b["end"]["column"]}')
           for b in branches if b["path"] == "web/src/ElseIf.ts"]
    assert got == [("if-then", "5:12", "9:6"), ("if-else", "7:12", "9:6")]


def test_else_if_contain_end(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    source = (web / "src/ElseIf.ts").read_text()
    value = json.loads((out / "coverage/coverage-final.json").read_text())[str(web / "src/ElseIf.ts")]
    arms = web_arms("web/src/ElseIf.ts", source, value)
    assert [a.kind for a in arms] == ["if-then", "if-then", "if-else"]
    from jsonui_test_cli.verify.source_scan import to_record
    assert to_record(source, arms[1].contain_end) == (7, 7)


def _add_classes(doc, web):
    for rel, branch in (("src/lib/Formatter.ts", None), ("src/lib/ApiClient.ts", True)):
        value = {"path": str(web / rel), "statementMap": {"0": {"start": {"line": 3, "column": 4},
                                                               "end": {"line": 3, "column": 20}}},
                 "fnMap": {"0": {"name": "f", "decl": {"start": {"line": 2, "column": 2}, "end": {"line": 2, "column": 6}},
                                 "loc": {"start": {"line": 2, "column": 2}, "end": {"line": 4, "column": 3}}, "line": 2}},
                 "branchMap": {}, "s": {"0": 1}, "f": {"0": 1}, "b": {}}
        if branch:
            value["branchMap"]["0"] = {"loc": {"start": {"line": 3, "column": 11}, "end": {"line": 3, "column": 24}},
                                       "type": "cond-expr", "line": 3, "locations": [
                                           {"start": {"line": 3, "column": 19}, "end": {"line": 3, "column": 20}},
                                           {"start": {"line": 3, "column": 23}, "end": {"line": 3, "column": 24}}]}
            value["b"]["0"] = [1, 0]
        doc[str(web / rel)] = value


CLASSES = {"src/lib/Formatter.ts": "export class Formatter {\n  trim(s: string): string {\n    return s.trim();\n  }\n}\n",
           "src/lib/ApiClient.ts": "export class ApiClient {\n  send(retry: boolean): number {\n    return retry ? 2 : 1;\n"
                                   "  }\n}\n"}


def test_classes_no_spec_names_and_the_app_target(tmp_path):
    root, web, out, ctx = _setup(tmp_path, change=_add_classes, sources=CLASSES)
    cov = read_web(out, ctx)
    rows, branches, notes = _extents(root, web, cov, app_targets=["ApiClient"])
    got = _owner(rows)
    assert got[("web/src/lib/Formatter.ts", "helper", "Formatter")] == (1, 5, False, 0, 0)
    assert not any(p == "web/src/lib/ApiClient.ts" for p, _k, _n in got)
    assert not any(b["path"] == "web/src/lib/ApiClient.ts" for b in branches)
    paths = [r["path"] for r in rows]
    assert paths.index("web/src/lib/Formatter.ts") < paths.index(VM)   # path byte order
    rows, branches, _ = _extents(root, web, cov, screen="_app", app_targets=["ApiClient"], unit_targets=["ApiClient"])
    assert _owner(rows)[("web/src/lib/ApiClient.ts", "helper", "ApiClient")] == (1, 5, True, 2, 1)
    assert [(b["start"]["line"], b["kind"]) for b in branches if b["path"] == "web/src/lib/ApiClient.ts"] == [
        (3, "ternary-else")]


def test_null_end_column_is_the_end_of_the_line(tmp_path):
    """vitest's v8 provider writes the end column as null when the source map has no place after
    the statement (trial W1 (e)); the range then runs to the end of that line."""
    def nulls(doc, web):
        for value in doc.values():
            for bm in value["branchMap"].values():
                for loc in (bm["loc"], *bm["locations"]):
                    if loc.get("end"):
                        loc["end"]["column"] = None
    root, web, out, ctx = _setup(tmp_path, change=nulls)
    source = (web / "src/viewmodels/RegisterViewModel.ts").read_text()
    value = json.loads((out / "coverage/coverage-final.json").read_text())[str(web / "src/viewmodels/RegisterViewModel.ts")]
    arms = web_arms(VM, source, value)
    first = arms[0]
    assert source[first.start:first.end] == "if (this.submitting) return;"


def test_viewmodel_without_executed_lines_is_unmeasured(tmp_path):
    from jsonui_test_cli.verify.coverage import check_viewmodel

    def zero(doc, web):
        doc[str(web / "src/viewmodels/RegisterViewModel.ts")]["s"] = {k: 0 for k in
                                                                      doc[str(web / "src/viewmodels/RegisterViewModel.ts")]["s"]}
    root, web, out, ctx = _setup(tmp_path, change=zero)
    got = check_viewmodel(read_web(out, ctx), ctx)
    assert (got.measured, got.reason) == (False, f"the ViewModel file {VM} has no executed statement in the "
                                                 "coverage report")


@pytest.mark.parametrize("kind,arm_kind", [("switch", None), ("default-arg", "logical-rhs"), ("binary-expr", "logical-rhs")])
def test_other_branch_types(kind, arm_kind):
    source = "function f(a = 1, b) {\n  switch (b) {\n    case 1: return a || 2;\n    default: return 0;\n  }\n}\n"
    if kind == "switch":
        locs = [{"start": {"line": 3, "column": 4}, "end": {"line": 3, "column": 26}},
                {"start": {"line": 4, "column": 4}, "end": {"line": 4, "column": 22}}]
    elif kind == "default-arg":
        locs = [{"start": {"line": 1, "column": 15}, "end": {"line": 1, "column": 16}}]
    else:
        locs = [{"start": {"line": 3, "column": 19}, "end": {"line": 3, "column": 20}},
                {"start": {"line": 3, "column": 24}, "end": {"line": 3, "column": 25}}]
    value = {"branchMap": {"0": {"type": kind, "loc": locs[0], "locations": locs}}, "b": {"0": [0] * len(locs)},
             "statementMap": {}, "s": {}, "fnMap": {"0": {"name": "(anonymous_0)", "loc": locs[0]}}, "f": {"0": 0}}
    arms = web_arms("a.ts", source, value)
    kinds = [a.kind for a in arms if a.origin != "fn"]
    if kind == "switch":
        assert kinds == ["switch-case", "switch-default"]
    else:
        assert kinds == [arm_kind] and arms[0].origin == kind
    assert [a.kind for a in arms if a.origin == "fn"] == ["closure"]


def test_a_typescript_constructor_is_no_member_range(tmp_path):
    root, web, out, ctx = _setup(tmp_path)
    vm = web / "src/viewmodels/RegisterViewModel.ts"
    vm.write_text(vm.read_text().replace("  submitting = false;\n",
                                         "  submitting = false;\n  constructor(a: number) {\n    super(a);\n  }\n"),
                  encoding="utf-8")
    rows, _branches, _notes = _extents(root, web, read_web(out, ctx))
    assert not any(r["owner"]["name"] == "constructor" for r in rows)
    assert (VM, "method", "onSubmit") in _owner(rows)


def test_a_spec_named_class_without_executed_lines_gets_no_extent(tmp_path):
    """§11.5: extents only inside this run's implementation files."""
    root, web, out, ctx = _setup(tmp_path, sources={
        "src/repositories/UserRepository.ts": "export class UserRepository {\n  createUser(): void {}\n}\n"})
    cov = read_web(out, ctx)
    rows, _b, _n = _extents(root, web, cov)
    assert not any(r["owner"]["name"] == "UserRepository" for r in rows)


def test_a_contract_key_without_a_range_is_noted_on_web(tmp_path):
    """§11.4: a contracted method with no range is not in extents, and web names it in notes."""
    import copy
    root, web, out, ctx = _setup(tmp_path)
    cov = read_web(out, ctx)
    spec = copy.deepcopy(SPEC)
    spec["branchContracts"]["methods"]["onMissing"] = {"branches": [{"when": {}, "then": {}}]}
    rows, _b, notes = _extents(root, web, cov, spec=spec)
    assert "no source extent for onMissing on web" in notes
    assert not any(r["owner"]["name"] == "onMissing" for r in rows)


def test_keeps_leaves_out_every_skipped_folder(tmp_path):
    """§8 / §9.3: files under node_modules, build, .gradle, .kotlin, DerivedData, .build, Pods, dist, .next
    and any dot-folder are not kept; ios/Pods/X/A.swift included."""
    from jsonui_test_cli.verify.coverage import keeps
    from jsonui_test_cli.verify.unexecuted import SKIP_DIRS
    root = tmp_path / "repo"
    for name in [*sorted(SKIP_DIRS), ".cache"]:
        write(root / "src" / name / "x" / "a.ts", "x\n")
    write(root / "src/ok/a.ts", "x\n")
    write(root / "ios/Pods/X/A.swift", "x\n")
    write(root / "ios/App/B.swift", "x\n")
    ctx = CoverageContext(record.canonical_path(root), ((root / "src").resolve(), (root / "ios").resolve()), [], False)
    for name in [*sorted(SKIP_DIRS), ".cache"]:
        assert not keeps(root / "src" / name / "x" / "a.ts", ctx), name
    assert not keeps(root / "ios/Pods/X/A.swift", ctx)
    assert keeps(root / "src/ok/a.ts", ctx) and keeps(root / "ios/App/B.swift", ctx)
