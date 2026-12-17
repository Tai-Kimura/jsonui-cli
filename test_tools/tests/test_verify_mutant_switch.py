"""The runtime switch of verify mutate and the test row marks (07 §5.7 <f>, §6).

Pure parts always run. The Kotlin switch is compiled with -Werror and run (the Gradle cache's Kotlin compiler,
tests/_android_runtime: skipped without it, FAILS with JSONUI_REQUIRE_ANDROID_JARS); the Swift switch is
type-checked with Swift 6 under both default isolations and run once (xcrun swiftc 6.2+: skipped without it,
FAILS with JSONUI_REQUIRE_DEFAULT_ISOLATION).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from jsonui_test_cli.verify import mutant_switch as ms

APP = Path(__file__).parent / "fixtures" / "verify-app"


@pytest.mark.parametrize("path,tag", [
    ("app/src/main/java/fixture/viewmodels/RegisterViewModel.kt", "a15a31"),
    ("app/src/main/java/fixture/helpers/PasswordStrength.kt", "c0f5d6"),
    ("Sources/Fixture/RegisterViewModel.swift", "cedf17"),
    ("Sources/Fixture/PasswordStrength.swift", "6e3191"),
])
def test_the_file_tags_of_the_chapter(path, tag):
    assert ms.file_tag(path) == tag and ms.switch_name(path) == f"JuiMutant_{tag}"


def test_the_control_file(tmp_path):
    p = ms.write_control(tmp_path, 7, tmp_path / "reach.txt")
    assert p == tmp_path / "switch" / "control"
    assert p.read_text(encoding="utf-8") == f"7\n{tmp_path / 'reach.txt'}\n"
    ms.write_control(tmp_path, 0, None)
    assert p.read_text(encoding="utf-8") == "0\n\n"
    assert [x.name for x in p.parent.iterdir()] == ["control"]


def test_the_web_module_and_import():
    text = ms.web_module()
    assert 'export function __jm(k)' in text and "process.env.JUI_MUTANT_REACH" in text
    assert 'const key = row + "\\t" + k;' in text
    assert ms.append_web_import("a;\n") == 'a;\nimport { __jm } from "virtual:jui-mutant";\n'
    assert ms.append_web_import("a;") == 'a;\nimport { __jm } from "virtual:jui-mutant";\n'


def test_the_kotlin_switch_text(tmp_path):
    text = ms.kotlin_switch("a15a31", tmp_path, set())
    assert text.startswith("\n// jui-verify-mutate: switch") and "private object JuiMutant_a15a31 {" in text
    assert f'java.io.File("{tmp_path}/switch/control")' in text
    assert "fun <T> pick" not in text and "fun <T> pick" in ms.kotlin_switch("a15a31", tmp_path, {"pick"})
    weird = ms.kotlin_switch("x", Path('/w/a"b$c'), set())
    assert 'java.io.File("/w/a\\"b\\$c/switch/control")' in weird


def test_the_swift_switch_text(tmp_path):
    full = ms.swift_switch("cedf17", tmp_path, {"alt", "pick"}, import_foundation=True, nonisolated=True)
    assert "\nimport Foundation\nnonisolated fileprivate enum JuiMutant_cedf17 {" in full
    assert "static func alt(" in full and "static func pick<T>" in full
    bare = ms.swift_switch("cedf17", tmp_path, set(), import_foundation=False, nonisolated=False)
    assert "import Foundation" not in bare and "\nfileprivate enum JuiMutant_cedf17 {" in bare
    assert "static func alt(" not in bare and "static func pick<T>" not in bare
    assert ms.swift_imports_foundation("import UIKit\nimport Foundation\n")
    assert not ms.swift_imports_foundation("// import Foundation later\nimport UIKit\n")
    assert ms.swift_nonisolated("swift-driver version: 1.0 Apple Swift version 6.2 (swiftlang-6.2.0.1)")
    assert ms.swift_nonisolated("Apple Swift version 6.1.2")
    assert not ms.swift_nonisolated("Apple Swift version 6.0.3") and not ms.swift_nonisolated("")


# --- 07 §6.5 row marks ---

def test_the_marks_of_the_generated_tests():
    swift_mark = (' UserDefaults.standard.register(defaults: ["JuiMutantRow": "RegisterBranchesTest/test_onSubmit_branch_1"]);'
                  ' defer { UserDefaults.standard.register(defaults: ["JuiMutantRow": ""]) };')
    for path, language, mark in (
            ("android/app/src/test/java/com/example/branchtests/RegisterBranchesTest.kt", "kotlin",
             ' System.setProperty("jui.mutant.row", "RegisterBranchesTest#onSubmit branch 1");'),
            ("ios/Tests/Generated/RegisterBranchesTest.swift", "swift", swift_mark)):
        text = (APP / path).read_text(encoding="utf-8")
        marked, got = ms.mark_generated_tests(text, language)
        assert len(got) == 14 and all(c == "RegisterBranchesTest" for c, _n in got)
        assert marked.count("\n") == text.count("\n")                     # no line is added
        heads = [line for line in marked.splitlines() if "@Test fun `" in line or "@MainActor func test" in line]
        assert len(heads) == 14 and all(("jui.mutant.row" in h) or ("JuiMutantRow" in h) for h in heads)
        assert any(h.endswith("{" + mark) for h in heads), heads[0]
        if language == "kotlin":   # the clearing rule, once, right after the class body's "{"
            assert marked.count("juiMutantRowClear") == 1
            (line,) = [x for x in marked.splitlines() if "juiMutantRowClear" in x]
            assert line.startswith("class RegisterBranchesTest") and line.endswith("{" + ms.kotlin_row_clear("", "RegisterBranchesTest"))
        else:
            assert "UserDefaults.standard.set(" not in marked


def test_the_marks_of_the_unit_tests():
    kt = (APP / "android/app/src/test/java/com/example/unittests/PasswordStrengthContractTest.kt").read_text("utf-8")
    marked, got = ms.mark_unit_tests(kt, "kotlin")
    assert len(got) == 4 and marked.count("\n") == kt.count("\n")
    # Kotlin: one rule in the class sets and clears the mark; the test bodies are not touched (07 §6.5)
    assert "{" + ms.kotlin_row_watch("", "PasswordStrengthContractTest") in marked
    assert marked.count("jui.mutant.row") == 2 and marked.count("juiMutantRowClear") == 1
    sw = (APP / "ios/Tests/Unit/ApiClientContractTests.swift").read_text("utf-8")
    marked, got = ms.mark_unit_tests(sw, "swift")
    assert len(got) == 2 and marked.count("\n") == sw.count("\n")
    assert marked.count("register(defaults: [\"JuiMutantRow\"") == 4   # the mark and its clearing, twice


def test_names_are_escaped_and_a_test_without_a_class_is_not_marked():
    assert ms.kotlin_mark("T", 'a "b" $c\\') == ' System.setProperty("jui.mutant.row", "T#a \\"b\\" \\$c\\\\");'
    k = "import org.junit.Test\n\nclass T {\n    @Test fun inside() {\n    }\n}\n@Test fun loose() {\n}\n"
    marked, got = ms.mark_unit_tests(k, "kotlin")
    assert "class T {" + ms.kotlin_row_watch("", "T") + "\n    @Test fun inside() {\n" in marked
    assert got == {("T", "inside")}                                   # loose got no mark: its reach is unknown
    assert "@Test fun loose() {\n" in marked
    assert ms.swift_mark('C"', "t\\x") == (' UserDefaults.standard.register(defaults: ["JuiMutantRow": "C\\"/t\\\\x"]);'
                                          ' defer { UserDefaults.standard.register(defaults: ["JuiMutantRow": ""]) };')


def test_a_reformatted_generated_file_gets_no_mark():
    """The heads differ from branch_tests.py's shape (a user reformatted the file): no test is marked, so every row
    of it is unknown rather than reaching nothing (07 §6.5's last item)."""
    text = (APP / "android/app/src/test/java/com/example/branchtests/RegisterBranchesTest.kt").read_text("utf-8")
    reformatted = text.replace("  @Test fun `", "    @Test\n    fun `")
    marked, got = ms.mark_generated_tests(reformatted, "kotlin")
    assert got == set() and marked == reformatted


# --- 07 §6.6 the reach record ---

@dataclass(frozen=True)
class T:
    titles: tuple = ()
    container: str = ""
    name: str = ""


def test_reading_the_reach_record(tmp_path):
    a = T(container="com.example.RegisterBranchesTest", name="onSubmit branch 1")
    b = T(container="com.example.Outer$InnerTest", name="x")
    c = T(container="com.example.Other", name="unmarked")
    rec = tmp_path / "reach.txt"
    rec.write_text("RegisterBranchesTest#onSubmit branch 1\t3\nRegisterBranchesTest#onSubmit branch 1\t-2\n"
                   "InnerTest#x\t5\n\t9\nNobody#y\t4\nbroken line\nInnerTest#x\tnope\n", encoding="utf-8")
    got = ms.read_reach(rec, [a, b, c], "android", unmarked=frozenset({c}))
    assert got[a] == ms.Reach({3, 9}, {2}) and got[b] == ms.Reach({5, 9}, set()) and got[c] is None
    assert ms.read_reach(tmp_path / "none.txt", [a], "android") == {a: None}


def test_the_marks_of_each_platform():
    assert ms.row_mark(T(titles=("register.onSubmit", 'branch 2: data.email=""')), "web") == \
        'register.onSubmit > branch 2: data.email=""'
    assert ms.row_mark(T(container="com.example.A$B", name="n"), "android") == "B#n"
    assert ms.row_mark(T(container="RegisterBranchesTest", name="test_x"), "ios") == "RegisterBranchesTest/test_x"


# --- the switches compile and work (07 §17.3) ---

def test_the_kotlin_switch_compiles_with_werror_and_reads_its_control(tmp_path):
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tag = ms.file_tag("app/src/main/java/probe/Probe.kt")
    src = tmp_path / "Probe.kt"
    src.write_text(
        "package probe\n\nfun f(x: Int): Int {\n"
        f"    JuiMutant_{tag}.on(-1)\n"
        f"    return JuiMutant_{tag}.pick(2, x + 1, x - 1)\n}}\n\n"
        "fun main() {\n"
        '    System.setProperty("jui.mutant.row", "ProbeTest#row")\n'
        '    println("F " + f(10))\n}\n' + ms.kotlin_switch(tag, tmp_path, {"pick"}), encoding="utf-8")
    out = tmp_path / "out"
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(out), str(src)],
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]

    def run(active: int, reach: Path | None) -> str:
        ms.write_control(tmp_path, active, reach)
        r = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.ProbeKt"], capture_output=True,
                           text=True, timeout=300)
        assert r.returncode == 0, r.stderr[-2000:]
        return r.stdout.strip()
    reach = tmp_path / "reach.txt"
    reach.write_text("", encoding="utf-8")
    assert run(0, reach) == "F 11"
    assert reach.read_text(encoding="utf-8").splitlines() == ["ProbeTest#row\t-1", "ProbeTest#row\t2"]
    reach.write_text("", encoding="utf-8")
    assert run(2, None) == "F 9" and reach.read_text(encoding="utf-8") == ""


