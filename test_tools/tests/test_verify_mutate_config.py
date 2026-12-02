"""07 §1.3: load_mutate's checks and defaults."""
from __future__ import annotations

import json

import pytest

from jsonui_test_cli.verify.config import VerifyConfigError, load_mutate


def _app(tmp_path, mutate=None):
    app = tmp_path / "repo" / "app"
    app.mkdir(parents=True)
    doc = {"platforms": {"web": {}}, "test": {"verify": {}}}
    if mutate is not None:
        doc["test"]["verify"]["mutate"] = mutate
    (app / "jui.config.json").write_text(json.dumps(doc), encoding="utf-8")
    return app


def test_defaults(tmp_path):
    app = _app(tmp_path)
    m = load_mutate(app, repo_root=str(tmp_path / "repo"))
    assert m.budget_minutes == 60 and m.screen_budget_minutes == {"web": 10, "android": 20, "ios": 30}
    assert m.clone_root == app.resolve() and m.clone_exclude == ()
    m = load_mutate(_app(tmp_path / "b", {"budgetMinutes": 0, "screenBudgetMinutes": {"ios": 5}, "cloneRoot": "..",
                                          "cloneExclude": ["fixtures", "a/b"], "_note": "x"}),
                    repo_root=str(tmp_path / "b" / "repo"))
    assert m.budget_minutes == 0 and m.screen_budget_minutes["ios"] == 5 and m.screen_budget_minutes["web"] == 10
    assert m.clone_root == (tmp_path / "b" / "repo").resolve() and m.clone_exclude == ("fixtures", "a/b")


@pytest.mark.parametrize("mutate,message", [
    ([], "test.verify.mutate must be an object"),
    ({"budget": 1}, "test.verify.mutate.budget: unknown key"),
    ({"screenBudgetMinutes": {"mac": 1}}, "test.verify.mutate.screenBudgetMinutes.mac: no such platform "
                                          "(web, android, ios)"),
    ({"budgetMinutes": True}, "test.verify.mutate.budgetMinutes: expected a number"),
    ({"screenBudgetMinutes": 3}, "test.verify.mutate.screenBudgetMinutes: expected an object"),
    ({"cloneRoot": 1}, "test.verify.mutate.cloneRoot: expected a string"),
    ({"cloneExclude": ["a", 1]}, "test.verify.mutate.cloneExclude: expected an array of strings"),
    ({"budgetMinutes": -1}, "test.verify.mutate.budgetMinutes: must be 0 or more"),
    ({"screenBudgetMinutes": {"web": -2}}, "test.verify.mutate.screenBudgetMinutes.web: must be 0 or more"),
    ({"cloneRoot": ""}, "test.verify.mutate.cloneRoot:  must be a relative path inside the repository"),
    ({"cloneRoot": "/abs"}, "test.verify.mutate.cloneRoot: /abs must be a relative path inside the repository"),
    ({"cloneRoot": "../.."}, "test.verify.mutate.cloneRoot: ../.. must be a relative path inside the repository"),
    ({"cloneExclude": [""]}, "test.verify.mutate.cloneExclude[0]: expected a relative path or a name"),
    ({"cloneExclude": ["ok", "/abs"]}, "test.verify.mutate.cloneExclude[1]: expected a relative path or a name"),
])
def test_errors(tmp_path, mutate, message):
    app = _app(tmp_path, mutate)
    with pytest.raises(VerifyConfigError) as e:
        load_mutate(app, repo_root=str(tmp_path / "repo"))
    assert e.value.args[0] == message


def test_a_missing_clone_root(tmp_path):
    app = _app(tmp_path, {"cloneRoot": "nope"})
    with pytest.raises(VerifyConfigError) as e:
        load_mutate(app, repo_root=str(tmp_path / "repo"))
    assert e.value.args[0] == f"test.verify.mutate.cloneRoot: {(app / 'nope').resolve()} does not exist"


@pytest.mark.parametrize("value,key", [(10 ** 400, "budgetMinutes"), (float("nan"), "budgetMinutes"),
                                       (float("inf"), "budgetMinutes")])
def test_r14_s5_huge_nan_and_infinite_budgets(tmp_path, value, key):
    app = tmp_path / "repo" / "app"
    app.mkdir(parents=True)
    text = json.dumps({"platforms": {"web": {}}, "test": {"verify": {"mutate": {key: 0}}}})
    text = text.replace(f'"{key}": 0', f'"{key}": {value if isinstance(value, int) else ("NaN" if value != value else "Infinity")}')
    (app / "jui.config.json").write_text(text, encoding="utf-8")
    with pytest.raises(VerifyConfigError) as e:
        load_mutate(app, repo_root=str(tmp_path / "repo"))
    assert e.value.args[0] == f"test.verify.mutate.{key}: must be 0 or more"
    sb = json.dumps({"platforms": {"web": {}}, "test": {"verify": {"mutate": {"screenBudgetMinutes": {"web": 0}}}}})
    (app / "jui.config.json").write_text(sb.replace('"web": 0', '"web": NaN'), encoding="utf-8")
    with pytest.raises(VerifyConfigError) as e:
        load_mutate(app, repo_root=str(tmp_path / "repo"))
    assert e.value.args[0] == "test.verify.mutate.screenBudgetMinutes.web: must be 0 or more"
