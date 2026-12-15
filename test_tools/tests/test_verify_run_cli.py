"""`verify run` through its platform-neutral flow (06 §2, §4, §14, §21.6).

The web runner is replaced by a stand-in (tests/_verify_project.py) that
starts no process; git is real. Records go to JSONUI_TEST_VERIFY_DIR under
tmp_path, never to the real state directory.
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from jsonui_test_cli.verify import record, run, runners
from tests._verify_project import (
    CONFIG,
    UNIT_FILE,
    isolate,
    make_project,
    regenerate,
    write,
)


@pytest.fixture
def base(tmp_path, monkeypatch):
    b = tmp_path / "base"
    isolate(monkeypatch, b)
    monkeypatch.delenv("JSONUI_TEST_VERIFY_IOS_UDID", raising=False)
    return b


@pytest.fixture
def app(tmp_path, base):
    return make_project(tmp_path / "app")


def _runner(monkeypatch, runner):
    monkeypatch.setitem(runners.RUNNERS, "web", runner)
    return runner


def _verify(app, capsys, *, screens=("register",), platforms=("web",), coverage=True, keep_temp=False):
    summary = run.run_verify(app, screens=list(screens), platforms=list(platforms) or None, coverage=coverage,
                             timeout=None, lock_wait=1, keep_temp=keep_temp, progress=print)
    for line in run.format_text(summary):
        print(line)
    out, err = capsys.readouterr()
    return summary, out.splitlines(), err.splitlines()


def _real(app, monkeypatch, *, vitest, coverage=None, exit_code=1, before=None):
    """The real WebRunner; only the process start of `node <vitest>` is replaced (06 §21.6)."""
    from jsonui_test_cli.verify import proc
    monkeypatch.setitem(runners.RUNNERS, "web", runners.WebRunner())
    monkeypatch.setattr(runners, "which", lambda name: sys.executable if name == "node" else None)
    native = _Native(proc.run_native, vitest=vitest, coverage=coverage, exit_code=exit_code, before=before)
    monkeypatch.setattr(proc, "run_native", native)
    return native


def _case_a(app, monkeypatch, **kw):
    """Case A: no @vitest/coverage-v8; branch 4 fails."""
    return _real(app, monkeypatch, vitest=_vitest_doc(app, **kw))


def _case_b(app, monkeypatch, *, statuses=None, before=None, **kw):
    """Case B: coverage-v8 present; every test passes unless statuses says otherwise."""
    _coverage_package(app)
    return _real(app, monkeypatch, vitest=_vitest_doc(app, statuses=statuses or {}, **kw),
                 coverage=_coverage_doc(app), exit_code=0, before=before)


def _record(summary, platform=0, screen=0) -> dict:
    return json.loads(Path(summary.platforms[platform].screens[screen].record).read_text(encoding="utf-8"))


HASH = r"[0-9a-f]{7}"


# --- case A (§21.6) ---


def test_case_a(app, base, monkeypatch, capsys):
    _case_a(app, monkeypatch)
    summary, out, err = _verify(app, capsys)
    assert summary.exit == 1
    assert out[0] == f"verify run: store {summary.store}"
    assert re.fullmatch(
        r"\[web\] register: tests 4/5 passed, 1 failed, 0 missing; unit 2/2 passed, 0 failed, 0 missing; "
        r"unexecuted unmeasured \(@vitest/coverage-v8 4\.1\.11 is not installed under .*\); hash " + HASH
        + "; failed", out[1])
    assert out[2:] == ["[web] register:   failed onSubmit branch 4: AssertionError: expected 'Register' to be 'Login'",
                       "[web] register: wrote register.web.run.json", "[web] exit 1 (failed)", "verify run: exit 1"]
    assert err == []
    doc = _record(summary)
    assert record.validate_record(doc, strict=True) is None
    assert doc["kind"] == "run" and doc["run"]["exit"] == 1
    assert [t["status"] for t in doc["tests"]] == ["passed", "passed", "failed", "passed", "passed"]
    assert doc["tests"][0] == {"method": "onSubmit", "branch": 1, "also": None,
                               "name": 'register.onSubmit branch 1: data.email=""', "status": "passed",
                               "durationMs": 12, "failure": None}
    assert doc["tests"][2]["failure"] == {"message": "AssertionError: expected 'Register' to be 'Login'\n    at …"}
    assert doc["tests"][3]["durationMs"] == 10
    assert doc["expected"][-1] == {"method": "onSubmit", "branch": 5, "also": "422"}
    assert doc["unit"] == [
        {"target": "PasswordStrength", "case": "empty_is_none", "name": "PasswordStrength empty_is_none",
         "status": "passed", "durationMs": 1, "failure": None},
        {"target": "PasswordStrength", "case": "letters_only_is_weak", "name": "PasswordStrength letters_only_is_weak",
         "status": "passed", "durationMs": 1, "failure": None}]
    assert doc["scope"] == {"measured": False, "real": [
        {"path": "src/lib/PasswordStrength.ts", "executedLines": None},
        {"path": "src/viewmodels/RegisterViewModel.ts", "executedLines": None}],
        "mocked": [{"op": "createUser", "method": "POST", "path": "/members",
                    "scenarios": ["default", "error_409", "error_422", "error_500", "error_503"]}]}
    assert doc["extents"] == [] and doc["unexecuted"]["measured"] is False
    assert doc["responses"]["openapi"] == [{"path": "docs/api/openapi.json",
                                            "sha256": record.sha256_file(app / "docs/api/openapi.json")}]
    assert [(f["path"], f["role"]) for f in doc["inputs"]["files"]] == [
        ("docs/screens/json/register.spec.json", "spec"),
        ("src/lib/PasswordStrength.ts", "implementation"),
        ("src/viewmodels/RegisterViewModel.ts", "implementation"),
        ("tests/mocks/generated/createUser.mock.json", "mock"),
        ("tests/unit/branch-harness/register.ts", "harness"),
        ("tests/unit/contracts/PasswordStrength.contract.test.ts", "unit-test"),
        ("tests/unit/generated/jsonui-branch-runtime.ts", "runtime"),
        ("tests/unit/generated/register.branches.test.ts", "generated-test")]
    assert list((base / "_tmp").iterdir()) == []


def test_case_a_missing_rows_and_no_result(app, monkeypatch, capsys):
    _case_a(app, monkeypatch, drop=(1,))
    summary, out, _err = _verify(app, capsys)
    assert summary.platforms[0].screens[0].tests == {"expected": 5, "passed": 3, "failed": 1, "skipped": 0,
                                                     "missing": 1}
    assert "[web] register:   missing onSubmit branch 3" in out
    _real(app, monkeypatch, vitest=None)
    summary, out, err = _verify(app, capsys)
    doc = _record(summary)
    assert summary.exit == 1 and doc["tests"] == []
    assert [u["status"] for u in doc["unit"]] == ["missing", "missing"]
    assert doc["unexecuted"]["reason"].startswith("@vitest/coverage-v8 4.1.11 is not installed under")
    assert "verify run: [web] register: missing unit PasswordStrength empty_is_none — the runner reported no " \
           f"result for this test ({UNIT_FILE})" in err


# --- case B ---


def test_case_b(app, monkeypatch, capsys):
    _case_b(app, monkeypatch)
    summary, out, _err = _verify(app, capsys)
    assert summary.exit == 0
    assert re.fullmatch(r"\[web\] register: tests 5/5 passed, 0 failed, 0 missing; unit 2/2 passed, 0 failed, "
                        r"0 missing; unexecuted 4 \(\+1 suppressed\); hash " + HASH + "; pass", out[1])
    doc = _record(summary)
    assert record.validate_record(doc, strict=True) is None
    assert doc["scope"]["real"] == [{"path": "src/lib/PasswordStrength.ts", "executedLines": 1},
                                    {"path": "src/viewmodels/RegisterViewModel.ts", "executedLines": 11}]
    assert [(e["path"], e["owner"]["name"]) for e in doc["extents"]] == [
        ("src/lib/PasswordStrength.ts", "PasswordStrength"), ("src/viewmodels/RegisterViewModel.ts", "onSubmit"),
        ("src/viewmodels/RegisterViewModel.ts", "onEmailChanged")]
    assert doc["unexecuted"]["measured"] is True and len(doc["unexecuted"]["branches"]) == 5


def test_no_coverage(app, monkeypatch, capsys):
    native = _case_b(app, monkeypatch)
    summary, out, _err = _verify(app, capsys, coverage=False)
    assert summary.exit == 3
    assert "unexecuted unmeasured (coverage was not requested (--no-coverage))" in out[1]
    assert not any(a.startswith("--coverage.") for a in native.calls[0])


def test_generated_tests_not_current(app, monkeypatch, capsys):
    native = _case_b(app, monkeypatch)
    spec_path = app / "docs/screens/json/register.spec.json"
    spec_path.write_text(spec_path.read_text().replace('"default"', '"error_409"', 1), encoding="utf-8")
    summary, out, err = _verify(app, capsys)
    assert summary.exit == 2
    assert err[0].startswith(
        "verify run: [web] register: cannot start — generated tests are not current (1 drifted, 0 absent: "
        "tests/unit/generated/register.branches.test.ts) — run jsonui-test generate branch-tests register "
        "--platform web; ")
    assert native.calls == []
    assert summary.platforms[0].screens[0].record is None
    assert not (Path(summary.store) / "register.web.run.json").exists()


def test_inputs_changed_during_the_run(app, monkeypatch, capsys):
    _case_b(app, monkeypatch)
    first, _o, _e = _verify(app, capsys)
    path = Path(first.platforms[0].screens[0].record)
    sha = record.sha256_file(path)

    def touch():
        vm = app / "src/viewmodels/RegisterViewModel.ts"
        vm.write_text(vm.read_text() + "x", encoding="utf-8")

    native = _case_b(app, monkeypatch, before=touch)
    summary, out, err = _verify(app, capsys)
    assert len(native.calls) == 1 and summary.exit == 3
    assert err == ["verify: inputs changed during the run: src/viewmodels/RegisterViewModel.ts"]
    assert out[1].endswith("hash -; unmeasured")
    assert out[2] == "[web] register:   note inputs changed during the run: src/viewmodels/RegisterViewModel.ts"
    assert record.sha256_file(path) == sha


def test_unit_case_without_a_test(app, monkeypatch, capsys):
    unit = app / UNIT_FILE
    unit.write_text("\n".join(l for l in unit.read_text().split("\n") if "letters_only_is_weak" not in l),
                    encoding="utf-8")
    _case_b(app, monkeypatch, units=("empty_is_none",))
    summary, out, err = _verify(app, capsys)
    assert summary.exit == 1
    assert "unit 1/2 passed, 0 failed, 1 missing" in out[1]
    assert "[web] register:   missing unit PasswordStrength letters_only_is_weak" in out
    assert err == ["verify run: [web] register: missing unit PasswordStrength letters_only_is_weak — "
                   "no test implements this case"]
    js = run.to_json(summary)["platforms"][0]["screens"][0]
    assert js["unitMissing"] == [{"target": "PasswordStrength", "case": "letters_only_is_weak",
                                  "reason": "no test implements this case"}]
    doc = _record(summary)
    assert doc["unit"][1] == {"target": "PasswordStrength", "case": "letters_only_is_weak", "name": None,
                              "status": "missing", "durationMs": None, "failure": None}


def test_skipped_is_unmeasured(app, monkeypatch, capsys):
    _case_b(app, monkeypatch, statuses={0: "skipped"})
    summary, out, _err = _verify(app, capsys)
    assert summary.exit == 3
    assert re.fullmatch(r"\[web\] register: tests 4/5 passed, 0 failed, 0 missing; unit 2/2 passed, 0 failed, "
                        r"0 missing; unexecuted unmeasured \(.*\); hash " + HASH + "; unmeasured", out[1])
    assert run.to_json(summary)["platforms"][0]["screens"][0]["tests"] == {
        "expected": 5, "passed": 4, "failed": 0, "skipped": 1, "missing": 0}
    assert summary.platforms[0].screens[0].record is not None


def test_nothing_to_run_on_a_platform_the_project_lacks(app, monkeypatch, capsys):
    _case_b(app, monkeypatch)
    summary, out, err = _verify(app, capsys, platforms=("ios",))
    assert summary.exit == 2 and summary.platforms == []
    assert err == ["verify run: cannot start — nothing to run for register on ios"]
    assert out == ["verify run: exit 2"]


# --- cannot start / not configured / composition ---


def test_app_spec_name_is_reserved(app, monkeypatch, capsys):
    _case_b(app, monkeypatch)
    write(app / "docs/screens/json/_app.spec.json", {"type": "screen_spec"})
    summary, out, err = _verify(app, capsys)
    assert summary.exit == 2
    assert err == ["verify run: cannot start — a screen named '_app' cannot be verified — the name is reserved "
                   "for the app contracts records"]


def test_no_config(tmp_path, base, capsys):
    summary, out, err = _verify(tmp_path, capsys)
    assert summary.exit == 2 and err == [f"verify run: cannot start — no jui.config.json in {tmp_path}"]


def _two_platforms(app):
    config = copy.deepcopy(CONFIG)
    config["platforms"]["ios"] = {"root": ".", "unitTestsDir": "Tests/Unit"}
    write(app / "jui.config.json", config)


def test_platform_not_configured_by_default(app, monkeypatch, capsys):
    _two_platforms(app)
    _case_b(app, monkeypatch)
    summary, out, _err = _verify(app, capsys, platforms=())
    assert "[ios] not configured — test.verify.ios is missing (unmeasured)" in out
    assert out[-2:] == ["[ios] exit 3 (unmeasured)", "verify run: exit 3"]
    assert run.to_json(summary)["platforms"][1] == {"platform": "ios", "exit": 3, "verdict": "unmeasured",
                                                    "screens": [],
                                                    "sharedMs": {"launchOnlyMs": None, "coverageReportMs": None},
                                                    "note": "test.verify.ios is missing"}


def test_platform_not_configured_named(app, monkeypatch, capsys):
    _two_platforms(app)
    summary, out, err = _verify(app, capsys, platforms=("ios",))
    assert summary.exit == 2
    assert err == ["verify run: [ios] cannot start — test.verify.ios is not configured"]


def test_unknown_screen(app, monkeypatch, capsys):
    _case_b(app, monkeypatch)
    summary, _out, err = _verify(app, capsys, screens=("register", "nope"))
    assert summary.exit == 2
    assert err == ["verify run: [web] nope: cannot start — no screen 'nope' under docs/screens/json"]
    assert [s.verdict for s in summary.platforms[0].screens] == ["pass", "cannot_start"]


def test_android_screen_on_a_web_only_spec_is_not_applicable(app, monkeypatch, capsys):
    config = copy.deepcopy(CONFIG)
    config["platforms"]["android"] = {"root": ".", "unitTestsDir": "x"}
    write(app / "jui.config.json", config)
    spec = json.loads((app / "docs/screens/json/register.spec.json").read_text())
    spec["metadata"]["platforms"] = ["web"]
    write(app / "docs/screens/json/register.spec.json", spec)
    regenerate(app)
    _case_b(app, monkeypatch)
    summary, out, _err = _verify(app, capsys, screens=(), platforms=())
    assert "[android] not applicable" in out
    assert summary.exit == 0


def test_composition_order():
    from jsonui_test_cli.contracts_coverage import compose_exit
    assert compose_exit([0, 3, 1]) == 1 and compose_exit([3, 0]) == 3 and compose_exit([1, 2]) == 2


def test_json_shape(app, monkeypatch, capsys):
    _case_a(app, monkeypatch)
    summary, _o, _e = _verify(app, capsys)
    js = run.to_json(summary)
    assert js["format"] == "jsonui-verify-run-summary" and js["version"] == 1 and js["error"] is None
    assert re.fullmatch("[0-9a-f]{16}", js["storeKey"])
    s = js["platforms"][0]["screens"][0]
    assert set(s) == {"screen", "exit", "verdict", "record", "hash", "tests", "unit", "unexecuted", "unitMissing",
                      "scopeMeasured", "responsesMeasured", "durationMs", "phases", "notes"}
    assert s["unexecuted"]["measured"] is False and s["responsesMeasured"] is True and s["scopeMeasured"] is False


def test_cli_json(app, monkeypatch, capsys):
    from jsonui_test_cli.cli import main
    _case_a(app, monkeypatch)
    monkeypatch.chdir(app)
    with patch.object(sys, "argv", ["jsonui-test", "verify", "run", "register", "--platform", "web", "--json",
                                    "--lock-wait", "1"]):
        code = main()
    out = capsys.readouterr().out
    assert code == 1
    assert json.loads(out)["exit"] == 1


def test_not_implemented_platform_is_cannot_start(app, monkeypatch, capsys):
    monkeypatch.setitem(runners.RUNNERS, "web", runners.Runner())
    summary, _out, err = _verify(app, capsys)
    assert summary.exit == 2
    assert err[0].startswith("verify run: [web] register: cannot start — web is not supported by this build yet")


def test_unit_cases_follow_the_platforms(app, monkeypatch, capsys):
    """The record's `unit` holds the cases for this platform only, not every declared pair."""
    _two_platforms(app)
    spec = json.loads((app / "docs/screens/json/register.spec.json").read_text())
    spec["unitContracts"][0]["cases"].append({"name": "ios_only_case", "platforms": ["ios"]})
    write(app / "docs/screens/json/register.spec.json", spec)
    regenerate(app)
    _case_b(app, monkeypatch)
    summary, _out, _err = _verify(app, capsys)
    assert summary.exit == 0
    assert [u["case"] for u in _record(summary)["unit"]] == ["empty_is_none", "letters_only_is_weak"]
    spec["metadata"]["platforms"] = ["ios"]
    write(app / "docs/screens/json/register.spec.json", spec)
    summary, out, err = _verify(app, capsys)
    assert summary.exit == 2 and err == ["verify run: cannot start — nothing to run for register on web"]