def _swiftc():
    if shutil.which("xcrun") is None:
        _skip("no xcrun")
    v = subprocess.run(["xcrun", "swiftc", "--version"], capture_output=True, text=True).stdout + \
        subprocess.run(["xcrun", "swiftc", "--version"], capture_output=True, text=True).stderr
    probe = subprocess.run(["xcrun", "swiftc", "-default-isolation", "MainActor", "-typecheck", "-"], input="",
                           capture_output=True, text=True)
    if "default-isolation" in probe.stderr and probe.returncode != 0:
        _skip(f"swiftc has no -default-isolation (6.2+): {v.splitlines()[0] if v else '?'}")
    return v


def _skip(why):
    if os.environ.get("CI") or os.environ.get("JSONUI_REQUIRE_DEFAULT_ISOLATION"):
        pytest.fail(why)
    pytest.skip(why)


SWIFT_USE = """struct Model { var count = 0; var name = "a" }

final class Probe {
    var model = Model()
    func run(_ x: Int) -> Int {
        _ = JuiMutant_{tag}.on(-1);
        if JuiMutant_{tag}.alt(1, (x > 0) || true, JuiMutant_{tag}.alt(2, !(x > 0), x > 0)) {
            model.count = JuiMutant_{tag}.pick(3, 1, 2)
        }
        if JuiMutant_{tag}.on(4) {} else { model.name = JuiMutant_{tag}.pick(5, "b", "c") }
        Task { if JuiMutant_{tag}.alt(6, false, self.model.count > 0) { print("t") } }
        return model.count
    }
    nonisolated func detached() -> Bool { JuiMutant_{tag}.alt(7, true, false) }
}
"""


