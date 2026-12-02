"""The expectations of 07 §17.4 for one platform of the shared app's `register`, shared by the Android and iOS
end-to-end tests (the native implementations copy web's statements in web's order, so the expectations are the
same, 09 §2.4.5). The caller has made the copy, its native parts and its isolation (records and work directories
under tmp_path) and committed them."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, record, run, workdir
from tests._verify_project import git_env


def verify_run(app: Path, platform: str) -> dict:
    s = run.run_verify(app, screens=["register"], platforms=[platform], coverage=True, timeout=None, lock_wait=60,
                       keep_temp=False, progress=None)
    assert s.exit == 0, run.to_json(s)
    return json.loads(Path(s.platforms[0].screens[0].record).read_text(encoding="utf-8"))


def mutate(app: Path, platform: str, lines: list, **opts):
    o = mt.MutateOptions(screens=["register"], platforms=[platform], budget=0, screen_budget=0, **opts)
    return mt.run_mutate(app, o, progress=lines.append)


def _record(report) -> dict:
    return json.loads(Path(report.pairs[0].record).read_text(encoding="utf-8"))


def _detected(doc):
    return ([(r["method"], r["branch"], r["detected"], r["killer"], r["mutantsTried"]) for r in doc["rows"]],
            [(u["target"], u["case"], u["detected"], u["killer"], u["mutantsTried"]) for u in doc["unit"]])


def check_register(app: Path, work: Path, monkeypatch, platform: str, vm: str, guard: str, anchor: str,
                   comment: str, left_behind) -> None:
    """Steps 2-3 and expectations 1-9 of 07 §17.4. `vm`: the ViewModel's path in the app; `guard`: the `before` of
    the isSubmitting condition; `anchor`: onPasswordChanged's head line; `comment`: the line put after it (8);
    left_behind(tokens): what of this test's runs is still running or still exists (marked JVMs, simulators) — must
    be empty. Only this test's tokens are looked at: another verify mutate on the machine is not this test's."""
    tokens: set[str] = set()
    real_acquire = workdir.acquire

    def recording(*a, **kw):
        w = real_acquire(*a, **kw)
        tokens.add(w.token)
        return w
    monkeypatch.setattr(workdir, "acquire", recording)
    run_doc = verify_run(app, platform)
    before = workdir.tree_digest(app)

    lines: list[str] = []
    report = mutate(app, platform, lines)
    # 1
    assert report.exit == 1, lines
    assert [x for x in lines if " not detected " in x] == \
        [f"verify mutate: register [{platform}] onSubmit#3 not detected (6 mutants tried)"]
    # 2
    doc = _record(report)
    assert record.validate_record(doc, strict=True) is None
    assert doc["inputs"] == run_doc["inputs"] and doc["complete"] is True
    assert [(r["method"], r["branch"], r["also"]) for r in doc["rows"]] == \
        [(e["method"], e["branch"], e["also"]) for e in run_doc["expected"]]
    assert len(doc["rows"]) == 14
    assert [(u["target"], u["case"]) for u in doc["unit"]] == [(u["target"], u["case"]) for u in run_doc["unit"]]
    assert len(doc["unit"]) == 4
    by_id = {m["id"]: m for m in doc["mutants"]}
    # 3
    for r in doc["rows"]:
        key = {"method": r["method"], "branch": r["branch"], "also": r["also"]}
        if (r["method"], r["branch"]) == ("onSubmit", 3):
            assert (r["detected"], r["killer"], r["mutantsTried"]) == ("no", None, 6), r
        else:
            assert r["detected"] == "yes" and r["mutantsTried"] >= 1, r
            assert by_id[r["killer"]]["status"] == "killed" and key in by_id[r["killer"]]["killedBy"], r
    # 4
    for u in doc["unit"]:
        assert u["detected"] == "yes", u
        assert by_id[u["killer"]]["owner"] == {"kind": "helper", "name": "PasswordStrength"}
    # 5
    assert not [m for m in doc["mutants"] if m["status"] in ("build_error", "timeout", "no_coverage")], \
        [(m["status"], m["path"], m["line"], m["operator"]) for m in doc["mutants"]
         if m["status"] in ("build_error", "timeout", "no_coverage")]
    on_guard = {m["operator"]: m for m in doc["mutants"] if m["before"] == guard and m["path"].endswith(Path(vm).name)}
    assert on_guard["guard_off"]["status"] == "survived"
    killers = on_guard["cond_negate"]["killedBy"]
    assert on_guard["cond_negate"]["status"] == "killed" and killers
    assert all(k["method"] == "onSubmit" and k["branch"] in (4, 5, 6, 7) for k in killers)
    for m in doc["mutants"]:
        assert bool(m["killedBy"]) == (m["status"] == "killed")
    assert doc["run"]["command"] == ["jsonui-test", "verify", "mutate", "register", "--platform", platform]
    assert doc["run"]["exit"] == 1
    # 6: S1, S2, S7 (and nothing of the run left running or existing)
    assert workdir.tree_digest(app) == before
    assert not list(work.rglob("lock.json"))
    assert tokens and left_behind(tokens) == []
    assert not [d for d in work.rglob("*") if d.is_dir() and any(d.name.endswith("-" + t) for t in tokens)]
    first_rows, first_unit = _detected(doc)

    # 7: cached, and only locate_store's git ran
    calls = []
    real = proc.run_native

    def counting(argv, **kw):
        calls.append(argv)
        return real(argv, **kw)

    monkeypatch.setattr(proc, "run_native", counting)
    lines = []
    again = mutate(app, platform, lines)
    assert again.exit == 1
    h7 = run_doc["inputs"]["hash"][:7]
    assert f"verify mutate: register [{platform}] cached — inputs {h7}, 14 rows, 4 unit cases" in lines, lines
    assert len(calls) == 1 and "git" in calls[0], calls
    monkeypatch.setattr(proc, "run_native", real)

    # 8: a comment line in onPasswordChanged's body; the other units carry
    path = app / vm
    text = path.read_text(encoding="utf-8")
    assert text.count(anchor) == 1
    path.write_text(text.replace(anchor, anchor + comment), encoding="utf-8")
    subprocess.run(["git", "-C", str(app), "commit", "-qam", "comment"], check=True, env=git_env())
    verify_run(app, platform)
    lines = []
    third = mutate(app, platform, lines, as_json=True)
    pair = mt.to_json(third)["pairs"][0]
    assert pair["carriedUnits"] == ["helper:PasswordStrength", "method:onEmailChanged", "method:onSubmit"]
    assert _detected(_record(third)) == (first_rows, first_unit) and third.exit == 1

    # 9: --force --method onSubmit
    lines = []
    fourth = mutate(app, platform, lines, force=True, methods=["onSubmit"], as_json=True)
    pair = mt.to_json(fourth)["pairs"][0]
    assert pair["carriedUnits"] == ["helper:PasswordStrength", "method:onEmailChanged", "method:onPasswordChanged"]
    assert pair["complete"] is True
    rows, unit = _detected(_record(fourth))
    assert [r[:3] for r in rows] == [r[:3] for r in first_rows] and [u[:3] for u in unit] == [u[:3] for u in first_unit]
    assert workdir.tree_digest(app) != before   # (the comment commit) — and still nothing left behind
    assert not list(work.rglob("lock.json")) and left_behind(tokens) == []
    # no work directory of this test's runs is left, with or without its lock.json (the review's z5)
    assert not [d for d in work.rglob("*") if d.is_dir() and any(d.name.endswith("-" + t) for t in tokens)]