# --- §21.6 through the real web runner: run_native and which replaced ---

FIXTURES = Path(__file__).parent / "fixtures" / "verify" / "web"


def _vitest_doc(app, *, statuses=None, units=("empty_is_none", "letters_only_is_weak"), extra_files=(), drop=()):
    doc = json.loads((FIXTURES / "vitest.json").read_text(encoding="utf-8"))
    doc["testResults"][0]["name"] = str(app / "tests/unit/generated/register.branches.test.ts")
    doc["testResults"][1]["name"] = str(app / UNIT_FILE)
    rows = doc["testResults"][0]["assertionResults"]
    for i, row in enumerate(rows):
        status = (statuses or {}).get(i, "passed" if statuses is not None else row["status"])
        row["status"] = status
        if status != "failed":
            row["failureMessages"] = []
    doc["testResults"][0]["assertionResults"] = [r for i, r in enumerate(rows) if i not in drop]
    doc["testResults"][1]["assertionResults"] = [
        a for a in doc["testResults"][1]["assertionResults"] if a["title"] in units]
    for f in extra_files:
        doc["testResults"].append({"name": str(f), "status": "passed", "assertionResults": [
            {"ancestorTitles": ["X"], "title": "x", "status": "passed", "duration": 1, "failureMessages": []}]})
    return doc