@pytest.mark.parametrize("isolation", ["MainActor", "nonisolated"])
def test_the_swift_switch_typechecks_under_swift_6(tmp_path, isolation):
    version = _swiftc()
    tag = "cedf17"
    src = tmp_path / "Probe.swift"
    src.write_text(SWIFT_USE.replace("{tag}", tag)
                   + ms.swift_switch(tag, tmp_path, {"alt", "pick"}, import_foundation=True,
                                     nonisolated=ms.swift_nonisolated(version)), encoding="utf-8")
    done = subprocess.run(["xcrun", "swiftc", "-typecheck", "-swift-version", "6", "-default-isolation", isolation,
                           str(src)], capture_output=True, text=True, timeout=600, cwd=tmp_path)
    assert done.returncode == 0, done.stderr[-3000:]


def test_the_swift_switch_reads_its_control_and_writes_its_reach(tmp_path):
    version = _swiftc()
    tag = "6e3191"
    main = tmp_path / "main.swift"
    main.write_text(
        'UserDefaults.standard.set("ProbeTests/test_row", forKey: "JuiMutantRow")\n'
        f"print(JuiMutant_{tag}.pick(2, \"plain\", \"mutant\"))\n"
        f"_ = JuiMutant_{tag}.on(-3)\n"
        + ms.swift_switch(tag, tmp_path, {"pick"}, import_foundation=True, nonisolated=ms.swift_nonisolated(version)),
        encoding="utf-8")
    exe = tmp_path / "probe"
    done = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-default-isolation", "MainActor", str(main), "-o",
                           str(exe)], capture_output=True, text=True, timeout=600, cwd=tmp_path)
    assert done.returncode == 0, done.stderr[-3000:]
    reach = tmp_path / "reach.txt"
    reach.write_text("", encoding="utf-8")
    ms.write_control(tmp_path, 0, reach)
    assert subprocess.run([str(exe)], capture_output=True, text=True, timeout=60).stdout.strip() == "plain"
    assert reach.read_text(encoding="utf-8").splitlines() == ["ProbeTests/test_row\t2", "ProbeTests/test_row\t-3"]
    ms.write_control(tmp_path, 2, None)
    assert subprocess.run([str(exe)], capture_output=True, text=True, timeout=60).stdout.strip() == "mutant"


