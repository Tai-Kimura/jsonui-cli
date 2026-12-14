"""A Kotlin unit test belongs to the innermost class whose BODY encloses it.

It used to be "the nearest `class` declared above the test", so a helper
without a body declared between two tests (`private class Holder(val a: Int)`)
took every test below it, and `android_classes` handed Gradle a `--tests`
filter for a class with no tests ("No tests found": the whole screen's run
failed). Pure text: no kotlinc, no Gradle.
"""
from __future__ import annotations

from types import SimpleNamespace

from jsonui_test_cli.unit_contracts import _kotlin_tests, _without_comments
from jsonui_test_cli.verify import runners


def _scan(text: str):
    return _kotlin_tests(_without_comments(text, nested_blocks=True))


BODYLESS = """\
package com.example.unittests

import org.junit.Test

class SampleContractTest {
    private class Stub : Source {
        override fun read(): String = "{"
    }

    @Test
    fun first() {
        val s = "}"
    }

    private class Holder(val a: Int, val b: String)

    @Test
    fun second() { }

    private data class Recorded(
        val items: List<String>,
    )

    // class Commented
    @Test fun third() { check("class Quoted { ") }
}
"""


def test_a_bodyless_helper_between_tests_takes_no_test():
    assert _scan(BODYLESS) == [
        ("SampleContractTest", "first"),
        ("SampleContractTest", "second"),
        ("SampleContractTest", "third"),
    ]


NESTED = """\
package com.example.unittests

class OuterContractTest {
    @Test fun outerOne() { }

    class InnerCases {
        @Test fun innerOne() { }
        @Test fun innerTwo() { }
    }

    @Test fun outerTwo() { }

    object Fixtures { val x = 1 }

    @Test fun outerThree() { }
}
"""


def test_a_test_inside_a_nested_class_body_takes_the_nested_name():
    assert _scan(NESTED) == [
        ("OuterContractTest", "outerOne"),
        ("InnerCases", "innerOne"),
        ("InnerCases", "innerTwo"),
        ("OuterContractTest", "outerTwo"),
        ("OuterContractTest", "outerThree"),
    ]


MIXED = """\
package com.example.unittests

class MixedContractTest {
    private class Pair2(val l: Int, val r: Int)

    @Test fun a() { }

    inner class Group {
        private class Row(val v: Int)

        @Test fun b() { }
    }

    private class Tail(val t: String)

    @Test fun c() { }
}

class Holder2(val x: Int)

@Test fun loose() { }
"""


def test_bodyless_and_nested_classes_together():
    assert _scan(MIXED) == [
        ("MixedContractTest", "a"),
        ("Group", "b"),
        ("MixedContractTest", "c"),
        (None, "loose"),
    ]


def test_gradle_gets_only_classes_that_hold_the_tests(tmp_path):
    f = tmp_path / "MixedContractTest.kt"
    f.write_text(MIXED, encoding="utf-8")
    sites = {name: cls for cls, name in _scan(MIXED)}

    def unit(case):
        return SimpleNamespace(target="T", case=case, implemented=True, sites=((str(f), sites[case]),))

    job = SimpleNamespace(expected=[], units=[unit("a"), unit("b"), unit("c"), unit("loose")])
    classes, reasons = runners.android_classes(job)
    assert classes == ["com.example.unittests.MixedContractTest", "com.example.unittests.*$Group"]
    assert reasons == {("T", "loose"): "the test is not inside a class"}


def test_swift_reads_methods_only_at_an_xctestcase_body_level():
    """The Swift side has no such shape: a Swift class always has a body, and
    `_swift_tests` brace-matches each XCTestCase subclass and reads only the
    methods at that body's own level — a helper type between two tests
    neither ends the body nor takes the tests below it."""
    from jsonui_test_cli.unit_contracts import _swift_tests
    src = """
final class SampleContractTests: XCTestCase {
    func test_a() {}
    private struct Holder { let a: Int }
    final class Helper { func test_inner() {} }
    func test_b() { let s = "class X: XCTestCase {" }
    class Nested: XCTestCase { func test_n() {} }
    func test_c() {}
}
private class Tail { func test_tail() {} }
"""
    assert _swift_tests(src) == [
        ("SampleContractTests", "test_a"),
        ("SampleContractTests", "test_b"),
        ("SampleContractTests", "test_c"),
        ("Nested", "test_n"),
    ]


STUB_BEFORE = """\
package com.example.unittests

import org.junit.Test

class ItemDetailContractTest {
    private class StubItemRepository : ItemRepository {
        var calls = 0
        override suspend fun load(id: String): Item {
            calls += 1
            return Item(id, "{name}")
        }
        override suspend fun delete(id: String) { }
    }

    private class GatedRepository(private val gate: Gate) : ItemRepository by Fake() {
        override suspend fun delete(id: String) { gate.await() }
    }

    @Test
    fun loadsTheItem() { }

    @Test
    fun deletesTheItem() { }

    private val made = Fixture()

    @Test fun keepsTheName() { }
}
"""


def test_a_test_after_a_helper_class_with_a_body_belongs_to_the_outer_class(tmp_path):
    # The helpers' bodies close before the first test, so they enclose none
    # of them: no `--tests pkg.*$StubItemRepository` (which runs nothing and
    # leaves the tests silently missing).
    assert _scan(STUB_BEFORE) == [
        ("ItemDetailContractTest", "loadsTheItem"),
        ("ItemDetailContractTest", "deletesTheItem"),
        ("ItemDetailContractTest", "keepsTheName"),
    ]
    f = tmp_path / "ItemDetailContractTest.kt"
    f.write_text(STUB_BEFORE, encoding="utf-8")
    job = SimpleNamespace(expected=[], units=[
        SimpleNamespace(target="T", case=name, implemented=True, sites=((str(f), cls),))
        for cls, name in _scan(STUB_BEFORE)])
    assert runners.android_classes(job) == (["com.example.unittests.ItemDetailContractTest"], {})
