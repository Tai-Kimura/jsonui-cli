"""The two owners of a mutant (07 §5.5): the one its record shows, and the one its id is made from."""
from __future__ import annotations

import pytest

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.record import mutant_id

from tests import _verify_mutator as F

VM = {"web": "src/FormViewModel.ts", "android": "app/FormViewModel.kt", "ios": "Sources/FormViewModel.swift"}
SOURCE = {
    "web": """export class FormViewModel {
  onSend(): void {
    if (this.a) { this.b = 1; }
    this.shared();
  }
  onOther(): void {
    this.shared();
  }
  private shared(): void {
    if (this.c) { this.b = 2; }
  }
  free(): void {
    if (this.d) { this.b = 3; }
  }
}
""",
    "android": """class FormViewModel {
    fun onSend() {
        if (a) { b = 1 }
        shared()
    }
    fun onOther() {
        shared()
    }
    private fun shared() {
        if (c) { b = 2 }
    }
    fun free() {
        if (d) { b = 3 }
    }
}
""",
    "ios": """final class FormViewModel {
    func onSend() {
        if a { b = 1 }
        shared()
    }
    func onOther() {
        shared()
    }
    private func shared() {
        if c { b = 2 }
    }
    func free() {
        if d { b = 3 }
    }
}
""",
}


def _spec(*targets: str) -> dict:
    return {"metadata": {"name": "Form"}, "branchContracts": {"methods": {"onSend": {}, "onOther": {}}},
            "unitContracts": [{"target": t, "cases": []} for t in targets]}


def _conditions(platform: str, mutants) -> dict:
    """{the condition's letter: its mutant}."""
    return {m.site.before[-1]: m for m in mutants if m.operator in ("cond_negate", "guard_off")
            and m.site.before[-1] in "acd"}


@pytest.mark.parametrize("platform", ["web", "android", "ios"])
def test_5_5_a_mutant_in_a_method_shows_the_method_when_the_helper_is_the_view_model(platform):
    path = VM[platform]
    _plan, _sites, mutants = F.mutate(platform, {path: SOURCE[platform]}, _spec("FormViewModel"), [path])
    by = _conditions(platform, mutants)
    assert by["a"].owner == {"kind": "method", "name": "onSend"}
    assert by["c"].owner == {"kind": "method", "name": "onSend"}       # one depth, both methods: the first expected
    assert by["d"].owner == {"kind": "helper", "name": "FormViewModel"}   # in no method's range
    # the id is made from the helper, as it was before the two owners were told apart
    for m in by.values():
        assert m.id == mutant_id(path, "helper", "FormViewModel", m.operator, m.site.before, 0)
        assert m.as_record()["owner"] == m.owner


@pytest.mark.parametrize("platform", ["web", "android", "ios"])
def test_5_5_with_no_helper_both_owners_are_the_method(platform):
    path = VM[platform]
    _plan, _sites, mutants = F.mutate(platform, {path: SOURCE[platform]}, _spec(), [path])
    by = _conditions(platform, mutants)
    assert set(by) == {"a", "c"}
    for m in by.values():
        assert m.owner == {"kind": "method", "name": "onSend"}
        assert m.id == mutant_id(path, "method", "onSend", m.operator, m.site.before, 0)


@pytest.mark.parametrize("other, id_owner", [("Draft", "Draft"), ("Step", "FormViewModel")])
def test_5_5_two_helpers_over_one_site(other, id_owner):
    """Draft sorts before FormViewModel, Step after it: the record shows the helper that is not the ViewModel either
    way, and the id takes the first name."""
    path = VM["android"]
    plan, sites, _ = F.mutate("android", {path: SOURCE["android"]}, _spec("FormViewModel"), [path])
    send = next(s for s in plan[path] if s.unit == "method:onSend" and s.depth == 0)
    plan[path].append(M.Scope(f"helper:{other}", "onSend", send.body_open, send.body_close, 0, True))
    mutants, _capped = M.assign(plan, sites, ["onSend", "onOther"])
    m = _conditions("android", mutants)["a"]
    assert m.owner == {"kind": "helper", "name": other}
    assert m.id == mutant_id(path, "helper", id_owner, m.operator, m.site.before, 0)


def test_5_5_a_helper_called_from_a_method_stays_the_owner():
    """Only the ViewModel's own class gives way to the method: another class's code is that class's."""
    path = VM["android"]
    plan, sites, _ = F.mutate("android", {path: SOURCE["android"]}, _spec(), [path])
    send = next(s for s in plan[path] if s.unit == "method:onSend" and s.depth == 0)
    plan[path].append(M.Scope("helper:PasswordStrength", "of", send.body_open, send.body_close, 0, True))
    m = _conditions("android", M.assign(plan, sites, ["onSend", "onOther"])[0])["a"]
    assert m.owner == {"kind": "helper", "name": "PasswordStrength"}


def test_5_5_the_app_contracts_have_no_view_model_class():
    job = F.job("android", {"metadata": {"name": "Form"}, "unitContracts": [{"target": "FormViewModel"}]},
                [VM["android"]])
    job.screen = "_app"
    plan = M.plan_scopes(job, sources={VM["android"]: SOURCE["android"]})
    sites = {p: M.find_sites(plan.files[p], [(s.body_open, s.body_close) for s in v]) for p, v in plan.items()}
    mutants, _capped = M.assign(plan, sites, [])
    assert mutants and all(m.owner == {"kind": "helper", "name": "FormViewModel"} for m in mutants)
    assert plan.vm_class is None
