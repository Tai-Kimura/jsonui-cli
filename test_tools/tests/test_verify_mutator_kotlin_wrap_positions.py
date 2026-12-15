"""Where the Kotlin switch may wrap (07 §5, §5.7) and step 1 by the error's text (07 §7.6).

The switch wraps a condition in an `if` expression (no smart cast passes through it, on either branch) and a
statement in `if (S(k)) {} else { … }` (Unit where a value is used). Three shapes still broke the build:
C — a condition that smart-casts through a local `val` or a safe call; D — the last statement of an if branch used
as a value whose final `else` has no braces; E — a statement cut at a line ending in `else`. A lambda's last
statement is read as its result unless the callee is known to drop it (one list, pinned here).
"""
from __future__ import annotations

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutate_types import CompileError

from tests import _verify_mutator as F

KT = "app/src/main/java/x/XViewModel.kt"


def _kt(body: str) -> str:
    return "class XViewModel {\n" + body + "}\n"


def _sites(text: str) -> list[tuple[str, int, str]]:
    sf = M.analyse(KT, text, "kotlin")
    areas = [(f.body_open, f.body_close) for f in sf.functions]
    return [(s.operator, sf.line_of(s.start), s.before) for s in M.find_sites(sf, areas)]


SHAPES = _kt(
    "    fun c1(kind: String?) {\n"                                        # 2
    "        val hasKind = !kind.isNullOrEmpty() && kind != \"std\"\n"
    "        val (t, c) = if (hasKind) {\n"                               # 4
    "            show(context, kind)\n"
    "        } else {\n"
    "            Pair(\"\", 0)\n"
    "        }\n"
    "        use(t, c)\n"                                                 # 9
    "    }\n"
    "    fun c2(initial: Caps?) {\n"
    "        if (initial?.has(1) == true) {\n"                            # 12
    "            networkOf(initial)\n"
    "        }\n"
    "    }\n"
    "    fun d1(any: Boolean) {\n"
    "        state = state.copy(\n"                                        # 17
    "            summary = if (any) {\n"
    "                context.getString(R.string.x, 1)\n"                   # 19
    "            } else \"\",\n"
    "        )\n"
    "    }\n"
    "    fun d2(prices: List<E>) {\n"
    "        val valid = prices.mapNotNull { entry ->\n"
    "            val ml = entry.ml\n"
    "            if (ml != null && ml > 0) {\n"
    "                Item(ml = ml)\n"                                      # 27
    "            } else null\n"
    "        }\n"
    "        use(valid)\n"
    "    }\n"
    "    fun e1(list: List<Int>) {\n"
    "        gate.value.confirm = if (list.isEmpty()) null else\n"         # 33
    "            com.example.Confirm.make(repo, { provider() })\n"         # 34
    "    }\n")


def test_the_five_shapes_make_no_site_that_breaks_the_build():
    got = _sites(SHAPES)
    lines = {(op, ln) for op, ln, _ in got}
    assert ("cond_negate", 4) not in lines            # C1: hasKind casts kind through the val
    assert ("cond_negate", 12) not in lines           # C2: initial?.has(1) == true casts initial
    assert ("call_drop", 19) not in lines             # D1: a named argument's if, final else without braces
    assert ("call_drop", 27) not in lines             # D2: the lambda's last if, final else without braces
    assert ("call_drop", 34) not in lines             # E: the else branch is part of the statement on line 33
    (e,) = [b for op, ln, b in got if op == "field_drop" and ln == 33]
    assert e.endswith("com.example.Confirm.make(repo, { provider() })")
    # what is still safe stays: the plain calls, the write, the conditions with no cast after them
    assert {("call_drop", 9), ("call_drop", 30), ("field_drop", 17), ("cond_negate", 18), ("cond_negate", 33)} <= lines


def test_a_condition_casts_only_when_its_subject_is_used_again():
    text = _kt(
        "    fun f(x: String?, code: String) {\n"
        "        val ok = x != null\n"
        "        if (ok) { done() }\n"                     # x not used again: no cast needed
        "        val same = code.length != 6\n"
        "        if (same) { done() }\n"                   # no null / type check in the val
        "        if (job?.isActive == true) { done() }\n"  # job not used again
        "        val bound = code.length\n"
        "        if (bound != 6) { done() }\n"             # a name that is not a whole operand
        "        if (task?.isActive == true) return\n"   # task is only written after it
        "        task = start()\n"
        "    }\n")
    conds = {ln for op, ln, _ in _sites(text) if op == "cond_negate"}
    assert conds == {4, 6, 7, 9, 10}


