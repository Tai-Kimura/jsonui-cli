"""The shapes the mutator skips, the known equivalents, the cap, entry marks, same_file_callees, the scopes that
cannot be made, and the recovery of a failed build (07 §17.2 items 6-9, 11, 12; §7.6)."""
from __future__ import annotations

import re

import pytest

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutate_types import CompileError
from jsonui_test_cli.verify.record import mutant_id
from jsonui_test_cli.verify.source_scan import blocks, function_extents, mask, same_file_callees

from tests import _verify_mutator as F

# --- item 6: shapes that make no site (one input per row) ---

NO_SITE = [
    ("ios", "        guard let a = b else { return }"),
    ("ios", "        guard case .some = b else { return }"),
    ("ios", "        if let a = b { return }"),
    ("android", "        val id = selectedId ?: return"),
    ("web", "    while (this.data.a < 3) { }"),
    ("android", "        while (a < 3) { }"),
    ("web", "    if (a = b) return;"),
    ("ios", "        if await f() { return }"),
    ("ios", "        guard try g() else { return }"),
    ("android", "        scope.launch { }"),
    ("ios", "        items.forEach { }"),
    ("web", "    super.run();"),
    ("android", "        super.run()"),
    ("web", '    console.log(a === 1 ? "gone" : "visible");'),
    ("android", '        Log.d("t", if (a == 1) "gone" else "visible")'),
    ("ios", '        print(a == 1 ? "gone" : "visible")'),
    ("web", "    this.handler = () => { };"),
    ("android", "        this.handler = { }"),
    ("ios", "        task = Task { }"),
    ("web", "    // >>> GENERATED_CODE_START\n    if (this.data.a) return;\n    // >>> GENERATED_CODE_END"),
    ("android", "        // >>> GENERATED_DISPLAY_LOGIC_START\n        if (a) return\n"
                "        // >>> GENERATED_DISPLAY_LOGIC_END"),
    ("web", "    // if (this.data.a) return;\n    const s = \"if (a) return;\";"),
    ("android", '        /* if (a) return */ val s = "if (a) return"'),
]


@pytest.mark.parametrize("platform,body", NO_SITE)
def test_shapes_that_make_no_site(platform, body):
    source, mutants = F.small(platform, body)
    assert F.described(source, mutants) == []


@pytest.mark.parametrize("platform,body", [
    ("web", "    this.data.v = `gone${a}`;"),
    ("android", '        data.v = "gone$a"'),
    ("android", '        data.v = "gone${a}"'),
    ("ios", '        data.v = "gone\\(a)"'),
])
def test_an_interpolated_string_is_no_literal(platform, body):
    source, mutants = F.small(platform, body)
    assert [op for _l, op, _e in F.described(source, mutants)] == ["field_drop"]


def test_an_inline_function_is_out_of_scope():
    members = "    private inline fun helper() {\n        if (a) return\n    }\n"
    source, mutants = F.small("android", "        helper()", members)
    assert F.described(source, mutants) == [("helper()", "call_drop", False)]


# --- item 7: E1-E5, a hit and a near miss each ---

