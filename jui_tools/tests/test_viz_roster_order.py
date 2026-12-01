"""The room's robot list put in order (requester 10-23: 「ロボットの一覧に並べ替え機能追加できる？左右キーで移動するのもその
順番に」): the person's own order (a drop or Alt+↑↓; remembered per room, a new session at the end), by name, by state
(waiting first), most recently active; the card's ‹ › and ← → go in the list's order and skip the robots it hides, in a
room's view and in the building's (room by room).
53-roster.js's functions and 50-panel.js's robotCycle / stepRobot are cut out and run in node with the page's state
stood in; dragging and the keys on the page itself are tools/viz_e2e/room_roster.py's."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

from tests.test_viz_bundle import web_text

STAND_IN = r"""
const PREF = {};
const readPref = (k, d) => (k in PREF ? PREF[k] : d), writePref = (k, v) => { PREF[k] = v; };
const STATES = { idle: { lamp: 'idle' }, typing: { lamp: 'busy' }, waiting: { lamp: 'waiting' }, done: { lamp: 'done' } };
const mk = (id, room, extra = {}) => ({ def: { id, room, kind: 'main', sessionId: `S-${id}`, title: extra.title || id, ...extra } });
const robots = [mk('10', 'r', { title: 'うし' }), mk('20', 'r', { title: 'いぬ' }), mk('30', 'r', { title: 'あひる' }), mk('40', 'other'),
                { def: { id: 'ag', room: 'r', kind: 'sub', mainLabel: '20', realId: 'agent-ag' } },
                { def: { id: 'ab', room: 'r', kind: 'sub', mainLabel: '20', realId: 'agent-ab' } }];
const DEF = Object.fromEntries(robots.map((R) => [R.def.id, R.def]));
const robotState = { 10: { state: 'idle', since: 300 }, 20: { state: 'typing', since: 100 }, 30: { state: 'done', since: 200 }, ag: { state: 'typing', since: 900 } };
let WAITS = {};
const waitKindOf = (id) => WAITS[id] || null;
const keys = (room = 'r') => rosterRows(room).map((r) => r.id);
"""


def _cut(src: str, name: str) -> str:
    start = re.search(rf"\nfunction {name}\(", src).start() + 1
    return src[start:src.index("\n}", start) + 2]


def _const(src: str, name: str) -> str:
    return re.search(rf"\nconst {name} = [^\n]*", src).group(0)


def _node(code: str):
    node = shutil.which("node")
    assert node, "node is needed (the jui_tools job has it; a skip would hide the arm)"
    out = subprocess.run([node, "-"], input=code, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _roster() -> str:
    src = web_text("js", "53-roster.js")
    consts = "\n".join(_const(src, n) for n in ("ROSTER", "ROSTER_SORTS", "rosterMainDef", "ROSTER_NAME", "rosterOwnKey", "rosterStays", "rosterKeysOf",
                                         "rosterSort", "rosterById", "rosterRank"))
    return consts + "\n" + "\n".join(_cut(src, n) for n in ("rosterKeyOf", "rosterOff", "rosterSave", "rosterOrder", "rosterRows", "rosterArrange",
                                                         "rosterMove", "rosterCycle", "rosterSet", "rosterHides", "rosterAdopt"))


def test_each_order_puts_the_rows_as_it_says():
    got = _node(STAND_IN + _roster() + r"""
const out = { own: keys() };
for (const how of ['name', 'state', 'recent']) { PREF['roster-sort:r'] = how; out[how] = keys(); }
WAITS = { 10: 'permission' }; PREF['roster-sort:r'] = 'state'; out.stateWaiting = keys();
WAITS = { ab: 'question' }; out.subWaiting = keys();
PREF['roster-sort:r'] = 'nonsense'; out.unknown = keys();
process.stdout.write(JSON.stringify(out));""")
    assert got == {
        "own": ["10", "20", "30"],             # nothing put yet: by number
        "name": ["30", "20", "10"],            # あひる いぬ うし
        "state": ["20", "10", "30"],           # at work, free, done
        "recent": ["20", "10", "30"],          # 20's subagent moved last (900), then 10 (300), 30 (200)
        "stateWaiting": ["10", "20", "30"],    # waiting on the person: first
        "subWaiting": ["20", "10", "30"],      # a subagent waiting lifts its main's row
        "unknown": ["10", "20", "30"],
    }


def test_a_row_moved_is_remembered_per_room_and_a_new_session_comes_last():
    got = _node(STAND_IN + _roster() + r"""
