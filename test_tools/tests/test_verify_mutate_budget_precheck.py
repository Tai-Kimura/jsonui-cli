"""07 §13 the estimate before a pair starts: a pair whose baseline alone would use up the screen budget is skipped
(screen-budget) before the platform is prepared, from the last mutate's baselineWallS or the verify run's
durationMs; nothing is written."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import mutate as mt

from tests.test_verify_mutate_flow import _go, _world


def _state(tmp_path, **extra) -> Path:
    path = mt.state_path(tmp_path, "s", "web")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"format": mt.STATE_FORMAT, "version": mt.STATE_VERSION, "verdictVersion": mt.verdict_version(),
           "inputsHash": "h", "rowsDone": False, "units": {}, "tests": [], "mutants": {}, "baselineUnstable": False,
           **extra}
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _main(tmp_path, monkeypatch, *, screen_budget=2, duration_ms=None, dry_run=False, pairs=1):
    """run_mutate up to the platforms: `pairs` ready pairs, the platform step and the dry run replaced."""
    def start(self):
        self.store = SimpleNamespace(dir=str(tmp_path), repo_root=str(tmp_path), key="0" * 16)
        self.mcfg = SimpleNamespace(budget_minutes=0, screen_budget_minutes={"web": screen_budget})
        self.plan = SimpleNamespace(platforms=["web"])

    def make_pairs(self):
        out = []
        for i in range(pairs):
            name = "s" if i == 0 else f"s{i}"
            run = {"run": {"durationMs": duration_ms}} if duration_ms is not None else {"run": {}}
            p = mt.Pair(name, "web", mt.PairReport(name, "web"), cfg=object(), run=run)
            p.report.state = "ready"
            out.append(p)
        return out

    calls = []

    def platform(self, name, ready):
        calls.append(("platform", [p.screen for p in ready]))

    def dry(self, ready):
        calls.append(("dry", [p.screen for p in ready]))
        for p in ready:
            p.report.state = "planned"

    monkeypatch.setattr(mt._Run, "start", start)
    monkeypatch.setattr(mt._Run, "pairs", make_pairs)
    monkeypatch.setattr(mt.vconfig, "load", lambda app, p: object())
    monkeypatch.setattr(mt, "check_preconditions", lambda pair, store, o, app: None)
    monkeypatch.setattr(mt._Run, "_platform", platform)
    monkeypatch.setattr(mt._Run, "_dry_run", dry)
    lines = []
    report = mt.run_mutate(tmp_path, mt.MutateOptions(screens=["s"], dry_run=dry_run), progress=lines.append)
    return report, calls, lines


# --- the rule ---


@pytest.mark.parametrize("wall, skip", [(70, True), (60, True), (59, False)])
def test_the_last_baseline_runs_twice_against_the_screen_budget(wall, skip):
    text = mt.screen_budget_skip(2, wall, None)
    assert (text is not None) is skip


@pytest.mark.parametrize("ms, skip", [(130000, True), (120000, True), (110000, False)])
def test_without_a_state_the_verify_run_alone_against_the_screen_budget(ms, skip):
    assert (mt.screen_budget_skip(2, None, ms) is not None) is skip


def test_a_state_value_under_the_budget_starts_even_with_a_long_verify_run():
    assert mt.screen_budget_skip(2, 30, 600000) is None


@pytest.mark.parametrize("ms", [None, 0, -5, float("nan"), "130000", True])
def test_no_estimate_starts(ms):
    assert mt.screen_budget_skip(2, None, ms) is None


def test_a_screen_budget_of_zero_is_not_judged():
    assert mt.screen_budget_skip(0, 10_000, 10**9) is None


def test_the_texts():
    assert mt.screen_budget_skip(2, 70, None) == ("not started — the baseline takes about 1.2 min (last mutate) and "
                                                  "runs twice, more than the screen budget (2 min)")
    assert mt.screen_budget_skip(2.5, None, 229500) == ("not started — the last verify run took about 3.8 min "
                                                        "(verify run), longer than the screen budget (2.5 min)")


@pytest.mark.parametrize("value", [-1, 0, float("nan"), float("inf"), "70", True, None])
def test_a_baseline_wall_that_is_not_a_positive_finite_number_is_none(tmp_path, value):
    path = _state(tmp_path, baselineWallS=value)
    assert mt.baseline_estimate(path) is None


def test_the_state_value_is_read_whatever_its_verdict_version_and_inputs(tmp_path):
    path = _state(tmp_path, baselineWallS=70.5, verdictVersion="another", inputsHash="other")
    assert mt.read_state(path) is None                  # no carry-over from it
    assert mt.baseline_estimate(path) == 70.5           # but the estimate is
    path.write_text(json.dumps({"format": mt.STATE_FORMAT, "version": 1, "baselineWallS": 70}), encoding="utf-8")
    assert mt.baseline_estimate(path) is None           # another version is no state
    assert mt.baseline_estimate(tmp_path / "missing.json") is None


# --- the run ---


def test_a_skipped_pair_is_screen_budget_exit_3_and_nothing_is_touched(tmp_path, monkeypatch):
    path = _state(tmp_path, baselineWallS=70)
    mutation = Path(tmp_path) / "s.web.mutation.json"
    mutation.write_text("{}", encoding="utf-8")
    old = 1_000_000_000
    for p in (path, mutation):
        os.utime(p, (old, old))
    before = (path.read_bytes(), mutation.read_bytes())
    report, calls, lines = _main(tmp_path, monkeypatch)
    rep = report.pairs[0]
    assert (rep.state, rep.reason, rep.exit, report.exit) == ("skipped", "screen-budget", 3, 3)
    assert ("verify mutate: s [web] skipped — not started — the baseline takes about 1.2 min (last mutate) and runs "
            "twice, more than the screen budget (2 min)") in lines
    assert mt.to_json(report)["pairs"][0]["state"] == "skipped"
    assert mt.to_json(report)["pairs"][0]["reason"] == "screen-budget"
    assert calls == []                                  # every ready pair skipped: no platform is prepared
    assert (path.read_bytes(), mutation.read_bytes()) == before
    assert path.stat().st_mtime == old and mutation.stat().st_mtime == old


def test_only_the_pairs_that_fit_go_to_the_platform(tmp_path, monkeypatch):
    _state(tmp_path, baselineWallS=70)                  # s only; s1 has no state and a short verify run
    report, calls, _lines = _main(tmp_path, monkeypatch, duration_ms=1000, pairs=2)
    assert calls == [("platform", ["s1"])]
    assert [p.state for p in report.pairs] == ["skipped", "ready"]


def test_from_the_verify_run_when_there_is_no_state(tmp_path, monkeypatch):
    report, calls, lines = _main(tmp_path, monkeypatch, duration_ms=130000)
    assert calls == [] and report.pairs[0].reason == "screen-budget"
    assert ("verify mutate: s [web] skipped — not started — the last verify run took about 2.2 min (verify run), "
            "longer than the screen budget (2 min)") in lines


def test_no_estimate_and_a_zero_budget_start(tmp_path, monkeypatch):
    _report, calls, _lines = _main(tmp_path, monkeypatch, duration_ms=0)
    assert calls == [("platform", ["s"])]
    _state(tmp_path, baselineWallS=10_000)
    _report, calls, _lines = _main(tmp_path, monkeypatch, screen_budget=0)
    assert calls == [("platform", ["s"])]


def test_the_dry_run_judges_the_same(tmp_path, monkeypatch):
    _state(tmp_path, baselineWallS=70)
    report, calls, lines = _main(tmp_path, monkeypatch, dry_run=True)
    assert calls == [] and report.pairs[0].state == "skipped"
    assert any(line.startswith("verify mutate: s [web] skipped — not started — the baseline takes about") for line in lines)


def test_the_state_file_carries_the_first_baselines_wall(tmp_path):
    w = _world(tmp_path)
    _doc, _state_doc = _go(w)
    raw = json.loads(mt.state_path(w.store.dir, "s", "web").read_text(encoding="utf-8"))
    assert raw["baselineWallS"] == 1.0                  # the stand-in engine's first baseline: wall_s 1.0
    assert mt.baseline_estimate(mt.state_path(w.store.dir, "s", "web")) == 1.0
