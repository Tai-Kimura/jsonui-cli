"""Owners, counts, suppression, tags and ids of unexecuted arms (06 §12.5–§12.7).

The arms are written out by hand here — as §12.2–§12.4 make them from the
inputs of §21.3–§21.5 — so the platform-neutral `finish` is tested on its own.
"""
from __future__ import annotations

import dataclasses

import pytest

from jsonui_test_cli.verify import record
from jsonui_test_cli.verify.source_scan import (
    Extent,
    blocks,
    class_bodies,
    mask,
    member_functions,
    to_index,
)
from jsonui_test_cli.verify.unexecuted import Arm, finish
from tests._verify_project import VIEWMODEL, viewmodel_arms

WEB_PATH = "web/src/viewmodels/RegisterViewModel.ts"
KT_PATH = "android/app/src/main/java/com/example/signup/viewmodels/RegisterViewModel.kt"
SW_PATH = "ios/Signup/ViewModel/RegisterViewModel.swift"


def method_extents(source, language, cls, path, contracted=("onSubmit",)):
    code = mask(source, language)
    bl = blocks(code, language)
    return [dataclasses.replace(m, path=path, contracted=m.name in contracted)
            for m in member_functions(source, code, bl, cls, language)]


def helper_extents(source, language, cls, path, contracted=True):
    code = mask(source, language)
    bl = blocks(code, language)
    src_lines = lambda i: source.count("\n", 0, i) + 1  # noqa: E731
    return [Extent(cls, "helper", src_lines(b.head_start), src_lines(b.close), b.head_start, b.close + 1, "class",
                   path, contracted) for b in class_bodies(bl, cls, language)]


def by_owner(extents):
    return {(e["owner"]["kind"], e["owner"]["name"]): (e["startLine"], e["endLine"], e["contracted"],
                                                      e["armsTotal"], e["armsUnexecuted"]) for e in extents}


def summary(branches):
    return [(b["start"]["line"], b["kind"], b["precision"], b["tags"],
             b["suppressed"]["rule"] if b["suppressed"] else None) for b in branches]


# --- web, §21.3 ---


def _web(source=VIEWMODEL):
    extents = method_extents(source, "ts", "RegisterViewModel", WEB_PATH)
    return finish(viewmodel_arms(source, WEB_PATH), extents, {WEB_PATH: source}, "ts")


def test_web_branches():
    extents, branches, notes = _web()
    assert notes == []
    assert summary(branches) == [
        (7, "if-then", "arm", ["early-exit"], None),
        (17, "if-then", "arm", ["defensive"], None),
        (20, "if-else", "arm", ["logging"], "logging"),
        (29, "ternary-then", "arm", [], None),
        (29, "ternary-else", "arm", [], None)]
    positions = [((b["start"]["line"], b["start"]["column"]), (b["end"]["line"], b["end"]["column"])) for b in branches]
    assert positions == [((7, 5), (7, 33)), ((17, 7), (17, 53)), ((20, 14), (22, 8)), ((29, 64), (29, 74)),
                         ((29, 77), (29, 79))]
    assert branches[0]["excerpt"] == "if (this.submitting) return;"
    assert branches[0]["id"] == "7e300142d79f1412d02c8c8fdda964cc4a624088"
    assert branches[1]["id"] == "8a8e9aa31c292732ae987f45ab7e9e55b7b5bcad"
    assert all(b["owner"] == {"kind": "method", "name": "onSubmit"} for b in branches[:3])
    got = by_owner(extents)
    assert got[("method", "onSubmit")][:2] == (6, 26)
    assert got[("method", "onSubmit")][4] == 2
    assert got[("method", "onEmailChanged")] == (28, 30, False, 2, 2)


def test_web_arms_total_of_the_acceptance_table():
    extents, _branches, _notes = _web()
    assert by_owner(extents)[("method", "onSubmit")] == (6, 26, True, 8, 2)


