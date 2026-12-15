"""Android's coverage readers (06 §8.2, §12.3, §21.4): JaCoCo's lines and the source blocks into arms."""
from __future__ import annotations

from pathlib import Path

import pytest

from jsonui_test_cli.verify import coverage
from jsonui_test_cli.verify.unexecuted import android_arms, finish
from tests.test_verify_unexecuted import KOTLIN, KT_PATH, by_owner, method_extents, summary
from tests.test_verify_unexecuted import android_arms as expected_arms

#: 06 §21.4: line nr -> (mi, ci, mb, cb)
LINES = {5: (1, 3, 1, 1), 6: (0, 4, 0, 0), 7: (0, 3, 0, 2), 8: (0, 6, 0, 0), 9: (0, 1, 0, 0), 11: (0, 8, 0, 0),
         13: (0, 5, 0, 0), 14: (0, 6, 1, 1), 15: (0, 2, 0, 0), 16: (0, 4, 1, 1), 17: (0, 6, 1, 1), 18: (4, 0, 0, 0),
         21: (3, 0, 0, 0), 24: (0, 1, 0, 0)}


def _key(a):
    return (a.start, a.end, a.kind, a.precision, a.count, a.origin)


def test_the_arms_of_the_acceptance_input():
    extents = method_extents(KOTLIN, "kotlin", "RegisterViewModel", KT_PATH)
    got = android_arms(KT_PATH, KOTLIN, LINES, extents)
    assert sorted(map(_key, got)) == sorted(map(_key, expected_arms()))


def test_the_branches_and_extent_of_the_acceptance_input():
    extents = method_extents(KOTLIN, "kotlin", "RegisterViewModel", KT_PATH)
    ext, branches, notes = finish(android_arms(KT_PATH, KOTLIN, LINES, extents), extents, {KT_PATH: KOTLIN}, "kotlin")
    assert by_owner(ext) == {("method", "onSubmit"): (4, 24, True, 4, 1)}
    assert summary(branches) == [
        (5, "line-partial", "line", [], None),
        (14, "line-partial", "line", [], "compiler"),
        (17, "line-partial", "line", [], "compiler"),
        (18, "switch-default", "arm", ["logging"], "logging"),
        (20, "catch", "arm", ["defensive"], "unreachable")]
    assert branches[0]["id"] == "21d6dcbe12b9ae16ac78cad431131b4edd06e86f"
    assert notes == []


def _jacoco(lines: dict) -> str:
    rows = "".join(f'<line nr="{n}" mi="{v[0]}" ci="{v[1]}" mb="{v[2]}" cb="{v[3]}"/>' for n, v in sorted(lines.items()))
    return ('<?xml version="1.0" encoding="UTF-8"?><report name="app">'
            '<package name="com/example/signup/viewmodels"><sourcefile name="RegisterViewModel.kt">'
            f'{rows}</sourcefile></package></report>')


def _ctx(tmp_path: Path):
    src = tmp_path / "android/app/src/main/java"
    vm = src / "com/example/signup/viewmodels/RegisterViewModel.kt"
    vm.parent.mkdir(parents=True)
    vm.write_text(KOTLIN, encoding="utf-8")
    return coverage.CoverageContext(str(tmp_path.resolve()), (src.resolve(),), [vm.resolve()], True), vm


def test_the_report_is_read_per_file(tmp_path):
    ctx, vm = _ctx(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "jacoco.xml").write_text(_jacoco(LINES), encoding="utf-8")
    got = coverage.check_viewmodel(coverage.read_android(out, ctx), ctx)
    assert got.measured and got.reason is None
    (fc,) = got.files.values()
    assert fc.path == KT_PATH and fc.executed_lines == 12 and fc.raw[5] == (1, 3, 1, 1)


