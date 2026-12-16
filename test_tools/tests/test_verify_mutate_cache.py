"""07 §12: the unit hash and the state file."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from types import SimpleNamespace

from jsonui_test_cli import __version__
from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutant_switch import Reach
from jsonui_test_cli.verify.mutate_types import Job

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["web"]


def _world(tmp_path, sources, unit_file="tests/PasswordStrength.test.ts", unit_text="test"):
    repo = tmp_path / "repo"
    files = []
    for path, text in sources.items():
        p = repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files.append({"path": path, "role": "implementation", "sha256": hashlib.sha256(text.encode()).hexdigest()})
    u = repo / unit_file
    u.parent.mkdir(parents=True, exist_ok=True)
    u.write_text(unit_text, encoding="utf-8")
    files.append({"path": unit_file, "role": "unit-test", "sha256": hashlib.sha256(unit_text.encode()).hexdigest()})
    files.sort(key=lambda f: f["path"].encode())
    sites = [SimpleNamespace(target="PasswordStrength", sites=((str(u), None),))]
    job = Job("register", "web", SimpleNamespace(method_extents={}), F.SPEC, {"inputs": {"files": files}},
              unit_sites=sites)
    plan = M.plan_scopes(job, sources=sources)
    board = M.Board({"register": plan}, {"register": ["onSubmit"]})
    return repo, job, board


def _entries(board, *names):
    return {n for (p, d), n in board.n_of.items() for f in board.files[p].functions
            if f.decl_start == d and f.name in names}


def _hash(tmp_path, sources, reach_names=("constructor", "onSubmit", "isStrong", "updateData"), unknown=False,
          unit="method:onSubmit", **kw):
    repo, job, board = _world(tmp_path, sources, **kw)
    reach = None if unknown else Reach(set(), _entries(board, *reach_names))
    item = mt.Item(("row", "onSubmit", 1, None), "method:onSubmit", [], "onSubmit#1", True, reach)
    return mt.unit_hash(job, unit, [item], board, repo)


def test_a_body_no_test_reaches_does_not_count(tmp_path):
    src = F.fixture_sources("web")
    base = _hash(tmp_path / "a", src)
    changed = dict(src)
    changed[VM] = src[VM].replace('this.updateData({ emailError: "" });', 'this.updateData({ emailError: "x" });')
    assert _hash(tmp_path / "b", changed) == base                         # reset is not reached
    assert _hash(tmp_path / "c", changed, unknown=True) != _hash(tmp_path / "d", src, unknown=True)
    reached = dict(src)
    reached[VM] = src[VM].replace("this.updateData({ isSubmitting: false });", "this.updateData({ isSubmitting: true });")
    assert _hash(tmp_path / "e", reached) != base


def test_a_unit_test_file_counts_for_its_target_only(tmp_path):
    src = F.fixture_sources("web")
    a = _hash(tmp_path / "a", src, unit="helper:PasswordStrength")
    b = _hash(tmp_path / "b", src, unit="helper:PasswordStrength", unit_text="changed")
    assert a != b
    assert _hash(tmp_path / "c", src) == _hash(tmp_path / "d", src, unit_text="changed")


def test_the_tool_version_and_the_operator_set_version_do_not_count(tmp_path, monkeypatch):
    """07 §12.2: neither is in the key (a release that does not touch mutate carries every unit)."""
    src = F.fixture_sources("web")
    a = _hash(tmp_path / "a", src)
    monkeypatch.setattr(M, "OPERATOR_SET_VERSION", M.OPERATOR_SET_VERSION + 1)
    monkeypatch.setattr(mt, "__version__", "99.0.0")
    assert _hash(tmp_path / "b", src) == a


def test_the_verdict_version_counts(tmp_path, monkeypatch):
    """07 §12.2 item 1: VERDICT_VERSION, and the bytes of a verdict module, change every unit's hash."""
    src = F.fixture_sources("web")
    a = _hash(tmp_path / "a", src)
    monkeypatch.setattr(mt, "_VERDICT_CACHE", [])
    monkeypatch.setattr(mt, "VERDICT_VERSION", mt.VERDICT_VERSION + 1)
    assert _hash(tmp_path / "b", src) != a
    monkeypatch.setattr(mt, "_VERDICT_CACHE", [])
    monkeypatch.setattr(mt, "VERDICT_VERSION", mt.VERDICT_VERSION - 1)
    assert _hash(tmp_path / "c", src) == a