def _coverage_doc(app):
    doc = json.loads((FIXTURES / "coverage-final.json").read_text(encoding="utf-8").replace("<ROOT>", str(app)))
    doc.pop(str(app / "src/ElseIf.ts"))
    for rel in ("src/lib/PasswordStrength.ts", "src/generated/viewmodels/RegisterViewModelBase.ts"):
        doc[str(app / rel)] = {"path": str(app / rel), "statementMap": {"0": {
            "start": {"line": 1, "column": 0}, "end": {"line": 1, "column": 5}}}, "fnMap": {}, "branchMap": {},
            "s": {"0": 1}, "f": {}, "b": {}}
    return doc


class _Native:
    """Stands in for `node <vitest> run …`; git goes to the real run_native."""

    def __init__(self, real, *, vitest=None, coverage=None, exit_code=1, before=None):
        self.real, self.vitest, self.coverage, self.exit_code, self.before = real, vitest, coverage, exit_code, before
        self.calls = []

    def __call__(self, argv, *, cwd, env, timeout_sec, stdout_path, stderr_path):
        from jsonui_test_cli.verify.proc import NativeResult
        if argv[0] != sys.executable:
            return self.real(argv, cwd=cwd, env=env, timeout_sec=timeout_sec, stdout_path=stdout_path,
                             stderr_path=stderr_path)
        self.calls.append(list(argv))
        if self.before:
            self.before()
        Path(stdout_path).write_text("", encoding="utf-8")
        Path(stderr_path).write_text("", encoding="utf-8")
        out = next(a.split("=", 1)[1] for a in argv if a.startswith("--outputFile="))
        if self.vitest is not None:
            write(Path(out), self.vitest)
        cov = next((a.split("=", 1)[1] for a in argv if a.startswith("--coverage.reportsDirectory=")), None)
        if cov and self.coverage is not None:
            write(Path(cov) / "coverage-final.json", self.coverage)
        return NativeResult(list(argv), self.exit_code, 5, False, Path(stdout_path), Path(stderr_path))