@pytest.mark.parametrize("platform,body,expected", [
    ("web", "    const seq = ++this.seq;\n    if (seq !== this.seq) return;",
     [("if (seq !== this.seq) return;", "guard_off", True), ("if (seq !== this.seq) return;", "cond_negate", True)]),
    ("web", "    const seq = 5;\n    if (seq !== this.seq) return;",
     [("if (seq !== this.seq) return;", "guard_off", False), ("if (seq !== this.seq) return;", "cond_negate", False)]),
    ("ios", "        guard !Task.isCancelled else { return }",
     [("guard !Task.isCancelled else { return }", "guard_off", True),
      ("guard !Task.isCancelled else { return }", "cond_negate", True)]),
    ("ios", "        guard !task.isDone else { return }",
     [("guard !task.isDone else { return }", "guard_off", False),
      ("guard !task.isDone else { return }", "cond_negate", False)]),
    ("android", "        if (!isActive) return",
     [("if (!isActive) return", "guard_off", True), ("if (!isActive) return", "cond_negate", True)]),
    ("android", "        if (!isActiveUser) return",
     [("if (!isActiveUser) return", "guard_off", False), ("if (!isActiveUser) return", "cond_negate", False)]),
    ("web", "    if (signal.aborted) return;",
     [("if (signal.aborted) return;", "guard_off", True), ("if (signal.aborted) return;", "cond_negate", True)]),
    ("web", "    if (signal.done) return;",
     [("if (signal.done) return;", "guard_off", False), ("if (signal.done) return;", "cond_negate", False)]),
    ("android", "        try {\n            x()\n        } catch (e: CancellationException) {\n"
                "            if (a) return\n        }",
     [("x()", "call_drop", False)]),
    ("android", "        try {\n            x()\n        } catch (e: IllegalStateException) {\n"
                "            if (a) return\n        }",
     [("x()", "call_drop", False), ("if (a) return", "guard_off", False), ("if (a) return", "cond_negate", False)]),
    ("ios", "        do {\n            try x()\n        } catch is CancellationError {\n"
            "            if a { return }\n        } catch {\n            if b { return }\n        }",
     [("try x()", "call_drop", False), ("if b { return }", "guard_off", False),
      ("if b { return }", "cond_negate", False)]),
    ("web", "    console.log(this.data.a === 1);", []),
    ("web", "    logEvent(this.data.a === 1);", [("logEvent(this.data.a === 1);", "call_drop", False)]),
    ("web", "    this.controller.abort();", [("this.controller.abort();", "call_drop", True)]),
    ("web", "    this.controller.start();", [("this.controller.start();", "call_drop", False)]),
])
def test_the_known_equivalents(platform, body, expected):
    source, mutants = F.small(platform, body)
    assert F.described(source, mutants) == expected


# --- item 8: the cap ---

def test_the_cap_keeps_the_shallow_sites_and_every_equivalent():
    body = "\n".join(["    if (this.data.a) return;"] * 700 + ["    this.helper();", "    const seq = ++this.seq;",
                                                                 "    if (seq !== this.seq) return;"])
    members = "  helper(): void {\n" + "\n".join(["    if (this.data.b) return;"] * 51) + "\n  }\n"
    source, mutants = F.small("web", body, members)
    live = [m for m in mutants if m.status != "skipped_equivalent"]
    assert len(live) == M.SITE_CAP
    assert sum(1 for m in mutants if m.status == "skipped_equivalent") == 2
    deep = [m for m in live if m.units["method:run"] == 1]
    assert len(deep) == M.SITE_CAP - 1401   # 700 conditions x 2 + the call, then the helper's first ones
    plan = M.plan_scopes(F.job("web", {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {}}}},
                                [F.SMALL["web"][0]]), sources={F.SMALL["web"][0]: source})
    sites = {p: M.find_sites(plan.files[p], [(s.body_open, s.body_close) for s in sc]) for p, sc in plan.items()}
    assert M.assign(plan, sites, ["run"])[1] is True


# --- item 9: entry marks ---

def test_a_single_expression_swift_function_takes_no_entry_mark(tmp_path):
    sources = F.fixture_sources("ios")
    vm = F.PATHS["ios"][0]
    sources[vm] = sources[vm].rstrip()[:-1] + "\n    func isValid() -> Bool { x == 1 }\n}\n"
    out = F.render_all("ios", tmp_path, sources=sources)[vm]
    assert "    func isValid() -> Bool { x == 1 }" in out.split("\n")
    assert any(line.startswith("    func reset() { _ = JuiMutant_cedf17.on(-") for line in out.split("\n"))


# --- item 11: same_file_callees ---

def _callees(source: str, language: str, root: str):
    code = mask(source, language)
    bl = blocks(code, language)
    fs = function_extents(source, code, bl, language)
    roots = [f for f in fs if f.name == root]
    return [(f.name, d, f.start_line) for f, d in same_file_callees(source, code, bl, language, roots)]


def test_same_file_callees():
    src = ("class A {\n"
           "  a(): void { this.a(); this.b(); PasswordStrength.of(x); repository.createUser(y); }\n"
           "  b(): void { this.c(); this.d(1); }\n"
           "  c(): void { this.b(); this.d(); }\n"
           "  d(): void { }\n"
           "  d(x: number): void { this.e(); }\n"
           "  e(): void { }\n"
           "  of(): void { }\n"
           "  createUser(): void { }\n"
           "}\n")
    assert _callees(src, "ts", "a") == [("b", 1, 3), ("c", 2, 4), ("d", 2, 5), ("d", 2, 6), ("e", 3, 7)]
    kt = "class A {\n    fun a() {\n        b()\n        b()\n    }\n    fun b() {\n        a()\n    }\n}\n"
    assert _callees(kt, "kotlin", "a") == [("b", 1, 6)]


