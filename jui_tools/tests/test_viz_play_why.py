"""__dbg.playWhy (80-dbg.js) names, per robot, the terms of playIdle (40-scene.js) it fails, so a wait for a game that
never comes says why (ticket 2026-12-03-viz-e2e-room-roster-waits-for-a-game-to-start-by-chance). It is a copy of the
terms, so this keeps the copy whole: every term of playIdle has its line in playWhy, and the scene's wait uses it."""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "jui_cli" / "viz" / "web" / "js"
E2E = Path(__file__).resolve().parents[1] / "tools" / "viz_e2e"


def _play_idle() -> str:
    src = (WEB / "40-scene.js").read_text(encoding="utf-8")
    start = src.index("const playIdle = ")
    return src[start:src.index(";", start)]


def _play_why() -> str:
    src = (WEB / "80-dbg.js").read_text(encoding="utf-8")
    start = src.index("playWhy: () => {")
    return src[start:src.index("rps: { round", start)]


def test_every_negated_term_of_play_idle_is_named_by_play_why():
    terms = re.findall(r"!\s*([A-Za-z_][\w.]*(?:\[[^\]]*\])?(?:\([^)]*\))?(?:\.\w+)*)", _play_idle())
    assert len(terms) >= 10, terms   # the expression was read, not an empty match
    why = _play_why()
    missing = [t for t in terms if f"if ({t})" not in why]
    assert not missing, f"playIdle terms playWhy does not name: {missing}"


def test_the_other_terms_and_play_ticks_rest_are_named_too():
    idle, why = _play_idle(), _play_why()
    for term, line in (("R.def.kind === 'main'", "R.def.kind !== 'main'"), ("st.state === 'idle'", "st.state !== 'idle'"),
                       ("Number.isFinite(st.since) && st.since > 0", "Number.isFinite(st.since) && st.since > 0"),
                       ("now - st.since >= PLAY.idleMs", "now - st.since < PLAY.idleMs")):
        assert term in idle, term   # playIdle still has it; if this changes, change playWhy with it
        assert line in why, line
    assert "(R.restUntil || 0) > nowSec" in why


def test_the_room_roster_game_waits_on_two_robots_that_can_play_before_it_lets_one_start():
    src = (E2E / "room_roster.py").read_text(encoding="utf-8")
    six_d = src[src.index("# 6d."):src.index("# 6e.")]
    ready, start = six_d.index("two robots in the room that can play"), six_d.index("window.__dbg.play({ p: 1 })")
    assert ready < start, "the game is let start only after two robots are ready"
    assert "soloEnd: true" in six_d and "endAll: true" in six_d and "smoke: 0, vend: 0" in six_d
    assert "playWhy" in six_d.split("a game in the room")[1][:200] or "why=play_why" in six_d
