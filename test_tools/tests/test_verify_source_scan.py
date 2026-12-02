"""Masking, blocks, member functions and positions from the source alone (06 §11, §12.0)."""
from __future__ import annotations

import pytest

from jsonui_test_cli.verify.source_scan import (
    blocks,
    class_bodies,
    find_method,
    mask,
    member_functions,
    to_index,
    to_record,
)

# --- positions (§12.0) ---


def test_utf16_columns_of_the_record_example():
    source = 'x\n    if (name === "山田") return;\n'
    i = to_index(source, 2, 4, "utf16-0")
    assert source[i] == "i"
    semicolon = source.index(";")
    assert to_record(source, semicolon + 1) == (2, 31)
    assert to_record(source, i) == (2, 5)


def test_emoji_is_two_utf16_units_and_kanji_three_utf8_bytes():
    source = "a😀b\n山x\n"
    assert to_index(source, 1, 3, "utf16-0") == source.index("b")
    assert to_index(source, 1, 4, "utf16-1") == source.index("b")
    assert to_record(source, source.index("b")) == (1, 4)
    assert to_index(source, 2, 4, "utf8-1") == source.index("x")


def test_column_past_the_line_end_lands_on_the_newline():
    source = "abc\ndef\n"
    assert to_index(source, 1, 99, "utf16-0") == 3
    assert to_index(source, 9, 0, "utf16-0") == len(source)


# --- mask (§11.1) ---


def test_mask_keeps_length_and_newlines():
    source = 'const a = "x{y}"; // c {\n/* d\n } */ let b = `t ${ {k: 1}.k } u`;\n'
    code = mask(source, "ts")
    assert len(code) == len(source)
    assert code.count("\n") == source.count("\n")
    assert "{" not in code.split("\n")[0]
    assert "x" not in code and " d" not in code
    # The template's expression stays code; its text does not.
    assert "{k: 1}.k" in code and "t " not in code.split("\n")[2].split("=")[1][:4]


def test_mask_ts_regex_literals():
    code = mask("const r = /a{2}\\/[/]b/g; x = 4 / 2 / 1;\nreturn /}/.test(s);\n", "ts")
    assert "{" not in code and "}" not in code
    assert "4 / 2 / 1" in code


def test_mask_ts_nested_template():
    code = mask("const s = `a ${ `b ${c}` } d`;\nf({});\n", "ts")
    assert code.split("\n")[1] == "f({});"
    assert "c" in code.split("\n")[0]


@pytest.mark.parametrize("language", ["kotlin", "swift"])
def test_mask_uses_class_scope(language):
    source = 'val s = "a { b"\n// }\n/* { /* } */ */\nfun f() {}\n'
    code = mask(source, language)
    assert len(code) == len(source)
    assert code.count("{") == 1 and code.count("}") == 1


# --- blocks (§11.2) ---

TS = """export class A extends B {
  x = 1;
  async run(): Promise<void> {
    if (a) {
      f();
    } else if (b) {
      g();
    } else {
      h();
    }
    switch (k) {
      default: break;
    }
    for (const i of xs) {
    }
    do {
    } while (c);
    try {
    } catch (e) {
    } finally {
    }
    xs.forEach((x) => {
    });
  }
  get v(): number {
    return 1;
  }
  tap = async (e: E): Promise<void> => {
  };
}
function top(a: number) {
}
"""


def _kinds(source, language):
    code = mask(source, language)
    return [(b.kind, b.name) for b in blocks(code, language)]


def test_ts_kinds():
    assert _kinds(TS, "ts") == [
        ("type", "A"), ("func", "run"), ("if-then", None), ("if-then", None), ("if-else", None),
        ("switch-body", None), ("loop", None), ("loop", None), ("try-body", None), ("catch", None),
        # An arrow body passed as an argument stays a closure: after "=>" a type literal needs
        # one of > | & [ after its "}", not ")" or "," (06 §11.2 step 2).
        ("finally", None), ("closure", None), ("func", "v"), ("func", "tap"), ("func", "top")]


def test_arrow_bodies_passed_as_arguments_are_closures():
    src = """class A {
  run(): void {
    f((x) => {
      g(x);
    }, y);
  }
  load(): Promise<(x: number) => { ok: boolean }> {
    return h();
  }
  pick(): (x: number) => { ok: boolean } {
    return k;
  }
}
"""
    kinds = _kinds(src, "ts")
    assert ("closure", None) in kinds
    assert ("func", "load") in kinds and ("func", "pick") in kinds