def test_one_entry_for_render_schema(tmp_path):
    kt = ms.switch_body("kotlin", "app/src/main/java/fixture/viewmodels/RegisterViewModel.kt", tmp_path, {"pick"})
    assert "private object JuiMutant_a15a31 {" in kt and "fun <T> pick" in kt
    sw = ms.switch_body("swift", "Sources/Fixture/RegisterViewModel.swift", tmp_path, {"alt"},
                        source="import Foundation\n", swiftc_version="Apple Swift version 6.2")
    assert "nonisolated fileprivate enum JuiMutant_cedf17 {" in sw and "\nimport Foundation\n" not in sw
    assert ms.switch_body("ts", "src/a.ts", tmp_path, set()) == ms.WEB_IMPORT + "\n"
    with pytest.raises(ValueError):
        ms.switch_body("go", "a.go", tmp_path, set())


# --- 07 §6.5: a mark is cleared when its test ends (the review's N1) ---

KOTLIN_TWO_CLASSES = """package probe

import org.junit.After
import org.junit.Before
import org.junit.Test

class ATest {
  val field = Code.f(1)
  @Before fun before() { Code.f(2) }
  @After fun after() { Code.f(3) }
  @Test fun aOne() {
    Code.f(4)
  }
  @Test fun aTwo() {
    Code.f(5)
  }
}

class BTest {
  @Before fun before() { Code.f(6) }
  @Test fun bOne() {
    Code.f(7)
  }
}
"""