SWIFT_TYPED_CALLS = """final class FormViewModel {
    func onSend() {
        Task { @MainActor [weak self] in
            let outcome = await Self.sendWith(mark: "m")
            self?.show(outcome)
        }
        let label = Labels.title(for: 1)
        Outside.check(label)
        Outside.sendWith(mark: "x")
    }
    func show(_ value: Int) {
    }
    private static func sendWith(mark: String) async -> Int {
        do {
            return try verdict(of: 1)
        } catch {
            if case Failure.server(404, _) = error { return 1 }
            return 0
        }
    }
    private static func verdict(of code: Int) throws -> Int {
        if code == 404 { return 1 }
        return 0
    }
    func check(_ value: String) {
    }
}
enum Labels {
    static func title(for n: Int) -> String {
        return "t"
    }
}
struct Sibling {
    static func sendWith(mark: String) -> Int {
        return 0
    }
}
"""

KOTLIN_TYPED_CALLS = """class FormViewModel {
    fun onSend() {
        val m = Companion.markOf(1)
        val t = Labels.title(m)
        val o = FormViewModel.ownerMade()
        Elsewhere.check(t)
    }
    fun check(t: String) {
    }
    companion object {
        fun markOf(n: Int): String {
            return "m"
        }
        fun ownerMade(): Int {
            return 0
        }
    }
}
object Labels {
    fun title(m: String): String {
        return m
    }
}
class Sibling {
    companion object {
        fun markOf(n: Int): String {
            return ""
        }
    }
}
"""


def test_same_file_callees_through_a_type_take_that_types_functions():
    # Self.f / T.f (Swift) and Companion.f / T.f (Kotlin, T an object or a class with a companion) are calls into
    # this file: only the functions of the type the receiver names. A type not declared here (Outside, Elsewhere)
    # makes no callee even where the name is one of this file's functions (check, sendWith).
    assert _callees(SWIFT_TYPED_CALLS, "swift", "onSend") == [
        ("show", 1, 11), ("sendWith", 1, 13), ("title", 1, 29), ("verdict", 2, 21)]
    assert _callees(KOTLIN_TYPED_CALLS, "kotlin", "onSend") == [
        ("markOf", 1, 11), ("ownerMade", 1, 14), ("title", 1, 20)]


def test_a_literal_in_a_static_helper_called_through_self_has_the_method_unit():
    path = "Sources/X/FormViewModel.swift"
    spec = {"metadata": {"name": "Form"}, "branchContracts": {"methods": {"onSend": {}}},
            "unitContracts": [{"target": "FormViewModel"}]}
    plan = _plan("ios", {path: SWIFT_TYPED_CALLS}, spec, [path])
    sf = plan.files[path]
    sites = M.find_sites(sf, [(s.body_open, s.body_close) for s in plan[path]])
    # the 404 in the catch of the static helper onSend reaches through Self.sendWith: onSend's rows are chosen for it
    literal = [s for s in sites if s.operator == "literal" and s.before == "404"]
    assert [sf.line_of(s.start) for s in literal] == [17]
    assert M.site_units(literal[0], plan[path]) == {"method:onSend": 1, "helper:FormViewModel": 0}
    deeper = [s for s in sites if s.operator == "cond_negate" and s.before == "code == 404"]
    assert M.site_units(deeper[0], plan[path]) == {"method:onSend": 2, "helper:FormViewModel": 0}


# --- item 12: scopes that cannot be made ---

def _plan(platform, sources, spec, paths, method_extents=None):
    return M.plan_scopes(F.job(platform, spec, paths, method_extents), sources=sources)


