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


WRAP_POSITIONS = '''
    data class Summary(val text: String = "")
    data class Entry(val ml: Int?)
    data class Item(val ml: Int)
    class Caps { fun has(n: Int): Boolean = n > 0 }
    var summary = Summary()
    var confirm: String? = null
    var noted: String = ""

    private fun show(kind: String): Pair<String, Int> = Pair(kind, kind.length)
    private fun networkOf(c: Caps): Int = if (c.has(1)) 1 else 0
    private fun word(n: Int): String = "w$n"
    private fun make(seed: Int, provider: () -> Int): String = "m" + seed + provider()
    private fun note(s: String) { noted = s }

    fun aliasCast(kind: String?): Int {
        val hasKind = !kind.isNullOrEmpty() && kind != "std"
        val (t, c) = if (hasKind) {
            show(kind)
        } else {
            Pair("", 0)
        }
        return t.length + c
    }

    fun safeCallCast(initial: Caps?): Int {
        var n = 0
        if (initial?.has(1) == true) {
            n = networkOf(initial)
        }
        return n
    }

    fun namedArgumentIf(any: Boolean) {
        summary = summary.copy(
            text = if (any) {
                word(1)
            } else "",
        )
    }

    fun lambdaLastIf(prices: List<Entry>): List<Item> {
        val valid = prices.mapNotNull { entry ->
            val ml = entry.ml
            if (ml != null && ml > 0) {
                Item(ml = ml)
            } else null
        }
        return valid
    }

    fun elseOnTheNextLine(list: List<Int>) {
        confirm = if (list.isEmpty()) null else
            make(list.size, { list.first() })
    }

    fun unitLambdas(x: String?, xs: List<Int>) {
        x?.let {
            note(it)
        }
        xs.forEachIndexed { i, v ->
            note(word(i + v))
        }
    }
}
'''


def test_kotlin_wrap_positions_behind_the_switch_compile(tmp_path):
    """07 §5: a condition that casts through a local val or a safe call is no condition site; the last statement of an
    if branch used as a value (a named argument, a lambda's last statement, a final else without braces) is no
    call_drop; a statement goes on past a line ending in `else`; a let standing alone and forEachIndexed drop their
    lambda's value, so a call there is a call_drop. All of it compiles with -Werror behind the switch."""
    from tests import _android_runtime as ar
    from tests import _toolchain as tc
    compiler_cp, target_cp = ar.classpath()
    _vm, ps, _ext = F.PATHS["android"]
    sources = F.fixture_sources("android")
    text = sources[ps].rstrip()
    assert text.endswith("}")
    sources[ps] = text[:-1] + WRAP_POSITIONS
    rendered = F.render_all("android", tmp_path / "work", sources=sources)
    body = rendered[ps]
    assert "{ note(it) }" in body and "null else\n            make(list.size, { list.first() }) }" in body
    files = []
    for path, src in rendered.items():
        p = tmp_path / "src" / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src, encoding="utf-8")
        files.append(str(p))
    files += [str(F.SOURCES / "types" / "Repositories.kt"), str(F.SOURCES / "types" / "RegisterData.kt")]
    done = subprocess.run([str(tc.JAVA), "-cp", compiler_cp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-Werror",
                           "-no-stdlib", "-cp", target_cp, "-d", str(tmp_path / "out"), *files],
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