@pytest.fixture
def web(app, monkeypatch):
    from jsonui_test_cli.verify import proc
    monkeypatch.setitem(runners.RUNNERS, "web", runners.WebRunner())
    monkeypatch.setattr(runners, "which", lambda name: sys.executable if name == "node" else None)

    def install(**kw):
        native = _Native(proc.run_native, **kw)
        monkeypatch.setattr(proc, "run_native", native)
        return native
    return install


def _coverage_package(app):
    write(app / "node_modules/@vitest/coverage-v8/package.json", {"version": "4.1.11"})


def test_real_case_a(app, web, capsys):
    native = web(vitest=_vitest_doc(app))
    summary, out, _err = _verify(app, capsys)
    assert summary.exit == 1
    assert out[1] == (f"[web] register: tests 4/5 passed, 1 failed, 0 missing; unit 2/2 passed, 0 failed, 0 missing; "
                      f"unexecuted unmeasured (@vitest/coverage-v8 4.1.11 is not installed under {app.resolve()}); "
                      f"hash {summary.platforms[0].screens[0].hash[:7]}; failed")
    argv = native.calls[0]
    assert not any(a.startswith("--coverage.") for a in argv)
    assert argv[3:5] == ["tests/unit/generated/register.branches.test.ts", UNIT_FILE]
    doc = _record(summary)
    assert record.validate_record(doc, strict=True) is None
    assert doc["scope"]["measured"] is False and doc["extents"] == []