def test_kotlin_marks_are_cleared_after_each_test(tmp_path):
    """The rule marks a test from its start to its end: @Before and @After carry the test's mark, never the previous
    test's. A field runs when JUnit makes the instance, before any rule: unmarked, so it goes to every test."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tests, got = ms.mark_unit_tests(KOTLIN_TWO_CLASSES, "kotlin")
    assert got == {("ATest", "aOne"), ("ATest", "aTwo"), ("BTest", "bOne")}
    tag = ms.file_tag("app/src/main/java/probe/Code.kt")
    code = ("package probe\n\nobject Code {\n"
            f"    fun f(k: Int): Int {{ JuiMutant_{tag}.on(-k); return k }}\n}}\n\n"
            "fun main() {\n"
            "    val r = org.junit.runner.JUnitCore.runClasses(ATest::class.java, BTest::class.java)\n"
            '    println("RUN " + r.runCount + " FAIL " + r.failureCount)\n}\n' + ms.kotlin_switch(tag, tmp_path, set()))
    (tmp_path / "Code.kt").write_text(code, encoding="utf-8")
    (tmp_path / "Tests.kt").write_text(tests, encoding="utf-8")
    out = tmp_path / "out"
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(out), str(tmp_path / "Code.kt"),
                           str(tmp_path / "Tests.kt")], capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    reach = tmp_path / "reach.tsv"
    reach.write_text("", encoding="utf-8")
    ms.write_control(tmp_path, 0, reach)
    r = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.CodeKt"], capture_output=True, text=True,
                       timeout=300)
    assert "RUN 3 FAIL 0" in r.stdout, r.stdout + r.stderr[-2000:]
    lines = set(reach.read_text(encoding="utf-8").splitlines())
    assert "\t-1" in lines                                         # the field: unmarked
    assert {"ATest#aOne\t-2", "ATest#aTwo\t-2", "BTest#bOne\t-6"} <= lines   # @Before: its test's mark
    assert "\t-2" not in lines and "\t-6" not in lines
    assert "ATest#aTwo\t-3" in lines and "ATest#aTwo\t-5" in lines and "BTest#bOne\t-7" in lines
    assert "ATest#aTwo\t-6" not in lines
    a2 = T(container="probe.ATest", name="aTwo")
    b1 = T(container="probe.BTest", name="bOne")
    reached = ms.read_reach(reach, [a2, b1], "android")
    assert 6 in reached[b1].entries and 7 in reached[b1].entries   # B's @Before reaches B's test
    assert 6 not in reached[a2].entries and 2 in reached[a2].entries


KOTLIN_TEST_SHAPES = """package probe

import kotlinx.coroutines.test.runTest
import org.junit.Before
import org.junit.Test