def test_ids_do_not_move_with_the_lines():
    _e, before, _n = _web()
    _e, after, _n = _web_shifted("\n\n\n")
    assert [b["id"] for b in before] == [b["id"] for b in after]
    assert [b["start"]["line"] for b in after] == [b["start"]["line"] + 3 for b in before]


def _web_shifted(prefix):
    source = prefix + VIEWMODEL
    shift = prefix.count("\n")
    arms = [dataclasses.replace(a, start=a.start + len(prefix), end=a.end + len(prefix),
                                contain_end=None if a.contain_end is None else a.contain_end + len(prefix))
            for a in viewmodel_arms(VIEWMODEL, WEB_PATH)]
    assert shift == 3
    extents = method_extents(source, "ts", "RegisterViewModel", WEB_PATH)
    return finish(arms, extents, {WEB_PATH: source}, "ts")


def test_marker_suppresses_with_its_reason():
    marked = VIEWMODEL.replace(
        "      if (!(error instanceof ApiError)) throw error;",
        "      // jsonui-verify: ignore ApiError 以外は上位で処理する\n      if (!(error instanceof ApiError)) throw error;")
    line17 = marked.index("      if (!(error")
    offset = len(marked) - len(VIEWMODEL)
    arms = []
    for a in viewmodel_arms(VIEWMODEL, WEB_PATH):
        move = offset if a.start >= line17 - offset else 0
        arms.append(dataclasses.replace(a, start=a.start + move, end=a.end + move,
                                        contain_end=None if a.contain_end is None else a.contain_end + move))
    extents = method_extents(marked, "ts", "RegisterViewModel", WEB_PATH)
    ext, branches, _ = finish(arms, extents, {WEB_PATH: marked}, "ts")
    assert branches[1]["suppressed"] == {"rule": "marker", "reason": "ApiError 以外は上位で処理する"}
    assert branches[1]["tags"] == ["defensive"]
    assert by_owner(ext)[("method", "onSubmit")][4] == 1


def test_marker_arms_total_of_the_designer_table():
    """§21.3: the marker reaches every arm starting on the line below it — the then arm and the
    implicit else of line 17 — so armsTotal is 6, armsUnexecuted 1."""
    marked = VIEWMODEL.replace(
        "      if (!(error instanceof ApiError)) throw error;",
        "      // jsonui-verify: ignore ApiError 以外は上位で処理する\n      if (!(error instanceof ApiError)) throw error;")
    offset = len(marked) - len(VIEWMODEL)
    line17 = VIEWMODEL.index("      if (!(error")
    arms = []
    for a in viewmodel_arms(VIEWMODEL, WEB_PATH):
        arms.append(dataclasses.replace(
            a, start=a.start + (offset if a.start >= line17 else 0), end=a.end + (offset if a.end > line17 else 0),
            contain_end=None if a.contain_end is None else a.contain_end + offset))
    extents = method_extents(marked, "ts", "RegisterViewModel", WEB_PATH)
    ext, _b, _ = finish(arms, extents, {WEB_PATH: marked}, "ts")
    assert by_owner(ext)[("method", "onSubmit")][3:] == (6, 1)


def test_marker_without_reason_and_two_lines_up():
    bare = VIEWMODEL.replace("    if (this.submitting) return;",
                             "    // jsonui-verify: ignore\n    if (this.submitting) return;")
    two_up = VIEWMODEL.replace("    if (this.submitting) return;",
                               "    // jsonui-verify: ignore far away\n\n    if (this.submitting) return;")
    for source, tags in ((bare, ["early-exit", "marker-without-reason"]), (two_up, ["early-exit"])):
        start = source.index("    if (this.submitting)") + 4
        arm = Arm(WEB_PATH, start, source.index("\n", start), "if-then", "arm", 0, "if")
        extents = method_extents(source, "ts", "RegisterViewModel", WEB_PATH)
        _e, branches, _n = finish([arm], extents, {WEB_PATH: source}, "ts")
        assert branches[0]["suppressed"] is None
        assert branches[0]["tags"] == tags


