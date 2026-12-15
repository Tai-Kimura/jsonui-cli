"""call_drop and the value of a branch used as a value (07 §5.2), and the recovery of a build that fails at an
expression's start (07 §7.6 step 1).

Kotlin's try / catch / if / else / when, and Swift's if / switch, are expressions: the last statement of a branch
block is the branch's value when the whole is used (`return try {…}`, `val x = if (…) {…} else {…}`, `fun f() =
when {…}`). Dropping it changes the expression's type, which does not build, so it is no site. When a shape the rule
misses still breaks the build, the compiler points at the expression's start; step 1 then drops the sites that give
the expression's value, not every site inside it."""
from __future__ import annotations

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutate_types import CompileError

from tests import _verify_mutator as F

KT = "app/src/main/java/x/XViewModel.kt"
SW = "Sources/X/XViewModel.swift"


def _call_drops(path: str, language: str, text: str) -> list[str]:
    sf = M.analyse(path, text, language)
    areas = [(f.body_open, f.body_close) for f in sf.functions]
    return [s.before for s in M.find_sites(sf, areas) if s.operator == "call_drop"]


def _kt(body: str) -> str:
    return "class XViewModel {\n" + body + "}\n"


# The ticket's shape: the value of the last catch is the value of the try that is returned.
TICKET = _kt(
    "    suspend fun run(): Outcome {\n"
    "        ids.suspend()\n"
    "        return try {\n"
    "            repo.delete()\n"
    "            gone.end()\n"
    "            Outcome.Gone\n"
    "        } catch (e: CancellationException) {\n"
    "            throw e\n"
    "        } catch (e: Exception) {\n"
    "            if (code(e) == 404) {\n"
    "                gone.end()\n"
    "                return Outcome.Gone\n"
    "            }\n"
    "            ids.register()\n"
    "            val c = e.code()\n"
    "            Outcome.Failed(e.message(), c)\n"
    "        }\n"
    "    }\n")


def test_kotlin_return_try_the_catch_value_is_no_site():
    got = _call_drops(KT, "kotlin", TICKET)
    assert "Outcome.Failed(e.message(), c)" not in got
    assert got == ["ids.suspend()", "repo.delete()", "gone.end()", "gone.end()", "ids.register()"]


def test_kotlin_if_else_value_and_when_value():
    text = _kt(
        "    fun a(c: Boolean) {\n"
        "        val x = if (c) {\n"
        "            log()\n"
        "            compute()\n"
        "        } else if (other) {\n"
        "            second()\n"
        "        } else {\n"
        "            fallback()\n"
        "        }\n"
        "        use(x)\n"
        "    }\n"
        "    fun b(v: Int): Int {\n"
        "        val r = when (v) {\n"
        "            1 -> {\n"
        "                note()\n"
        "                one()\n"
        "            }\n"
        "            else -> {\n"
        "                other()\n"
        "            }\n"
        "        }\n"
        "        return r\n"
        "    }\n"
        "    fun d(c: Boolean): Int {\n"
        "        val y = try { load() } catch (e: Exception) { zero() }\n"
        "        return y\n"
        "    }\n")
    assert _call_drops(KT, "kotlin", text) == ["log()", "use(x)", "note()"]


def test_kotlin_nested_value_and_lambda_result():
    text = _kt(
        "    fun a(c: Boolean): Int {\n"
        "        return try {\n"
        "            if (c) {\n"
        "                first()\n"
        "                inner()\n"
        "            } else {\n"
        "                outer()\n"
        "            }\n"
        "        } catch (e: Exception) {\n"
        "            zero()\n"
        "        } finally {\n"
        "            close()\n"
        "        }\n"
        "    }\n"
        "    fun b(items: List<Int>) {\n"
        "        val m = items.map {\n"
        "            if (it > 0) {\n"
        "                pos()\n"
        "            } else {\n"
        "                neg()\n"
        "            }\n"
        "        }\n"
        "        items.forEach {\n"
        "            if (it > 0) {\n"
        "                p()\n"
        "            } else {\n"
        "                q()\n"
        "            }\n"
        "        }\n"
        "    }\n")
    # close() is in finally (not a value); forEach's lambda result is not used (_CLOSURE_LAST_OK).
    assert _call_drops(KT, "kotlin", text) == ["first()", "close()", "p()", "q()"]


def test_kotlin_statements_keep_their_sites():
    text = _kt(
        "    fun a(c: Boolean) {\n"
        "        if (c) {\n"
        "            one()\n"
        "        } else {\n"
        "            two()\n"
        "        }\n"
        "        try {\n"
        "            three()\n"
        "        } catch (e: Exception) {\n"
        "            four()\n"
        "        }\n"
        "        when (c) {\n"
        "            true -> {\n"
        "                five()\n"
        "            }\n"
        "            else -> {\n"
        "                six()\n"
        "            }\n"
        "        }\n"
        "    }\n")
    assert _call_drops(KT, "kotlin", text) == ["one()", "two()", "three()", "four()", "five()", "six()"]