def test_scopes_that_cannot_be_made():
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"onTap": {}}},
            "unitContracts": [{"target": "Missing"}]}
    plan = _plan("android", {}, spec, ["app/src/main/java/x/Other.kt"])
    assert plan.missing == {
        "method:onTap": "no ViewModel file XViewModel.kt among the run record's implementation files",
        "helper:Missing": "Missing: no file Missing.kt among the run record's implementation files"}
    path = "app/src/main/java/x/XViewModel.kt"
    plan = _plan("android", {path: "class XViewModel {\n    fun other() {\n    }\n}\n"}, spec, [path])
    assert plan.missing["method:onTap"] == \
        "onTap: no source extent (declare test.verify.android.methodExtents.register.onTap)"
    plan = _plan("android", {path: "class XViewModel {\n    fun onTap() = run()\n    fun run() {\n    }\n}\n"},
                 spec, [path])
    assert plan.missing["method:onTap"] == "onTap: the method has no block body — no mutation applies"
    swift = "Sources/X/XViewModel.swift"
    text = ("final class XViewModel {\n    var onTap: (() -> Void)? = nil\n    init() {\n"
            "        onTap = {\n            if a { return }\n            b()\n            c()\n        }\n    }\n}\n")
    plan = _plan("ios", {swift: text}, spec, [swift])
    assert [(s.unit, s.function, s.depth, s.entry) for s in plan[swift]] == [("method:onTap", "onTap", 0, False)]
    helper = "Sources/X/Missing.swift"
    plan = _plan("ios", {swift: text, helper: "enum Other {\n}\n"}, spec, [swift, helper])
    assert plan.missing["helper:Missing"] == f"Missing: no type Missing in {helper}"


# --- 07 §7.6: recovery ---

def _board(platform, sources=None):
    plan = M.plan_scopes(F.job(platform), sources=sources or F.fixture_sources(platform))
    return M.Board({"register": plan}, {"register": ["onSubmit"]})


def test_recover_steps():
    board = _board("android")
    vm = F.PATHS["android"][0]
    board.render()
    err = CompileError(vm, 18, 10, "type mismatch", "/x")
    d1 = board.recover([err], 1, None)
    sf = board.files[vm]
    assert d1 == {k for k, s in board.by_k.items() if s.path == vm and sf.line_of(s.start) == 18} and len(d1) == 2
    f = next(f for f in sf.functions if f.name == "onSubmit")
    on_entry = CompileError(vm, 17, 22, "unresolved", "/x")
    assert board.recover([on_entry], 1, set()) == {-board.n_of[(vm, f.decl_start)]}
    d2 = board.recover([err], 2, d1)
    inside = {k for k, s in board.by_k.items() if s.path == vm and f.body_open < s.start < f.body_close}
    assert d2 == d1 | inside | {-board.n_of[(vm, f.decl_start)]}
    d3 = board.recover([err], 3, d2)
    assert d3 >= {k for k, s in board.by_k.items() if s.path == vm}
    d4 = board.recover([err], 4, d3)
    assert {-n for (p, _d), n in board.n_of.items() if p == vm} <= d4
    d5 = board.recover([err], 5, d4)
    assert vm in d5 and board.render(dropped=d5)[vm] == sf.source
    assert board.recover([err], 6, d5) is None
    texts = board.render(dropped=d3)
    assert "JuiMutant_a15a31.on(4)" not in texts[vm] and "JuiMutant_a15a31.on(-" in texts[vm] and "private object JuiMutant_a15a31" in texts[vm]


def test_recover_step1_follows_the_identifier_of_a_lost_smart_cast(monkeypatch):
    # A null check is no condition site now (07 §5); with the rule off, as for a shape the rule misses, step 1 still
    # follows the identifier back to the wrapped condition.
    monkeypatch.setattr(M, "_KOTLIN_NULL_CHECK", re.compile(r"(?!x)x"))
    path = "app/src/main/java/x/XViewModel.kt"
    text = ("class XViewModel {\n    fun run() {\n        if (name == null) return\n"
            "        val n = name.length\n    }\n}\n")
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {}}}}
    plan = M.plan_scopes(F.job("android", spec, [path]), sources={path: text})
    board = M.Board({"x": plan}, {"x": ["run"]})
    rendered = board.render()[path].split("\n")
    col = rendered[3].index(".length") + 1          # Kotlin points at the dot after the receiver
    got = board.recover([CompileError(path, 4, col, "only safe calls", "/x")], 1, set())
    conds = {k for k, s in board.by_k.items() if s.operator in M.CONDITION_OPERATORS}
    assert got == conds and conds


# --- review fixes (07 §5.2, §5.3.2, §5.7) ---