def _copy_package(tmp_path):
    import shutil
    root = mt._package_root()
    copy = tmp_path / "pkg" / "jsonui_test_cli"
    shutil.copytree(root, copy, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


def test_a_verdict_modules_bytes_count_and_an_excluded_ones_do_not(tmp_path, monkeypatch):
    copy = _copy_package(tmp_path)
    monkeypatch.setattr(mt, "_package_root", lambda: copy)
    monkeypatch.setattr(mt, "_VERDICT_CACHE", [])
    base = mt.verdict_version()
    for rel, counts in (("verify/mutant_render.py", True), ("verify/mutant_switch.py", True),
                        ("verify/engine_android.py", True), ("verify/mutator.py", False),
                        ("verify/source_scan.py", False), ("verify/record.py", False), ("__init__.py", False)):
        p = copy / rel
        old = p.read_bytes()
        p.write_bytes(old + b"\n# changed\n")
        monkeypatch.setattr(mt, "_VERDICT_CACHE", [])
        assert (mt.verdict_version() != base) is counts, rel
        p.write_bytes(old)
    monkeypatch.setattr(mt, "_VERDICT_CACHE", [])
    assert mt.verdict_version() == base


def test_an_import_inside_a_function_is_followed(tmp_path, monkeypatch):
    copy = _copy_package(tmp_path)
    (copy / "verify" / "late_helper.py").write_text("X = 1\n", encoding="utf-8")
    eng = copy / "verify" / "engine_web.py"
    eng.write_text(eng.read_text(encoding="utf-8") + "\n\ndef _late():\n    from .late_helper import X\n    return X\n",
                   encoding="utf-8")
    monkeypatch.setattr(mt, "_package_root", lambda: copy)
    assert "verify/late_helper.py" in mt.verdict_modules()


#: 07 §12.2: the verdict modules, each with why it is one. The list is fixed: a module the import walk adds or loses
#: fails this test until a line with its reason is added here (or removed), or it goes to mutate.VERDICT_EXCLUDED with
#: one. When unsure, a module stays in (a needless re-run is cheap; a missed one carries an old verdict).
#: 2.6.20: branch_tests.py left (its spec and mock reading moved to branch_spec.py), and with it the two modules only
#: it reached — branch_runtime_prose.py (the runtime's text) and mock/headers.py (the headers the generator writes
#: into the generated tests). Both are the generation's second half: mutate runs the generated files in the app,
#: whose bytes are in the unit hashes, so a change there re-runs a pair only once the app regenerates.
VERDICT_MODULES = {
    "branch_spec.py": "reading the specs and mocks, binding a screen's contracts, the rows' order and the "
                       "tests' names (imported by plan, expected, mutate, unit_contracts and contracts_coverage)",
    "contract_declarations.py": "read by the test generation the engines run",
    "contracts_baseline.py": "imported by contracts_coverage.py, whose exit codes the conclusions use",
    "contracts_coverage.py": "exit codes and coverage composition mutate's conclusions use",
    "contracts_data_axis.py": "imported by contracts_coverage.py, whose exit codes the conclusions use",
    "mock/body_file.py": "the mock server the tests run against",
    "mock/contract.py": "the mock server the tests run against",
    "mock/generate.py": "the mock server the tests run against",
    "mock/openapi.py": "the mock server the tests run against",
    "mock/scope.py": "the mock server the tests run against",
    "shared_core.py": "shared helpers of the generation the engines run",
    "swift_isolation.py": "the Swift isolation the iOS build uses",
    "unit_contracts.py": "the unit-contract tests the engines run",
    "verify/__init__.py": "the verify package",
    "verify/config.py": "the mutate configuration (timeouts, budgets, xcodebuild arguments)",
    "verify/engine_android.py": "the Android engine (7.4)",
    "verify/engine_ios.py": "the iOS engine (7.5)",
    "verify/engine_web.py": "the web engine (7.3)",
    "verify/expected.py": "the expected rows and unit cases the conclusions are about",
    "verify/mutant_render.py": "the switch's rewrites (5.7)",
    "verify/mutant_switch.py": "the switch's runtime and reach (5.7, 6)",
    "verify/mutate.py": "K, the baselines, the strategy and the conclusions (8-11)",
    "verify/mutate_types.py": "the verdict and result types (9.2)",
    "verify/native_results.py": "the native tools' result readers, failure and duration rules, error lines and the "
                                "simulator pick the engines use (7, 7.1)",
    "verify/plan.py": "the pairs, the app rules, the tree lock and which raw result is a unit case (mutate's 2-4)",
    "verify/proc.py": "starting the test processes (7)",
    "verify/workdir.py": "the temporary copy the tests run in (7.2)",
}

#: mutate.VERDICT_EXCLUDED, fixed the same way.
VERDICT_EXCLUDED = {"__init__.py", "verify/mutator.py", "verify/source_scan.py", "verify/record.py"}


def test_the_verdict_module_list_is_fixed():
    got = mt.verdict_modules()
    added = sorted(set(got) - set(VERDICT_MODULES))
    lost = sorted(set(VERDICT_MODULES) - set(got))
    assert not added and not lost, (
        f"the verdict modules changed (07 §12.2): added {added}, lost {lost}. Add or remove a line with its reason in "
        "VERDICT_MODULES, or exclude it in mutate.VERDICT_EXCLUDED with a reason")
    assert got == sorted(got, key=lambda m: m.encode("utf-8"))
    assert all(isinstance(why, str) and why.strip() for why in VERDICT_MODULES.values())


#: 07 §12.2: verify run's own code, which mutate's verdict modules do not import (not even inside a function): the
#: coverage reading and the unexecuted branches go through run_coverage.py, which only run.py imports, what mutate
#: shares with verify run is in plan.py, and the native tools' readers mutate uses are in native_results.py, so
#: runners.py (the argv builders, the Runner classes, the kept DerivedData, the standard-error block) is verify run's
#: alone. These are in neither list: unreached, not excluded.
NOT_REACHED = {"verify/run.py", "verify/coverage.py", "verify/unexecuted.py", "verify/run_coverage.py",
               "verify/inputs.py", "verify/runners.py"}


def test_verify_runs_own_code_is_not_reached():
    got = set(mt.verdict_modules())
    assert not NOT_REACHED & got, f"a verdict module imports verify run's own code: {sorted(NOT_REACHED & got)}"
    assert not NOT_REACHED & set(mt.VERDICT_EXCLUDED)
    root = mt._package_root()
    assert all((root / m).is_file() for m in NOT_REACHED)   # no stale name hiding a rename


#: 2.6.20: the generated runtime's text is not a verdict module. What verify needs from the branch-test generation
#: (reading the specs and mocks, binding, the rows' order and the tests' names) is in branch_spec.py, and
#: branch_tests.py imports it back; a verdict module that imports branch_tests.py again brings the runtime text
#: (branch_runtime_prose.py) into verdict_version(), so a change to the runtime would re-run every mutate.
GENERATION_ONLY = {"branch_tests.py", "branch_runtime_prose.py"}


def test_the_runtime_text_is_not_a_verdict_module():
    got = set(mt.verdict_modules())
    assert not GENERATION_ONLY & got, (
        f"a verdict module imports the branch-test generation again: {sorted(GENERATION_ONLY & got)}. Import what "
        "it needs from branch_spec.py")
    assert not GENERATION_ONLY & set(mt.VERDICT_EXCLUDED)
    root = mt._package_root()
    assert all((root / m).is_file() for m in GENERATION_ONLY)
    assert "branch_spec.py" in got


def test_no_verdict_module_imports_branch_tests():
    """07 §12.2 (2.6.20): the verdict modules, branch_spec.py and verify/source_scan.py (excluded, but walked through)
    import what they need from branch_spec.py, never branch_tests.py — inside a function too."""
    root = mt._package_root()
    for rel in sorted(set(mt.verdict_modules()) | {"branch_spec.py", "verify/source_scan.py"}):
        imported = mt._imports_of(root / rel, root)
        assert "branch_tests.py" not in imported, f"{rel} imports branch_tests; import from branch_spec instead"
        assert "branch_runtime_prose.py" not in imported, f"{rel} imports branch_runtime_prose"


def test_no_verdict_module_imports_runners():
    """07 §12.2: an engine, plan.py or any module they reach takes what it shares with verify run from
    native_results.py; runners.py imports those names back, never the other way."""
    root = mt._package_root()
    importers = [m for m in mt.verdict_modules() if "verify/runners.py" in mt._imports_of(root / m, root)]
    assert not importers, f"a verdict module imports verify/runners.py: {importers}"
    assert "verify/native_results.py" in mt._imports_of(root / "verify" / "runners.py", root)


def test_runners_never_imports_the_coverage_code():
    root = mt._package_root()
    for m in ("runners.py", "native_results.py"):
        assert not {"verify/coverage.py", "verify/unexecuted.py", "verify/run_coverage.py", "verify/runners.py"} & \
            mt._imports_of(root / "verify" / m, root), m
    assert not {"verify/run.py", "verify/coverage.py", "verify/unexecuted.py", "verify/run_coverage.py"} & \
        mt._imports_of(root / "verify" / "plan.py", root)


def test_the_excluded_list_is_fixed():
    assert set(mt.VERDICT_EXCLUDED) == VERDICT_EXCLUDED, "add or remove the exclusion here with mutate's reason"
    assert all(isinstance(why, str) and why.strip() for why in mt.VERDICT_EXCLUDED.values())
    # each exclusion is still reached by the walk (no stale exclusion hiding a renamed module)
    root = mt._package_root()
    seen, stack = set(), list(mt.VERDICT_ROOTS)
    while stack:
        rel = stack.pop()
        if rel not in seen:
            seen.add(rel)
            stack.extend(mt._imports_of(root / rel, root) - seen)
    assert VERDICT_EXCLUDED <= seen


def test_the_state_file(tmp_path):
    path = mt.state_path(tmp_path / "store", "register", "web")
    doc = {"format": mt.STATE_FORMAT, "version": 2, "tool": __version__, "operatorSetVersion": 1,
           "verdictVersion": mt.verdict_version(), "inputsHash": "x",
           "tests": [{"key": ["row", "m", 1, None], "tried": {"a": {"k": "alive", "key": "k1"}},
                      "settled": {"b": {"k": "killed", "key": "k2"}}, "killer": {"id": "b", "key": "k2"}}]}
    mt._write_state(path, doc)
    assert mt.read_state(path) == {**doc, "partial": False}           # version 2 reads as partial: false
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    path.write_text("{broken", encoding="utf-8")
    assert mt.read_state(path) is None
    # tool and operatorSetVersion are not read (07 §12.3)
    path.write_text(json.dumps({**doc, "tool": "0.0.0", "operatorSetVersion": 99}), encoding="utf-8")
    assert mt.read_state(path) is not None
    path.write_text(json.dumps({**doc, "verdictVersion": "0" * 64}), encoding="utf-8")
    assert mt.read_state(path) is None
    # version 1 (no content keys) is not carried
    path.write_text(json.dumps({**doc, "version": 1}), encoding="utf-8")
    assert mt.read_state(path) is None
    old = {**doc, "tests": [{"key": ["row", "m", 1, None], "tried": {"a": "alive"}, "settled": {}, "killer": "a"}]}
    path.write_text(json.dumps(old), encoding="utf-8")
    assert mt.read_state(path) is None

# --- 07 §12.2 rule 1: the per-mutant content key ---

def _site(**kw):
    base = dict(path="src/a.ts", start=4, end=9, operator="cond_negate", before="a > b", after="!(a > b)",
                shape="cond", cond=(4, 9), alt="!(a > b)")
    base.update(kw)
    return M.Site(**base)


def test_the_mutant_key():
    src = "if (a > b) x();\n"
    k = mt.mutant_key(_site(), src)
    assert k == hashlib.sha256(json.dumps(["src/a.ts", "cond_negate", "a > b", "!(a > b)", "!(a > b)", "2", "a > b",
                                           4, 9], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    for change in ({"after": "!(a>b)"}, {"alt": "a <= b"}, {"shape": "token"}, {"cond": (3, 9)}, {"start": 5},
                   {"end": 8}, {"operator": "rel_swap"}, {"before": "a>b"}, {"path": "src/b.ts"}):
        assert mt.mutant_key(_site(**change), src) != k, change
    # positions are UTF-16 code units
    wide = "😀if (a > b) x();\n"
    assert json.dumps(mt.mutant_key(_site(start=6, end=11, cond=(6, 11)), wide)) != json.dumps(k)
    e = M.Site("src/a.ts", 0, 3, "field_drop", "k", "", shape="elem_ts", elem_short=True)
    assert mt.mutant_key(e, src) != mt.mutant_key(M.Site("src/a.ts", 0, 3, "field_drop", "k", "", shape="elem_ts"),
                                                  src)


def _second(tmp_path, first, **kw):
    from tests import test_verify_mutate_flow as FL
    w2 = FL._world(tmp_path / "second", **kw)
    w2.store.dir = first.store.dir
    w2.runner.store = w2.store
    doc, state = FL._go(w2)
    return w2, doc, state


def test_a_mutant_whose_content_changed_is_run_again_and_the_rest_carried(tmp_path):
    from tests import test_verify_mutate_flow as FL
    w = FL._world(tmp_path)
    FL._go(w)
    w2, doc, state = _second(tmp_path, w, afters={4: "a4-changed"})
    assert w2.pair.report.carried_units == ["method:onSubmit"]
    calls = w2.engine.calls
    assert (4, ("r2a",), False) in calls                                  # m4's content changed: tried again
    assert not any(c[0] in (1, 2, 3, 5) for c in calls)                    # the others carried
    # r2a's killer was m4, dropped with m4's results; its carried B kill by m2 now names it (m4 was still tried)
    assert FL._rows(doc) == [(1, None, "no", None, 2), (2, None, "yes", FL._id(3), 1), (2, "429", "yes", FL._id(2), 1),
                             (3, None, "yes", FL._id(5), 1)]
    r2a = next(t for t in state["tests"] if tuple(t["key"]) == FL.R2A.key)
    got = {**r2a["tried"], **r2a["settled"]}[FL._id(4)]                     # tried again in A or B
    assert got["key"] == w2_key(w2, 4)


def w2_key(w, k):
    m = next(m for m in w.board.pairs["s"].mutants if m.id == f"{k:040d}")
    return mt.mutant_key(m.site, w.board.files[m.path].source)


def test_a_build_error_is_decided_again_even_with_the_same_key(tmp_path):
    from tests import test_verify_mutate_flow as FL
    w = FL._world(tmp_path)
    FL._go(w)
    w2, doc, state = _second(tmp_path, w, unbuilt=(5,))
    m5 = next(m for m in doc["mutants"] if m["id"] == FL._id(5))
    assert m5["status"] == "build_error" and m5["killedBy"] == []
    r3 = next(t for t in state["tests"] if tuple(t["key"]) == FL.R3.key)
    assert FL._id(5) not in r3["tried"] and (r3["killer"] or {}).get("id") != FL._id(5)


def test_the_same_inputs_with_another_tool_version_carry_everything(tmp_path, monkeypatch):
    """07 §12.2 first paragraph: inputs the same, tool.version not: no `cached` (4.5), but every unit carries."""
    from tests import test_verify_mutate_flow as FL
    w = FL._world(tmp_path)
    FL._go(w)
    monkeypatch.setattr(mt, "__version__", "99.0.0")
    w2, doc, _state = _second(tmp_path, w)
    assert w2.pair.report.carried_units == ["method:onSubmit"]
    assert [c for c in w2.engine.calls if c[0] != 0] == []                # only the two baselines ran
    assert FL._rows(doc) == [(1, None, "no", None, 2), (2, None, "yes", FL._id(3), 1), (2, "429", "yes", FL._id(4), 2),
                             (3, None, "yes", FL._id(5), 1)]


def test_a_version_1_state_is_not_carried(tmp_path):
    from tests import test_verify_mutate_flow as FL
    w = FL._world(tmp_path)
    FL._go(w)
    path = mt.state_path(w.store.dir, "s", "web")
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["version"] = 1
    path.write_text(json.dumps(doc), encoding="utf-8")
    w2, _doc, _state = _second(tmp_path, w)
    assert w2.pair.report.carried_units == []
    assert any(c[0] == 5 for c in w2.engine.calls)