def test_real_case_b(app, web, capsys):
    _coverage_package(app)
    native = web(vitest=_vitest_doc(app, statuses={}), coverage=_coverage_doc(app), exit_code=0)
    summary, out, _err = _verify(app, capsys)
    assert summary.exit == 0
    assert re.fullmatch(r"\[web\] register: tests 5/5 passed, 0 failed, 0 missing; unit 2/2 passed, 0 failed, "
                        r"0 missing; unexecuted 4 \(\+1 suppressed\); hash " + HASH + "; pass", out[1])
    argv = native.calls[0]
    for a in ("--coverage.enabled=true", "--coverage.reportOnFailure=true", "--coverage.include=src/**/*.ts",
              "--coverage.include=src/**/*.tsx"):
        assert a in argv
    assert any(a.startswith("--coverage.reportsDirectory=") and a.endswith("/web/register/coverage") for a in argv)
    doc = _record(summary)
    assert record.validate_record(doc, strict=True) is None
    assert doc["scope"]["real"] == [{"path": "src/lib/PasswordStrength.ts", "executedLines": 1},
                                    {"path": "src/viewmodels/RegisterViewModel.ts", "executedLines": 11}]
    assert [(e["owner"]["name"], e["armsTotal"], e["armsUnexecuted"]) for e in doc["extents"]] == [
        ("PasswordStrength", 0, 0), ("onSubmit", 8, 2), ("onEmailChanged", 2, 2)]


def test_real_skipped(app, web, capsys):
    _coverage_package(app)
    web(vitest=_vitest_doc(app, statuses={0: "skipped"}), coverage=_coverage_doc(app), exit_code=0)
    summary, out, _err = _verify(app, capsys)
    assert summary.exit == 3 and "tests 4/5 passed, 0 failed, 0 missing" in out[1]


def test_real_other_files_ran(app, web, capsys):
    _coverage_package(app)
    other = app / "tests/unit/other.test.ts"
    write(other, "x\n")
    web(vitest=_vitest_doc(app, statuses={}, extra_files=[other]), coverage=_coverage_doc(app), exit_code=0)
    summary, out, _err = _verify(app, capsys)
    pair = summary.platforms[0].screens[0]
    assert summary.exit == 3
    assert "the file filter also matched tests/unit/other.test.ts" in pair.notes
    assert pair.unexecuted["reason"] == "other test files ran in the same process"
    assert pair.tests["passed"] == 5


def test_real_no_node(app, web, monkeypatch, capsys):
    web(vitest=_vitest_doc(app))
    monkeypatch.setattr(runners, "which", lambda name: None)
    summary, _out, err = _verify(app, capsys)
    assert summary.exit == 2 and err == ["verify run: [web] register: cannot start — node is not on PATH"]


def test_real_no_vitest(app, web, capsys):
    import shutil
    shutil.rmtree(app / "node_modules")
    web(vitest=_vitest_doc(app))
    summary, _out, err = _verify(app, capsys)
    assert summary.exit == 2
    assert err == [f"verify run: [web] register: cannot start — vitest is not installed under {app.resolve()} — run npm ci"]


def test_real_coverage_version_mismatch(app, web, capsys):
    write(app / "node_modules/@vitest/coverage-v8/package.json", {"version": "4.0.0"})
    web(vitest=_vitest_doc(app, statuses={}))
    summary, out, _err = _verify(app, capsys)
    assert "unexecuted unmeasured (@vitest/coverage-v8 is 4.0.0 but vitest is 4.1.11)" in out[1]


def test_real_no_report(app, web, capsys):
    _coverage_package(app)
    web(vitest=None)
    summary, _out, _err = _verify(app, capsys)
    doc = _record(summary)
    assert summary.exit == 1 and doc["tests"] == []
    assert doc["unexecuted"]["reason"] == "the test command produced no result (exit 1)"


def test_real_inputs_changed(app, web, capsys):
    _coverage_package(app)
    vm = app / "src/viewmodels/RegisterViewModel.ts"
    native = web(vitest=_vitest_doc(app, statuses={}), coverage=_coverage_doc(app), exit_code=0,
                 before=lambda: vm.write_text(vm.read_text() + "x", encoding="utf-8"))
    summary, out, err = _verify(app, capsys)
    assert len(native.calls) == 1 and summary.exit == 3
    assert err == ["verify: inputs changed during the run: src/viewmodels/RegisterViewModel.ts"]


