"""Kotlin conditions whose smart cast the switch would cut (07 §5), the recovery that still follows the identifier
when the line has sites of its own (07 §7.6 step 1), and Kotlin expression-body functions, whose first lambda's "{"
is no function body (§5.7 item 5).

The switch wraps a condition in an `if` expression — `if ((if (on(k)) (!(c)) else (c)))` — for every condition
operator. Kotlin carries no smart cast through the value of an `if` expression, so code after `item != null`,
`year == null` or `s.isNullOrEmpty()` that relies on the cast no longer builds, and the baseline build fails.
"""
from __future__ import annotations

import re

import pytest

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify import source_scan
from jsonui_test_cli.verify.mutate_types import CompileError

from tests import _verify_mutator as F

KT = "app/src/main/java/x/XViewModel.kt"
SW = "Sources/X/XViewModel.swift"


def _sites(path: str, language: str, text: str) -> list[tuple[int, str, str]]:
    sf = M.analyse(path, text, language)
    areas = [(f.body_open, f.body_close) for f in sf.functions]
    return [(sf.line_of(s.start), s.operator, s.before) for s in M.find_sites(sf, areas)]


def _conditions(path: str, language: str, text: str) -> list[tuple[int, str, str]]:
    return [x for x in _sites(path, language, text) if x[1] in M.CONDITION_OPERATORS]


def _kt(body: str) -> str:
    return "class XViewModel {\n    fun run(item: Item?, year: Int?, s: String?, n: Int) {\n" + body + "    }\n}\n"


# --- 07 §5: no condition site on a Kotlin condition that smart-casts ---

@pytest.mark.parametrize("cond", [
    "item != null",                       # the ticket's first shape
    "year == null",                       # the ticket's second shape (an early return)
    "null != item",
    "item !== null",
    "item === null",
    "item != null && item.ok",
    "n > 3 && year != null",
    "n > 3 || item == null",
    "s.isNullOrEmpty()",
    "!s.isNullOrBlank()",
    "s?.isNullOrEmpty() == true",
], ids=["ne", "eq", "null-left", "ne3", "eq3", "and-after", "and-before", "or", "isNullOrEmpty", "isNullOrBlank",
        "safe-call"])
def test_a_kotlin_condition_with_a_null_check_has_no_condition_site(cond):
    text = _kt(f"        if ({cond}) return\n        use(item)\n")
    assert _conditions(KT, "kotlin", text) == []
    # the statements around it keep theirs
    assert ("call_drop" in {op for _l, op, _b in _sites(KT, "kotlin", text)})


def test_the_tickets_three_shapes():
    text = _kt("        if (item != null) {\n"
               "            updated = updated.copy(name = item.displayName)\n"
               "        }\n"
               "        if (year == null) return\n"
               "        if (year < 1700 || year > current) {\n"
               "            warn()\n"
               "        }\n")
    conds = _conditions(KT, "kotlin", text)
    # `year < 1700 || year > current` relies on the cast but has no null check itself: its own sites stay (the
    # wrap of this condition cuts nothing after it)
    assert {line for line, _op, _b in conds} == {7}
    assert {op for _l, op, _b in conds} == {"cond_negate", "rel_swap", "logic_swap"}
    assert [op for line, op, _b in _sites(KT, "kotlin", text) if line == 4] == ["field_drop", "field_drop"]


@pytest.mark.parametrize("cond", ["n > 3", "n == 3 && ready", "name.isEmpty()", "nullable", "isNull(n)"])
def test_a_condition_without_a_null_check_keeps_its_sites(cond):
    text = _kt(f"        if ({cond}) return\n        use(item)\n")
    assert "cond_negate" in {op for _l, op, _b in _conditions(KT, "kotlin", text)}


def test_a_status_literal_in_a_null_checked_condition_stays():
    """literal wraps the number alone: no smart cast is cut, so it stays (07 §5.3.6)."""
    text = _kt("        if (item != null && item.status == 404) return\n        use(item)\n")
    ops = [(op, b) for _l, op, b in _sites(KT, "kotlin", text)]
    assert ("literal", "404") in ops and not [o for o, _b in ops if o in M.CONDITION_OPERATORS]


def test_swift_keeps_its_condition_sites():
    """Swift has no smart cast: `x != nil` wrapped still builds (`x!` is a force unwrap either way), and `if let` /
    `guard let` bind, which _treatable already leaves out."""
    text = ("final class XViewModel {\n    func run(item: Item?) {\n        if item != nil {\n"
            "            use(item!)\n        }\n        guard let it = item else { return }\n        use(it)\n    }\n}\n")
    conds = _conditions(SW, "swift", text)
    assert [(line, op) for line, op, _b in conds] == [(3, "cond_negate")]


def test_typescript_keeps_its_condition_sites():
    text = ("export class XViewModel {\n  run(item: Item | null) {\n    if (item !== null) {\n"
            "      this.use(item.name);\n    }\n  }\n}\n")
    assert "cond_negate" in {op for _l, op, _b in _conditions("src/XViewModel.ts", "ts", text)}


# --- 07 §7.6 step 1: the identifier search runs with the sites on the line too ---

def _board(text: str, method: str = "run"):
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {method: {}}}}
    plan = M.plan_scopes(F.job("android", spec, [KT]), sources={KT: text})
    return M.Board({"x": plan}, {"x": [method]})