ELSE_IF = """export class ElseIf {
  pick(x: number): void {
    if (x > 1) {
      this.a();
    } else if (x > 0) {
      this.b();
    } else {
      this.c();
    }
  }
  a(): void {}
  b(): void {}
  c(): void {}
}
"""


def test_else_if_contain_end():
    s = ELSE_IF
    path = "web/src/ElseIf.ts"
    ix = lambda line, col: to_index(s, line, col, "utf16-0")  # noqa: E731
    else7 = s.index("else", ix(7, 0))
    arms = [Arm(path, ix(3, 4), ix(9, 5), "if-then", "arm", 1, "if", contain_end=s.index("else", ix(5, 0))),
            Arm(path, ix(5, 11), ix(9, 5), "if-then", "arm", 0, "if", contain_end=else7),
            Arm(path, ix(7, 11), ix(9, 5), "if-else", "arm", 0, "if")]
    extents = helper_extents(s, "ts", "ElseIf", path)
    ext, branches, _ = finish(arms, extents, {path: s}, "ts")
    assert [(b["kind"], b["start"], b["end"]) for b in branches] == [
        ("if-then", {"line": 5, "column": 12}, {"line": 9, "column": 6}),
        ("if-else", {"line": 7, "column": 12}, {"line": 9, "column": 6})]
    assert by_owner(ext)[("helper", "ElseIf")] == (1, 14, True, 3, 2)


def test_same_range_counts_once_unless_then_and_implicit_else():
    s = "export class T {\n  f(a: boolean) {\n    return a ? () => 1 : 2;\n  }\n}\n"
    path = "web/src/T.ts"
    start = s.index("() => 1")
    arms = [Arm(path, start, start + 7, "ternary-then", "arm", 1, "cond-expr"),
            Arm(path, start, start + 7, "closure", "arm", 0, "fn")]
    ext, _b, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert by_owner(ext)[("method", "f")][3] == 1


def test_containment_and_same_ranges():
    s = ELSE_IF
    path = "web/src/ElseIf.ts"
    ix = lambda line, col: to_index(s, line, col, "utf16-0")  # noqa: E731
    outer = Arm(path, ix(3, 4), ix(9, 5), "if-then", "arm", 0, "if")
    inner = Arm(path, ix(4, 6), ix(4, 15), "logical-rhs", "arm", 0, "binary-expr")
    twin_a = Arm(path, ix(12, 2), ix(12, 14), "closure", "arm", 0, "fn")
    twin_b = Arm(path, ix(12, 2), ix(12, 14), "closure", "arm", 0, "fn")
    ran = Arm(path, ix(13, 2), ix(13, 14), "closure", "arm", 3, "fn")
    extents = helper_extents(s, "ts", "ElseIf", path)
    ext, branches, _ = finish([outer, inner, twin_a, twin_b, ran], extents, {path: s}, "ts")
    # inner is inside outer, the twins count once, the closure that ran is no arm
    assert [(b["start"]["line"], b["kind"]) for b in branches] == [(3, "if-then"), (12, "closure")]
    assert by_owner(ext)[("helper", "ElseIf")][3:] == (3, 2)


def test_same_text_twice_gets_two_occurrences():
    s = "export class T {\n  f(a: boolean, b: boolean) {\n    if (a) return;\n    if (a) return;\n  }\n}\n"
    path = "web/src/T.ts"
    arms = [Arm(path, s.index("if (a)"), s.index(";") + 1, "if-then", "arm", 0, "if"),
            Arm(path, s.rindex("if (a)"), s.rindex(";") + 1, "if-then", "arm", 0, "if")]
    _e, branches, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert [b["id"] for b in branches] == [
        record.branch_id(path, "method", "f", "if-then", "if (a) return;", 0),
        record.branch_id(path, "method", "f", "if-then", "if (a) return;", 1)]


def test_arms_outside_any_extent_are_dropped_and_counted():
    s = VIEWMODEL
    arm = Arm(WEB_PATH, 0, 5, "if-then", "arm", 0, "if")
    _e, branches, notes = finish([arm], method_extents(s, "ts", "RegisterViewModel", WEB_PATH), {WEB_PATH: s}, "ts")
    assert branches == [] and notes == ["arms outside any extent: 1"]


