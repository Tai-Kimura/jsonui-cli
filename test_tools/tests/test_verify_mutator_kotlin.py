"""The mutator on the Kotlin fixture (07 §17.2): the exact mutant table, before / after, ids, the line shift, the
switched rewrite (07 §5.7's examples) and the plain rewrite."""
from __future__ import annotations

from jsonui_test_cli.verify import mutator as M

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["android"]
G, C, R, L, LIT, FD, CD = "guard_off", "cond_negate", "rel_swap", "logic_swap", "literal", "field_drop", "call_drop"

EXPECTED_VM = [
    (18, G, False), (18, C, False),
    (19, G, False), (19, C, False),
    (20, FD, False),
    (23, G, False), (23, C, False),
    (25, FD, False), (25, LIT, False), (25, FD, False), (25, LIT, False),
    (28, CD, False),
    (29, G, True), (29, C, True),
    (30, CD, False),
    (34, LIT, False),
    (35, CD, False),
    (37, FD, False), (37, LIT, False),
    (40, FD, False), (40, LIT, False),
    (45, C, False),
    (46, FD, False),
]


def test_the_scopes():
    plan, _sites, _mutants = F.mutate("android")
    assert [(s.unit, s.function, s.depth, s.entry) for s in plan[VM]] == [
        ("method:onSubmit", "onSubmit", 0, True), ("method:onSubmit", "isStrong", 1, True)]
    assert [(s.unit, s.function, s.depth) for s in plan[PS]] == [("helper:PasswordStrength", "of", 0)]


def test_the_table_in_order():
    _plan, _sites, mutants = F.mutate("android")
    assert F.table(mutants, VM) == EXPECTED_VM
    assert F.table(mutants, PS) == [(5, G, False), (5, C, False), (5, R, False)]


def test_before_after():
    _plan, _sites, mutants = F.mutate("android")
    by = {(m.line, m.operator): m.site for m in mutants if m.path == VM}
    assert (by[(18, G)].before, by[(18, G)].after) == \
        ("_data.value.isSubmitting", "(_data.value.isSubmitting) && false")
    assert (by[(20, FD)].before, by[(20, FD)].after) == ('emailError = "@register_email_required"', "")
    assert (by[(30, CD)].before, by[(30, CD)].after) == ('onNavigate?.invoke("complete")', "")
    assert (by[(34, LIT)].before, by[(34, LIT)].after) == ("409", "410")


def test_ids_survive_a_shift():
    sources = F.fixture_sources("android")
    _p, _s, base = F.mutate("android", sources)
    shifted = dict(sources)
    shifted[VM] = "\n" * 5 + sources[VM]
    _p, _s, moved = F.mutate("android", shifted)
    assert [m.id for m in moved] == [m.id for m in base]
    assert [m.line for m in moved if m.path == VM] == [m.line + 5 for m in base if m.path == VM]


def test_render_schema_keeps_the_lines_and_matches_the_chapter(tmp_path):
    source, out = F.render_view_model("android", tmp_path)
    tail = out.split("\n// jui-verify-mutate: switch", 1)[1]
    assert len(out.splitlines()) == len(source.splitlines()) + 1 + len(tail.splitlines())
    lines = out.split("\n")
    assert lines[17] == ("        if ((if (JuiMutant_a15a31.on(1)) ((_data.value.isSubmitting) && false) else if "
                         "(JuiMutant_a15a31.on(2)) (!(_data.value.isSubmitting)) else "
                         "(_data.value.isSubmitting))) return")
    assert lines[24] == ("        _data.update { it.copy(isSubmitting = JuiMutant_a15a31.pick(8, "
                         "JuiMutant_a15a31.pick(9, true, false), it.isSubmitting), errorVisibility = "
                         "JuiMutant_a15a31.pick(10, "
                         'JuiMutant_a15a31.pick(11, "gone", "visible"), it.errorVisibility)) }')
    assert "private object JuiMutant_a15a31 {" in out and "fun <T> pick" in out
    assert "    fun reset() { JuiMutant_a15a31.on(-3);" in lines


def test_render_plain_changes_only_its_site():
    sources = F.fixture_sources("android")
    _plan, _sites, mutants = F.mutate("android", sources)
    for m in mutants:
        src = sources[m.path]
        out = M.render_plain(src, m.site)
        s = m.site
        end = s.semi_end if s.shape == "stmt" else max(s.end, s.elem_end)
        assert out.count("\n") == src.count("\n")
        assert out[:s.start] == src[:s.start] and out[s.start:] == s.after + src[end:]
    one = next(m for m in mutants if m.line == 20)
    assert M.render_plain(sources[VM], one.site).split("\n")[19] == "            _data.update { it.copy() }"