def test_b1_a_ternary_whose_condition_goes_on_from_the_line_before_is_no_site():
    body = ('    const t = this.data.a.length > 0 &&\n      this.data.b === "weak" ? "danger" : "ok";\n'
            '    this.data.t = t;')
    source, mutants = F.small("web", body)
    assert [op for _l, op, _e in F.described(source, mutants)] == ["field_drop"]
    lead = '    const u = this.data.a\n      ? "x" : "y";\n    this.data.u = u;'
    source, mutants = F.small("web", lead)
    assert [op for _l, op, _e in F.described(source, mutants)] == ["field_drop"]
    # on one line it is a site
    source, mutants = F.small("web", '    const t = this.data.b === "weak" ? "danger" : "ok";\n    this.data.t = t;')
    assert [op for _l, op, _e in F.described(source, mutants)] == ["cond_negate", "field_drop"]


def test_b1_a_swift_closure_parameter_ends_the_ternary_condition():
    source, mutants = F.small("ios", "        let f = items.map { x in x > 1 ? 1 : 2 }\n        data.f = f")
    cn = [m for m in mutants if m.operator == "cond_negate"]
    assert [m.site.before for m in cn] == ["x > 1 ? 1 : 2"]


@pytest.mark.parametrize("platform,body,expected", [
    ("web", "    switch (this.data.k) {\n      case 1:\n        this.go();\n        break;\n"
            "      default:\n        this.stop();\n    }",
     [("this.go();", "call_drop"), ("this.stop();", "call_drop")]),
    ("ios", "        switch data.k {\n        case 1:\n            go()\n        default:\n            stop()\n        }",
     [("go()", "call_drop"), ("stop()", "call_drop")]),
    ("android", "        items.forEach { item ->\n            go(item)\n        }\n"
                "        result.onSuccess { user: User ->\n            data.name = user.name\n        }",
     [("go(item)", "call_drop"), ("data.name = user.name", "field_drop")]),
])
def test_m2_statements_after_a_case_label_or_a_lambda_header_are_sites(platform, body, expected):
    source, mutants = F.small(platform, body)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == expected


def test_m3_a_line_with_two_statements_gets_no_statement_operator():
    source, mutants = F.small("web", "    this.data.a = true; const y = 2;\n    if (this.data.b) { this.go(); this.stop(); }")
    ops = [(line, op) for line, op, _e in F.described(source, mutants)]
    assert ("this.data.a = true; const y = 2;", "field_drop") not in ops
    assert all(op != "literal" for _l, op in ops)
    assert ("if (this.data.b) { this.go(); this.stop(); }", "cond_negate") in ops
    source, mutants = F.small("android", "        data = data.copy(a = true); val y = 2")
    assert F.described(source, mutants) == []


def test_m1_an_arrow_inside_a_parameter_type_is_not_a_return_type():
    members = "    func apply(_ f: (Int) -> Int) {\n        go()\n    }\n"
    source, mutants = F.small("ios", "        apply { $0 }", members)
    from jsonui_test_cli.verify import mutator as MM
    plan = MM.plan_scopes(F.job("ios", {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {}}}},
                                [F.SMALL["ios"][0]]), sources={F.SMALL["ios"][0]: source})
    sf = plan.files[F.SMALL["ios"][0]]
    f = next(f for f in sf.functions if f.name == "apply")
    assert not MM._returns_value(f, sf)


def test_m3_render_plain_keeps_the_line_breaks_of_a_range_over_lines():
    body = '    this.data.msg =\n      "gone";'
    source, mutants = F.small("web", body)
    fd = next(m for m in mutants if m.operator == "field_drop")
    out = M.render_plain(source, fd.site)
    assert out.count("\n") == source.count("\n")


# --- t2: every field of every fixture mutant (position, end, id, owner, before, after) ---

@pytest.mark.parametrize("platform,name", [("web", "typescript"), ("android", "kotlin"), ("ios", "swift")])
def test_every_fixture_mutant_as_recorded(platform, name):
    import json
    expected = json.loads((F.SOURCES.parent / "expected" / f"{name}.json").read_text(encoding="utf-8"))
    _plan, _sites, mutants = F.mutate(platform)
    assert [{**m.as_record(), "status": m.status or "pending"} for m in mutants] == expected


# --- recheck 1: r1-r4 ---

@pytest.mark.parametrize("head", ["    const t =", "    this.data.t = f(", "    this.data.t = [", "    this.data.t = g(1,",
                                  "    const f = () =>"])
def test_r1_a_ternary_after_a_line_that_ends_with_a_t_delimiter_is_a_site(head):
    close = {"(": ")", "[": "]", ",": ")"}.get(head.rstrip()[-1], "")
    body = f'{head}\n      this.data.b === "weak" ? "danger" : "ok"{close};'
    source, mutants = F.small("web", body)
    assert any(m.operator == "cond_negate" and m.site.before.startswith('this.data.b === "weak" ?') for m in mutants), \
        F.described(source, mutants)


