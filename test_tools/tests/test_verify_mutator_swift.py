"""The mutator on the Swift fixture (07 §17.2): the exact mutant table, before / after, ids, the line shift, the
switched rewrite (07 §5.7's examples) and the plain rewrite."""
from __future__ import annotations

from jsonui_test_cli.verify import mutator as M

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["ios"]
G, C, R, L, LIT, FD, CD = "guard_off", "cond_negate", "rel_swap", "logic_swap", "literal", "field_drop", "call_drop"

EXPECTED_VM = [
    (16, G, False), (16, C, False),
    (17, G, False), (17, C, False),
    (18, FD, False),
    (21, G, False), (21, C, False),
    (24, FD, False), (24, LIT, False),
    (25, FD, False), (25, LIT, False),
    (29, CD, False),
    (30, G, True), (30, C, True), (30, G, True), (30, C, True),
    (31, FD, False),
    (33, C, False), (33, LIT, False),
    (34, FD, False),
    (36, FD, False), (36, LIT, False),
    (39, FD, False), (39, LIT, False),
    (44, C, False),
    (45, FD, False),
]


def test_the_scopes():
    plan, _sites, _mutants = F.mutate("ios")
    assert [(s.unit, s.function, s.depth, s.entry) for s in plan[VM]] == [
        ("method:onSubmit", "onSubmit", 0, True), ("method:onSubmit", "isStrong", 1, True)]
    assert [(s.unit, s.function, s.depth) for s in plan[PS]] == [("helper:PasswordStrength", "of", 0)]


def test_the_table_in_order():
    _plan, _sites, mutants = F.mutate("ios")
    assert F.table(mutants, VM) == EXPECTED_VM
    assert F.table(mutants, PS) == [(3, G, False), (3, C, False), (3, R, False)]


def test_before_after():
    _plan, _sites, mutants = F.mutate("ios")
    by = {(m.line, m.operator, m.column): m.site for m in mutants if m.path == VM}
    first = {(line, op): s for (line, op, _c), s in sorted(by.items(), key=lambda kv: kv[0][2], reverse=True)}
    assert (first[(16, G)].before, first[(16, G)].after) == ("!data.isSubmitting", "(!data.isSubmitting) || true")
    assert (first[(17, G)].after) == '(data.email == "") && false'
    assert (first[(29, CD)].before) == \
        "try await self.repository.createUser(email: self.data.email, password: self.data.password)"
    assert (first[(33, C)].before, first[(33, C)].after) == ("e.status == 409", "!(e.status == 409)")


def test_ids_survive_a_shift():
    sources = F.fixture_sources("ios")
    _p, _s, base = F.mutate("ios", sources)
    shifted = dict(sources)
    shifted[VM] = "\n" * 5 + sources[VM]
    _p, _s, moved = F.mutate("ios", shifted)
    assert [m.id for m in moved] == [m.id for m in base]


def test_render_schema_keeps_the_lines_and_matches_the_chapter(tmp_path):
    source, out = F.render_view_model("ios", tmp_path)
    lines = out.split("\n")
    tail = out.split("\n// jui-verify-mutate: switch", 1)[1]
    assert len(out.splitlines()) == len(source.splitlines()) + 1 + len(tail.splitlines())
    assert lines[15] == ("        guard JuiMutant_cedf17.alt(1, (!data.isSubmitting) || true, JuiMutant_cedf17.alt(2, "
                         "!(!data.isSubmitting), !data.isSubmitting)) else { return }")
    assert lines[23] == ("        if JuiMutant_cedf17.on(8) {} else { data.isSubmitting = "
                         "JuiMutant_cedf17.pick(9, true, false) }")
    assert "    init(repository: UserRepository) {" in lines          # no entry mark in init
    assert "    func reset() { _ = JuiMutant_cedf17.on(-3);" in lines
    assert "\nimport Foundation\n" not in out.split("// jui-verify-mutate: switch")[1]   # the file imports it


def test_render_plain_changes_only_its_site():
    sources = F.fixture_sources("ios")
    _plan, _sites, mutants = F.mutate("ios", sources)
    for m in mutants:
        src = sources[m.path]
        out = M.render_plain(src, m.site)
        s = m.site
        end = s.semi_end if s.shape == "stmt" else max(s.end, s.elem_end)
        assert out.count("\n") == src.count("\n")
        assert out[:s.start] == src[:s.start] and out[s.start:] == s.after + src[end:]
