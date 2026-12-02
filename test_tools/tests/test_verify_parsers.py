"""Reading the runners' results into RawResult, and the record's `tests` / `unit` (06 §7, §21.2).

Web part. The Android (Gradle XML) and iOS (xcresulttool, xcodebuild log)
readers add their cases here.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from jsonui_test_cli.verify import runners
from jsonui_test_cli.verify.run import _tests, _units
from jsonui_test_cli.verify.runners import Execution, read_vitest, vitest_load_errors
from tests._verify_project import BRANCH_TITLES, make_project

FIXTURE = Path(__file__).parent / "fixtures" / "verify" / "web" / "vitest.json"
TEST_FILE = "tests/unit/generated/register.branches.test.ts"
UNIT_FILE = "tests/unit/contracts/PasswordStrength.contract.test.ts"


@pytest.fixture
def app(tmp_path):
    return make_project(tmp_path / "app", commit=False)


def _report(app: Path, tmp_path: Path, change=None) -> Path:
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    doc["testResults"][0]["name"] = str(app / TEST_FILE)
    doc["testResults"][1]["name"] = str(app / UNIT_FILE)
    if change:
        change(doc)
    out = tmp_path / "vitest.json"
    out.write_text(json.dumps(doc), encoding="utf-8")
    return out


def _expected_and_units(app):
    from jsonui_test_cli.branch_tests import generate_branch_tests
    from jsonui_test_cli.unit_contracts import check_unit_contracts
    from jsonui_test_cli.verify.expected import bind_screen, expected_tests, expected_units
    bound = bind_screen("register", app, config_platforms=["web"])
    report = generate_branch_tests("register", app, check=True, config_platforms=["web"])
    units = expected_units(check_unit_contracts(app, project_platforms=["web"]), "register", "web", ["web"])
    return expected_tests(bound, "web", None), report, units


def _records(app, results):
    expected, report, units = _expected_and_units(app)
    notes: list[str] = []
    tests, missing = _tests(results or [], expected, "register", "web", None, report, notes)
    unit_rows, unit_missing = _units(Execution([], 0, "", 0, False, results), units, "web", app, app)
    return tests, missing, unit_rows, unit_missing, notes


def test_the_records_of_21_2(app, tmp_path):
    tests, missing, unit_rows, _um, _n = _records(app, read_vitest(_report(app, tmp_path)))
    assert tests == [
        {"method": "onSubmit", "branch": 1, "also": None, "name": 'register.onSubmit branch 1: data.email=""',
         "status": "passed", "durationMs": 12, "failure": None},
        {"method": "onSubmit", "branch": 3, "also": None, "name": 'register.onSubmit branch 3: api.createUser="default"',
         "status": "passed", "durationMs": 8, "failure": None},
        {"method": "onSubmit", "branch": 4, "also": None,
         "name": 'register.onSubmit branch 4: api.createUser="error_409"', "status": "failed", "durationMs": 31,
         "failure": {"message": "AssertionError: expected 'Register' to be 'Login'\n    at …"}},
        {"method": "onSubmit", "branch": 5, "also": None,
         "name": 'register.onSubmit branch 5: api.createUser="error_503"', "status": "passed", "durationMs": 10,
         "failure": None},
        {"method": "onSubmit", "branch": 5, "also": "422",
         "name": 'register.onSubmit branch 5: api.createUser="error_503" [+422 via error_422]', "status": "passed",
         "durationMs": 7, "failure": None}]
    assert missing == []
    assert unit_rows == [
        {"target": "PasswordStrength", "case": "empty_is_none", "name": "PasswordStrength empty_is_none",
         "status": "passed", "durationMs": 1, "failure": None},
        {"target": "PasswordStrength", "case": "letters_only_is_weak", "name": "PasswordStrength letters_only_is_weak",
         "status": "passed", "durationMs": 1, "failure": None}]


def test_raw_results(app, tmp_path):
    raw = read_vitest(_report(app, tmp_path))
    assert [r.name for r in raw[:5]] == BRANCH_TITLES
    assert raw[0].file == os.path.realpath(app / TEST_FILE) and raw[0].container == "register.onSubmit"
    assert raw[5].container == "PasswordStrength" and raw[5].reported == "PasswordStrength empty_is_none"


def test_a_missing_row(app, tmp_path):
    def drop(doc):
        del doc["testResults"][0]["assertionResults"][1]
    tests, missing, *_ = _records(app, read_vitest(_report(app, tmp_path, drop)))
    assert len(tests) == 4 and missing == [("onSubmit", 3, None)]


def test_no_report(app, tmp_path):
    assert read_vitest(tmp_path / "nope.json") is None
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert read_vitest(tmp_path / "bad.json") is None
    (tmp_path / "shape.json").write_text('{"testResults": {}}', encoding="utf-8")
    assert read_vitest(tmp_path / "shape.json") is None
    tests, missing, unit_rows, unit_missing, _ = _records(app, None)
    assert tests == [] and len(missing) == 5
    assert unit_rows == [{"target": "PasswordStrength", "case": c, "name": None, "status": "missing",
                          "durationMs": None, "failure": None} for c in ("empty_is_none", "letters_only_is_weak")]
    assert unit_missing[0]["reason"] == f"the runner reported no result for this test ({UNIT_FILE})"


def test_the_first_message_only(app, tmp_path):
    def two(doc):
        doc["testResults"][0]["assertionResults"][2]["failureMessages"] = ["first", "second"]
    tests, *_ = _records(app, read_vitest(_report(app, tmp_path, two)))
    assert tests[2]["failure"] == {"message": "first"}


def test_a_long_message_is_cut_without_a_mark(app, tmp_path):
    def long(doc):
        doc["testResults"][0]["assertionResults"][2]["failureMessages"] = ["\x1b[31m" + "x" * 2001 + "\x1b[39m"]
    tests, *_ = _records(app, read_vitest(_report(app, tmp_path, long)))
    assert tests[2]["failure"] == {"message": "x" * 2000}


@pytest.mark.parametrize("value,status,failure", [
    ("pending", "skipped", None), ("todo", "skipped", None), ("skipped", "skipped", None),
    ("disabled", "failed", "unrecognised result: disabled")])
def test_statuses(app, tmp_path, value, status, failure):
    def change(doc):
        doc["testResults"][0]["assertionResults"][0]["status"] = value
    raw = read_vitest(_report(app, tmp_path, change))
    assert (raw[0].status, raw[0].failure) == (status, failure)


def test_no_duration_is_null(app, tmp_path):
    def change(doc):
        del doc["testResults"][0]["assertionResults"][0]["duration"]
    tests, *_ = _records(app, read_vitest(_report(app, tmp_path, change)))
    assert tests[0]["durationMs"] is None


def test_the_same_key_twice_is_merged(app, tmp_path):
    def twice(doc):
        rows = doc["testResults"][0]["assertionResults"]
        rows.append(dict(rows[0], status="failed", duration=3, failureMessages=["boom"]))
        rows.append(dict(rows[0], status="skipped"))
        del rows[0]["duration"]
    tests, *_ = _records(app, read_vitest(_report(app, tmp_path, twice)))
    first = tests[0]
    assert (first["status"], first["durationMs"], first["failure"]) == ("failed", 3 + 12, {"message": "boom"})
    assert len(tests) == 5


def test_a_file_that_did_not_load(app, tmp_path):
    def broken(doc):
        doc["testResults"][1] = {"name": str(app / UNIT_FILE), "status": "failed", "assertionResults": [],
                                 "message": "SyntaxError: x\n  at y"}
    path = _report(app, tmp_path, broken)
    raw = read_vitest(path)
    assert all(r.file != os.path.realpath(app / UNIT_FILE) for r in raw)
    assert vitest_load_errors(path) == [(os.path.realpath(app / UNIT_FILE), "SyntaxError: x")]


def test_full_name_absent_is_joined(app, tmp_path):
    raw = read_vitest(_report(app, tmp_path))
    assert raw[4].reported == 'register.onSubmit branch 5: api.createUser="error_503" [+422 via error_422]'
    def with_full(doc):
        doc["testResults"][0]["assertionResults"][0]["fullName"] = "given"
    assert read_vitest(_report(app, tmp_path, with_full))[0].reported == "given"


def test_web_argv(app):
    from jsonui_test_cli.verify import config
    cfg = config.load(app, "web")
    out = Path("/o")
    argv = runners.web_argv(cfg, "node", Path("/v/vitest.mjs"), ["a.test.ts"], out, True)
    assert argv[:6] == ["node", "/v/vitest.mjs", "run", "a.test.ts", "--reporter=json", "--outputFile=/o/vitest.json"]
    assert "--coverage.include=src/**/*.ts" in argv and "--coverage.thresholds.autoUpdate=false" in argv
    assert not any(a.startswith("--coverage.") for a in runners.web_argv(cfg, "node", Path("/v"), [], out, False))


# --- Android (Gradle XML) and iOS (xcresulttool) into the same records (06 §21.2) ---

import copy  # noqa: E402
import time  # noqa: E402

from tests._verify_project import CONFIG  # noqa: E402

PKG = "com.example.signup.branchtests"
#: (title in the web report, (duration in s, failure message or None)) of 06 §21.2, in report order
ROWS = [("onSubmit branch 1", 0.0124, None), ("onSubmit branch 3", 0.008, None),
        ("onSubmit branch 4", 0.031, "expected:<Login> but was:<Register>"),
        ("onSubmit branch 5", 0.0096, None), ("onSubmit branch 5 also 422", 0.823, None)]


@pytest.fixture
def native_app(tmp_path):
    cfg = copy.deepcopy(CONFIG)
    cfg["platforms"].update({"android": {"root": "android"}, "ios": {"root": "ios"}})
    return make_project(tmp_path / "app", config=cfg, commit=False)


def _native_records(app, platform, results):
    from jsonui_test_cli.branch_tests import generate_branch_tests
    from jsonui_test_cli.verify.expected import bind_screen, expected_tests
    pkg = PKG if platform == "android" else None
    module = "Signup" if platform == "ios" else None
    bound = bind_screen("register", app, config_platforms=["web", "android", "ios"], package=pkg, module=module)
    report = generate_branch_tests("register", app, check=True, config_platforms=["web", "android", "ios"])
    notes: list[str] = []
    return _tests(results, expected_tests(bound, platform, pkg), "register", platform, pkg, report, notes)


def _expect(names, durations, message):
    keys = [("onSubmit", 1, None), ("onSubmit", 3, None), ("onSubmit", 4, None), ("onSubmit", 5, None),
            ("onSubmit", 5, "422")]
    out = []
    for (method, branch, also), name, ms in zip(keys, names, durations):
        failed = branch == 4
        out.append({"method": method, "branch": branch, "also": also, "name": name,
                    "status": "failed" if failed else "passed", "durationMs": ms,
                    "failure": {"message": message} if failed else None})
    return out


def test_the_records_of_21_2_from_gradle(native_app, tmp_path):
    cases = "".join(
        f'<testcase name="{name}" classname="{PKG}.RegisterBranchesTest" time="{sec}">'
        + (f'<failure message="{msg.replace("<", "&lt;").replace(">", "&gt;")}">trace</failure>' if msg else "")
        + "</testcase>" for name, sec, msg in ROWS)
    (tmp_path / f"TEST-{PKG}.RegisterBranchesTest.xml").write_text(f"<testsuite>{cases}</testsuite>", encoding="utf-8")
    read = runners.read_gradle_xml(tmp_path, [f"{PKG}.RegisterBranchesTest"], time.time() - 5)
    tests, missing = _native_records(native_app, "android", read[f"{PKG}.RegisterBranchesTest"])
    assert missing == []
    assert tests == _expect([n for n, _s, _m in ROWS], [12, 8, 31, 10, 823], "expected:<Login> but was:<Register>")


def test_the_records_of_21_2_from_the_result_bundle(native_app):
    def case(name, sec, msg):
        node = {"nodeType": "Test Case", "name": name, "result": "Failed" if msg else "Passed", "durationInSeconds": sec}
        if msg:
            node["children"] = [{"nodeType": "Failure Message", "name": msg}]
        return node
    names = ["test_onSubmit_branch_1()", "test_onSubmit_branch_3()", "test_onSubmit_branch_4()",
             "test_onSubmit_branch_5()", "test_onSubmit_branch_5_also_422()"]
    msg = "XCTAssertEqual failed: (\"Register\") is not equal to (\"Login\")"
    durations = [0.0124, 0.008, 0.031, 0.0096, 0.81]
    data = {"testNodes": [{"nodeType": "Test Suite", "name": "RegisterBranchesTest", "children": [
        case(n, d, msg if i == 2 else None) for i, (n, d) in enumerate(zip(names, durations))]}]}
    tests, missing = _native_records(native_app, "ios", runners.xcresult_results(data))
    assert missing == []
    assert tests == _expect(names, [12, 8, 31, 10, 810], msg)