def test_an_all_zero_report_is_not_measured(tmp_path):
    ctx, _vm = _ctx(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    (out / "jacoco.xml").write_text(_jacoco({n: (v[0] + v[1], 0, v[2] + v[3], 0) for n, v in LINES.items()}),
                                    encoding="utf-8")
    got = coverage.read_android(out, ctx)
    assert not got.measured
    assert got.reason == ("the JaCoCo report is all zero — Robolectric needs isIncludeNoLocationClasses = true, "
                          "or jacoco.classDirs does not match the classes that ran")


def test_without_a_report(tmp_path):
    ctx, _vm = _ctx(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    exec_path = tmp_path / "missing.exec"
    assert coverage.read_android(out, ctx, exec_path=exec_path).reason == (
        f"no JaCoCo execution data at {exec_path} — enable unit-test coverage for the variant "
        "or correct test.verify.android.jacoco.exec")
    exec_path.write_bytes(b"x")
    assert coverage.read_android(out, ctx, exec_path=exec_path).reason == (
        "the JaCoCo report was not written (see the Gradle log)")
    (out / "jacoco-unavailable.txt").write_text("the jacoco plugin is not applied to :app", encoding="utf-8")
    assert coverage.read_android(out, ctx, exec_path=exec_path).reason == "the jacoco plugin is not applied to :app"


# --- the runner's parts (06 §6.4, §7.1) ---

import os  # noqa: E402
import time  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from jsonui_test_cli.verify import runners  # noqa: E402

FQ = "com.example.branchtests.RegisterBranchesTest"


def _cfg(**raw):
    base = {"task": ":app:testDebugUnitTest", "gradleArgs": [], "resultsDir": "app/build/test-results/testDebugUnitTest",
            "jacoco": {"exec": "x.exec", "classDirs": []}}
    base.update(raw)
    return SimpleNamespace(raw=base, cwd=Path("/app/android"), source_roots=())


def test_the_argv():
    """06 §6.4: a screen's Gradle names its test task only (no init script, no report task); the reports' Gradle
    names jsonuiVerifyJacocoReports only (no test task)."""
    assert runners.android_argv(_cfg(), [FQ, "com.example.u.*$Inner"]) == [
        "./gradlew", "--continue", "--no-build-cache",
        ":app:testDebugUnitTest", "--rerun", "--tests", FQ, "--tests", "com.example.u.*$Inner"]
    assert runners.android_argv(_cfg(gradleArgs=["--offline"], task=":testDebugUnitTest"), [FQ], rerun=False) == [
        "./gradlew", "--offline", "--continue", "--no-build-cache", ":testDebugUnitTest", "--tests", FQ]
    assert runners.android_reports_argv(_cfg(gradleArgs=["--offline"]), Path("/run")) == [
        "./gradlew", "--offline", "--continue", "--no-build-cache", "--init-script", "/run/android/verify.init.gradle",
        ":app:jsonuiVerifyJacocoReports"]
    assert runners.android_reports_task(":") == ":jsonuiVerifyJacocoReports"
    assert runners.android_reports_task(":lib:core") == ":lib:core:jsonuiVerifyJacocoReports"


def test_the_xml_of_this_run_only(tmp_path):
    started = time.time()
    (tmp_path / f"TEST-{FQ}.xml").write_text(
        f'<testsuite><testcase classname="{FQ}" name="onSubmit branch 1[35]" time="0.25"/>'
        f'<testcase classname="{FQ}" name="onSubmit branch 2" time="1.0045"><failure message="  expected done  ">'
        'trace</failure></testcase>'
        f'<testcase classname="{FQ}" name="onSubmit branch 3"><error>boom</error></testcase>'
        f'<testcase classname="{FQ}" name="onSubmit branch 4"><skipped/></testcase></testsuite>', encoding="utf-8")
    old = tmp_path / "TEST-com.example.Old.xml"
    old.write_text("<testsuite/>", encoding="utf-8")
    os.utime(old, (started - 60, started - 60))
    got = runners.read_gradle_xml(tmp_path, [FQ, "com.example.Old", "com.example.Missing"], started)
    assert got["com.example.Old"] is None and got["com.example.Missing"] is None
    rows = got[FQ]
    assert [(r.name, r.reported, r.status, r.duration_ms, r.failure) for r in rows] == [
        ("onSubmit branch 1", "onSubmit branch 1[35]", "passed", 250, None),
        ("onSubmit branch 2", "onSubmit branch 2", "failed", 1005, "expected done"),
        ("onSubmit branch 3", "onSubmit branch 3", "failed", None, "boom"),
        ("onSubmit branch 4", "onSubmit branch 4", "skipped", None, None)]
    assert {r.container for r in rows} == {FQ} and all(r.file is None for r in rows)


def test_a_nested_class_is_found_by_its_pattern(tmp_path):
    (tmp_path / "TEST-com.example.u.Outer$Inner.xml").write_text(
        '<testsuite><testcase classname="com.example.u.Outer$Inner" name="nested_runs"/></testsuite>', encoding="utf-8")
    got = runners.read_gradle_xml(tmp_path, ["com.example.u.*$Inner"], time.time() - 5)
    assert [r.reported for r in got["com.example.u.*$Inner"]] == ["nested_runs"]


def test_the_classes_of_a_pair(tmp_path):
    flat = tmp_path / "Flat.kt"
    flat.write_text("// package wrong.one\npackage com.example.u\n\nclass FlatTest {\n}\n", encoding="utf-8")
    nested = tmp_path / "Nested.kt"
    nested.write_text("package com.example.u\n\nclass Outer {\n    class InnerTest {\n    }\n}\n", encoding="utf-8")
    unit = lambda case, sites: SimpleNamespace(target="T", case=case, implemented=True, sites=sites)  # noqa: E731
    job = SimpleNamespace(expected=[SimpleNamespace(container=FQ)],
                          units=[unit("a", ((str(flat), "FlatTest"),)), unit("b", ((str(nested), "InnerTest"),)),
                                 unit("c", ((str(flat), None),)), unit("d", ((str(flat), "FlatTest"),))])
    classes, reasons = runners.android_classes(job)
    assert classes == [FQ, "com.example.u.FlatTest", "com.example.u.*$InnerTest"]
    assert reasons == {("T", "c"): "the test is not inside a class"}


def test_gradle_and_agp_that_do_not_work_together():
    err = ("Execution failed for task ':app:testDebugUnitTest'.\n> Querying the mapped value of map(java.io.File task "
           "':app:testDebugUnitTest' property 'jacocoCoverageOutputFile' …) before task ':app:testDebugUnitTest' has "
           "completed is not supported\n")
    assert runners.gradle_agp_mismatch(err)
    assert not runners.gradle_agp_mismatch("jacocoCoverageOutputFile\nis not supported\n")
    assert runners.GRADLE_AGP_HINT.startswith(" — the project's Gradle and Android Gradle Plugin versions")


# --- the fixture files of 06 §19.3 ---

FIX = Path(__file__).parent / "fixtures" / "verify" / "android"


def test_the_fixture_files(tmp_path):
    assert (FIX / "RegisterViewModel.kt").read_text(encoding="utf-8") == KOTLIN
    src = tmp_path / "android/app/src/main/java"
    vm = src / "com/example/signup/viewmodels/RegisterViewModel.kt"
    vm.parent.mkdir(parents=True)
    vm.write_text((FIX / "RegisterViewModel.kt").read_text(encoding="utf-8"), encoding="utf-8")
    ctx = coverage.CoverageContext(str(tmp_path.resolve()), (src.resolve(),), [vm.resolve()], True)
    out = tmp_path / "out"
    out.mkdir()
    (out / "jacoco.xml").write_bytes((FIX / "jacoco.xml").read_bytes())
    (fc,) = coverage.read_android(out, ctx).files.values()
    assert fc.path == KT_PATH and fc.executed_lines == 12 and fc.raw == LINES
    fq = "com.example.signup.branchtests.RegisterBranchesTest"
    rows = runners.read_gradle_xml(FIX, [fq], 0)[fq]
    assert [(r.reported, r.status, r.duration_ms) for r in rows][-1] == ("onSubmit branch 5 also 422", "passed", 823)
    assert rows[2].failure == "expected:<Login> but was:<Register>"


# --- the review's N6: a one-line when entry and its line's line arm share a range (06 §12.5 4 and 6) ---

WHEN = """class A {
    fun f(x: Int, m: String?) {
        when (x) {
            1 -> Log.w("t", m ?: "none")
        }
    }
}
"""


@pytest.mark.parametrize("entry,total,unexecuted,shown", [
    ((0, 6, 1, 1), 2, 2, [("line-partial", "line", None), ("line-partial", "line", None)]),
    ((6, 0, 0, 0), 0, 0, [("switch-case", "arm", "logging")]),
])
def test_a_when_entry_and_its_line_arm(entry, total, unexecuted, shown):
    """Counted apart by precision; a suppressed entry never makes armsUnexecuted exceed armsTotal."""
    path = "android/A.kt"
    extents = method_extents(WHEN, "kotlin", "A", path, contracted=("f",))
    lines = {3: (0, 4, 1, 1), 4: entry, 6: (0, 1, 0, 0)}
    ext, branches, notes = finish(android_arms(path, WHEN, lines, extents), extents, {path: WHEN}, "kotlin")
    (e,) = ext
    assert (e["armsTotal"], e["armsUnexecuted"]) == (total, unexecuted)
    assert e["armsUnexecuted"] <= e["armsTotal"]
    assert [(b["kind"], b["precision"], (b["suppressed"] or {}).get("rule")) for b in branches] == shown
    assert notes == []


# --- the recheck: one file name in two packages is told apart by the report's package (06 §8.2 step 3) ---

def test_a_file_name_in_two_packages_goes_to_the_reports_package(tmp_path):
    src = tmp_path / "android/app/src/main/java"
    for pkg in ("a", "b"):
        f = src / "com/example" / pkg / "RegisterViewModel.kt"
        f.parent.mkdir(parents=True)
        f.write_text(f"package com.example.{pkg}\n\nclass RegisterViewModel {{\n    fun f() = {pkg!r}\n}}\n",
                     encoding="utf-8")
    ctx = coverage.CoverageContext(str(tmp_path.resolve()), (src.resolve(),), [], True)
    out = tmp_path / "out"
    out.mkdir()

    def report(package: str) -> str:
        return ('<report name="r"><package name="%s"><sourcefile name="RegisterViewModel.kt">'
                '<line nr="4" mi="0" ci="3" mb="0" cb="0"/></sourcefile></package></report>' % package)

    (out / "jacoco.xml").write_text(report("com/example/b"), encoding="utf-8")
    got = coverage.read_android(out, ctx)
    assert [fc.path for fc in got.files.values()] == ["android/app/src/main/java/com/example/b/RegisterViewModel.kt"]
    assert got.files[next(iter(got.files))].raw == {4: (0, 3, 0, 0)} and not getattr(got, "notes", [])

    # a package that holds neither: not resolved (and counted), the report's other files still are
    other = src / "com/example/b/Other.kt"
    other.write_text("package com.example.b\n\nclass Other {\n    fun g() = 1\n}\n", encoding="utf-8")
    (out / "jacoco.xml").write_text(report("com/example/c").replace(
        "</report>", '<package name="com/example/b"><sourcefile name="Other.kt"><line nr="4" mi="0" ci="1" mb="0" '
                     'cb="0"/></sourcefile></package></report>'), encoding="utf-8")
    got = coverage.read_android(out, ctx)
    assert [fc.path for fc in got.files.values()] == ["android/app/src/main/java/com/example/b/Other.kt"]
    assert got.notes == ["jacoco: 1 source file(s) could not be resolved"]
