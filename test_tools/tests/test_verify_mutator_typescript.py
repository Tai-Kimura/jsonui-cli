"""The mutator on the TypeScript fixture (07 §17.2): the exact mutant table, before / after, ids, the line shift,
the switched rewrite (07 §5.7's examples) and the plain rewrite."""
from __future__ import annotations

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.record import mutant_id
from jsonui_test_cli.verify.mutant_switch import WEB_IMPORT

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["web"]
G, C, R, L, LIT, FD, CD = "guard_off", "cond_negate", "rel_swap", "logic_swap", "literal", "field_drop", "call_drop"

EXPECTED_VM = [
    (11, G, False), (11, C, False),
    (12, G, False), (12, C, False),
    (13, FD, False),
    (16, G, False), (16, C, False),
    (18, FD, False), (18, LIT, False), (18, FD, False), (18, LIT, False),
    (20, CD, False),
    (21, G, True), (21, C, True),
    (22, CD, False),
    (24, C, False), (24, L, False), (24, R, False), (24, LIT, False),
    (25, CD, False),
    (27, FD, False), (27, LIT, False),
    (30, FD, False), (30, LIT, False),
    (34, C, False),
    (35, FD, False),
]


def test_the_scopes():
    plan, _sites, _mutants = F.mutate("web")
    assert [(s.unit, s.function, s.depth, s.entry) for s in plan[VM]] == [
        ("method:onSubmit", "updateData", 1, True), ("method:onSubmit", "onSubmit", 0, True),
        ("method:onSubmit", "isStrong", 1, True)]
    assert [(s.unit, s.function, s.depth) for s in plan[PS]] == [("helper:PasswordStrength", "of", 0)]
    assert plan.missing == {}


def test_the_table_in_order():
    _plan, _sites, mutants = F.mutate("web")
    assert F.table(mutants, VM) == EXPECTED_VM
    assert F.table(mutants, PS) == [(3, G, False), (3, C, False), (3, R, False)]
    assert [m.path for m in mutants] == sorted((m.path for m in mutants), key=lambda p: p.encode())


def test_before_after_and_ids():
    _plan, _sites, mutants = F.mutate("web")
    by = {(m.line, m.operator, m.site.before): m for m in mutants if m.path == VM}
    g = by[(11, G, "this.data.isSubmitting")]
    assert g.site.after == "(this.data.isSubmitting) && false"
    assert g.id == mutant_id(VM, "method", "onSubmit", G, "this.data.isSubmitting", 0) \
        == "b95dff483afe4b5aa2826b80442452d3fa2bfed8"
    assert g.owner == {"kind": "method", "name": "onSubmit"}
    assert by[(13, FD, 'emailError: "@register_email_required"')].site.after == ""
    assert by[(22, CD, 'this.router.push("/complete")')].site.after == ""
    assert by[(24, R, "===")].site.after == "!==" and by[(24, LIT, "409")].site.after == "410"
    assert by[(34, C, 'PasswordStrength.of(this.data.password) === "weak" ? "danger" : "ok"')].site.after == \
        'PasswordStrength.of(this.data.password) === "weak" ? "ok" : "danger"'
    assert all(m.owner == {"kind": "method", "name": "onSubmit"} for m in mutants if m.path == VM)
    assert all(m.owner == {"kind": "helper", "name": "PasswordStrength"} for m in mutants if m.path == PS)
    rec = g.as_record()
    assert (rec["line"], rec["column"], rec["endLine"], rec["endColumn"]) == (11, 9, 11, 31)


def test_ids_survive_a_shift_and_change_only_where_the_text_changes():
    sources = F.fixture_sources("web")
    _p, _s, base = F.mutate("web", sources)
    shifted = dict(sources)
    shifted[VM] = "\n" * 5 + sources[VM]
    _p, _s, moved = F.mutate("web", shifted)
    assert [m.id for m in moved] == [m.id for m in base]
    assert [m.line for m in moved if m.path == VM] == [m.line + 5 for m in base if m.path == VM]
    renamed = dict(sources)
    renamed[VM] = sources[VM].replace("if (this.data.isSubmitting) return;", "if (this.data.isBusy) return;")
    _p, _s, changed = F.mutate("web", renamed)
    differ = [(a.line, a.operator) for a, b in zip(base, changed) if a.id != b.id]
    assert differ == [(11, G), (11, C)]


def test_render_schema_keeps_the_lines_and_matches_the_chapter(tmp_path):
    source, out = F.render_view_model("web", tmp_path)
    lines = out.split("\n")
    assert out.endswith(WEB_IMPORT + "\n")
    assert len(out.splitlines()) == len(source.splitlines()) + 1
    assert lines[10] == ("    if ((__jm(1) ? ((this.data.isSubmitting) && false) : __jm(2) ? "
                         "(!(this.data.isSubmitting)) : (this.data.isSubmitting))) return;")
    assert lines[17] == ('    this.updateData({ ...(__jm(8) ? {} : { isSubmitting: (__jm(9) ? false : true) }), '
                         '...(__jm(10) ? {} : { errorVisibility: (__jm(11) ? "visible" : "gone") }) });')
    assert lines[21] == '      if (__jm(13)) {} else { this.router.push("/complete"); }'
    # entry marks: every function, reset included (07 §5.7 step 5)
    assert "  reset(): void { __jm(-5);" in lines
    # E1's condition is not switched
    assert lines[20] == "      if (seq !== this.seq) return;"


def test_render_plain_changes_only_its_site():
    sources = F.fixture_sources("web")
    _plan, _sites, mutants = F.mutate("web", sources)
    for m in mutants:
        src = sources[m.path]
        out = M.render_plain(src, m.site)
        assert out.count("\n") == src.count("\n")
        s = m.site
        end = s.semi_end if s.shape == "stmt" else max(s.end, s.elem_end)
        assert out[:s.start] == src[:s.start] and out[len(out) - (len(src) - end):] == src[end:]
        assert out[s.start:len(out) - (len(src) - end)] == s.after
    one = next(m for m in mutants if m.line == 18 and m.operator == FD)
    assert M.render_plain(sources[VM], one.site).split("\n")[17] == \
        '    this.updateData({ errorVisibility: "gone" });'
    call = next(m for m in mutants if m.line == 22)
    assert M.render_plain(sources[VM], call.site).split("\n")[21] == "      "
