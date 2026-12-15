"""The switched Kotlin sources compile with -Werror (07 §17.3): the fixture's RegisterViewModel.kt and
PasswordStrength.kt with every mutant behind the switch, with the type-only partners. Uses the Gradle cache's Kotlin
compiler (tests/_android_runtime: skipped without it, FAILS with JSONUI_REQUIRE_ANDROID_JARS)."""
from __future__ import annotations

import subprocess

from tests import _verify_mutator as F


def test_the_switched_kotlin_sources_compile_with_werror(tmp_path):
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    rendered = F.render_all("android", tmp_path / "work")
    files = []
    for path, text in rendered.items():
        p = tmp_path / "src" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files.append(str(p))
    files += [str(F.SOURCES / "types" / "Repositories.kt"), str(F.SOURCES / "types" / "RegisterData.kt")]
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(tmp_path / "out"), *files],
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]


SMART_CASTS = '''
    var label: String = ""

    fun smartCasts(name: String?, year: Int?, tag: String?): Int {
        var n = 0
        if (name != null) {
            label = name.uppercase()
        }
        if (year == null) return n
        if (year < 1700 || year > 2000) {
            n += 1
        }
        if (tag.isNullOrEmpty()) return n
        n += tag.length
        return n
    }

    fun pairs(labels: List<Pair<String, Int>>): List<String> =
        labels.map { (value, count) -> value + count }

    fun plain(xs: List<Int>): List<Int> =
        xs.map { it + 1 }
}
'''


def test_kotlin_smart_casts_and_expression_bodies_behind_the_switch_compile(tmp_path):
    """07 §5 and §5.7 item 5: a condition with a null check (or isNullOrEmpty) is no condition site, as the switch's
    wrap would cut the smart cast the code after it relies on; an expression body's first lambda gets no entry mark
    (a mark inside `{ (value, count) -> … }` breaks its parameters). Both compile with -Werror behind the switch."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    _vm, ps, _ext = F.PATHS["android"]
    sources = F.fixture_sources("android")
    text = sources[ps].rstrip()
    assert text.endswith("}")
    sources[ps] = text[:-1] + SMART_CASTS
    rendered = F.render_all("android", tmp_path / "work", sources=sources)
    assert ".on(" in rendered[ps] and "year < 1700" in rendered[ps]
    files = []
    for path, body in rendered.items():
        p = tmp_path / "src" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        files.append(str(p))
    files += [str(F.SOURCES / "types" / "Repositories.kt"), str(F.SOURCES / "types" / "RegisterData.kt")]
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(tmp_path / "out"), *files],
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