def test_web_default_arg_and_binary_expr():
    s = "export class T {\n  f(a = 1, b?: number) {\n    return b ?? 2;\n  }\n}\n"
    path = "web/src/T.ts"
    arms = [Arm(path, s.index("1"), s.index("1") + 1, "logical-rhs", "arm", 0, "default-arg"),
            Arm(path, s.index("2"), s.index("2") + 1, "logical-rhs", "arm", 0, "binary-expr")]
    _e, branches, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert [b["suppressed"] for b in branches] == [{"rule": "compiler", "reason": "default argument"}, None]


# --- Android, §21.4 ---

KOTLIN = """package com.example.signup.viewmodels

class RegisterViewModel(private val useCase: RegisterUseCase) : ViewModel() {
    private fun onSubmit() {
        if (submitting) return
        val email = _data.value.email
        if (email.isEmpty()) {
            _data.update { it.copy(emailError = "required") }
            return
        }
        viewModelScope.launch {
            try {
                useCase.register(email)
                onNavigate?.invoke(Screen.Done)
            } catch (e: HttpException) {
                when (e.code()) {
                    409 -> onNavigate?.invoke(Screen.Login)
                    else -> Log.w("register", "failed")
                }
            } catch (e: Exception) {
                error("unexpected")
            }
        }
    }
}
"""


def _line(s, n):
    start = to_index(s, n, 0, "utf16-0")
    while s[start] == " ":
        start += 1
    return start, s.index("\n", start)


def _block_arm(s, path, open_line, kind, count, origin="block"):
    start = s.index("{", to_index(s, open_line, 0, "utf16-0"))
    code = mask(s, "kotlin")
    b = next(b for b in blocks(code, "kotlin") if b.open == start)
    return Arm(path, start, b.close + 1, kind, "arm", count, origin)


def _line_arm(s, path, n, kind="line-partial", count=0):
    a, b = _line(s, n)
    return Arm(path, a, b, kind, "line", count, "line")


def android_arms(s=KOTLIN, path=KT_PATH):
    return [
        _block_arm(s, path, 7, "if-then", 1), _block_arm(s, path, 11, "closure", 1),
        _block_arm(s, path, 15, "catch", 1), _block_arm(s, path, 20, "catch", 0),
        Arm(path, *_line(s, 17), "switch-case", "arm", 1, "entry"),
        Arm(path, *_line(s, 18), "switch-default", "arm", 0, "entry"),
        _line_arm(s, path, 5), _line_arm(s, path, 14), _line_arm(s, path, 17)]


def test_android_branches():
    extents = method_extents(KOTLIN, "kotlin", "RegisterViewModel", KT_PATH)
    ext, branches, notes = finish(android_arms(), extents, {KT_PATH: KOTLIN}, "kotlin")
    assert by_owner(ext) == {("method", "onSubmit"): (4, 24, True, 4, 1)}
    assert summary(branches) == [
        (5, "line-partial", "line", [], None),
        (14, "line-partial", "line", [], "compiler"),
        (17, "line-partial", "line", [], "compiler"),
        (18, "switch-default", "arm", ["logging"], "logging"),
        (20, "catch", "arm", ["defensive"], "unreachable")]
    assert branches[1]["suppressed"]["reason"] == "safe-call or cast nil arm"
    assert branches[2]["suppressed"]["reason"] == "safe-call or cast nil arm"
    assert branches[4]["suppressed"]["reason"] == "the arm cannot be reached by construction (error)"
    assert branches[0]["start"] == {"line": 5, "column": None} and branches[0]["end"] == {"line": 5, "column": None}
    assert branches[0]["id"] == "21d6dcbe12b9ae16ac78cad431131b4edd06e86f"
    assert notes == []