PREF['roster-sort:r'] = 'name';
rosterMove('r', 'name:うし', 0);                                    // moved while by name shows: the person's own from that
const fromName = [keys(), PREF['roster-sort:r'], JSON.parse(PREF['roster-order:r'])];
rosterMove('r', 'name:いぬ', 3);                                    // to the end (Alt+↓ from the last but one)
const toEnd = keys();
ROSTER.order.clear();                                          // the page loaded again: from the pref
const again = keys();
robots.push(mk('05', 'r'));
const withNew = keys();
const otherRoom = keys('other');
robots.splice(robots.findIndex((R) => R.def.id === '30'), 1);  // 30 left the room: kept in the order to come back to
rosterMove('r', 'name:05', 0);
const kept = JSON.parse(PREF['roster-order:r']);
process.stdout.write(JSON.stringify({ fromName, toEnd, again, withNew, otherRoom, kept }));""")
    assert got == {
        "fromName": [["10", "30", "20"], "own", ["name:うし", "S-10", "name:あひる", "S-30", "name:いぬ", "S-20"]],
        "toEnd": ["10", "30", "20"],
        "again": ["10", "30", "20"],
        "withNew": ["10", "30", "20", "05"],
        "otherRoom": ["40"],
        "kept": ["name:05", "S-05", "name:うし", "S-10", "name:いぬ", "S-20", "name:あひる", "S-30"],
    }


def test_the_cards_steps_go_in_the_lists_order_and_skip_the_hidden():
    panel = web_text("js", "50-panel.js")
    got = _node(STAND_IN + _roster() + r"""
const SOURCE = { mode: 'live' }, LIVE = { leaving: {} };
let has3D = true;
let SOLO = 'r';
const liveSolo = () => SOLO;
const ROBOT_DEFS = robots.map((R) => R.def), roomsInView = () => ['r', 'other'], projectOfRobot = (id) => DEF[id].room;
const rbState = { id: '10' };
const goRobot = (id) => { rbState.id = id; };
""" + _cut(panel, "robotCycle") + _cut(panel, "stepRobot") + r"""
PREF['roster-order:r'] = JSON.stringify(['S-30', 'S-10', 'S-20']);
const cycle = robotCycle();
const walk = []; for (let i = 0; i < 5; i++) { stepRobot(1); walk.push(rbState.id); }
rbState.id = '30'; stepRobot(-1); const back = rbState.id;
rosterOff('r').add('S-10');
const hidden = robotCycle();
rbState.id = '10'; stepRobot(1); const fromHidden = rbState.id;
rbState.id = '10'; stepRobot(-1); const fromHiddenBack = rbState.id;
LIVE.leaving.ab = true; const leaving = robotCycle();
SOLO = null; const building = robotCycle();
PREF['roster-order:r'] = JSON.stringify(['S-20', 'S-30']); ROSTER.order.clear(); const buildingOwn = robotCycle();
has3D = false; const no3D = robotCycle();
has3D = true; SOURCE.mode = 'demo'; const demo = robotCycle();
process.stdout.write(JSON.stringify({ cycle, walk, back, hidden, fromHidden, fromHiddenBack, leaving, building, buildingOwn, no3D, demo }));""")
    assert got == {
        "cycle": ["30", "10", "20", "ab", "ag"],
        "walk": ["20", "ab", "ag", "30", "10"],
        "back": "ag",
        "hidden": ["30", "20", "ab", "ag"],
        "fromHidden": "30",
        "fromHiddenBack": "ag",
        "leaving": ["30", "20", "ag"],
        "building": ["30", "20", "ag", "40"],          # the building: room by room, each in its list's order, 10 hidden, ab leaving
        "buildingOwn": ["20", "ag", "30", "40"],
        "no3D": ["10", "20", "30", "ag", "40"],        # no 3D, no list: rooms, then numbers
        "demo": ["10", "20", "30", "ab", "ag", "40"],  # the demo: as before (no leaving there)
    }


def test_a_session_made_again_under_its_name_comes_back_to_its_place_and_its_check():
    """Ticket 2026-12-01-viz-roster-own-order-survives-session-restart (requester 12-01: 「ここの並び替えを前回と同じ状態保存する
    ことできない？」): the order and the checks are kept by a named session's name besides its session, so the session made
    again under the name takes the old one's place and check; two under one name at once, the one leaving, and an unnamed
    one keep their sessions; a pref of sessions only (written before) is still read; a session renamed keeps its place."""
    got = _node(STAND_IN + _roster() + r"""