def test_a_val_alias_and_a_safe_call_cast_when_the_subject_follows():
    text = _kt(
        "    fun f(x: String?, y: Any) {\n"
        "        val ok = !x.isNullOrBlank()\n"
        "        if (!ok) return\n"                         # 4: the rest reads x as String
        "        show(x)\n"
        "        val isText = y is String\n"
        "        if (isText && flag) { use(y) }\n"          # 7
        "        if (holder?.ready == true) { open(holder) }\n"   # 8
        "    }\n")
    conds = {ln for op, ln, _ in _sites(text) if op in M.CONDITION_OPERATORS}
    assert not conds & {4, 7, 8}


def test_the_lambdas_whose_last_statement_is_no_result_are_one_list():
    assert M._CLOSURE_LAST_OK["kotlin"] == {"launch", "forEach", "forEachIndexed", "onEach", "onEachIndexed", "apply",
                                            "also", "repeat", "collect", "collectLatest"}
    assert M._CLOSURE_RESULT_IF_USED["kotlin"] == {"let", "run", "with", "takeIf", "takeUnless"}


def test_a_lambda_last_statement_is_a_statement_only_where_its_result_goes_nowhere():
    text = _kt(
        "    fun f(x: String?, items: List<Int>) {\n"
        "        x?.let {\n"
        "            show(it)\n"                         # 4: the let stands alone: dropped value
        "        }\n"
        "        val y = x?.let {\n"
        "            make(it)\n"                         # 7: the let's value is y
        "        }\n"
        "        z = w ?: x?.let {\n"
        "            make(it)\n"                         # 10: the right of an elvis in an assignment
        "        }\n"
        "        run {\n"
        "            ping()\n"                           # 13: a bare run standing alone
        "        }\n"
        "        holder.run {\n"
        "            ping()\n"                           # 16: maybe the type's own run
        "        }\n"
        "        items.forEachIndexed { i, v ->\n"
        "            put(i, v)\n"                        # 19: forEachIndexed drops it
        "        }\n"
        "        val m = items.map { v ->\n"
        "            x?.let { conv(v) }\n"               # 22: the last of map's lambda is its result
        "        }\n"
        "        use(y, m)\n"
        "    }\n"
        "    fun g(x: String?) = x?.let {\n"
        "        make(it)\n"                             # 27: an expression body's value
        "    }\n")
    drops = {ln for op, ln, _ in _sites(text) if op == "call_drop"}
    assert {4, 13, 19, 24} <= drops
    assert not drops & {7, 10, 16, 22, 27}


def test_a_line_ending_in_else_goes_on_and_an_if_with_a_bare_else_is_a_value():
    text = _kt(
        "    fun f(c: Boolean) {\n"
        "        label = if (c) {\n"
        "            title()\n"                          # 4: the then branch of a value
        "        } else fallback()\n"
        "        mode = if (c) null else\n"
        "            pick()\n"                           # 7: the else branch, on the next line
        "        if (c) {\n"
        "            start()\n"                          # 9: a statement if with a braced else stays
        "        } else {\n"
        "            stop()\n"
        "        }\n"
        "    }\n")
    got = _sites(text)
    drops = {ln for op, ln, _ in got if op == "call_drop"}
    assert not drops & {4, 7} and {9, 11} <= drops
    (w,) = [b for op, ln, b in got if op == "field_drop" and ln == 6]
    assert w.endswith("pick()")


# --- step 1 by the error's text (07 §7.6) ---


def test_the_kind_of_an_error_is_read_from_its_text():
    kinds = {
        "Argument type mismatch: actual type is 'String?', but 'String' was expected.": "nullable",
        "Smart cast to 'String' is impossible, because 'x' is a mutable property.": "nullable",
        "Only safe (?.) or non-null asserted (!!.) calls are allowed on a nullable receiver of type 'A?'.": "nullable",
        "Argument type mismatch: actual type is 'Any', but 'String' was expected.": "value",
        "Argument type mismatch: actual type is 'List<Any>', but 'List<Item>' was expected.": "value",
        "Assignment type mismatch: actual type is 'Any?', but '(suspend (P) -> String?)?' was expected.": "value",
        "'if' must have both main and 'else' branches when used as an expression.": "value",
        "Syntax error: Expecting an expression.": "syntax",
        "Unresolved reference 'x'.": None,
    }
    for msg, kind in kinds.items():
        assert M.error_kind(msg) == kind, msg