@pytest.mark.parametrize("body,rule", [
    ("        val enabled = !loading\n", ("compiler", "no branch syntax on the line")),
    ("        val name = input ?: return\n", None),
])
def test_android_line_rules(body, rule):
    s = f"class A {{\n    fun f() {{\n{body}    }}\n}}\n"
    path = "a/A.kt"
    arms = [_line_arm(s, path, 3)]
    _e, branches, _n = finish(arms, method_extents(s, "kotlin", "A", path, ()), {path: s}, "kotlin")
    got = branches[0]["suppressed"]
    assert (None if got is None else (got["rule"], got["reason"])) == rule


def test_android_inline_function_body():
    s = "class A {\n    inline fun f(x: Boolean) {\n        if (x) {\n            g()\n        }\n    }\n}\n"
    path = "a/A.kt"
    _e, branches, _n = finish([_block_arm(s, path, 3, "if-then", 0)], method_extents(s, "kotlin", "A", path, ()),
                              {path: s}, "kotlin")
    assert branches[0]["suppressed"] == {"rule": "compiler", "reason": "inline function body"}


GEN = """class A {
    fun f(k: String, v: Any?) {
        when (k) {
            // >>> GENERATED_CODE_START
            "email" -> copy(email = v as? String ?: email)
            // >>> GENERATED_CODE_END
            // >>> GENERATED_CODE_START
            "name" -> copy(name = v as? String ?: name)
            // >>> GENERATED_DISPLAY_LOGIC_END
        }
        "x" -> copy(x = v as? String ?: x)
    }
}
"""


def test_generated_marker_region():
    path = "a/A.kt"
    arms = [_line_arm(GEN, path, 5), _line_arm(GEN, path, 8), _line_arm(GEN, path, 11)]
    _e, branches, _n = finish(arms, method_extents(GEN, "kotlin", "A", path, ()), {path: GEN}, "kotlin")
    assert [b["suppressed"] for b in branches] == [
        {"rule": "generated", "reason": "inside a GENERATED_CODE marker region"}, None, None]


def test_generated_file():
    s = "// @generated by a tool\nclass A {\n    fun f() {\n        val x = !y\n    }\n}\n"
    path = "a/A.kt"
    _e, branches, _n = finish([_line_arm(s, path, 4)], method_extents(s, "kotlin", "A", path, ()), {path: s},
                              "kotlin")
    assert branches[0]["suppressed"] == {"rule": "generated", "reason": "the file is @generated"}


# --- iOS, §21.5 ---

SWIFT = """import Foundation

final class RegisterViewModel {
    var data = RegisterData()

    func onSubmit() {
        guard !submitting else { return }
        if data.email.isEmpty {
            data.emailError = "required"
            return
        }
        submitting = true
        task = Task { @MainActor [weak self] in
            do {
                try await self?.useCase.register()
                self?.navigateToDone = true
            } catch ApiError.status(409) {
                self?.navigateToLogin = true
            } catch {
                fatalError("unexpected")
            }
        }
    }
}
"""


def ios_arms(s=SWIFT, path=SW_PATH, then_count=1):
    ix = lambda line, col: to_index(s, line, col, "utf8-1")  # noqa: E731
    if_pos = s.index("if data")
    return [
        Arm(path, ix(4, 16), ix(4, 30), "closure", "arm", 3, "vpfi"),
        Arm(path, ix(7, 32), ix(7, 42), "guard-else", "arm", 0, "region"),
        Arm(path, ix(8, 31), ix(11, 10), "if-then", "arm", then_count, "region"),
        Arm(path, if_pos, ix(8, 31), "if-implicit-else", "arm", max(0, 3 - then_count), "region"),
        Arm(path, ix(13, 21), ix(22, 10), "closure", "arm", 2, "fU"),
        Arm(path, ix(17, 42), ix(19, 14), "catch", "arm", 1, "region"),
        Arm(path, ix(19, 21), ix(21, 14), "catch", "arm", 0, "region")]