def test_swift_if_and_switch_expressions():
    text = ("final class XViewModel {\n"
            "    func a(c: Bool) {\n"
            "        let x = if c {\n"
            "            make()\n"
            "        } else {\n"
            "            other()\n"
            "        }\n"
            "        let y = switch c {\n"
            "        case true:\n"
            "            yes()\n"
            "        default:\n"
            "            no()\n"
            "        }\n"
            "        use(x, y)\n"
            "    }\n"
            "    func b(c: Bool) -> Int {\n"
            "        return if c {\n"
            "            one()\n"
            "        } else {\n"
            "            two()\n"
            "        }\n"
            "    }\n"
            "    func d(c: Bool) {\n"
            "        if c {\n"
            "            three()\n"
            "        } else {\n"
            "            four()\n"
            "        }\n"
            "        switch c {\n"
            "        case true:\n"
            "            five()\n"
            "        default:\n"
            "            six()\n"
            "        }\n"
            "        do {\n"
            "            try seven()\n"
            "        } catch {\n"
            "            eight()\n"
            "        }\n"
            "    }\n"
            "}\n")
    assert _call_drops(SW, "swift", text) == ["use(x, y)", "three()", "four()", "five()", "six()", "try seven()",
                                             "eight()"]


# --- 07 §7.6 step 1: an error at an expression's start ---

def _ticket_board(monkeypatch):
    """The ticket's function as a shape the rule misses (value_statement off): the build breaks at `return try`."""
    monkeypatch.setattr(M, "value_statement", lambda sf, st: False, raising=False)
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {}}}}
    plan = M.plan_scopes(F.job("android", spec, [KT]), sources={KT: TICKET})
    board = M.Board({"x": plan}, {"x": ["run"]})
    board.render()
    return board


def test_recover_step1_drops_only_the_value_of_the_expression(monkeypatch):
    board = _ticket_board(monkeypatch)
    sf = board.files[KT]
    by_line = {sf.line_of(s.start): k for k, s in board.by_k.items() if s.operator == "call_drop"}
    culprit = by_line[17]                                     # Outcome.Failed(e.message(), c)
    assert sorted(by_line) == [3, 5, 6, 12, 15, 17]
    err = CompileError(KT, 4, 16, "Return type mismatch: expected 'Outcome', actual 'Any'.", "/x")
    d1 = board.recover([err], 1, set())
    assert d1 == {culprit}
    text = board.render(dropped=d1)[KT]
    for line, k in by_line.items():
        assert (f".on({k})" in text) == (k != culprit), line
    # Step 2 is unchanged: when the guess was wrong, the whole function.
    f = next(f for f in sf.functions if f.name == "run")
    d2 = board.recover([err], 2, d1)
    assert set(by_line.values()) <= d2 and -board.n_of[(KT, f.decl_start)] in d2


def test_recover_step1_on_a_statement_line_is_unchanged(monkeypatch):
    board = _ticket_board(monkeypatch)
    sf = board.files[KT]
    k = next(k for k, s in board.by_k.items() if sf.line_of(s.start) == 15)
    assert board.recover([CompileError(KT, 15, 13, "unresolved", "/x")], 1, set()) == {k}


def test_statements_that_only_look_like_values_keep_their_sites():
    # Kotlin: an if without else is no value, even as a lambda's last statement; a head the scan runs on from the
    # line before (`?: ""` masks to `?:`) is still an if, not a lambda.
    kt = _kt(
        "    fun a(items: List<Int>, r: R) {\n"
        "        items.map { i ->\n"
        "            if (i > 0) {\n"
        "                more()\n"
        "            }\n"
        "        }\n"
        "        val s = r.summary ?: \"\"\n"
        "        if (s.isEmpty()) {\n"
        "            if (r.ok) {\n"
        "                yes()\n"
        "            } else {\n"
        "                no()\n"
        "            }\n"
        "        }\n"
        "    }\n")
    assert _call_drops(KT, "kotlin", kt) == ["more()", "yes()", "no()"]
    # Swift: a switch / if that ends a closure of more statements is a statement (a closure returns its body only
    # when that is one expression), and an if whose branch has more statements is no expression.
    sw = ("final class XViewModel {\n"
          "    func a(r: R) {\n"
          "        run { [weak self] in\n"
          "            guard let self else { return }\n"
          "            switch r {\n"
          "            case .ok:\n"
          "                first()\n"
          "                second()\n"
          "            default:\n"
          "                third()\n"
          "            }\n"
          "        }\n"
          "        run {\n"
          "            note()\n"
          "            if r.ok {\n"
          "                fourth()\n"
          "            } else {\n"
          "                fifth()\n"
          "            }\n"
          "        }\n"
          "    }\n"
          "}\n")
    assert _call_drops(SW, "swift", sw) == ["first()", "second()", "third()", "note()", "fourth()", "fifth()"]


# --- an if / when used as a value right of `?:`, or as an argument (07 §5.2; the shapes A–D of the ticket) ---

