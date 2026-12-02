"""07 §14: what goes into mutation.json (the parts not run end to end): cut before / after, UTF-16 columns, the
pair without any scope, the 2.5 counts on the shared sample, the exit of a pair."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import record

from tests import _verify_mutator as F

VALID = Path(__file__).parent / "fixtures" / "verify-record" / "valid"


def test_before_and_after_are_cut_at_200_code_points():
    cond = " && ".join(f"this.data.v{i}" for i in range(40))
    source, mutants = F.small("web", f"    if ({cond}) return;")
    g = next(m for m in mutants if m.operator == "guard_off")
    rec = g.as_record()
    assert len(g.site.before) > 200 and rec["before"] == g.site.before[:200] and len(rec["after"]) == 200


def test_columns_are_utf16_units():
    source, mutants = F.small("web", '    if ("あ😀" === this.data.v && this.data.w) return;')
    swap = next(m for m in mutants if m.operator == "logic_swap").as_record()
    line = source.split("\n")[swap["line"] - 1]
    before = line[:line.index("&&")]
    assert swap["column"] == len(before.encode("utf-16-le")) // 2 + 1 == line.index("&&") + 2
    assert swap["endColumn"] == swap["column"] + 2


def test_the_counts_of_the_shared_sample():
    doc = json.loads((VALID / "register.web.mutation.json").read_text(encoding="utf-8"))
    rows, unit = mt._counts(doc["rows"]), mt._counts(doc["unit"])
    assert rows["total"] == len(doc["rows"]) == rows["yes"] + rows["no"] + rows["unknown"] + rows["notApplicable"]
    assert unit["total"] == len(doc["unit"])
    m = mt._mutant_counts(doc["mutants"])
    assert m["total"] == len(doc["mutants"]) and m["pending"] == 0
    assert mt.pair_exit_of(doc["rows"], doc["unit"], False) == (1 if rows["no"] or unit["no"] else
                                                                (3 if rows["unknown"] or unit["unknown"] else 0))


def test_the_exit_of_a_pair():
    na = [{"detected": "not_applicable"}]
    assert mt.pair_exit_of(na, na, False) == 0
    assert mt.pair_exit_of([{"detected": "unknown"}], [], False) == 3
    assert mt.pair_exit_of([{"detected": "no"}, {"detected": "unknown"}], [], False) == 1
    assert mt.pair_exit_of([{"detected": "no"}], [], True) == 3


def test_a_pair_without_any_scope(tmp_path):
    run = json.loads((VALID / "register.web.run.json").read_text(encoding="utf-8"))
    run["tests"][0]["status"], run["tests"][0]["failure"] = "failed", {"message": "x"}
    runner = mt._Run(tmp_path, mt.MutateOptions(), lambda line: None, lambda line: None)
    runner.store = SimpleNamespace(dir=str(tmp_path / "store"))
    (tmp_path / "store").mkdir()
    pair = mt.Pair("register", "web", mt.PairReport("register", "web"), run=run)
    plan = SimpleNamespace(units=["method:onSubmit"], missing={"method:onSubmit": "x"})
    runner._write_empty(pair, None, plan)
    doc = json.loads(Path(pair.report.record).read_text(encoding="utf-8"))
    assert record.validate_record(doc, strict=True) is None
    assert doc["mutants"] == [] and doc["complete"] is True and doc["run"]["durationMs"] == 0
    first = (run["tests"][0]["method"], run["tests"][0]["branch"], run["tests"][0]["also"])
    for r in doc["rows"]:
        want = "unknown" if (r["method"], r["branch"], r["also"]) == first else "not_applicable"
        assert r["detected"] == want and r["mutantsTried"] == 0 and r["killer"] is None
    assert [r["method"] for r in doc["rows"]] == [e["method"] for e in run["expected"]]
    assert pair.report.exit == 3 and doc["run"]["exit"] == 3


def test_the_record_order_breaks_a_tie_by_operator_name_then_id():
    source, mutants = F.small("web", "    if (this.data.a) return;")
    assert [m.operator for m in mutants] == ["guard_off", "cond_negate"]          # the mutator's rank order
    recs = [m.as_record() for m in mutants]
    assert (recs[0]["line"], recs[0]["column"]) == (recs[1]["line"], recs[1]["column"])
    assert [r["operator"] for r in sorted(recs, key=mt.record_order)] == ["cond_negate", "guard_off"]
    a, b = dict(recs[0], operator="literal", id="b" * 40), dict(recs[0], operator="literal", id="a" * 40)
    assert [r["id"] for r in sorted([a, b], key=mt.record_order)] == ["a" * 40, "b" * 40]