const LIVE = { leaving: {} };
let SOLO = 'r';
const liveSolo = () => SOLO;
rosterMove('r', 'name:あひる', 0);                              // あひる (30) first: 30 10 20
rosterSet('r', 'name:うし', false);                             // うし (10) hidden
const before = { order: JSON.parse(PREF['roster-order:r']), off: JSON.parse(PREF['roster:r']) };
// あひる made again: the old one leaving (its successor already in), then gone
const R31 = mk('31', 'r', { title: 'あひる' }); robots.push(R31); DEF['31'] = R31.def;
LIVE.leaving['30'] = true;
const whileLeaving = rosterRows('r').map((r) => [r.id, r.key]);
robots.splice(robots.findIndex((R) => R.def.id === '30'), 1); delete LIVE.leaving['30'];
// うし made again, the page loaded again (from the prefs)
robots.splice(robots.findIndex((R) => R.def.id === '10'), 1);
const R11 = mk('11', 'r', { title: 'うし' }); robots.push(R11); DEF['11'] = R11.def;
ROSTER.order.clear(); ROSTER.off.clear();
const again = rosterRows('r').map((r) => [r.id, r.on]);
const hides11 = rosterHides(R11);
rosterAdopt('r', rosterRows('r'));                             // the rows changed (rosterSync): their sessions written beside
const adopted = { order: JSON.parse(PREF['roster-order:r']), off: JSON.parse(PREF['roster:r']) };
// two under one name at once: their sessions, the newer at the end
const R12 = mk('12', 'r', { title: 'いぬ' }); robots.push(R12); DEF['12'] = R12.def;
const twins = rosterRows('r').map((r) => [r.id, r.key]);
robots.splice(robots.findIndex((R) => R.def.id === '12'), 1);
// shown again: both keys out of the hidden
rosterSet('r', 'name:うし', true);
const shown = { on: rosterRows('r').map((r) => r.on), off: JSON.parse(PREF['roster:r']) };
// a session renamed keeps its place by its session
R31.def.title = 'がちょう';
const renamed = rosterRows('r').map((r) => r.id);
// an unnamed session: its session only
const R50 = mk('50', 'r', { title: '' }); R50.def.title = ''; robots.push(R50); DEF['50'] = R50.def;
const unnamed = rosterRows('r').find((r) => r.id === '50').key;
// a pref of sessions only, as before names were
PREF['roster-order:r'] = JSON.stringify(['S-20', 'S-11', 'S-31']); PREF['roster:r'] = JSON.stringify(['S-20']);
ROSTER.order.clear(); ROSTER.off.clear();
const old = rosterRows('r').map((r) => [r.id, r.on]);
process.stdout.write(JSON.stringify({ before, whileLeaving, again, hides11, adopted, twins, shown, renamed, unnamed, old }));""")
    assert got == {
        "before": {"order": ["name:あひる", "S-30", "name:うし", "S-10", "name:いぬ", "S-20"], "off": ["name:うし", "S-10"]},
        "whileLeaving": [["31", "name:あひる"], ["30", "S-30"], ["10", "name:うし"], ["20", "name:いぬ"]],
        "again": [["31", True], ["11", False], ["20", True]],       # あひる first again, うし hidden again
        "hides11": True,
        "adopted": {"order": ["name:あひる", "S-31", "S-30", "name:うし", "S-11", "S-10", "name:いぬ", "S-20"],
                    "off": ["name:うし", "S-10", "S-11"]},
        "twins": [["31", "name:あひる"], ["11", "name:うし"], ["20", "S-20"], ["12", "S-12"]],
        "shown": {"on": [True, True, True], "off": ["S-10"]},      # the session gone stays where it was, out of the rows
        "renamed": ["31", "11", "20"],
        "unnamed": "S-50",
        "old": [["20", False], ["11", True], ["31", True], ["50", True]],
    }


def test_a_session_made_again_under_its_name_sits_at_its_desk():
    """The same ticket's desk (30-source-live.js takeSeat, the desk memory): a named session's desk is remembered by its
    name besides its session, so the session made again under the name sits where the last one sat, even while the old
    one walks out from it; the others' desks stay; an unnamed one, and two of one name at once, keep their own only; a
    desk remembered by the session (as before) still wins."""
    live = web_text("js", "30-source-live.js")
    got = _node(STAND_IN + _roster() + r"""