def test_ios_branches():
    extents = method_extents(SWIFT, "swift", "RegisterViewModel", SW_PATH)
    ext, branches, notes = finish(ios_arms(), extents, {SW_PATH: SWIFT}, "swift")
    assert by_owner(ext) == {("method", "onSubmit"): (6, 23, True, 4, 1)}
    assert [(b["start"]["line"], b["kind"], b["start"]["column"], b["end"]["column"], b["tags"],
             b["suppressed"]["rule"] if b["suppressed"] else None) for b in branches] == [
        (7, "guard-else", 32, 42, ["early-exit"], None),
        (19, "catch", 21, 14, ["defensive"], "unreachable")]
    assert branches[1]["suppressed"]["reason"] == "the arm cannot be reached by construction (fatalError)"
    assert branches[0]["id"] == "46982ea68fe467a9895787bf582aedb6bffc5520"
    assert notes == ["arms outside any extent: 1"]


def test_ios_implicit_else_unexecuted():
    extents = method_extents(SWIFT, "swift", "RegisterViewModel", SW_PATH)
    ext, branches, _ = finish(ios_arms(then_count=3), extents, {SW_PATH: SWIFT}, "swift")
    assert [(b["start"]["line"], b["kind"]) for b in branches] == [
        (7, "guard-else"), (8, "if-implicit-else"), (19, "catch")]
    assert (branches[1]["start"], branches[1]["end"]) == ({"line": 8, "column": 9}, {"line": 8, "column": 31})
    assert by_owner(ext)[("method", "onSubmit")][4] == 2


def test_ios_property_initializer_and_assert():
    """§12.4 / §12.6: the initializer record (vpfi) is an arm suppressed as `property initializer`;
    the assert's @autoclosure argument (a `fu` record) is no arm at all."""
    from jsonui_test_cli.verify.coverage import Region
    from jsonui_test_cli.verify.unexecuted import ios_arms
    s = ("final class Cache {\n    var cache = [String: Int]()\n    func put(_ count: Int) {\n"
         "        assert(count > 0)\n    }\n}\n")
    path = "ios/Cache.swift"
    init_start = s.index("[String")
    cond = s.index("count > 0")
    regions = [Region(init_start, s.index("()") + 2, 0, "$s5Cache5cacheSDySSSiGvpfi", True),
               Region(s.index("{", s.index("func put")), s.rindex("}", 0, s.rindex("}")) + 1, 1,
                      "$s5Cache3putyySiF", True),
               Region(cond, cond + len("count > 0"), 0, "$s5Cache3putyySiFSbyXEfu_", True)]
    arms = ios_arms(path, s, regions)
    extents = helper_extents(s, "swift", "Cache", path)
    _e, branches, _n = finish(arms, extents, {path: s}, "swift")
    assert [b["suppressed"] for b in branches] == [{"rule": "compiler", "reason": "property initializer"}]


def test_swift_print_only_then_side_is_logging():
    s = "final class A {\n    func f(debug: Bool) {\n        if debug { print(\"x\") }\n    }\n}\n"
    path = "ios/A.swift"
    code = mask(s, "swift")
    b = [b for b in blocks(code, "swift") if b.kind == "if-then"][0]
    arm = Arm(path, b.open, b.close + 1, "if-then", "arm", 0, "region")
    _e, branches, _n = finish([arm], method_extents(s, "swift", "A", path, ()), {path: s}, "swift")
    assert branches[0]["suppressed"] == {"rule": "logging", "reason": "the arm only logs"}