class ShapesTest {
  @Before fun before() { Code.f(10) }
  @Test fun plain() {
    Code.f(11)
  }
  @Test
  fun `a_ticked_name`() {
    Code.f(12)
  }
  @Test
  fun `ticked_wrapped`() = runTest {
    Code.f(13)
  }
  @Test fun bare() = check(Code.f(14) == 14)
}
"""


def test_kotlin_unit_tests_of_every_head_shape_are_marked(tmp_path):
    """A backticked name, an expression body around a lambda and one with no braces get the same mark as a plain test
    (the rule, not the body, carries it), and what @Before reaches is that test's."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tests, got = ms.mark_unit_tests(KOTLIN_TEST_SHAPES, "kotlin")
    names = ["plain", "a_ticked_name", "ticked_wrapped", "bare"]
    assert got == {("ShapesTest", n) for n in names}
    tag = ms.file_tag("app/src/main/java/probe/Code.kt")
    code = ("package probe\n\nobject Code {\n"
            f"    fun f(k: Int): Int {{ JuiMutant_{tag}.on(-k); return k }}\n}}\n\n"
            "fun main() {\n"
            "    val r = org.junit.runner.JUnitCore.runClasses(ShapesTest::class.java)\n"
            '    println("RUN " + r.runCount + " FAIL " + r.failureCount)\n}\n' + ms.kotlin_switch(tag, tmp_path, set()))
    (tmp_path / "Code.kt").write_text(code, encoding="utf-8")
    (tmp_path / "Tests.kt").write_text(tests, encoding="utf-8")
    out = tmp_path / "out"
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(out), str(tmp_path / "Code.kt"),
                           str(tmp_path / "Tests.kt")], capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    reach = tmp_path / "reach.tsv"
    reach.write_text("", encoding="utf-8")
    ms.write_control(tmp_path, 0, reach)
    r = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.CodeKt"], capture_output=True, text=True,
                       timeout=300)
    assert "RUN 4 FAIL 0" in r.stdout, r.stdout + r.stderr[-2000:]
    refs = {n: T(container="probe.ShapesTest", name=n) for n in names}
    reached = ms.read_reach(reach, list(refs.values()), "android")
    for n, k in zip(names, (11, 12, 13, 14)):
        assert reached[refs[n]] is not None, n
        assert reached[refs[n]].entries == {10, k}, (n, reached[refs[n]])   # its own call and its @Before


KOTLIN_PARAMETERIZED = """package probe

import org.junit.Test
import org.junit.runner.RunWith
import org.junit.runners.Parameterized

@RunWith(Parameterized::class)
class TableTest(private val k: Int) {
  companion object {
    @JvmStatic @Parameterized.Parameters fun data(): List<Array<Any>> = listOf(arrayOf<Any>(21), arrayOf<Any>(22))
  }
  @Test fun row() {
    Code.f(k)
  }
}
"""


def test_kotlin_parameterized_tests_are_marked_by_their_declared_name(tmp_path):
    """Parameterized names its tests "row[0]", "row[1]"; the run's results drop the "[n]", so the mark is "TableTest#row"
    and the reach holds both rows' calls (not an empty reach, which would read as reaching nothing)."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tests, got = ms.mark_unit_tests(KOTLIN_PARAMETERIZED, "kotlin")
    assert got == {("TableTest", "row")}
    tag = ms.file_tag("app/src/main/java/probe/Code.kt")
    code = ("package probe\n\nobject Code {\n"
            f"    fun f(k: Int): Int {{ JuiMutant_{tag}.on(-k); return k }}\n}}\n\n"
            "fun main() {\n"
            "    val r = org.junit.runner.JUnitCore.runClasses(TableTest::class.java)\n"
            '    println("RUN " + r.runCount + " FAIL " + r.failureCount)\n}\n' + ms.kotlin_switch(tag, tmp_path, set()))
    (tmp_path / "Code.kt").write_text(code, encoding="utf-8")
    (tmp_path / "Tests.kt").write_text(tests, encoding="utf-8")
    out = tmp_path / "out"
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(out), str(tmp_path / "Code.kt"),
                           str(tmp_path / "Tests.kt")], capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    reach = tmp_path / "reach.tsv"
    reach.write_text("", encoding="utf-8")
    ms.write_control(tmp_path, 0, reach)
    r = subprocess.run([str(tc.JAVA), "-cp", f"{out}:{target_cp}", "probe.CodeKt"], capture_output=True, text=True,
                       timeout=300)
    assert "RUN 2 FAIL 0" in r.stdout, r.stdout + r.stderr[-2000:]
    assert {"TableTest#row\t-21", "TableTest#row\t-22"} <= set(reach.read_text(encoding="utf-8").splitlines())
    ref = T(container="probe.TableTest", name="row")
    assert ms.read_reach(reach, [ref], "android")[ref].entries == {21, 22}


SWIFT_TWO_CLASSES = """import XCTest
@testable import Lib

