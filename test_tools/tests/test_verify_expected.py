"""The expected tests and unit cases of a (screen, platform) (06 §5, §21.1)."""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest

from jsonui_test_cli.branch_tests import _test_file_path, generate_branch_tests
from jsonui_test_cli.unit_contracts import check_unit_contracts
from jsonui_test_cli.verify.expected import bind_screen, expected_keys, expected_tests, expected_units
from jsonui_test_cli.verify.status import generated_names
from tests._verify_project import CONFIG, SPEC, make_project, write

PACKAGE = "com.example.signup.branchtests"
MODULE = "signup_dev"
ALL = ["web", "android", "ios"]

EXPECTED = {
    "web": ("register.onSubmit", ['branch 1: data.email=""', 'branch 3: api.createUser="default"',
                                  'branch 4: api.createUser="error_409"', 'branch 5: api.createUser="error_503"',
                                  'branch 5: api.createUser="error_503" [+422 via error_422]']),
    "android": (f"{PACKAGE}.RegisterBranchesTest", ["onSubmit branch 1", "onSubmit branch 3", "onSubmit branch 4",
                                                     "onSubmit branch 5", "onSubmit branch 5 also 422"]),
    "ios": ("RegisterBranchesTest", ["test_onSubmit_branch_1", "test_onSubmit_branch_3", "test_onSubmit_branch_4",
                                     "test_onSubmit_branch_5", "test_onSubmit_branch_5_also_422"]),
}


@pytest.fixture
def app(tmp_path):
    return make_project(tmp_path / "app", generate=False, commit=False)


@pytest.mark.parametrize("platform", ALL)
def test_expected_tests(app, platform):
    bound = bind_screen("register", app, platform=platform, package=PACKAGE, module=MODULE, config_platforms=ALL)
    tests = expected_tests(bound, platform, PACKAGE)
    container, names = EXPECTED[platform]
    assert [(t.container, t.name) for t in tests] == [(container, n) for n in names]
    assert expected_keys(tests) == [
        {"method": "onSubmit", "branch": 1, "also": None}, {"method": "onSubmit", "branch": 3, "also": None},
        {"method": "onSubmit", "branch": 4, "also": None}, {"method": "onSubmit", "branch": 5, "also": None},
        {"method": "onSubmit", "branch": 5, "also": "422"}]


def _spec_with_everything():
    """note rows, a platform-limited row, alsoStatuses and harness conditions for control copies."""
    spec = copy.deepcopy(SPEC)
    branches = spec["branchContracts"]["methods"]["onSubmit"]["branches"]
    branches.append({"when": {"data.email": "x", "harness.session": "absent"}, "then": {"api": "none"},
                     "platforms": ["ios", "android"]})
    return spec


@pytest.mark.parametrize("platform", ALL)
def test_expected_names_are_the_generated_files_names(tmp_path, platform):
    app = make_project(tmp_path / "app", spec=_spec_with_everything(), generate=False, commit=False)
    write(app / "docs/screens/json/app_contracts.spec.json", {
        "type": "app_contracts_spec",
        "harnessConditions": {"session": {"values": ["present", "absent"], "default": "present",
                                          "reason": "the session decides the first screen"}}})
    report = generate_branch_tests("register", app, platform=platform, package=PACKAGE, module=MODULE,
                                   config_platforms=ALL, condition_controls=True,
                                   out_dir={"web": "tests/unit/generated"}.get(platform, "Gen"),
                                   harness_dir={"web": "tests/unit/branch-harness"}.get(platform, "Gen"))
    assert report.test_file is not None
    bound = bind_screen("register", app, platform=platform, package=PACKAGE, module=MODULE, config_platforms=ALL,
                        condition_controls=True)
    tests = expected_tests(bound, platform, PACKAGE)
    names = generated_names(report.test_file, platform, "register")
    assert {(t.container, t.name) for t in tests} == names
    if platform != "web":
        assert any(t.control for t in tests)
        assert len(expected_keys(tests)) == 6
    else:
        assert len(expected_keys(tests)) == 5


def test_no_test_file_no_names(tmp_path):
    assert generated_names(_test_file_path("register", tmp_path, "x", "web", None), "web", "register") == set()


def test_web_only_config_excludes_the_other_platforms(app):
    bound = bind_screen("register", app, platform="android", package=PACKAGE, config_platforms=["web"])
    assert not bound.applicable
    assert expected_tests(bound, "android", PACKAGE) == []


# --- unit (§5.4) ---