def test_r1_a_ternary_after_a_line_that_continues_the_condition_is_not():
    for tail in ("&&", "||", "+", "."):
        body = f'    const t = this.data.a {tail}\n      this.data.b === "weak" ? "danger" : "ok";'
        source, mutants = F.small("web", body)
        assert not any(m.operator == "cond_negate" for m in mutants), (tail, F.described(source, mutants))


def test_r2_a_newline_inside_a_multi_line_string_is_no_line_break():
    body = '    const s = `a\n? "x" : "y"\nb`;\n    this.data.s = s;'
    source, mutants = F.small("web", body)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == [("this.data.s = s;", "field_drop")]
    kt = '        val s = """\n        go()\n        """\n        data.s = s'
    source, mutants = F.small("android", kt)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == [("data.s = s", "field_drop")]
    sw = '        let s = """\n        go()\n        """\n        data.s = s'
    source, mutants = F.small("ios", sw)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == [("data.s = s", "field_drop")]


def test_r3_an_element_over_two_lines_keeps_its_lines(tmp_path):
    for platform, body in (("web", "    this.updateData({ a:\n      true });"),
                           ("android", "        data = data.copy(a =\n            true)")):
        path = F.SMALL[platform][0]
        source, _m = F.small(platform, body)
        spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {}}}}
        plan = M.plan_scopes(F.job(platform, spec, [path]), sources={path: source})
        board = M.Board({"x": plan}, {"x": ["run"]}, work=tmp_path)
        out = board.render()[path]
        body_lines = out.split("\n")[:source.count("\n")]
        assert len(out.split("\n")) >= source.count("\n")
        assert body_lines[-2].strip() == "}" or body_lines[-1].strip() == "}"
        assert [i for i, ln in enumerate(source.split("\n")) if ln.strip() == "}"] == \
            [i for i, ln in enumerate(out.split("\n")[:len(source.split("\n"))]) if ln.strip() == "}"]


def test_r4_an_object_key_named_default_is_no_label():
    body = '    const o = {\n      default:\n        this.make(),\n    };\n    this.data.o = o;'
    source, mutants = F.small("web", body)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == [("this.data.o = o;", "field_drop")]


def test_r2_the_closing_line_of_a_multi_line_string_can_continue_the_statement():
    body = '    const s = `a\n  b` +\n      this.data.go();\n    this.data.s = s;'
    source, mutants = F.small("web", body)
    assert [(line, op) for line, op, _e in F.described(source, mutants)] == [("this.data.s = s;", "field_drop")]


# --- 07 §5.1, a helper class: its file, by name, else by the one declaration of the type ---

KT_VM = "app/src/main/java/x/XViewModel.kt"
KT_OTHER = "app/src/main/java/x/Other.kt"
OBJECT_T = "object T {\n    fun of(a: Int): Int {\n        if (a == 1) { return 2 }\n        return 3\n    }\n}\n"


def _helper(platform, sources, paths=None):
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {}}, "unitContracts": [{"target": "T"}]}
    plan = _plan(platform, sources, spec, paths or sorted(sources))
    return {p: [(s.unit, s.function) for s in v] for p, v in plan.items() if v}, plan.missing.get("helper:T")


@pytest.mark.parametrize("platform, path, text", [
    ("android", KT_OTHER, "class Other {\n    fun a() {\n        b()\n    }\n}\n" + OBJECT_T),
    ("android", KT_OTHER, "class Other {\n" + OBJECT_T + "}\n"),   # a nested T is a declaration
    ("ios", "Sources/X/Other.swift", "struct Other {}\nenum T {\n    static func of(a: Int) -> Int {\n"
     "        if a == 1 { return 2 }\n        return 3\n    }\n}\n"),
    ("web", "src/other.ts", "export class Other {}\nexport class T {\n  of(a: number): number {\n"
     "    if (a === 1) { return 2; }\n    return 3;\n  }\n}\n"),
])
def test_5_1_a_helper_that_shares_a_file_is_found_by_its_declaration(platform, path, text):
    assert _helper(platform, {path: text}) == ({path: [("helper:T", "of")]}, None)