def test_real_case_c(app, web, capsys):
    _coverage_package(app)
    write(app / "docs/screens/json/app_contracts.spec.json", {
        "type": "app_contracts_spec", "unitContracts": [{"target": "ApiClient", "cases": [{"name": "retries_once"}]}]})
    unit = app / "tests/unit/contracts/ApiClient.contract.test.ts"
    write(unit, "describe('ApiClient', () => {\n  it('retries_once', () => {});\n});\n")
    write(app / "src/lib/ApiClient.ts", "export class ApiClient {\n  send(retry: boolean): number {\n"
                                        "    return retry ? 2 : 1;\n  }\n}\n")
    cov = {str(app / "src/lib/ApiClient.ts"): {
        "path": str(app / "src/lib/ApiClient.ts"),
        "statementMap": {"0": {"start": {"line": 3, "column": 4}, "end": {"line": 3, "column": 25}}},
        "fnMap": {}, "s": {"0": 1}, "f": {}, "branchMap": {"0": {
            "type": "cond-expr", "loc": {"start": {"line": 3, "column": 11}, "end": {"line": 3, "column": 24}},
            "locations": [{"start": {"line": 3, "column": 19}, "end": {"line": 3, "column": 20}},
                          {"start": {"line": 3, "column": 23}, "end": {"line": 3, "column": 24}}]}}, "b": {"0": [1, 0]}}}
    vit = {"testResults": [{"name": str(unit), "status": "passed", "assertionResults": [
        {"ancestorTitles": ["ApiClient"], "title": "retries_once", "status": "passed", "duration": 2,
         "failureMessages": []}]}]}
    web(vitest=vit, coverage=cov, exit_code=0)
    summary, out, _err = _verify(app, capsys, screens=("_app",))
    assert summary.exit == 0
    assert re.fullmatch(r"\[web\] _app: tests 0/0 passed, 0 failed, 0 missing; unit 1/1 passed, 0 failed, "
                        r"0 missing; unexecuted 1 \(\+0 suppressed\); hash " + HASH + "; pass", out[1])
    doc = _record(summary)
    assert record.validate_record(doc, strict=True) is None
    assert doc["responses"] == {"measured": False, "openapi": [], "ops": []}
    assert doc["scope"]["mocked"] == []
    assert [(b["start"]["line"], b["kind"]) for b in doc["unexecuted"]["branches"]] == [(3, "ternary-else")]


def test_real_a_class_the_run_did_not_execute_gets_no_extent(app, web, capsys):
    """§11.5: a spec-named class whose file has no executed line (an interface-only repository) is
    no implementation input, so it gets no extent and the record is written."""
    _coverage_package(app)
    repo = app / "src/repositories/UserRepository.ts"
    write(repo, "export class UserRepository {\n  createUser(): void {\n    if (x) {\n      y();\n    }\n  }\n}\n")
    cov = _coverage_doc(app)
    cov[str(repo)] = {"path": str(repo), "statementMap": {"0": {"start": {"line": 3, "column": 4},
                                                              "end": {"line": 5, "column": 5}}},
                      "fnMap": {}, "branchMap": {}, "s": {"0": 0}, "f": {}, "b": {}}
    web(vitest=_vitest_doc(app, statuses={}), coverage=cov, exit_code=0)
    summary, _out, _err = _verify(app, capsys)
    assert summary.exit == 0
    doc = _record(summary)
    assert not any(e["path"] == "src/repositories/UserRepository.ts" for e in doc["extents"])
    assert not any(f["path"] == "src/repositories/UserRepository.ts" for f in doc["inputs"]["files"])


def test_real_third_party_folders_are_no_implementation(app, web, capsys):
    """§8 / §9.4: a covered file under a folder §9.3 skips (node_modules, .cache …) is not an
    implementation input, so it never reads as changed during the run."""
    _coverage_package(app)
    vendored = app / "src/node_modules/lib/x.ts"
    write(vendored, "export const x = 1;\n")
    cov = _coverage_doc(app)
    cov[str(vendored)] = {"path": str(vendored), "statementMap": {"0": {"start": {"line": 1, "column": 0},
                                                                      "end": {"line": 1, "column": 19}}},
                          "fnMap": {}, "branchMap": {}, "s": {"0": 1}, "f": {}, "b": {}}
    web(vitest=_vitest_doc(app, statuses={}), coverage=cov, exit_code=0)
    summary, _out, err = _verify(app, capsys)
    assert summary.exit == 0, err
    assert all("node_modules" not in r["path"] for r in _record(summary)["scope"]["real"])


def test_real_related_files_outside_the_source_roots_do_not_read_as_changed(app, web, capsys):
    """§9.4 step 1: relatedFiles outside sourceRoots are stat'ed into the snapshot."""
    spec = json.loads((app / "docs/screens/json/register.spec.json").read_text())
    spec["relatedFiles"] = [{"type": "Model", "path": "lib/Member.ts"}]
    write(app / "docs/screens/json/register.spec.json", spec)
    write(app / "lib/Member.ts", "export class Member {}\n")
    regenerate(app)
    web(vitest=_vitest_doc(app))      # no coverage package: §9.3's list, relatedFiles included
    summary, _out, err = _verify(app, capsys)
    assert summary.exit == 1 and not any("inputs changed" in line for line in err)
    assert {"path": "lib/Member.ts", "executedLines": None} in _record(summary)["scope"]["real"]