def test_expected_units_implemented(app):
    report = check_unit_contracts(app, project_platforms=["web"])
    units = expected_units(report, "register", "web", ["web"])
    path = str((app / "tests/unit/contracts/PasswordStrength.contract.test.ts").resolve())
    assert [(u.target, u.case, u.implemented, u.why_missing) for u in units] == [
        ("PasswordStrength", "empty_is_none", True, None), ("PasswordStrength", "letters_only_is_weak", True, None)]
    assert [tuple((str(__import__("os").path.realpath(f)), c) for f, c in u.sites) for u in units] == \
        [((path, "PasswordStrength"),)] * 2


def test_expected_units_file_removed(app):
    (app / "tests/unit/contracts/PasswordStrength.contract.test.ts").unlink()
    report = check_unit_contracts(app, project_platforms=["web"])
    units = expected_units(report, "register", "web", ["web"])
    assert [(u.implemented, u.why_missing, u.sites) for u in units] == [
        (False, "no test implements this case", ())] * 2


def test_expected_units_directory_removed(app):
    shutil.rmtree(app / "tests/unit/contracts")
    report = check_unit_contracts(app, project_platforms=["web"])
    units = expected_units(report, "register", "web", ["web"])
    assert all(not u.implemented for u in units)
    assert all(u.why_missing.startswith("unit test directory not found: ") for u in units)
    assert units[0].why_missing == report.unscannable["web"]


def test_expected_units_filtered_to_the_platform(app):
    config = copy.deepcopy(CONFIG)
    config["platforms"]["ios"] = {"root": ".", "unitTestsDir": "Tests/Unit"}
    write(app / "jui.config.json", config)
    spec = copy.deepcopy(SPEC)
    spec["unitContracts"][0]["cases"][1]["platforms"] = ["ios"]
    write(app / "docs/screens/json/register.spec.json", spec)
    report = check_unit_contracts(app, project_platforms=["web", "ios"])
    assert [u.case for u in expected_units(report, "register", "web", ["web", "ios"])] == ["empty_is_none"]
    ios = expected_units(report, "register", "ios", ["web", "ios"])
    assert [(u.case, u.implemented) for u in ios] == [("empty_is_none", False), ("letters_only_is_weak", False)]


def test_expected_units_of_app(app):
    write(app / "docs/screens/json/app_contracts.spec.json", {
        "type": "app_contracts_spec", "unitContracts": [{"target": "ApiClient", "cases": [{"name": "retries_once"}]}]})
    report = check_unit_contracts(app, project_platforms=["web"])
    units = expected_units(report, "_app", "web", ["web"])
    assert [(u.target, u.case, u.implemented) for u in units] == [("ApiClient", "retries_once", False)]
    assert [u.target for u in expected_units(report, "register", "web", ["web"])] == ["PasswordStrength"] * 2


# --- the generator's output, byte for byte, before and after bind_screen (09 L1-3) ---

GENERATED = Path(__file__).parent / "fixtures" / "verify" / "generated"


def _with_controls(tmp_path):
    """§21.1 plus a row naming a harness condition on every platform (control copies everywhere)."""
    spec = copy.deepcopy(SPEC)
    spec["branchContracts"]["methods"]["onSubmit"]["branches"].append(
        {"when": {"data.email": "x", "harness.session": "absent"}, "then": {"api": "none"}})
    app = make_project(tmp_path / "app", spec=spec, generate=False, commit=False)
    write(app / "docs/screens/json/app_contracts.spec.json", {
        "type": "app_contracts_spec",
        "harnessConditions": {"session": {"values": ["present", "absent"], "default": "present",
                                          "reason": "the session decides the first screen"}}})
    return app


def test_the_generator_output_is_byte_identical_to_the_release_before(tmp_path):
    """The files under fixtures/verify/generated were written by the generator of f9e0c68d6 (before
    bind_screen and the test-name functions were cut out) from this same input."""
    app = _with_controls(tmp_path)
    for p in ALL:
        generate_branch_tests("register", app, platform=p, package=PACKAGE, module=MODULE, config_platforms=ALL,
                              condition_controls=True, out_dir=f"out/{p}", harness_dir=f"harness/{p}")
    expected = sorted(f.relative_to(GENERATED) for f in GENERATED.rglob("*") if f.is_file())
    got = sorted(f.relative_to(app / "out") for f in (app / "out").rglob("*") if f.is_file())
    assert got == expected
    for rel in expected:
        assert (app / "out" / rel).read_bytes() == (GENERATED / rel).read_bytes(), rel


def test_web_control_copies_are_expected_and_generated(tmp_path):
    app = _with_controls(tmp_path)
    report = generate_branch_tests("register", app, platform="web", config_platforms=ALL, condition_controls=True)
    bound = bind_screen("register", app, platform="web", config_platforms=ALL, condition_controls=True)
    tests = expected_tests(bound, "web", None)
    assert any(t.control for t in tests)
    assert {(t.container, t.name) for t in tests} == generated_names(report.test_file, "web", "register")
    assert len(expected_keys(tests)) == 6