def test_recover_step1_drops_the_wrapped_condition_above_a_line_with_its_own_sites(monkeypatch):
    """With the rule off (a shape it misses), the build fails on a line that has a field_drop of its own; step 1
    drops that and the condition above it whose identifier the error names, so step 2 does not take the function."""
    monkeypatch.setattr(M, "_KOTLIN_NULL_CHECK", re.compile(r"(?!x)x"))
    text = ("class XViewModel {\n    fun run(item: Item?) {\n        if (item != null) {\n"
            "            updated = updated.copy(name = item.displayName)\n        }\n        other()\n    }\n}\n")
    board = _board(text)
    rendered = board.render()[KT].split("\n")
    sf = board.files[KT]
    conds = {k for k, s in board.by_k.items() if s.operator in M.CONDITION_OPERATORS}
    on_line = {k for k, s in board.by_k.items() if sf.line_of(s.start) == 4}
    other = {k for k, s in board.by_k.items() if sf.line_of(s.start) == 6}
    assert conds and on_line and other
    col = rendered[3].index("item.displayName") + len("item") + 1    # Kotlin points at the dot after the receiver
    err = CompileError(KT, 4, col, "Unsafe call on receiver of nullable type 'Item?'", "/x")
    d1 = board.recover([err], 1, set())
    assert conds <= d1 and on_line <= d1
    assert not (other & d1)                                          # not the whole function
    f = next(f for f in sf.functions if f.name == "run")
    assert -board.n_of[(KT, f.decl_start)] not in d1


def test_recover_step1_without_a_matching_condition_is_unchanged():
    """A line with its own sites and no condition before it naming the identifier: step 1 drops the line only."""
    text = ("class XViewModel {\n    fun run(n: Int) {\n        if (n > 3) warn()\n"
            "        updated = updated.copy(name = label.text)\n    }\n}\n")
    board = _board(text)
    board.render()
    sf = board.files[KT]
    on_line = {k for k, s in board.by_k.items() if sf.line_of(s.start) == 4}
    err = CompileError(KT, 4, 40, "type mismatch", "/x")
    assert board.recover([err], 1, set()) == on_line


# --- §5.7 item 5: a Kotlin expression body has no "{" of its own ---

EXPR = ("class XViewModel {\n    companion object {\n"
        "        fun options(context: Context): List<Pair<String, String>> =\n"
        "            labels.map { (value, resId) -> value to context.getString(resId) }\n"
        "        fun plain(xs: List<Int>): List<Int> =\n            xs.map { it + 1 }\n"
        "        fun pairs(xs: List<Int>) = xs.map { a -> a to a }\n"
        "        fun withDefault(block: () -> Unit = {}) {\n            block()\n        }\n"
        "        fun typed(x: Int = 1): Map<String, Int> {\n            return mapOf(\"a\" to x)\n        }\n"
        "        fun lambdaType(): (Int) -> Unit {\n            return { n -> use(n) }\n        }\n"
        "        fun compare(a: Int, b: Int): Boolean {\n            return a >= b\n        }\n"
        "    }\n}\n")


def test_an_expression_body_function_is_no_function_block():
    sf = M.analyse(KT, EXPR, "kotlin")
    assert [f.name for f in sf.functions] == ["withDefault", "typed", "lambdaType", "compare"]
    with_default = next(f for f in sf.functions if f.name == "withDefault")
    assert EXPR[with_default.body_open:with_default.body_open + 25].startswith("{\n            block()")


def test_no_entry_mark_goes_into_an_expression_bodys_lambda():
    sf = M.analyse(KT, EXPR, "kotlin")
    entries = M.entry_functions(sf)
    out = M.render_schema(EXPR, "kotlin", [], [(f, i + 1) for i, f in enumerate(entries)], M.Switch(KT))
    lines = out.split("\n")
    for needle in ("labels.map {", "xs.map { it", "xs.map { a ->"):
        line = next(x for x in lines if needle in x)
        assert ".on(-" not in line, line
    assert "= {}) { JuiMutant" in next(x for x in lines if "fun withDefault" in x)    # the default stays "{}"
    assert sum(".on(-" in x for x in lines) == len(entries) == 4


def test_the_expression_body_extent_still_reads_the_function():
    """The owner extent of an expression body (06 §11) is the "expression-body" one, as before; the lambda no longer
    adds a second, "function" extent."""
    text = EXPR.replace("    companion object {\n", "").replace("    }\n}\n", "}\n")
    code = source_scan.mask(text, "kotlin")
    bl = source_scan.blocks(code, "kotlin")
    ext = source_scan.member_functions(text, code, bl, "XViewModel", "kotlin")
    by_name = {}
    for e in ext:
        by_name.setdefault(e.name, []).append(e.via)
    assert by_name["options"] == ["expression-body"] and by_name["plain"] == ["expression-body"]
    assert by_name["withDefault"] == ["function"] and by_name["compare"] == ["function"]


def test_a_swift_computed_property_and_closure_are_no_functions():
    text = ("final class XViewModel {\n    var label: String {\n        items.map { $0.name }.joined()\n    }\n"
            "    lazy var f: (Int) -> Int = { x in x + 1 }\n"
            "    func run() -> [Int] {\n        items.map { $0.id }\n    }\n}\n")
    sf = M.analyse(SW, text, "swift")
    assert [f.name for f in sf.functions] == ["run"]