# --- review round (B1-B10) ---


def test_real_a_failed_test_leaves_unexecuted_unmeasured(app, monkeypatch, capsys):
    _coverage_package(app)
    _real(app, monkeypatch, vitest=_vitest_doc(app), coverage=_coverage_doc(app))
    summary, _out, _err = _verify(app, capsys)
    doc = _record(summary)
    assert summary.exit == 1
    assert doc["scope"]["measured"] is True and doc["extents"] == []
    assert doc["unexecuted"] == {"measured": False,
                                 "reason": "not every test passed (1 failed, 0 skipped, 0 missing)",
                                 "branches": []}


@pytest.mark.parametrize("statuses, drop, units, reason", [
    # 06 §7.2: <f>, <s>, <m> count branch tests and unit tests together; skipped is written even at 0
    ({0: "skipped"}, (), None, "not every test passed (0 failed, 1 skipped, 0 missing)"),
    ({0: "skipped", 2: "skipped"}, (), None, "not every test passed (0 failed, 2 skipped, 0 missing)"),
    ({1: "failed"}, (), None, "not every test passed (1 failed, 0 skipped, 0 missing)"),
    ({}, (3,), None, "not every test passed (0 failed, 0 skipped, 1 missing)"),
    ({}, (), ("empty_is_none",), "not every test passed (0 failed, 0 skipped, 1 missing)"),
    ({0: "skipped", 1: "failed"}, (3,), ("empty_is_none",),
     "not every test passed (1 failed, 1 skipped, 2 missing)"),
], ids=["skipped-only", "two-skipped", "failed-only", "branch-missing", "unit-missing", "mixed"])
def test_real_the_unexecuted_reason_counts_failed_skipped_and_missing(app, monkeypatch, capsys,
                                                                      statuses, drop, units, reason):
    kw = {"drop": drop} if units is None else {"drop": drop, "units": units}
    _case_b(app, monkeypatch, statuses=statuses, **kw)
    summary, _out, _err = _verify(app, capsys)
    doc = _record(summary)
    assert doc["scope"]["measured"] is True
    assert doc["unexecuted"]["measured"] is False and doc["unexecuted"]["reason"] == reason


def test_real_the_app_target_file_is_an_input_but_no_extent(app, monkeypatch, capsys):
    """§21.3 third input: ApiClient (an app contracts target) is in inputs and scope.real, with no extent."""
    write(app / "docs/screens/json/app_contracts.spec.json", {
        "type": "app_contracts_spec", "unitContracts": [{"target": "ApiClient", "cases": [{"name": "retries_once"}]}]})
    client = app / "src/lib/ApiClient.ts"
    write(client, "export class ApiClient {\n  send(retry: boolean): number {\n    return retry ? 2 : 1;\n  }\n}\n")
    _coverage_package(app)
    cov = _coverage_doc(app)
    cov[str(client)] = {"path": str(client), "statementMap": {"0": {"start": {"line": 3, "column": 4},
                                                                    "end": {"line": 3, "column": 25}}},
                        "fnMap": {}, "s": {"0": 1}, "f": {}, "b": {"0": [1, 0]}, "branchMap": {"0": {
                            "type": "cond-expr", "loc": {"start": {"line": 3, "column": 11}, "end": {"line": 3, "column": 24}},
                            "locations": [{"start": {"line": 3, "column": 19}, "end": {"line": 3, "column": 20}},
                                          {"start": {"line": 3, "column": 23}, "end": {"line": 3, "column": 24}}]}}}
    _real(app, monkeypatch, vitest=_vitest_doc(app, statuses={}), coverage=cov, exit_code=0)
    summary, _out, _err = _verify(app, capsys)
    doc = _record(summary)
    assert summary.exit == 0
    assert ("src/lib/ApiClient.ts", "implementation") in [(f["path"], f["role"]) for f in doc["inputs"]["files"]]
    assert {"path": "src/lib/ApiClient.ts", "executedLines": 1} in doc["scope"]["real"]
    assert not any(e["path"] == "src/lib/ApiClient.ts" for e in doc["extents"])
    assert not any(b["path"] == "src/lib/ApiClient.ts" for b in doc["unexecuted"]["branches"])


def _no_record(summary, app):
    store = record.locate_store(app).dir
    return not (store / "register.web.run.json").exists()


def test_no_record_in_any_cannot_start_case(app, monkeypatch, capsys):
    """§14.3: a pair that cannot start writes no record — stale generated files, a platform named but not
    configured, a screen named _app, nothing to run."""
    native = _case_b(app, monkeypatch)
    # 1. generated files not current
    spec_path = app / "docs/screens/json/register.spec.json"
    original = spec_path.read_text()
    spec_path.write_text(original.replace('"default"', '"error_409"', 1), encoding="utf-8")
    summary, _o, _e = _verify(app, capsys)
    assert summary.exit == 2 and _no_record(summary, app)
    spec_path.write_text(original, encoding="utf-8")
    # 2. the named platform is not configured
    config = json.loads((app / "jui.config.json").read_text())
    config["test"]["verify"] = {"android": {"task": ":app:testDebugUnitTest", "package": "p"}}
    write(app / "jui.config.json", config)
    summary, _o, _e = _verify(app, capsys)
    assert summary.exit == 2 and _no_record(summary, app)
    write(app / "jui.config.json", CONFIG)
    # 3. a spec named _app
    write(app / "docs/screens/json/_app.spec.json", {"type": "screen_spec"})
    summary, _o, _e = _verify(app, capsys)
    assert summary.exit == 2 and _no_record(summary, app)
    (app / "docs/screens/json/_app.spec.json").unlink()
    # 4. nothing to run
    store = record.locate_store(app).dir
    before = sorted(p.name for p in store.glob("*.run.json")) if store.is_dir() else []
    summary, _o, _e = _verify(app, capsys, platforms=("ios",))
    assert summary.exit == 2
    assert (sorted(p.name for p in store.glob("*.run.json")) if store.is_dir() else []) == before == []
    assert native.calls == []