KOTLIN = """class RegisterViewModel(private val useCase: UseCase) : ViewModel() {
    private fun onSubmit() {
        if (a) {
            f()
        } else {
            g()
        }
        val x = when (k) {
            1 -> {
                h()
            }
            else -> {
            }
        }
        for (i in xs) {
        }
        try {
        } catch (e: Exception) {
        } finally {
        }
        scope.launch {
        }
    }
    val y: Int
        get() {
            return 1
        }
    companion object {
    }
}
"""


def test_kotlin_kinds():
    assert _kinds(KOTLIN, "kotlin") == [
        ("type", "RegisterViewModel"), ("func", "onSubmit"), ("if-then", None), ("if-else", None),
        ("switch-body", None), ("switch-case", None), ("switch-default", None), ("loop", None),
        ("try-body", None), ("catch", None), ("finally", None), ("closure", None),
        ("member", None), ("type", "Companion")]


SWIFT = """final class VM {
    func onSubmit() {
        guard ready else { return }
        if a {
        } else {
        }
        switch k {
        default:
            break
        }
        repeat {
        } while c
        do {
        } catch {
        }
        task = Task { @MainActor in
        }
    }
    init(x: Int) {
    }
    var v: Int {
        1
    }
}
extension VM {
    func more() {
    }
}
"""


def test_swift_kinds():
    assert _kinds(SWIFT, "swift") == [
        ("type", "VM"), ("func", "onSubmit"), ("guard-else", None), ("if-then", None), ("if-else", None),
        ("switch-body", None), ("loop", None), ("try-body", None), ("catch", None), ("closure", None),
        ("func", "init"), ("member", None), ("type", "VM"), ("func", "more")]


def test_head_continues_over_a_wrapped_condition():
    source = "class A {\n  f() {\n    if (a &&\n        b) {\n    }\n  }\n}\n"
    code = mask(source, "ts")
    b = [x for x in blocks(code, "ts") if x.kind == "if-then"][0]
    assert source[b.head_start:].startswith("if (a &&")


def test_unclosed_brace_is_dropped():
    assert [b.kind for b in blocks(mask("class A {\n  f() {\n", "ts"), "ts")] == []


# --- member functions (§11.3) ---


def _members(source, language, cls):
    code = mask(source, language)
    bl = blocks(code, language)
    return code, bl, member_functions(source, code, bl, cls, language)


def test_overloads_are_kept():
    source = "class A {\n  fun f() {\n  }\n  fun f(x: Int, y: (Int) -> Unit) {\n  }\n}\n"
    code, bl, members = _members(source, "kotlin", "A")
    assert [(m.name, m.start_line, m.end_line, m.via) for m in members] == [
        ("f", 2, 3, "function"), ("f", 4, 5, "function")]
    notes = []
    picked = find_method(members, source, code, bl, "A", "kotlin", "f", 2, None, notes=notes)
    assert picked.start_line == 4 and notes == []
    picked = find_method(members, source, code, bl, "A", "kotlin", "f", None, None, notes=notes)
    assert picked.start_line == 2 and notes == ["f is overloaded; the first declaration was taken"]


def test_kotlin_expression_body():
    source = ("class A {\n    fun one(): Int = 1\n    fun two(x: Int): Map<String, Int> =\n"
              "        mapOf(\"a\" to x)\n\n    val z = 3\n    fun three() {\n    }\n}\n")
    _code, _bl, members = _members(source, "kotlin", "A")
    assert [(m.name, m.start_line, m.end_line, m.via) for m in members] == [
        ("one", 2, 2, "expression-body"), ("two", 3, 4, "expression-body"), ("three", 7, 8, "function")]


def test_swift_extension_members():
    _code, bl, members = _members(SWIFT, "swift", "VM")
    assert len(class_bodies(bl, "VM", "swift")) == 2
    assert [m.name for m in members] == ["onSubmit", "init", "more"]


# --- find_method (§11.3, §11.4) ---

CALLBACKS = """final class VM {
    init() {
        data.onRetryTap = { [weak self] in
            self?.retry()
        }
        data.onBoth = {
            self.a()
            self.b()
        }
        data.onSame = { self?.retry(); self?.retry() }
    }
    private func retry() {
    }
    private func a() {
    }
    private func b() {
    }
}
"""


def _find(name, alias=None, language="swift", source=CALLBACKS):
    code, bl, members = _members(source, language, "VM")
    return find_method(members, source, code, bl, "VM", language, name, None, alias)


def test_alias():
    e = _find("onRetryTap", alias="retry")
    assert (e.name, e.via, e.start_line) == ("onRetryTap", "alias", 12)
    assert _find("onRetryTap", alias="nothere") is None


