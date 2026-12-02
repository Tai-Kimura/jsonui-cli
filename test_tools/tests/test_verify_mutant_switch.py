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
    for path, language, mark in (
            ("android/app/src/test/java/com/example/branchtests/RegisterBranchesTest.kt", "kotlin",
             ' System.setProperty("jui.mutant.row", "RegisterBranchesTest#onSubmit branch 1");'),
            ("ios/Tests/Generated/RegisterBranchesTest.swift", "swift",
             ' UserDefaults.standard.set("RegisterBranchesTest/test_onSubmit_branch_1", forKey: "JuiMutantRow");')):
        text = (APP / path).read_text(encoding="utf-8")
        marked, missed = ms.mark_generated_tests(text, language)
        assert missed == []
        assert marked.count("\n") == text.count("\n")                     # no line is added
        heads = [line for line in marked.splitlines() if "@Test fun `" in line or "@MainActor func test" in line]
        assert len(heads) == 14 and all(("jui.mutant.row" in h) or ("JuiMutantRow" in h) for h in heads)
        assert any(h.endswith("{" + mark) for h in heads), heads[0]


def test_the_marks_of_the_unit_tests():
    kt = (APP / "android/app/src/test/java/com/example/unittests/PasswordStrengthContractTest.kt").read_text("utf-8")
    marked, missed = ms.mark_unit_tests(kt, "kotlin")
    assert missed == [] and marked.count("\n") == kt.count("\n")
    assert ' System.setProperty("jui.mutant.row", "PasswordStrengthContractTest#empty_is_none");' in marked
    assert marked.count("jui.mutant.row") == 4
    sw = (APP / "ios/Tests/Unit/ApiClientContractTests.swift").read_text("utf-8")
    marked, missed = ms.mark_unit_tests(sw, "swift")
    assert missed == [] and marked.count("\n") == sw.count("\n")
    assert marked.count("JuiMutantRow") == 2


def test_names_are_escaped_and_a_test_without_a_class_is_missed():
    assert ms.kotlin_mark("T", 'a "b" $c\\') == ' System.setProperty("jui.mutant.row", "T#a \\"b\\" \\$c\\\\");'
    k = "class T {\n    @Test fun inside() {\n    }\n}\n@Test fun loose() {\n}\n"
    marked, missed = ms.mark_unit_tests(k, "kotlin")
    assert '@Test fun inside() { System.setProperty("jui.mutant.row", "T#inside");' in marked
    assert missed == [("", "loose")]
    assert ms.swift_mark('C"', "t\\x") == ' UserDefaults.standard.set("C\\"/t\\\\x", forKey: "JuiMutantRow");'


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