def test_5_1_the_file_named_after_the_helper_comes_first():
    named = "app/src/main/java/x/T.kt"
    assert _helper("android", {KT_OTHER: OBJECT_T, named: OBJECT_T}) == ({named: [("helper:T", "of")]}, None)
    # and one that holds no T is still the answer: the name decides the file
    assert _helper("android", {KT_OTHER: OBJECT_T, named: "class U {\n}\n"}) == ({}, f"T: no type T in {named}")


@pytest.mark.parametrize("sources, n", [
    ({KT_OTHER: OBJECT_T, KT_VM: OBJECT_T}, 2),
    ({KT_OTHER: "class A {\n" + OBJECT_T + "}\nclass B {\n" + OBJECT_T + "}\n"}, 2),   # in one file
    ({KT_OTHER: OBJECT_T, KT_VM: "data class T(val a: Int)\n"}, 2),                     # with no body
])
def test_5_1_two_types_of_the_name_choose_none(sources, n):
    assert _helper("android", sources) == (
        {}, f"T: {n} types named T among the run record's implementation files")


NO_KT, NO_SWIFT = (f"T: no file T.{e} among the run record's implementation files" for e in ("kt", "swift"))


def test_5_1_what_declares_no_type():
    extension = "extension T {\n    static func of(a: Int) -> Int {\n        if a == 1 { return 2 }\n        return 3\n    }\n}\n"
    assert _helper("ios", {"Sources/X/Other.swift": extension}) == ({}, NO_SWIFT)
    # an extension beside the declaration is no second declaration
    both = "enum T {\n}\n" + extension
    assert _helper("ios", {"Sources/X/Other.swift": both}) == ({"Sources/X/Other.swift": [("helper:T", "of")]}, None)
    assert _helper("android", {KT_OTHER: '// class T\nval s = "object T {"\nfun f(t: T) {\n    g(T::class)\n}\n'
                                         "class TT {\n}\ntypealias T = Int\n"}) == ({}, NO_KT)


@pytest.mark.parametrize("platform, ext, text", [
    ("android", "kt", "data class T(val a: Int)\n"), ("android", "kt", "object T\n\nfun a() {\n    b()\n}\n"),
    ("android", "kt", "class T(\n    val a: Int,\n    val f: () -> Int = { 1 },\n)\n")])
def test_5_1_a_declaration_with_no_body_has_no_function(platform, ext, text):
    """Found by its declaration, or in the file of its name: the type is there, and has nothing to mutate."""
    for path in (f"app/src/main/java/x/Other.{ext}", f"app/src/main/java/x/T.{ext}"):
        assert _helper(platform, {path: text}) == ({}, f"T: no function of T can be mutated in {path}")


def test_5_1_the_file_of_its_name_without_the_declaration():
    for platform, path, text in [
            ("android", "app/src/main/java/x/T.kt", "class U {\n}\n// class T\nclass TT\n"),
            ("ios", "Sources/X/T.swift", "enum U {\n}\nextension TT {\n}\n")]:
        assert _helper(platform, {path: text}) == ({}, f"T: no type T in {path}")


def test_5_1_a_launch_file_is_not_looked_in():
    job = F.job("android", {"metadata": {"name": "X"}, "unitContracts": [{"target": "T"}]}, [KT_OTHER])
    job.run["inputs"]["files"][0]["role"] = "launch"
    plan = M.plan_scopes(job, sources={KT_OTHER: OBJECT_T})
    assert not plan and plan.missing["helper:T"] == NO_KT


@pytest.mark.parametrize("name, id_owner", [("Draft", "Draft"), ("Zone", "XViewModel")])
def test_5_5_a_helper_nested_in_the_view_models_class(name, id_owner):
    """07 §5.1's note on ids, with §5.5's example: both ranges hold the site."""
    text = ("class XViewModel {\n    fun onTap() {\n        %s.of(1)\n    }\n" % name
            + OBJECT_T.replace("object T", f"object {name}") + "}\n")
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"onTap": {}}},
            "unitContracts": [{"target": name}, {"target": "XViewModel"}]}
    _plan_, _sites, mutants = F.mutate("android", {KT_VM: text}, spec, [KT_VM])
    inside = [m for m in mutants if f"helper:{name}" in m.units]
    assert inside and all(m.owner == {"kind": "helper", "name": name} for m in inside)
    m = next(m for m in inside if m.operator == "cond_negate")
    assert m.id == mutant_id(KT_VM, "helper", id_owner, "cond_negate", m.site.before, 0)
