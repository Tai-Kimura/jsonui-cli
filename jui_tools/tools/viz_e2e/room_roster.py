"""The room's robot list (ticket 2026-10-23-viz-room-robot-list-show-hide; requester: 「botが多くなると全体が見づらいので部屋の中の時は
3dの右側にbotの名前とチェックを表示してチェックしてないbotは消して欲しい。」).

The real `jui viz serve` in a throwaway HOME and the real forward.py; nine sessions in one room. Checked, from the page
(window.__dbg.roster) and the 3D (each robot's root, so its desk, and its tag):

  - in the room's view the list is there, a row per session with its number and name; on the floor it is not;
  - a robot unchecked leaves the 3D with its desk and tag, the others stay; checked again it is back;
  - the check is kept per room in this browser: a reload brings the same robots back hidden;
  - a hidden robot that comes to wait on the person (a permission) marks its row, and the list's head says so;
  - なし hides all, 全部 brings all back, 作業中だけ keeps the busy and the waiting only;
  - a session new to the room comes in shown;
  - a subagent follows its main session's check, and its wait alone marks the main's row;
  - a robot's spirit's bubble goes with it; a game it plays ends for its partner too;
  - every board drawn over the 3D (the whiteboard, the task board, the bills, the data server, the server room) hides
    the list while it is open, the header's waiting chip staying; closed, the list is back;
  - put in order (requester 10-23: 「ロボットの一覧に並べ替え機能追加できる？左右キーで移動するのもその順番に」): by state the
    waiting first; Alt+↓ / Alt+↑ on a row and a drag move it, the order shown becoming the person's own; kept over a
    reload; the card's → and › go in the list's order, the hidden robots skipped;
  - the robot selected now (its card open) is the list's one highlighted row (aria-current), a subagent its main's row,
    scrolled into the list's view when it was not; none selected, none highlighted;
  - the list lies on no control of the page (the floor buttons, the name box, a robot's card...) and keeps off the
    source's error line, inside the 3D, at 1920, 1440, 1280, 1024 and 390 px wide: seven sessions in other folders
    make eight rooms, two floors, so the floor buttons are up in the room's view as on a real machine (the gate,
    10-23: the list's fold button lay on them); with a robot's card open and the other robots' waits beside it
    (#rb-waits, two robots here wait on a permission) the list keeps off that block too, at 1920, 1440 and 1280 (the
    gate, 2.3.21: the list beside the card lay on rbw-sum and rbw-robot at 1920).
Stills for the requester: all shown and some hidden, at each width.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

from common import LAUNCH_ARGS, PHONE, Watch, new_page, ready
from data_server import _room
from server_room import _examples, _write
from waits import read_until, until

SUB = "agent-roster-sub-1"
ISOLATE = ("JUI_VIZ_HOME", "XDG_STATE_HOME", "JSONUI_TEST_PROGRESS_DIR", "JSONUI_TEST_RESULTS_DIR")
N = 9
# each its own first letter, so the numbers the page gives them are short ones (the last one comes later)
SID = [f"{c}0e20000-0000-4000-8000-{0x7000 + i:012x}" for i, c in enumerate("123456789a")]
NAMED = [f"c{i}e20000-0000-4000-8000-{0x7200 + i:012x}" for i in range(2)]   # one named session, then the one made again under its name
NAMED_TITLE = "roster-named-lane"
CROWD = [f"c{i:x}e20000-0000-4000-8000-{0x7200 + i:012x}" for i in range(12)]   # 8: more in the room until one has no desk
OTHER = [f"b{i}e20000-0000-4000-8000-{0x7100 + i:012x}" for i in range(7)]   # one session each in seven other folders
RO = "() => window.__dbg.roster()"
WIDE = {"viewport": {"width": 1920, "height": 1080}, "device_scale_factor": 1}
MID = {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1}


def check(failures, cond, text):
    if not cond:
        failures.append(f"room-roster: {text}")


def _apart(a, b):
    """Two page boxes [l, t, r, b] that do not overlap (a missing one overlaps nothing)."""
    return not a or not b or a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def _inside(a, b):
    return bool(a) and bool(b) and a[0] >= b[0] - 1 and a[1] >= b[1] - 1 and a[2] <= b[2] + 1 and a[3] <= b[3] + 1


async def run_room_roster(pw, out, failures, jt=None):
    from run import free_port
    name = "room-roster"
    out = pathlib.Path(out) / name
    out.mkdir(parents=True, exist_ok=True)
    home = out / "home"
    (home / ".local" / "state" / "jui-viz").mkdir(parents=True, exist_ok=True)
    jt = pathlib.Path(jt) if jt else pathlib.Path(__file__).resolve().parents[2]
    forward = jt / "jui_cli" / "viz" / "forward.py"
    # a real folder: an API and a database to read (the data server's rack), a model of servers (the server room's door)
    CWD = home / "work" / "roster-app"
    _room(CWD, True)
    _write(home / "work", _examples(jt), "aws-three-tier", "roster-app")
    # a spirit with a bubble for code-review, always: the two bundled spirits are drawn by weight and gear-giant has no
    # bubble, so half the runs had none to look at (the gate, 10-23). A model naming the skill is the one taken
    # (spiritPick); the person's own models live here (as spirits.py makes them)
    own = home / ".local" / "state" / "jui-viz" / "spirits" / "scholar"
    shutil.copytree(jt / "jui_cli" / "viz" / "web" / "spirits" / "ink-scholar", own)
    spec = json.loads((own / "spirit.json").read_text(encoding="utf-8"))
    spec["skills"] = ["code-review"]
    (own / "spirit.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    # the sources' error line down: the session files' folder there, and an adb that sees no device. The line holds the
    # 3D's top right, as the floor buttons do, and taller: up, keeping off it kept the list off them too, and the arm for
    # the floor buttons proved nothing (the gate met them with the line down). It is brought up later for its own arm.
    (home / ".claude" / "sessions").mkdir(parents=True, exist_ok=True)
    adb = home / "Library" / "Android" / "sdk" / "platform-tools" / "adb"
    adb.parent.mkdir(parents=True, exist_ok=True)
    adb.write_text("#!/bin/sh\nprintf 'List of devices attached\\n\\n'\n")
    adb.chmod(0o755)
    port = free_port()
    base_env = {k: v for k, v in os.environ.items() if k not in ISOLATE}
    log = open(out / "serve.log", "w")
    srv = subprocess.Popen([sys.executable, str(jt / "bin" / "jui"), "viz", "serve", "--port", str(port)], stdout=log, stderr=subprocess.STDOUT,
                           env=dict(base_env, HOME=str(home), JUI_VIZ_E2E="1"))
    url = f"http://127.0.0.1:{port}"
    res: dict = {}

    def hook(i, **payload):
        body = {"session_id": SID[i] if isinstance(i, int) else i, "cwd": str(CWD), "transcript_path": f"{home}/t-{i}.jsonl", "permission_mode": "default", **payload}
        subprocess.run([sys.executable, "-I", "-S", str(forward)], input=json.dumps(body).encode(), capture_output=True,
                       env=dict(base_env, HOME=str(home)), timeout=10)

    browser = await pw.chromium.launch(args=LAUNCH_ARGS)
    t0 = time.monotonic()
    try:
        import urllib.request
        for _ in range(400):
            try:
                urllib.request.urlopen(f"{url}/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.1)
        context = await browser.new_context(**WIDE)   # one context: the reload keeps this browser's storage
        watch = Watch(origin=url)
        page = await new_page(context, watch, name)
        await page.emulate_media(color_scheme="light", reduced_motion="no-preference")   # a game starts only with motion
        await page.goto(url + "/")
        await ready(page)
        await until(page, "() => document.querySelector('.chip.demo').dataset.net === 'connected'", "connected")
        for i in range(N):
            hook(i, hook_event_name="SessionStart", source="startup")
        for i, sid in enumerate(OTHER):
            body = {"session_id": sid, "cwd": f"/work/roster-other-{i}", "transcript_path": f"{home}/o-{i}.jsonl", "permission_mode": "default",
                    "hook_event_name": "SessionStart", "source": "startup"}
            subprocess.run([sys.executable, "-I", "-S", str(forward)], input=json.dumps(body).encode(), capture_output=True, env=dict(base_env, HOME=str(home)), timeout=10)
        # the room's robots (a robot is built for the floor drawn only: the other folders' may be on another floor), and the
        # building on two floors
        await until(page, f"(sids) => sids.every((s) => window.__dbg.robots.some((R) => R.def.sessionId === s)) && window.__dbg.floors().floors.length >= 2",
                    f"{N} robots, two floors", arg=SID[:N], timeout=60000, why="() => ({ floors: window.__dbg.floors(), settle: window.__dbg.settleInfo() })")
        ids = await page.evaluate("() => Object.fromEntries(window.__dbg.robots.map((R) => [R.def.sessionId, R.def.id]))")
        rid = [ids[s] for s in SID[:N]]
        room = await page.evaluate("(id) => window.__dbg.robots.find((R) => R.def.id === id).def.room", rid[0])
        # two at work, each with a call running (作業中だけ keeps these); a prompt alone leaves a robot idle
        hook(1, hook_event_name="UserPromptSubmit", prompt="build")
        hook(1, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="toolu_b1", tool_input={"command": "make"})
        hook(2, hook_event_name="UserPromptSubmit", prompt="read")
        hook(2, hook_event_name="PreToolUse", tool_name="Read", tool_use_id="toolu_r2", tool_input={"file_path": "/work/roster-app/README.md"})

        # 0. on the floor: no list
        s = res["floor"] = await page.evaluate(RO)
        check(failures, not s["shown"], f"on the floor the list is not shown: {s['shown']}")

        async def enter():   # as the project menu does: the room may be on another floor than the one shown
            await page.evaluate("(id) => window.__dbg.setProject(id)", room)
            await until(page, f"() => window.__dbg.solo() === '{room}'", "the room's view")
            await until(page, f"() => window.__dbg.roster().rows.length >= {N}", "a row per session", timeout=15000, why=RO)
        await enter()
        s = res["all"] = await page.evaluate(RO)
        check(failures, s["shown"] and [r["id"] for r in s["rows"]] == sorted(rid, key=lambda x: (len(x), x)) and all(r["on"] for r in s["rows"]) and all(r["name"] for r in s["rows"]),
              f"in the room: a checked row per session, with its name: {s['rows']}")
        check(failures, all(b["root"] for b in s["bots"]), f"all shown at first: {s['bots']}")
        await page.wait_for_timeout(500)
        await page.screenshot(path=str(out / "1920-all.png"))

        # a lamp that changes is written into its row: the rows' checks stay the same elements (written again whole, each
        # lamp took them out of the page, and a press between its down and up went nowhere; on a busy machine the list was
        # written again before a press could land: ticket 2026-11-06-viz-e2e-full-run-red-under-load)
        lamp0 = next(r["lamp"] for r in s["rows"] if r["id"] == rid[0])
        await page.evaluate("() => document.querySelectorAll('#roster-list .roster-check').forEach((e) => { e.__kept = true; })")
        hook(0, hook_event_name="UserPromptSubmit", prompt="list")
        hook(0, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="toolu_k0", tool_input={"command": "ls"})
        lit = "(want) => { const r = window.__dbg.roster().rows.find((x) => x.id === %s); return r && (want == null ? r.lamp !== %s : r.lamp === want) ? r : null; }" % (
            json.dumps(rid[0]), json.dumps(lamp0))
        await until(page, lit, "a lamp lit in the list", arg=None, timeout=15000, why=RO)
        kept = res["keptRows"] = await page.evaluate("() => [...document.querySelectorAll('#roster-list .roster-check')].map((e) => !!e.__kept)")
        check(failures, len(kept) == N and all(kept), f"a lamp that changes leaves the rows' checks where they were (written in place): {kept}")
        hook(0, hook_event_name="Stop")
        await until(page, lit, "the lamp back to idle", arg=lamp0, timeout=15000, why=RO)

        def bot(st, i):
            return next(b for b in st["bots"] if b["id"] == rid[i])

        # 1. three unchecked: gone from the 3D with desk and tag, the rest stay
        for i in (0, 3, 4):
            await page.click(f"#roster-list [data-roster-check='{SID[i]}']")
        s = res["three"] = await until(page, "() => { const s = window.__dbg.roster(); return s.bots.filter((b) => !b.root).length === 3 ? s : null; }", "three hidden", timeout=5000, why=RO)
        hidden = {rid[i] for i in (0, 3, 4)}
        check(failures, all((not b["root"]) == (b["id"] in hidden) for b in s["bots"]) and all(b["tag"] == "hidden" for b in s["bots"] if b["id"] in hidden),
              f"the unchecked leave the 3D (root, so desk) and their tags; the rest stay: {s['bots']}")
        check(failures, [r["on"] for r in s["rows"] if r["id"] in hidden] == [False] * 3 and s["count"] == f"{N - 3} / {N}", f"their rows unchecked, the head counts: {s['count']}")
        check(failures, sorted(json.loads(s["saved"] or "[]")) == sorted(SID[i] for i in (0, 3, 4)), f"kept in this browser for the room: {s['saved']}")
        await page.wait_for_timeout(400)
        await page.screenshot(path=str(out / "1920-some-hidden.png"))

        # 2. one of them comes to wait on a permission: its row is marked, the head says so
        hook(3, hook_event_name="UserPromptSubmit", prompt="clean")
        hook(3, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="toolu_p3", tool_input={"command": "make clean"})
        hook(3, hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "make clean"})
        s = res["waiting"] = await until(page, f"() => {{ const s = window.__dbg.roster(); const r = s.rows.find((x) => x.id === '{rid[3]}'); return r && r.alert ? s : null; }}",
                                         "the hidden robot's wait marked", timeout=15000, why=RO)
        row = next(r for r in s["rows"] if r["id"] == rid[3])
        check(failures, row["alert"] and row["wait"] == "perm" and not bot(s, 3)["root"] and s["alert"], f"a hidden robot waiting: its row marked, the head says it, it stays hidden: {row} {s['alert']}")
        check(failures, not any(r["alert"] for r in s["rows"] if r["id"] != rid[3]), f"only its row is marked: {s['rows']}")
        await page.screenshot(path=str(out / "1920-hidden-waiting.png"))

        # 2b. a board over the 3D hides the list (requester 10-23: 「ボード出してる時はbotの切り替えの表示も消していいよ」); closed,
        # it is back; the header's chip still says a robot waits
        # the bills: the settings' 単価 button (the header's chip shows only while a model has no price)
        OPEN = {"wb": "#btn-specboard", "tb": "#chip-perm", "pr": "() => { const b = document.getElementById('prices-open'); if (!b) return false; b.click(); return true; }",
                "ds": "() => window.__dbg.pressRack()", "sr": f"() => window.__dbg.srEnter('{room}')",
                # the page-wide dialogs (aria-modal): the full-screen log, the room's call
                "log-overlay": "#btn-log", "call": "#room-call"}
        await until(page, "() => window.__dbg.props && window.__dbg.props().uses.dataServer && window.__dbg.sr().door", "the room's rack and door", timeout=20000,
                    why="() => ({ props: window.__dbg.props && window.__dbg.props(), sr: window.__dbg.sr() })")
        for board, opener in OPEN.items():
            if opener.startswith("#"):
                await page.click(opener)
            else:
                check(failures, await page.evaluate(opener) is not False, f"{board}: opened")
            await until(page, f"() => !document.getElementById('{board}').hidden", f"the {board} board open", timeout=20000)
            s = res[f"board-{board}"] = await until(page, "() => { const s = window.__dbg.roster(); return s.shown ? null : s; }", f"the list hidden under {board}", timeout=5000, why=RO)
            check(failures, not s["shown"] and s["permChip"], f"{board} open: the list hidden, the header still says a robot waits: {s['shown']} {s['permChip']}")
            if board == "wb":
                await page.screenshot(path=str(out / "1920-board.png"))
            await page.keyboard.press("Escape")
            s = res[f"board-{board}-closed"] = await until(page, "() => { const s = window.__dbg.roster(); return s.shown ? s : null; }", f"the list back after {board}", timeout=8000, why=RO)
            check(failures, s["shown"] and len(s["rows"]) == N, f"{board} closed: the list back: {s['shown']}")

        # 2c. put in order (requester 10-23: 「ロボットの一覧に並べ替え機能追加できる？左右キーで移動するのもその順番に」)
        ids = "(w) => { const s = window.__dbg.roster(); return JSON.stringify(s.rows.map((r) => r.id)) === JSON.stringify(w) ? s : null; }"
        await page.select_option("#roster-sort", "state")
        s = res["sortState"] = await until(page, f"() => {{ const s = window.__dbg.roster(); return s.rows.length === {N} && s.rows[0].id === '{rid[3]}' ? s : null; }}",
                                           "by state: the waiting first", timeout=5000, why=RO)
        shown = [r["id"] for r in s["rows"]]
        check(failures, s["sort"] == "state" and shown[1:3] == [rid[1], rid[2]], f"by state: the waiting, then the busy: {shown}")
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(out / "1920-sort-state.png"))
        key_of = {r["id"]: r["key"] for r in s["rows"]}
        await page.focus(f"#roster-list [data-roster-check='{key_of[shown[0]]}']")
        await page.keyboard.press("Alt+ArrowDown")
        want = [shown[1], shown[0]] + shown[2:]
        s = res["altDown"] = await until(page, ids, "Alt+↓: one down", arg=want, timeout=5000, why=RO)
        check(failures, s["sort"] == "own" and json.loads(s["order"] or "[]")[:N] == [key_of[i] for i in want] and s["focusKey"] == key_of[shown[0]],
              f"Alt+↓ makes the order shown the person's own, the focus kept on the row: {s['sort']} {s['order']} {s['focusKey']}")
        await page.keyboard.press("Alt+ArrowUp")
        res["altUp"] = await until(page, ids, "Alt+↑: back up", arg=shown, timeout=5000, why=RO)
        src, dst = f"#roster-list .roster-row[data-roster-key='{key_of[shown[-1]]}']", f"#roster-list .roster-row[data-roster-key='{key_of[shown[0]]}']"
        a, b = await page.locator(src).bounding_box(), await page.locator(dst).bounding_box()
        await page.mouse.move(a["x"] + 40, a["y"] + a["height"] / 2)
        await page.mouse.down()
        await page.mouse.move(b["x"] + 40, b["y"] + 4, steps=8)
        # headless Chromium sends this page no dragover until the button is let go (a bare page gets them): the line is
        # drawn from one dispatched where the pointer is, the drop below being the real one
        mark = await page.evaluate("""([sel, x, y]) => { const row = document.querySelector(sel);
            row.dispatchEvent(new DragEvent('dragover', { bubbles: true, cancelable: true, clientX: x, clientY: y, dataTransfer: new DataTransfer() }));
            return document.querySelectorAll('#roster-list .roster-drop-before').length === 1 && row.classList.contains('roster-drop-before')
                && getComputedStyle(row, '::after').content !== 'none' && getComputedStyle(row, '::after').height === '3px' ? 1 : 0; }""",
            [dst, b["x"] + 40, b["y"] + 4])
        await page.wait_for_timeout(200)
        await page.screenshot(path=str(out / "1920-dragging.png"))
        await page.mouse.up()
        dragged = [shown[-1]] + shown[:-1]
        s = res["dragged"] = await until(page, ids, "dragged to the top", arg=dragged, timeout=5000, why=RO)
        check(failures, mark == 1 and s["sort"] == "own", f"while dragged a line where it goes, dropped the order the person's own: {mark} {s['sort']}")
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(out / "1920-sort-own-dragged.png"))

        # 3. kept: a reload, the room again, the same three hidden
        await page.reload()
        await ready(page)
        await until(page, f"() => window.__dbg.robots.length >= {N}", "robots after the reload", timeout=40000)
        if await page.evaluate("() => window.__dbg.solo()") != room:
            await enter()
        s = res["reload"] = await until(page, "() => { const s = window.__dbg.roster(); return s.rows.length && s.bots.filter((b) => !b.root).length === 3 ? s : null; }",
                                        "the same three hidden after a reload", timeout=15000, why=RO)
        check(failures, {b["id"] for b in s["bots"] if not b["root"]} == hidden and {r["id"] for r in s["rows"] if not r["on"]} == hidden, f"a reload keeps them hidden: {s['rows']}")
        check(failures, [r["id"] for r in s["rows"]] == dragged and s["sort"] == "own", f"a reload keeps the order: {[r['id'] for r in s['rows']]} {s['sort']}")
        # the card's → and › go in the list's order, the hidden skipped
        cycle = [r["id"] for r in s["rows"] if r["on"]]
        await page.click(f"#roster-list [data-roster-open='{cycle[0]}']")
        cur = "(id) => { const s = window.__dbg.roster(); const c = s.rows.filter((r) => r.current); return s.card && c.length === 1 && c[0].id === id ? c[0] : null; }"
        await until(page, cur, "the first row's card", arg=cycle[0], timeout=8000, why=RO)
        walked = []
        for i, nxt in enumerate(cycle[1:] + cycle[:1]):
            if i == 1:
                await page.click("#rb [data-rb-step='1']")
            else:
                await page.keyboard.press("ArrowRight")
            walked.append((await until(page, cur, f"→ to {nxt}", arg=nxt, timeout=8000, why=RO))["id"])
        await page.keyboard.press("ArrowLeft")
        walked.append((await until(page, cur, "← back", arg=cycle[-1], timeout=8000, why=RO))["id"])
        res["walked"] = walked
        check(failures, not hidden & set(walked), f"→ and › skip the hidden: {walked} {sorted(hidden)}")
        await page.keyboard.press("Escape")
        await until(page, "() => !window.__dbg.roster().card", "the card closed", timeout=8000, why=RO)

        # 4. checked again: back
        await page.click(f"#roster-list [data-roster-check='{SID[0]}']")
        s = res["back"] = await until(page, f"() => {{ const s = window.__dbg.roster(); const b = s.bots.find((x) => x.id === '{rid[0]}'); return b && b.root ? s : null; }}",
                                      "checked again: back", timeout=5000, why=RO)
        check(failures, bot(s, 0)["root"] and not bot(s, 3)["root"] and not bot(s, 4)["root"], f"checked again, it is back; the others stay hidden: {s['bots']}")

        # 5. at once: なし, 作業中だけ, 全部
        await page.click("[data-roster-bulk='none']")
        s = res["none"] = await until(page, "() => { const s = window.__dbg.roster(); return s.bots.every((b) => !b.root) ? s : null; }", "none shown", timeout=5000, why=RO)
        check(failures, not any(r["on"] for r in s["rows"]), f"なし: all unchecked: {s['rows']}")
        await page.click("[data-roster-bulk='busy']")
        busy = {rid[1], rid[2], rid[3]}
        s = res["busy"] = await until(page, "() => { const s = window.__dbg.roster(); return s.bots.some((b) => b.root) ? s : null; }", "the busy shown", timeout=5000, why=RO)
        check(failures, {b["id"] for b in s["bots"] if b["root"]} == busy, f"作業中だけ: the working and the waiting ({sorted(busy)}): {[(b['id'], b['root']) for b in s['bots']]}")
        await page.click("[data-roster-bulk='all']")
        s = res["allAgain"] = await until(page, "() => { const s = window.__dbg.roster(); return s.bots.every((b) => b.root) ? s : null; }", "all shown again", timeout=5000, why=RO)
        check(failures, all(r["on"] for r in s["rows"]) and json.loads(s["saved"] or "[]") == [], f"全部: all checked, nothing kept hidden: {s['saved']}")

        # 6. a new session in the room comes in shown, while others are hidden
        await page.click(f"#roster-list [data-roster-check='{SID[5]}']")
        hook(N, hook_event_name="SessionStart", source="startup")
        s = res["newcomer"] = await until(page, f"() => {{ const s = window.__dbg.roster(); return s.rows.length >= {N + 1} ? s : null; }}", "the newcomer's row", timeout=20000, why=RO)
        new = next(r for r in s["rows"] if r["key"] == SID[N])
        check(failures, new["on"] and next(b for b in s["bots"] if b["sid"] == SID[N])["root"], f"a newcomer is shown: {new}")
        await page.click("[data-roster-bulk='all']")

        # 6b. a subagent: hidden with its main; its wait alone marks the main's row
        hook(5, hook_event_name="SubagentStart", agent_id=SUB, agent_type="general-purpose")
        await until(page, f"() => window.__dbg.roster().bots.some((b) => b.main === '{rid[5]}')", "the subagent in the room", timeout=20000, why=RO)
        await page.click(f"#roster-list [data-roster-check='{SID[5]}']")
        s = res["subHidden"] = await until(page, f"() => {{ const s = window.__dbg.roster(); const b = s.bots.filter((x) => x.id === '{rid[5]}' || x.main === '{rid[5]}'); return b.length === 2 && b.every((x) => !x.root) ? s : null; }}",
                                           "the main and its subagent hidden", timeout=5000, why=RO)
        check(failures, not next(r for r in s["rows"] if r["id"] == rid[5])["alert"], f"hidden, not waiting: no mark yet: {s['rows']}")
        sub_in = {"command": "rm -rf build"}
        hook(5, hook_event_name="PreToolUse", tool_name="Bash", tool_use_id="toolu_sub5", tool_input=sub_in, agent_id=SUB, agent_type="general-purpose")
        hook(5, hook_event_name="PermissionRequest", tool_name="Bash", tool_input=sub_in, agent_id=SUB, agent_type="general-purpose")
        s = res["subWaiting"] = await until(page, f"() => {{ const s = window.__dbg.roster(); const r = s.rows.find((x) => x.id === '{rid[5]}'); return r && r.alert ? s : null; }}",
                                            "the subagent's wait marks its main's row", timeout=15000, why=RO)
        row = next(r for r in s["rows"] if r["id"] == rid[5])
        check(failures, row["alert"] and row["wait"] == "perm" and all(not b["root"] for b in s["bots"] if b["id"] == rid[5] or b["main"] == rid[5]),
              f"a hidden main's subagent waiting: the main's row marked, both still hidden: {row}")
        idle_lamp = next(r["lamp"] for r in s["rows"] if r["id"] == rid[7])   # an idle main's lamp, as the page draws it
        check(failures, row["lamp"] == idle_lamp, f"the row is the main's: its own lamp (idle), the subagent's wait marked beside it: {row['lamp']} vs idle {idle_lamp}")
        await page.click(f"#roster-list [data-roster-check='{SID[5]}']")

        # 6c. a spirit's bubble: placed hidden while its robot is hidden, and its time runs from the frame it is first drawn
        # (the gate, 10-23: it ran from the spirit standing, so a bubble that could not be drawn then - its robot hidden,
        # the spirit far or off the page - was gone before anyone saw it). The model read is slowed (3 s, a loaded machine),
        # the robot hidden, the skill called; the spirit stands and 5 s pass, more than a bubble's 4; shown again, the
        # bubble must be drawn, and stay about 4 s from then. Every write the page makes to the bubble is kept with its
        # time (a MutationObserver on the tags), so the arm reads what was drawn, not a sample of it.
        await page.evaluate("() => window.__dbg.spiritLoadDelay(3000)")
        await page.click(f"#roster-list [data-roster-check='{SID[6]}']")
        await until(page, f"() => {{ const b = window.__dbg.roster().bots.find((x) => x.id === '{rid[6]}'); return b && !b.root; }}", "the spirit's robot hidden", timeout=5000, why=RO)
        await page.evaluate("""(id) => { window.__spiritLog = [];
          const note = (t) => window.__spiritLog.push({ t: performance.now(), vis: t.style.visibility || '', hidden: t.hidden });
          window.__spiritObs = new MutationObserver((ms) => { for (const m of ms) {
            const els = m.type === 'childList' ? [...m.addedNodes] : [m.target];
            for (const t of els) if (t.dataset && t.dataset.spiritBubble === id) note(t); } });
          window.__spiritObs.observe(document.getElementById('tags'), { subtree: true, childList: true, attributes: true, attributeFilter: ['style', 'hidden'] }); }""", rid[6])
        hook(6, hook_event_name="PreToolUse", tool_name="Skill", tool_input={"skill": "code-review", "args": ""}, tool_use_id="toolu_sk6")
        await until(page, f"() => {{ const s = window.__dbg.spirit('{rid[6]}'); return s && s.phase === 'shown'; }}", "the hidden robot's spirit standing", timeout=60000,
                    why=f"() => window.__dbg.spirit('{rid[6]}')")
        sp = res["spiritModel"] = await page.evaluate(f"() => window.__dbg.spirit('{rid[6]}')")
        check(failures, sp["model"] == "own/scholar", f"the spirit is the one with a bubble (else the arms below prove nothing): {sp['model']}")
        await page.wait_for_timeout(5000)
        log = res["spiritHiddenLog"] = await page.evaluate("() => window.__spiritLog.slice()")
        drawn = [e for e in log if e["vis"] == "visible" and not e["hidden"]]
        check(failures, any(e["vis"] == "hidden" for e in log) and not drawn, f"its robot hidden, the spirit's bubble is placed hidden and never drawn: {log[:6]}")
        await page.click(f"#roster-list [data-roster-check='{SID[6]}']")
        await until(page, "() => window.__spiritLog.some((e) => e.vis === 'visible' && !e.hidden)", "the bubble drawn once its robot is back", timeout=15000,
                    why=f"() => ({{ spirit: window.__dbg.spirit('{rid[6]}'), log: window.__spiritLog.slice(-4) }})")
        await until(page, "() => { const L = window.__spiritLog, i = L.findIndex((e) => e.vis === 'visible' && !e.hidden); return i >= 0 && L.slice(i).some((e) => e.hidden); }",
                    "the bubble's time over", timeout=20000, why="() => window.__spiritLog.slice(-4)")
        life = res["spiritLife"] = await page.evaluate("""() => { window.__spiritObs.disconnect(); const L = window.__spiritLog, i = L.findIndex((e) => e.vis === 'visible' && !e.hidden);
          const end = L.slice(i).find((e) => e.hidden); return { drawnFor: Math.round(end.t - L[i].t), events: L.length }; }""")
        check(failures, 3500 <= life["drawnFor"] <= 7000, f"shown again, the bubble is drawn about 4 s from its first drawn frame: {life}")
        await page.evaluate("() => window.__dbg.spiritLoadDelay(0)")

        # 6e. a named session made again under its name takes its place and its check (ticket 2026-12-01-viz-roster-own-
        # order-survives-session-restart, requester 12-01: 「ここの並び替えを前回と同じ状態保存することできない？」): put first and
        # hidden, it ends and the session made again under the name comes in first and hidden, at the desk the last one had
        # (30-source-live.js takeSeat); a reload keeps all three
        nkey = f"name:{NAMED_TITLE}"
        hook(NAMED[0], hook_event_name="SessionStart", source="startup", session_title=NAMED_TITLE)
        s = await until(page, f"() => {{ const s = window.__dbg.roster(); return s.rows.some((r) => r.key === {json.dumps(nkey)}) ? s : null; }}",
                        "the named session's row", timeout=20000, why=RO)
        await page.focus(f"#roster-list [data-roster-check='{nkey}']")
        for _ in range(len(s["rows"])):
            at = [r["key"] for r in (await page.evaluate(RO))["rows"]].index(nkey)
            if at == 0:
                break
            await page.keyboard.press("Alt+ArrowUp")
            await until(page, f"() => window.__dbg.roster().rows.findIndex((r) => r.key === {json.dumps(nkey)}) === {at - 1}", "one up", timeout=5000, why=RO)
        await page.click(f"#roster-list [data-roster-check='{nkey}']")
        s = res["namedPut"] = await until(page, f"() => {{ const s = window.__dbg.roster(); return s.rows[0].key === {json.dumps(nkey)} && !s.rows[0].on ? s : null; }}",
                                          "the named session first and hidden", timeout=5000, why=RO)
        before = [r["key"] for r in s["rows"]]
        desk_of = "(id) => { const s = window.__dbg.seats()[id]; return s && !s.standing ? [s.dx, s.dz] : null; }"
        old_desk = res["namedDesk"] = await page.evaluate(desk_of, s["rows"][0]["id"])
        check(failures, old_desk is not None, f"the named session sits at a desk: {old_desk}")
        hook(NAMED[0], hook_event_name="SessionEnd", reason="exit")
        hook(NAMED[1], hook_event_name="SessionStart", source="startup", session_title=NAMED_TITLE)
        made = f"""() => {{ const s = window.__dbg.roster(), b = s.bots.find((x) => x.sid === {json.dumps(NAMED[1])});
          return b && !s.bots.some((x) => x.sid === {json.dumps(NAMED[0])}) && s.rows[0].key === {json.dumps(nkey)} ? s : null; }}"""
        s = res["namedAgain"] = await until(page, made, "the session made again under the name, the old one gone", timeout=30000, why=RO)
        nb = next(b for b in s["bots"] if b["sid"] == NAMED[1])
        check(failures, s["rows"][0]["id"] == nb["id"] and not s["rows"][0]["on"] and not nb["root"] and [r["key"] for r in s["rows"]] == before,
              f"made again under its name: its place (first) and its check (hidden) kept: {[(r['id'], r['key'], r['on']) for r in s['rows']]} {nb}")
        check(failures, NAMED[1] in json.loads(s["order"] or "[]") and NAMED[1] in json.loads(s["saved"] or "[]"),
              f"its own session written beside the name (a rename keeps it): {s['order']} {s['saved']}")
        new_desk = res["namedDeskAgain"] = await page.evaluate(desk_of, nb["id"])
        check(failures, new_desk == old_desk, f"made again under its name: at the desk the last one had: {new_desk} vs {old_desk}")
        await page.reload()
        await ready(page)
        await until(page, f"() => window.__dbg.robots.length >= {N}", "robots after the reload", timeout=40000)
        if await page.evaluate("() => window.__dbg.solo()") != room:
            await enter()
        s = res["namedReload"] = await until(page, made, "the named row after a reload", timeout=15000, why=RO)
        check(failures, [r["key"] for r in s["rows"]] == before and not s["rows"][0]["on"], f"a reload keeps its place and its check: {[(r['key'], r['on']) for r in s['rows']]}")
        desk = res["namedDeskReload"] = await page.evaluate(desk_of, s["rows"][0]["id"])
        check(failures, desk == old_desk, f"a reload keeps its desk: {desk} vs {old_desk}")
        hook(NAMED[1], hook_event_name="SessionEnd", reason="exit")
        await until(page, f"() => !window.__dbg.roster().rows.some((r) => r.key === {json.dumps(nkey)})", "the named session gone", timeout=30000, why=RO)
        await page.click("[data-roster-bulk='all']")

        # 7. the place on the page: on no control (the floor buttons up: two floors), off the error line, inside the 3D,
        # at each width; with a robot's card open on a wide page, beside it
        for i in (0, 3):
            await page.click(f"#roster-list [data-roster-check='{SID[i]}']")

        async def placed(pg, label, card=False):
            def clear(s):
                return s["shown"] and s["hits"] == [] and _apart(s["rect"], s["err"]) and _apart(s["rect"], s["soloBox"]) and _apart(s["rect"], s["floorNav"]) \
                    and _apart(s["rect"], s["waits"]) and _inside(s["rect"], s["scene"]) and (not card or s["card"])
            s = res[f"place-{label}"] = await read_until(pg, RO, clear)   # rosterPlace runs each quarter second of a page that has the time
            check(failures, clear(s),
                  f"{label}: the list on no control, off the error line and the waits, inside the 3D: rect {s['rect']} hits {s['hits']} floors {s['floorNav']} "
                  f"name {s['soloBox']} err {s['err']} waits {s['waits']} card {s['card']}")
            return s
        await until(page, "() => !window.__dbg.roster().err", "the sources' error line down", timeout=30000, why=RO)
        s = await placed(page, "1920")
        check(failures, s["floorNav"] is not None and s["err"] is None,
              f"1920: the floor buttons up and the error line down in the room's view (else the arm above proves nothing): {s['floorNav']} {s['err']}")
        await page.screenshot(path=str(out / "1920-floors.png"))
        await page.click(f"#roster-list [data-roster-open='{rid[1]}']")
        await until(page, "() => window.__dbg.roster().card", "a robot's card", timeout=8000, why=RO)
        # the other robots' waits beside the card (robots 3 and 5 wait on a permission): up, so the arm is about them
        await until(page, "() => window.__dbg.roster().waits", "the waits beside the card", timeout=8000, why=RO)
        await placed(page, "1920-card", card=True)
        # the card and the list open, the room's 呼び出し and サーバールームに入る stay up and take the press (requester, 10-29:
        # 「この状態でもサーバールームの入り口と呼び鈴は押せるようにして」; ticket 2026-10-29-viz-card-open-door-bell-perm-cards 1):
        # each button is the element at its own centre (no card, list or wait block over it), and 呼び出し opens its dialog
        UNDER = """() => { const at = (id) => { const b = document.getElementById(id); if (!b || b.hidden || !b.getClientRects().length) return null;
            const r = b.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2, e = document.elementFromPoint(x, y);
            return { id: e && e.closest('button') ? e.closest('button').id : (e ? e.id || e.className : null), rect: [r.left, r.top, r.right, r.bottom] }; };
          return { box: !document.getElementById('room-solo').hidden, call: at('room-call'), sr: at('room-sr'),
                   card: !document.getElementById('rb').hidden }; }"""
        u = res["cardOpenBar"] = await page.evaluate(UNDER)
        await page.screenshot(path=str(out / "1920-card-door-bell.png"))
        check(failures, u["box"] and u["card"] and u["call"] and u["call"]["id"] == "room-call" and u["sr"] and u["sr"]["id"] == "room-sr",
              f"a robot's card open: the room's 呼び出し and サーバールームに入る are up and nothing lies on them: {u}")
        await page.click("#room-call")
        await until(page, "() => window.__dbg.bell().open", "呼び出し from the bar with the card open", timeout=8000)
        await page.screenshot(path=str(out / "1920-card-call-open.png"))
        await page.keyboard.press("Escape")
        await until(page, "() => !window.__dbg.bell().open", "呼び出し closed", timeout=8000)
        await until(page, "() => window.__dbg.roster().card", "the card still open after 呼び出し", timeout=8000, why=RO)
        # the robot selected now is the list's highlighted row (requester 10-23: 「今選択されてるロボットがチェックの方でも
        # ハイライトされるようにしてほしい」): selected from the list, moved to another, a subagent, none
        cur = "(id) => { const s = window.__dbg.roster(); const c = s.rows.filter((r) => r.current); return c.length === 1 && c[0].id === id ? c[0] : null; }"
        res["currentPicked"] = await until(page, cur, "the picked robot's row highlighted", arg=rid[1], timeout=5000, why=RO)
        await page.screenshot(path=str(out / "1920-card.png"))
        await page.set_viewport_size({"width": 1920, "height": 520})        # a short list: the last row is scrolled away
        await page.evaluate("() => { document.getElementById('roster-list').scrollTop = 0; }")
        last = await page.evaluate("() => { const r = window.__dbg.roster().rows.filter((x) => x.on); return r[r.length - 1].id; }")
        await page.evaluate("(id) => window.__dbg.openRobot(id)", last)
        moved = res["currentMoved"] = await until(page, cur, "another robot's row highlighted", arg=last, timeout=8000, why=RO)
        # in view where the page shows it (not under the log below the 3D): the list is fitted to the shorter page within
        # its placing beat, and the row selected brought into view again then
        moved = res["currentInView"] = await until(page, "(id) => { const s = window.__dbg.roster(); const c = s.rows.find((r) => r.current); return c && c.id === id && c.inView ? c : null; }",
                                                    "the highlighted row seen in the list", arg=last, timeout=3000, why=RO)
        check(failures, moved["inView"], f"the highlighted row is scrolled into the list's view: {moved}")
        await page.screenshot(path=str(out / "520-current-scrolled.png"))
        await page.set_viewport_size({"width": 1920, "height": 1080})
        sub = await page.evaluate("() => (window.__dbg.robots.find((R) => R.def.kind === 'sub' && R.def.room === window.__dbg.roster().solo) || {def: {}}).def")
        if sub.get("id"):
            await page.evaluate("(id) => window.__dbg.openRobot(id)", sub["id"])
            res["currentSub"] = await until(page, cur, "a subagent: its main's row highlighted", arg=sub["mainLabel"], timeout=8000, why=RO)
        else:
            check(failures, False, "a subagent in the room to select (the arm above would prove nothing without one)")
        await page.keyboard.press("Escape")
        res["currentNone"] = await until(page, "() => { const s = window.__dbg.roster(); return s.shown && !s.card && s.rows.every((r) => !r.current) ? s : null; }",
                                         "no row highlighted once none is selected", timeout=8000, why=RO)
        # the card open with the waits beside it at 1440 and 1280 as well (1920 above)
        for w, h in ((1440, 900), (1280, 800)):
            await page.set_viewport_size({"width": w, "height": h})
            await page.evaluate("(id) => window.__dbg.openRobot(id)", rid[1])
            await until(page, "() => { const s = window.__dbg.roster(); return s.card && s.waits; }", f"{w}: a card and the waits beside it",
                        timeout=8000, why=RO)
            await placed(page, f"{w}-card", card=True)
            await page.screenshot(path=str(out / f"{w}-card-waits.png"))
            await page.keyboard.press("Escape")
            await until(page, "() => !window.__dbg.roster().card", f"{w}: the card closed", timeout=8000, why=RO)
        for w, h in ((1440, 900), (1280, 800), (1024, 768)):
            await page.set_viewport_size({"width": w, "height": h})
            # the floor buttons come back once the card's camera has returned: measured with them up
            await until(page, "() => window.__dbg.roster().floorNav", f"{w}: the floor buttons up", timeout=10000, why=RO)
            await placed(page, str(w))
            await page.screenshot(path=str(out / f"{w}-some-hidden.png"))
        # the error line up: a server's sources say what they lack once, when it starts, so a second server with a HOME
        # lacking both (no session files' folder, no adb) shows it; two sessions in this room, the list keeps off it
        home2 = out / "home-error-line"
        (home2 / ".local" / "state" / "jui-viz").mkdir(parents=True, exist_ok=True)
        port2 = free_port()
        srv2 = subprocess.Popen([sys.executable, str(jt / "bin" / "jui"), "viz", "serve", "--port", str(port2)], stdout=open(out / "serve2.log", "w"),
                                stderr=subprocess.STDOUT, env=dict(base_env, HOME=str(home2), JUI_VIZ_E2E="1"))
        try:
            for _ in range(400):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port2}/health", timeout=1).read()
                    break
                except OSError:
                    time.sleep(0.1)
            for i in (0, 1):
                body = {"session_id": SID[i], "cwd": str(CWD), "transcript_path": f"{home2}/t-{i}.jsonl", "permission_mode": "default",
                        "hook_event_name": "SessionStart", "source": "startup"}
                subprocess.run([sys.executable, "-I", "-S", str(forward)], input=json.dumps(body).encode(), capture_output=True, env=dict(base_env, HOME=str(home2)), timeout=10)
            page2 = await new_page(browser, Watch(origin=f"http://127.0.0.1:{port2}"), f"{name}-error-line", **WIDE)
            await page2.goto(f"http://127.0.0.1:{port2}/")
            await ready(page2)
            await until(page2, "() => window.__dbg.robots.length >= 2", "two robots on the second server", timeout=40000)
            room2 = await page2.evaluate("() => window.__dbg.robots[0].def.room")
            await page2.evaluate("(id) => window.__dbg.setProject(id)", room2)
            await until(page2, "() => { const s = window.__dbg.roster(); return s.shown && s.err; }", "the list and the error line up", timeout=30000, why=RO)
            s = await placed(page2, "1920-error-line")
            check(failures, s["err"] is not None, f"1920: the error line is up (else the arm above proves nothing): {s['err']}")
            await page2.screenshot(path=str(out / "1920-error-line.png"))
            await page2.close()
        finally:
            srv2.send_signal(2)
            try:
                srv2.wait(10)
            except subprocess.TimeoutExpired:
                srv2.kill()
        await page.set_viewport_size(MID["viewport"])
        await page.click("[data-roster-bulk='all']")
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(out / "1440-all.png"))

        phone = await new_page(browser, Watch(origin=url), f"{name}-phone", **PHONE)
        await phone.goto(url + "/")
        await ready(phone)
        await until(phone, f"() => window.__dbg.robots.length >= {N}", "robots on the phone", timeout=40000)
        await phone.evaluate("(id) => window.__dbg.setProject(id)", room)
        await until(phone, "() => window.__dbg.roster().shown", "the list on the phone", timeout=10000)
        s = await placed(phone, "390-folded")
        check(failures, s["folded"] and s["rect"] and s["rect"][3] - s["rect"][1] < 60, f"390: opens folded to its head: {s['rect']}")
        await phone.screenshot(path=str(out / "390-folded.png"))
        await phone.click("#roster-fold")
        s = await placed(phone, "390-open")
        check(failures, not s["folded"], f"390: opened: {s['folded']}")
        await phone.screenshot(path=str(out / "390-open.png"))
        await page.set_viewport_size(WIDE["viewport"])
        # 8. the room not full. Last in the scene: it changes the room's size, and 6e's desks and 7's subagent need the
        # room as it was (ticket 2026-12-03-viz-e2e-room-roster-waits-for-a-game-to-start-by-chance, the ja full run of
        # 2.6.3): no game starts in a room where a robot stands (40-scene.js playTick: no aisle to play in), and a robot
        # stands when the room's desks are drawn out (30-source-live.js takeSeat; the draw is seeded by the room's id,
        # which is new each run, so some runs had one standing and some none). A robot that stands keeps standing until
        # it leaves. So the room is made full on purpose, more sessions coming in until one stands (else the arm proves
        # nothing), and then the ones only the steps before needed end — the newcomer (6), the subagent (6b) and these —
        # and the room must be left with none standing before the game is let start.
        standing = f"() => Object.values(window.__dbg.seats()).some((s) => s.room === {json.dumps(room)} && s.standing)"
        crowd = []
        for sid in CROWD:
            if await page.evaluate(standing):
                break
            hook(sid, hook_event_name="SessionStart", source="startup")
            crowd.append(sid)
            await until(page, "(sid) => window.__dbg.robots.some((R) => R.def.sessionId === sid && R.def.pos)", "a robot more in the room", arg=sid, timeout=20000,
                        why="() => window.__dbg.seats()")
        res["crowded"] = await page.evaluate(f"() => Object.entries(window.__dbg.seats()).filter(([, s]) => s.room === {json.dumps(room)} && s.standing).map(([id]) => id)")
        check(failures, res["crowded"], f"the room made full: a robot stands ({len(crowd)} more came in): {res['crowded']}")
        hook(N, hook_event_name="SessionEnd", reason="exit")
        hook(5, hook_event_name="SubagentStop", agent_id=SUB, agent_type="general-purpose")
        for sid in crowd:
            hook(sid, hook_event_name="SessionEnd", reason="exit")
        gone = json.dumps([SID[N], *crowd])
        res["unfull"] = await until(page, f"""() => {{ const R = window.__dbg.robots, w = window.__dbg.playWhy(), r = w.rooms[{json.dumps(room)}];
          return !R.some((x) => {gone}.includes(x.def.sessionId) || (x.def.room === {json.dumps(room)} && x.def.kind === 'sub')) && r && !r.standing.length ? w.rooms : null; }}""",
                                    "the room left with none standing", timeout=60000,
                                    why=f"() => ({{ rooms: window.__dbg.playWhy().rooms, left: window.__dbg.robots.filter((x) => {gone}.includes(x.def.sessionId) || x.def.kind === 'sub').map((x) => x.def.id) }})")

        # 8b. a game: one player hidden ends it for the other too. Nothing is left to chance (ticket 2026-12-03-viz-e2e-room-
        # roster-waits-for-a-game-to-start-by-chance: in the full runs a game never came in 60 s, the robots still busy
        # with what the steps before left — a break, a nap, a rest): breaks, games and naps end and none starts, and the
        # rests are cleared; the room must then have two robots playIdle takes (playWhy names, for each robot, the terms
        # it fails) and no robot standing; only then is a game let start, and it starts at the next roll (p 1).
        play_why = "() => { const w = window.__dbg.playWhy(); return { robots: w.robots.filter((r) => r.why.length).map((r) => `${r.id}@${r.room}: ${r.why.join(',')}`), rooms: w.rooms, list: window.__dbg.play().list, p: w.p, nextIn: w.nextIn, reduceMotion: w.reduceMotion }; }"
        await page.evaluate("""() => { window.__dbg.brk({ p: { smoke: 0, vend: 0 }, endAll: true, restMaxSec: 0 });
          window.__dbg.play({ p: 0, endAll: true, soloEnd: true, idleMs: 0, restMaxSec: 0, solo: { p: 0 } }); }""")
        res["playReady"] = await until(page, f"""() => {{ const w = window.__dbg.playWhy(), r = w.rooms[{json.dumps(room)}];
          return r && r.known && r.ready.length >= 2 && !r.standing.length && !r.game ? w : null; }}""",
                                       "two robots in the room that can play", timeout=30000, why=play_why)
        await page.evaluate("() => window.__dbg.play({ p: 1 })")
        s = await until(page, "() => { const s = window.__dbg.roster(); return s.bots.filter((b) => b.play).length >= 2 ? s : null; }", "a game in the room", timeout=10000,
                        why=play_why)
        players = [b["id"] for b in s["bots"] if b["play"]][:2]
        await page.evaluate("() => window.__dbg.play({ p: 0 })")   # no new game while this one is watched
        hide = SID[rid.index(players[0])] if players[0] in rid else next(b["sid"] for b in s["bots"] if b["id"] == players[0])
        await page.click(f"#roster-list [data-roster-check='{hide}']")
        s = res["play"] = await until(page, f"() => {{ const s = window.__dbg.roster(); return s.bots.filter((b) => {json.dumps(players)}.includes(b.id) && b.play).length === 0 ? s : null; }}",
                                      "the game over for both", timeout=8000, why="() => window.__dbg.play()")
        check(failures, all(next(b for b in s["bots"] if b["id"] == p_)["play"] is None for p_ in players) and next(b for b in s["bots"] if b["id"] == players[1])["root"],
              f"one player hidden: the game is over for its partner too, who stays shown: {players}")
        await page.evaluate("() => window.__dbg.play({ p: 0, endAll: true })")
        await page.click("[data-roster-bulk='all']")

        res["seconds"] = round(time.monotonic() - t0, 1)
    finally:
        await browser.close()
        srv.send_signal(2)
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()
        (out / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