def test_an_interrupt_keeps_the_finished_pairs(app, monkeypatch, capsys):
    """B1 (§16.1): the pairs a platform finished before the signal stay in the summary."""
    import signal
    write(app / "docs/screens/json/second.spec.json", {
        "type": "screen_spec", "metadata": {"name": "Second"},
        "unitContracts": [{"target": "PasswordStrength", "cases": [{"name": "empty_is_none"}]}]})
    calls = []

    def stop():
        calls.append(1)
        if len(calls) == 2:
            os.kill(os.getpid(), signal.SIGINT)
    _case_b(app, monkeypatch, before=stop)
    summary, _o, _e = _verify(app, capsys, screens=("register", "second"))
    assert summary.exit == 130
    assert [s.screen for s in summary.platforms[0].screens] == ["register"]
    assert summary.platforms[0].verdict == "pass"


def test_a_busy_lock_leaves_not_applicable_pairs_alone(app, monkeypatch, capsys):
    """B2: lock not taken: the pairs that would have run cannot start; a not-applicable pair stays so."""
    import fcntl
    import hashlib
    write(app / "docs/screens/json/second.spec.json", {
        "type": "screen_spec", "metadata": {"name": "Second", "platforms": ["ios"]},
        "unitContracts": [{"target": "PasswordStrength", "cases": [{"name": "empty_is_none"}]}]})
    config = json.loads((app / "jui.config.json").read_text())
    config["platforms"]["ios"] = {"root": "."}
    write(app / "jui.config.json", config)
    _case_b(app, monkeypatch)
    base = Path(os.environ["JSONUI_TEST_VERIFY_DIR"])
    digest = hashlib.sha256(os.fsencode(os.path.realpath(app))).hexdigest()[:16]
    (base / "_locks").mkdir(parents=True, exist_ok=True)
    with open(base / "_locks" / f"tree-{digest}-web.lock", "a+") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX)
        summary, _o, _e = _verify(app, capsys, screens=("register", "second"))
    verdicts = {s.screen: s.verdict for s in summary.platforms[0].screens}
    assert verdicts == {"register": "cannot_start", "second": "not_applicable"}


def test_an_input_that_cannot_be_recorded_names_its_path(app, monkeypatch, capsys):
    """B5: `cannot record <absolute path> as an input: …`."""
    from jsonui_test_cli.verify import record as rec
    real = rec.record_path

    def refuse(p, root):
        if str(p).endswith("RegisterViewModel.ts"):
            raise ValueError("cannot be written as a record path: 'x'")
        return real(p, root)
    monkeypatch.setattr(rec, "record_path", refuse)
    _case_b(app, monkeypatch)
    summary, _o, err = _verify(app, capsys)
    assert summary.exit == 2
    assert any(f"cannot start — cannot record {app.resolve() / 'src/viewmodels/RegisterViewModel.ts'} as an input: "
               in line or f"cannot record {app / 'src/viewmodels/RegisterViewModel.ts'} as an input: " in line
               for line in err), err


def test_a_platform_interrupted_before_any_pair_finished_is_left_out(app, monkeypatch, capsys):
    """§16.1: no `[web] exit 0 (pass)` for a platform whose first pair was interrupted."""
    import signal
    _case_b(app, monkeypatch, before=lambda: os.kill(os.getpid(), signal.SIGINT))
    summary, out, _e = _verify(app, capsys)
    assert summary.exit == 130 and summary.platforms == []
    assert not any(line.startswith("[web] exit") for line in out)


def test_a_node_that_cannot_be_started_fails_that_pair_only(app, monkeypatch, capsys):
    """§6.5 step 1 (web share): an OSError starting the process makes the pair cannot_start; the next pair runs."""
    write(app / "docs/screens/json/second.spec.json", {
        "type": "screen_spec", "metadata": {"name": "Second"},
        "unitContracts": [{"target": "PasswordStrength", "cases": [{"name": "empty_is_none"}]}]})
    native = _case_b(app, monkeypatch)
    real_call = native.__call__
    calls = []

    def flaky(argv, **kw):
        if argv[0] == sys.executable:
            calls.append(1)
            if len(calls) == 1:
                raise FileNotFoundError(2, "No such file or directory")
        return real_call(argv, **kw)
    from jsonui_test_cli.verify import proc
    monkeypatch.setattr(proc, "run_native", flaky)
    summary, _o, err = _verify(app, capsys, screens=("register", "second"))
    verdicts = {s.screen: s.verdict for s in summary.platforms[0].screens}
    assert verdicts["register"] == "cannot_start"
    assert verdicts["second"] != "cannot_start" and len(calls) == 2
    assert f"verify run: [web] register: cannot start — cannot start {sys.executable}: No such file or directory" in err