def test_a_wrapped_logging_call_is_one_statement():
    """§12.6: statements split on newlines only outside brackets."""
    s = ("export class T {\n  f(e: { status: number }, x: boolean) {\n    if (x) {\n      g();\n    } else {\n"
         "      console.warn(\n        \"register failed\",\n        e.status,\n      );\n    }\n  }\n}\n")
    path = "web/src/T.ts"
    start = s.index("{", s.index("} else"))
    end = s.index("}", s.index(");")) + 1
    arm = Arm(path, start, end, "if-else", "arm", 0, "if")
    _e, branches, _n = finish([arm], method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert branches[0]["suppressed"] == {"rule": "logging", "reason": "the arm only logs"}


@pytest.mark.parametrize("body,tags,suppressed", [
    ('guard ready else { print("skip"); return }', [], None),
    ("do { try f() } catch {}", [], None),
    ("if x { throw error }", ["defensive"], None),
    ("if x { return fatalErrorCount }", ["early-exit"], None),
])
def test_ios_rules_that_do_not_suppress(body, tags, suppressed):
    s = f"final class A {{\n    func f() {{\n        {body}\n    }}\n}}\n"
    path = "ios/A.swift"
    code = mask(s, "swift")
    last = [b for b in blocks(code, "swift") if b.kind in ("guard-else", "catch", "if-then")][-1]
    kind = last.kind
    arm = Arm(path, last.open, last.close + 1, kind, "arm", 0, "region")
    _e, branches, _n = finish([arm], method_extents(s, "swift", "A", path, ()), {path: s}, "swift")
    assert branches[0]["tags"] == tags and branches[0]["suppressed"] == suppressed


def test_arms_of_one_branch_never_contain_each_other():
    """§12.5 step 5: a ternary's two sides with null end columns both run to the line's end, yet
    both stay (they are two paths of one branch, not nested)."""
    from jsonui_test_cli.verify.unexecuted import web_arms
    s = "export class T {\n  f(a: boolean) {\n    return a ? 1 : 2;\n  }\n}\n"
    path = "web/src/T.ts"
    value = {"branchMap": {"0": {"type": "cond-expr", "loc": {"start": {"line": 3, "column": 11},
                                                              "end": {"line": 3, "column": None}},
                                 "locations": [{"start": {"line": 3, "column": 15}, "end": {"line": 3, "column": None}},
                                               {"start": {"line": 3, "column": 19}, "end": {"line": 3, "column": None}}]}},
             "b": {"0": [0, 0]}, "statementMap": {}, "s": {}, "fnMap": {}, "f": {}}
    arms = web_arms(path, s, value)
    _e, branches, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert [b["kind"] for b in branches] == ["ternary-then", "ternary-else"]


def test_different_precision_is_counted_apart():
    """§12.5 step 4/6: an Android when entry (arm) and its line arm share the line's range; the entry
    is suppressed (logging), the line arm is not. armsTotal 1 (the line arm); step 5 keeps the entry
    (made first) for the shared range, so armsUnexecuted is 0 — never more than armsTotal."""
    s = ("class A {\n    fun f(k: Int, x: String?) {\n        when (k) {\n"
         "            1 -> Log.w(\"t\", x ?: \"none\")\n        }\n    }\n}\n")
    path = "a/A.kt"
    entry = Arm(path, *_line(s, 4), "switch-case", "arm", 0, "entry")
    line = Arm(path, *_line(s, 4), "line-partial", "line", 0, "line")
    ext, branches, _ = finish([entry, line], method_extents(s, "kotlin", "A", path, ()), {path: s}, "kotlin")
    assert by_owner(ext)[("method", "f")][3:] == (1, 0)
    assert [b["suppressed"]["rule"] if b["suppressed"] else None for b in branches] == ["logging"]


def test_an_open_ended_expression_arm_does_not_hold_its_own_line():
    """§12.5 step 5: `a && b ? 1 : 2` with null end columns, b and 1 not executed: 2 arms."""
    from jsonui_test_cli.verify.unexecuted import web_arms
    s = "export class T {\n  f(a: boolean, b: boolean) {\n    return a && b ? 1 : 2;\n  }\n}\n"
    path = "web/src/T.ts"

    def loc(col):
        return {"start": {"line": 3, "column": col}, "end": {"line": 3, "column": None}}
    value = {"branchMap": {
        "0": {"type": "cond-expr", "loc": loc(11), "locations": [loc(20), loc(24)]},
        "1": {"type": "binary-expr", "loc": loc(11), "locations": [loc(11), loc(16)]}},
        "b": {"0": [0, 1], "1": [1, 0]}, "statementMap": {}, "s": {}, "fnMap": {}, "f": {}}
    arms = web_arms(path, s, value)
    _e, branches, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert sorted(b["kind"] for b in branches) == ["logical-rhs", "ternary-then"]


def test_an_open_ended_arm_still_holds_later_lines():
    from jsonui_test_cli.verify.unexecuted import web_arms
    s = "export class T {\n  f(a: boolean) {\n    return a ? g(() => {\n      h();\n    }) : 2;\n  }\n}\n"
    path = "web/src/T.ts"
    value = {"branchMap": {"0": {"type": "cond-expr",
                                 "loc": {"start": {"line": 3, "column": 11}, "end": {"line": 5, "column": None}},
                                 "locations": [{"start": {"line": 3, "column": 15}, "end": {"line": 5, "column": None}},
                                               {"start": {"line": 5, "column": 9}, "end": {"line": 5, "column": None}}]}},
             "b": {"0": [0, 1]}, "statementMap": {}, "s": {}, "f": {"0": 0},
             "fnMap": {"0": {"name": "(anonymous_0)", "loc": {"start": {"line": 4, "column": 6},
                                                             "end": {"line": 4, "column": 10}}}}}
    arms = web_arms(path, s, value)
    _e, branches, _n = finish(arms, method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert [b["kind"] for b in branches] == ["ternary-then"]


def test_a_swift_extension_is_no_helper_of_its_own(tmp_path):
    """§11.5: `extension String { … }` makes no range; an extension of a type declared in the
    implementation files joins that type."""
    from jsonui_test_cli.verify.unexecuted import ExtentInputs, collect_extents
    src = tmp_path / "ios"
    src.mkdir()
    (src / "Ext.swift").write_text("extension String {\n    func shout() -> String {\n        if isEmpty { return self }\n"
                                   "        return uppercased()\n    }\n}\n", encoding="utf-8")
    (src / "S.swift").write_text("struct S {\n    var a = 1\n}\nextension S {\n    func f() {\n    }\n}\n",
                                 encoding="utf-8")
    ctx = ExtentInputs(screen="register", platform="ios", language="swift", repo_root=record.canonical_path(tmp_path),
                       spec=None, viewmodel_files=[], implementation_files=[src / "Ext.swift", src / "S.swift"],
                       coverage_files=[], source_roots=(src,), unit_targets=[], app_targets=[], method_extents={})
    extents, _sources = collect_extents(ctx, [])
    assert [(e.path, e.name, e.start_line) for e in extents] == [("ios/S.swift", "S", 1), ("ios/S.swift", "S", 4)]


def test_a_location_without_an_end_line_runs_to_the_start_line_end():
    from jsonui_test_cli.verify.unexecuted import web_arms
    s = "export class T {\n  f(a: boolean) {\n    return a ? 1 : 2;\n  }\n}\n"
    value = {"branchMap": {"0": {"type": "cond-expr", "loc": {"start": {"line": 3, "column": 11}, "end": {}},
                                 "locations": [{"start": {"line": 3, "column": 15}, "end": {}},
                                               {"start": {"line": 3, "column": 19}, "end": {}}]}},
             "b": {"0": [0, 1]}, "statementMap": {}, "s": {}, "fnMap": {}, "f": {}}
    arms = web_arms("web/src/T.ts", s, value)
    assert [s[a.start:a.end] for a in arms] == ["1 : 2;", "2;"]


def test_a_braced_case_body_is_read_inside_the_braces():
    """§12.6 body: `default: { console.warn("x") }` only logs."""
    s = ("export class T {\n  f(k: number) {\n    switch (k) {\n      case 1: return 1;\n"
         "      default: { console.warn(\"x\") }\n    }\n  }\n}\n")
    path = "web/src/T.ts"
    start = s.index("default")
    arm = Arm(path, start, s.index("}", start) + 1, "switch-default", "arm", 0, "switch")
    _e, branches, _n = finish([arm], method_extents(s, "ts", "T", path, ()), {path: s}, "ts")
    assert branches[0]["suppressed"] == {"rule": "logging", "reason": "the arm only logs"}