RECOVER = _kt(
    "    fun save(x: String?, n: Int) {\n"                 # 2
    "        if (n > 1) { note() }\n"                      # 3
    "        val ok = flag && n < 3\n"
    "        if (ok) { mark() }\n"                         # 5
    "        val r = check(n)\n"
    "        report(x, r)\n"                               # 7: the error's line, which has a site of its own
    "        state = state.copy(\n"                        # 8
    "            label = if (n > 0) {\n"
    "                text()\n"
    "            } else {\n"
    "                \"\"\n"
    "            },\n"
    "        )\n"
    "        after(n)\n"                                   # 15
    "    }\n")


def _board(monkeypatch=None):
    """A missed shape is played by turning value_statement off: the then branch's text() gets a call_drop that would
    break the build, as one a future shape could."""
    if monkeypatch is not None:
        monkeypatch.setattr(M, "value_statement", lambda sf, st: False, raising=False)
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"save": {}}}}
    plan = M.plan_scopes(F.job("android", spec, [KT]), sources={KT: RECOVER})
    board = M.Board({"x": plan}, {"x": ["save"]})
    board.render()
    return board, board.files[KT]


def _at(board, sf, op, line):
    return next(k for k, s in board.by_k.items() if s.operator == op and sf.line_of(s.start) == line)


def test_step1_a_lost_smart_cast_takes_the_condition_sites_before_the_line_and_no_more():
    board, sf = _board()
    err = CompileError(KT, 7, 16, "Argument type mismatch: actual type is 'String?', but 'String' was expected.", "/x")
    d1 = board.recover([err], 1, set())
    conds = {k for k, s in board.by_k.items() if s.operator in M.CONDITION_OPERATORS and sf.line_of(s.start) < 7}
    assert conds and conds <= d1
    assert _at(board, sf, "call_drop", 15) not in d1          # not the whole function
    assert not {k for k, s in board.by_k.items() if s.operator in M.CONDITION_OPERATORS and sf.line_of(s.start) > 7} & d1


def test_step1_a_value_of_type_any_takes_the_statement_sites_of_the_statement_that_holds_it(monkeypatch):
    board, sf = _board(monkeypatch)
    # reported on the `},` that closes the branch (line 13): no site starts there and no expression's head is there,
    # so before this only the write spanning it (line 8) went, and the branch's text() stayed for step 2
    err = CompileError(KT, 13, 14, "Argument type mismatch: actual type is 'Any', but 'String' was expected.", "/x")
    d1 = board.recover([err], 1, set())
    assert _at(board, sf, "call_drop", 10) in d1 and _at(board, sf, "field_drop", 8) in d1
    assert _at(board, sf, "call_drop", 7) not in d1 and _at(board, sf, "call_drop", 15) not in d1
    assert _at(board, sf, "cond_negate", 3) not in d1        # the value kind takes statement sites only


def test_step1_a_syntax_error_takes_every_site_of_its_statement(monkeypatch):
    board, sf = _board(monkeypatch)
    err = CompileError(KT, 13, 14, "Syntax error: Expecting an expression.", "/x")
    d1 = board.recover([err], 1, set())
    assert {_at(board, sf, "call_drop", 10), _at(board, sf, "field_drop", 8), _at(board, sf, "cond_negate", 9)} <= d1
    assert _at(board, sf, "call_drop", 15) not in d1


def test_an_error_step1_cannot_place_falls_to_the_whole_function_at_step2():
    board, sf = _board()
    err = CompileError(KT, 6, 9, "Unresolved reference 'check'.", "/x")
    d1 = board.recover([err], 1, set())
    assert _at(board, sf, "call_drop", 15) not in d1
    d2 = board.recover([err], 2, d1)
    f = next(f for f in sf.functions if f.name == "save")
    inside = {k for k, s in board.by_k.items() if f.body_open < s.start < f.body_close}
    assert inside <= d2 and -board.n_of[(KT, f.decl_start)] in d2