nonisolated final class ATests: XCTestCase {
    func makeSUT() -> Int { Code.f(8) }
    func helper() { _ = Code.f(9) }
    override func setUp() { _ = Code.f(2) }
    override func tearDown() { _ = Code.f(3) }
    @MainActor func test_one() {
        _ = Code.f(4)
        _ = makeSUT()
        helper()
    }
    @MainActor func test_two_async() async throws {
        try await Task.sleep(nanoseconds: 1_000_000)
        _ = Code.f(5)
    }
}

nonisolated final class BTests: XCTestCase {
    override func setUp() { _ = Code.f(6) }
    @MainActor func test_b() {
        _ = Code.f(7)
    }
}
"""


@pytest.mark.parametrize("isolation", ["MainActor.self", "nil"])
def test_swift_marks_are_cleared_after_each_test(tmp_path, isolation):
    """The register(defaults:) mark and its defer: setUp and tearDown run unmarked, an async test's mark holds across
    its await and is cleared when it ends; Swift 6 under both default isolations (a local package, no dependency)."""
    version = _swiftc()
    if shutil.which("swift") is None:
        _skip("no swift")
    tests, got = ms.mark_unit_tests(SWIFT_TWO_CLASSES, "swift")
    assert got == {("ATests", "test_one"), ("ATests", "test_two_async"), ("BTests", "test_b")}
    pkg = tmp_path / "pkg"
    (pkg / "Sources" / "Lib").mkdir(parents=True)
    (pkg / "Tests" / "LibTests").mkdir(parents=True)
    (pkg / "Package.swift").write_text(
        "// swift-tools-version:6.2\nimport PackageDescription\n"
        'let package = Package(name: "Probe", platforms: [.macOS(.v14)], targets: [\n'
        f'  .target(name: "Lib", swiftSettings: [.defaultIsolation({isolation})]),\n'
        f'  .testTarget(name: "LibTests", dependencies: ["Lib"], swiftSettings: [.defaultIsolation({isolation})])])\n',
        encoding="utf-8")
    tag = ms.file_tag("Sources/Lib/Code.swift")
    (pkg / "Sources" / "Lib" / "Code.swift").write_text(
        "nonisolated public enum Code { public static func f(_ k: Int) -> Int { _ = JuiMutant_" + tag + ".on(-k); return k } }\n"
        + ms.swift_switch(tag, tmp_path, set(), import_foundation=True, nonisolated=ms.swift_nonisolated(version)),
        encoding="utf-8")
    (pkg / "Tests" / "LibTests" / "Tests.swift").write_text(tests, encoding="utf-8")
    reach = tmp_path / "reach.tsv"
    reach.write_text("", encoding="utf-8")
    ms.write_control(tmp_path, 0, reach)
    env = dict(os.environ, http_proxy="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9")
    r = subprocess.run(["swift", "test", "--scratch-path", str(tmp_path / "build")], cwd=pkg, capture_output=True,
                       text=True, timeout=900, env=env)
    assert r.returncode == 0, (r.stdout + r.stderr)[-4000:]
    assert "warning:" not in r.stdout + r.stderr
    lines = set(reach.read_text(encoding="utf-8").splitlines())
    assert {"\t-2", "\t-3", "\t-6"} <= lines                      # setUp and tearDown: unmarked
    assert {"ATests/test_one\t-4", "ATests/test_two_async\t-5", "BTests/test_b\t-7"} <= lines
    # the helpers carry no mark of their own: what they reach goes to the test that called them (the review's X1)
    assert {"ATests/test_one\t-8", "ATests/test_one\t-9"} <= lines
    assert not any(x.endswith("\t-6") and x != "\t-6" for x in lines)


def test_kotlin_werror_names_the_warning_a_mutant_made(tmp_path):
    """The review's n1 with kotlinc itself: under -Werror the only e: line has no place, so the engine reads the w:
    lines; the place is the switched line of the mutant (07 §7.6)."""
    from jsonui_test_cli.verify import engine_android as ea
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tag = ms.file_tag("app/src/main/java/probe/W.kt")
    src = tmp_path / "W.kt"
    src.write_text("package probe\n\nfun f(x: Int): Int {\n"
                   f"    val y = JuiMutant_{tag}.pick(1, x, x + 1)!!\n"     # line 4: an unneeded !! warns
                   "    return y\n}\n" + ms.kotlin_switch(tag, tmp_path, {"pick"}), encoding="utf-8")
    # GradleStyle: kotlinc's messages in the form Gradle prints (e: / w: file://…), which the engine reads
    done = subprocess.run([str(tc.JAVA), "-Dorg.jetbrains.kotlin.cliMessageRenderer=GradleStyle", "-cp", compiler_cp,
                           "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror", "-no-stdlib", "-cp", target_cp,
                           "-d", str(tmp_path / "out"), str(src)], capture_output=True, text=True, timeout=900)
    out = done.stdout + done.stderr
    assert done.returncode != 0 and ea.KOTLIN_WERROR in out, out[-2000:]
    errs = ea.compile_errors(out, lambda real: "W.kt" if real == os.path.realpath(src) else None)
    assert [(e.path, e.line) for e in errs] == [("W.kt", 4)], out[-2000:]
    assert ea.classify(False, out, False) == "build_error"



def test_only_xctest_test_methods_get_a_mark():
    """The review's X1: _swift_tests returns every argument-less method; only test… methods without a return value
    are marked (a helper's mark would match no test, and a one-expression body would stop compiling)."""
    sw = ("import XCTest\n\nnonisolated final class T: XCTestCase {\n"
          "    func makeSUT() -> Int { 1 }\n    func helper() {}\n    func testValue() -> Int { 2 }\n"
          "    func test_a() {\n    }\n}\n")
    marked, got = ms.mark_unit_tests(sw, "swift")
    assert got == {("T", "test_a")} and marked.count("JuiMutantRow") == 2
    assert "func makeSUT() -> Int { 1 }" in marked and "func helper() {}" in marked


def test_junit5_classes_get_no_rule_and_no_mark():
    """The review's z3: a JUnit 4 rule does not run under Jupiter, so a JUnit 5 file is left unmarked (unknown)."""
    k = "import org.junit.jupiter.api.Test\n\nclass T {\n    @Test fun a() {\n    }\n}\n"
    assert ms.mark_unit_tests(k, "kotlin") == (k, set())
    assert not ms.kotlin_is_junit4("class T {\n    @org.junit.Test fun a() {\n    }\n}\n")   # qualified only
    assert not ms.kotlin_is_junit4(k)
    assert not ms.kotlin_is_junit4("import org.junit.Test\nimport org.junit.jupiter.api.Test as J\n")   # mixed
    assert ms.kotlin_is_junit4("import org.junit.*\n")
    k4 = "import org.junit.Test\n\nclass T {\n    @Test fun a() {\n    }\n}\n"
    assert ms.mark_unit_tests(k4, "kotlin")[1] == {("T", "a")}


KOTLIN_BASE_AND_SUB = """package probe

import org.junit.Test

open class BaseTest {
  @Test fun base() {
    Code.f(1)
  }
}

class SubTest : BaseTest() {
  @Test fun sub() {
    Code.f(2)
  }
}
"""


def test_a_base_class_and_its_subclass_both_marked_compile(tmp_path):
    """The review's Y1: each class gets its own rule name, so two marked classes where one extends the other compile
    under -Werror."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    tests, got = ms.mark_unit_tests(KOTLIN_BASE_AND_SUB, "kotlin")
    assert got == {("BaseTest", "base"), ("SubTest", "sub")}
    assert ms.kotlin_row_clear("", "BaseTest") != ms.kotlin_row_clear("", "SubTest")
    assert ms.kotlin_row_clear("a/T.kt", "T") != ms.kotlin_row_clear("b/T.kt", "T")   # same name, another package
    tag = ms.file_tag("app/src/main/java/probe/Code.kt")
    (tmp_path / "Code.kt").write_text("package probe\n\nobject Code {\n"
                                      f"    fun f(k: Int): Int {{ JuiMutant_{tag}.on(-k); return k }}\n}}\n"
                                      + ms.kotlin_switch(tag, tmp_path, set()), encoding="utf-8")
    (tmp_path / "Tests.kt").write_text(tests, encoding="utf-8")
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(tmp_path / "out"), str(tmp_path / "Code.kt"),
                           str(tmp_path / "Tests.kt")], capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