def _elvis_arg(arg: str) -> str:
    return _kt(
        "    fun save() {\n"
        "        try {\n"
        "            api.change()\n"
        "        } catch (e: Failure) {\n"
        + arg +
        "        }\n"
        "    }\n")


#: A: the argument on its own line, `x ?: if (…) {a} else {b}`.
ELVIS_ARG = _elvis_arg(
    "            report(\n"
    "                e.detail() ?: if (e.code() == 400) {\n"
    "                    text.get(1)\n"
    "                } else {\n"
    "                    text.get(2)\n"
    "                }\n"
    "            )\n")


def test_kotlin_if_right_of_elvis_or_in_an_argument_is_a_value():
    report_a = ELVIS_ARG.split("            report(", 1)[1]
    whole = "report(" + report_a[:report_a.index("            )\n") + len("            )")]
    # A: the arguments on their own line; B: the same line as the call; C: no `?:`, the if alone as the argument.
    a = ELVIS_ARG
    b = a.replace("report(\n                e.detail() ?: if", "report(e.detail() ?: if")
    c = a.replace("e.detail() ?: if", "if")
    for text in (a, b, c):
        got = _call_drops(KT, "kotlin", text)
        assert "text.get(1)" not in got and "text.get(2)" not in got, got
        assert got[0] == "api.change()" and len(got) == 2 and got[1].startswith("report("), got
    assert _call_drops(KT, "kotlin", a)[1] == whole
    # D: an initializer, `val m = x ?: if (…) {a} else {b}`; and a later argument, `f(x, if (…) {a} else {b})`;
    # and `?: when {…}` with a call as a branch's value.
    d = _kt(
        "    fun save(e: Failure) {\n"
        "        val m = e.detail() ?: if (e.code() == 400) {\n"
        "            text.get(1)\n"
        "        } else {\n"
        "            text.get(2)\n"
        "        }\n"
        "        report(m, if (e.code() == 500) {\n"
        "            text.get(3)\n"
        "        } else {\n"
        "            text.get(4)\n"
        "        })\n"
        "        val w = e.detail() ?: when (e.code()) {\n"
        "            400 -> text.get(5)\n"
        "            else -> {\n"
        "                note()\n"
        "                text.get(6)\n"
        "            }\n"
        "        }\n"
        "    }\n")
    got = _call_drops(KT, "kotlin", d)
    assert [g for g in got if g.startswith("text.get")] == [], got
    assert "note()" in got


def test_kotlin_a_statement_if_after_a_line_ending_in_a_string_keeps_its_sites():
    # The block scan runs the head on from `?: ""`: the `?:` is before a string, not before the `if`.
    kt = _kt(
        "    fun a(r: R) {\n"
        "        val s = r.summary ?: \"\"\n"
        "        if (s.isEmpty()) {\n"
        "            yes()\n"
        "        } else {\n"
        "            no()\n"
        "        }\n"
        "        val t = r.name ?: \"x\" // ends in ?:\n"
        "        if (t.isEmpty()) {\n"
        "            yes()\n"
        "        } else {\n"
        "            no()\n"
        "        }\n"
        "    }\n")
    # The else branches keep their sites. (The then branch, a block the scan reads as a closure, has none: its last
    # statement is taken as a lambda's result, as before this change — fewer sites, and the build is unchanged.)
    assert _call_drops(KT, "kotlin", kt) == ["no()", "no()"]


def test_recover_step1_with_other_sites_on_the_line_drops_the_value_too(monkeypatch):
    """Value_statement off (a shape the rule misses): the build breaks at `e.detail() ?: if`, a line that has sites of
    its own (the report(…) call spans it). Step 1 drops those and the branches' values together, so the second
    build passes without step 2 taking the whole function."""
    monkeypatch.setattr(M, "value_statement", lambda sf, st: False, raising=False)
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"save": {}}}}
    plan = M.plan_scopes(F.job("android", spec, [KT]), sources={KT: ELVIS_ARG})
    board = M.Board({"x": plan}, {"x": ["save"]})
    board.render()
    sf = board.files[KT]
    drops = {sf.line_of(s.start): k for k, s in board.by_k.items() if s.operator == "call_drop"}
    # api.change(), report(…), and the else branch's text.get(2): the then branch (a block the scan reads as a
    # closure) has no call_drop even with the rule off, as before this change.
    assert sorted(drops) == [4, 6, 10]
    on_line = {k for k, s in board.by_k.items() if sf.line_of(s.start) <= 7 <= sf.line_of(max(s.start, s.end - 1))}
    assert drops[6] in on_line and drops[10] not in on_line
    err = CompileError(KT, 7, 17, "Argument type mismatch: actual type is 'Any', but 'String' was expected.", "/x")
    d1 = board.recover([err], 1, set())
    assert drops[10] in d1 and on_line <= d1
    assert drops[4] not in d1                       # not the whole function
    f = next(f for f in sf.functions if f.name == "save")
    assert -board.n_of[(KT, f.decl_start)] not in d1