const LIVE = { leaving: {}, seatOf: {} };
const DESKS = new Map();
const deskMemory = () => DESKS, rememberDesk = (k, p) => { DESKS.set(k, p); };
const seatArea = () => ({ x0: 0, x1: 20, z0: 0, z1: 20 });
const seatsClear = (a, b) => Math.abs(a[0] - b[0]) >= 2 || Math.abs(a[1] - b[1]) >= 2;
let NEXT = 0;
const drawSeat = () => { NEXT += 3; return [NEXT, 1]; };
const room = { id: 'r', baseW: 20, baseD: 20 };
for (const R of robots) R.def.realId = R.def.sessionId;
""" + _cut(live, "takeSeat") + r"""
const seat = (id) => { const s = LIVE.seatOf[id]; return [s.dx, s.dz]; };
for (const id of ['10', '20', '30']) takeSeat(DEF[id], room);
const first = { 10: seat('10'), 20: seat('20'), 30: seat('30'), mem: Object.fromEntries(DESKS) };
// あひる (30) made again: 31 comes in while 30 walks out, still holding its desk
const R31 = mk('31', 'r', { title: 'あひる', realId: 'S-31' }); robots.push(R31); DEF['31'] = R31.def;
LIVE.leaving['30'] = true;
takeSeat(R31.def, room);
const again = seat('31');
const adopted = DESKS.get('r|S-31');
// an unnamed session: its own only
const R50 = mk('50', 'r', { realId: 'S-50' }); R50.def.title = ''; robots.push(R50); DEF['50'] = R50.def;
takeSeat(R50.def, room);
const unnamedKeys = [...DESKS.keys()].filter((k) => k.includes('50'));
// two of one name at once: their own only (いぬ 20 is in, 21 comes under the same name)
const R21 = mk('21', 'r', { title: 'いぬ', realId: 'S-21' }); robots.push(R21); DEF['21'] = R21.def;
takeSeat(R21.def, room);
const twin = { seat: seat('21'), byName: DESKS.get('r|name:いぬ'), own: DESKS.get('r|S-21') };
// a desk remembered by its session wins over the name's
DESKS.set('r|S-11', [15, 15]);
robots.splice(robots.findIndex((R) => R.def.id === '10'), 1); delete LIVE.seatOf['10'];
const R11 = mk('11', 'r', { title: 'うし', realId: 'S-11' }); robots.push(R11); DEF['11'] = R11.def;
takeSeat(R11.def, room);
const ownWins = seat('11');
process.stdout.write(JSON.stringify({ first, again, adopted, unnamedKeys, twin, ownWins, others: [seat('20'), seat('30')] }));""")
    assert got == {
        "first": {"10": [3, 1], "20": [6, 1], "30": [9, 1],
                  "mem": {"r|S-10": [3, 1], "r|name:うし": [3, 1], "r|S-20": [6, 1], "r|name:いぬ": [6, 1], "r|S-30": [9, 1], "r|name:あひる": [9, 1]}},
        "again": [9, 1],          # the old あひる's desk, though it is still walking out from it
        "adopted": [9, 1],        # and remembered by its own session too
        "unnamedKeys": ["r|S-50"],
        "twin": {"seat": [15, 1], "byName": [6, 1], "own": [15, 1]},   # a new desk; the name's left as it was
        "ownWins": [15, 15],
        "others": [[6, 1], [9, 1]],   # the others' desks stay
    }