def test_callback_one_hop():
    e = _find("onRetryTap")
    assert (e.name, e.via, e.start_line, e.end_line) == ("onRetryTap", "callback-one-hop", 12, 13)
    e = _find("onSame")
    assert e.via == "callback-one-hop"


def test_callback_closure():
    e = _find("onBoth")
    assert (e.via, e.start_line, e.end_line) == ("callback-closure", 6, 9)


def test_not_found():
    assert _find("onMissing") is None
    source = CALLBACKS.replace("data.onRetryTap", "x.onRetryTap").replace("data.onSame = {", "data.onRetryTap = {")
    assert _find("onRetryTap", source=source) is None   # wired twice: not one


def test_ts_does_not_follow_callbacks():
    source = "class VM {\n  init() {\n    this.onTap = () => { this.go(); };\n  }\n  go() {\n  }\n}\n"
    assert _find("onTap", language="ts", source=source) is None
    assert _find("go", language="ts", source=source).name == "go"


def test_kotlin_init_and_constructor_are_not_members():
    source = ("class A(val x: Int) {\n    init {\n        y()\n    }\n    constructor() : this(1) {\n    }\n"
              "    fun y() {\n    }\n}\n")
    _code, _bl, members = _members(source, "kotlin", "A")
    assert [m.name for m in members] == ["y"]


# --- TypeScript type literals in a signature (amended §11.2 step 2) ---


def _methods(source):
    code = mask(source, "ts")
    bl = blocks(code, "ts")
    return [(m.name, m.start_line, m.end_line) for m in member_functions(source, code, bl, "A", "ts")], bl


@pytest.mark.parametrize("head", [
    "async load(): Promise<{ ok: boolean }> {",
    "load(): { ok: boolean } {",
    "pick<T extends { id: string }>(x: T): void {",
    "load(): Promise<Array<{ ok: boolean } | null>> {",
])
def test_type_literal_in_a_signature(head):
    source = f"class A {{\n  {head}\n    if (x) {{\n      y();\n    }}\n  }}\n}}\n"
    members, bl = _methods(source)
    name = head.split("(")[0].split("<")[0].split()[-1]
    assert members == [(name, 2, 6)]
    literal = [b for b in bl if b.open > source.index(head) and b.close < source.index(head) + len(head)]
    assert literal and all(b.kind == "member" for b in literal)


def test_a_property_type_literal_stops_at_the_line():
    source = "class A {\n  opts: { a: number }\n  run() {\n  }\n}\n"
    members, _bl = _methods(source)
    assert members == [("run", 3, 4)]


# --- rules 6 and 7 (amended §11.2) ---


@pytest.mark.parametrize("language,line,kind", [
    ("kotlin", "1 -> if (a) {", "if-then"),
    ("kotlin", "else -> when (y) {", "switch-body"),
    ("swift", "case .a: if x {", "if-then"),
    ("swift", "default: switch y {", "switch-body"),
    ("ts", "case 1: if (x) {", "if-then"),
    ("ts", "default: switch (y) {", "switch-body"),
])
def test_if_and_switch_after_an_entry(language, line, kind):
    source = f"x {{\n{line}\n}}\n}}\n"
    code = mask(source, language)
    got = [b.kind for b in blocks(code, language)]
    assert got[1] == kind


@pytest.mark.parametrize("head,name", [
    ("f(): (x: number) => { ok: boolean } {", "f"),
    ("f(): [{ a: 1 }] {", "f"),
    ("f(): keyof { a: 1; b: 2 } {", "f"),
])
def test_more_type_literals(head, name):
    source = f"class A {{\n  {head}\n    if (x) {{\n      y();\n    }}\n  }}\n}}\n"
    members, _bl = _methods(source)
    assert members == [(name, 2, 6)]


def test_an_arrow_property_does_not_swallow_the_next_method():
    source = "class A {\n  handler = (x) => {\n    go(x);\n  }\n  run() {\n    if (a) {\n    }\n  }\n}\n"
    members, _bl = _methods(source)
    assert ("run", 5, 8) in members
    assert ("handler", 2, 4) in members


def test_tsx_closing_tag_is_no_regex():
    source = "function A() {\n  return <p>{a}</p>;\n}\nfunction B() {\n  if (x) {\n  }\n}\n"
    code = mask(source, "ts", tsx=True)
    assert [b.name for b in blocks(code, "ts") if b.kind == "func"] == ["A", "B"]


def test_an_arrow_property_return_type_literal():
    source = ("class A {\n  parse = (s: string): { ok: boolean } => {\n    if (s) {\n      g();\n    }\n"
              "    return { ok: true };\n  }\n}\n")
    members, _bl = _methods(source)
    assert members == [("parse", 2, 7)]
