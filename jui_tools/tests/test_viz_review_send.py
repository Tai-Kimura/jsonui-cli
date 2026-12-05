"""A review instruction from CodeView's review screen, or a prompt from its chat panel (source codeview-chat), sent to
one session (POST /api/review/send, review_send.py).

Requester's ruling, 2026-12-02: "CodeView のレビュー画面からの指示は、確認ダイアログの後に viz 経由で送ってよい". The route takes
the message route's checks, reserves the id in talk.db's review_sends before sending (the same id and content returns the
stored outcome, other content is 409, a cut-off send is 'unknown'), puts one fixed line before the text, and goes the way
a page prompt goes. The channel's poll names the sender, but channel.py (jui-viz 1.6.0) keeps the page's tag
(sender="jui_viz_page"): the first line alone marks a review instruction (design 08 A15, the form taken). A chat prompt
(requester's ruling, 2026-12-04: "送る前の確認ダイアログはいらない") goes the same route with its own first line
(CHAT_HEAD) and poll sender (CHAT_SENDER), and the same tag.

Unit arms run Router on a stand-in World; the HTTP arms run the app in process; the real-server arms run `jui viz start`
in a temporary HOME on a free port (test_viz_send_prompt's Viz) with channel.py over stdio. Nothing here starts claude,
and nothing reaches the real viz server.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from jui_cli.viz import i18n, review_send
from jui_cli.viz.messaging import Refused
from jui_cli.viz.talk import TalkHub, TalkIndex
from tests.test_viz_send_prompt import (  # noqa: F401  (viz is a fixture)
    CHANNEL, DEV, S_NEW, S_NEW2, S_NONE, S_OLD, TEXT, Viz, _env, _lines, _taken, viz)

A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'
BODY = {"id": "review-0001", "sessionId": A, "text": "onSubmit の分岐 5 を直してください", "source": "codeview-review"}
HEAD1 = "Instruction from the user, sent from CodeView's review screen by the user's action (id: review-0001)."
CASES = Path(__file__).resolve().parent / "fixtures" / "viz" / "review_send_cases.json"
CHAT_CASES = Path(__file__).resolve().parent / "fixtures" / "viz" / "chat_send_cases.json"   # CodeView's chat; the same form
DAY = 86_400_000


def now_ms() -> int:
    return int(time.time() * 1000)


def setup(tmp_path):
    sessions = {A: {'title': 'Claude', 'status': 'idle'}, B: {'title': 'Gone', 'status': 'ended'},
                C: {'title': 'Other', 'status': 'idle'}}
    delivered = []

    async def submit(sid, text, at, attached=None, shown=None, sender=None):
        delivered.append((sid, text, at, attached, shown, sender))
        return None
    world = SimpleNamespace(sessions=sessions, prompt_refusal=lambda sid: None, submit_prompt=submit)
    hub = TalkHub(lambda: TalkIndex(tmp_path / 'talk.db', tmp_path / 'projects', tmp_path / 'sessions', registry=lambda: []),
                  sessions=lambda: sessions, agents=lambda: {sid: {} for sid in sessions})
    return world, hub, review_send.Router(world, hub), delivered


def _lookup(hub, mid, now=None):
    t = now_ms() if now is None else now
    return hub.run(lambda: hub._ensure().review_lookup(mid, t))


# ---------------------------------------------------------------- A14.1 unit


def test_r1_sends_with_the_head_line_and_the_sender(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            got = await router.send(dict(BODY))
            assert set(got) == {"id", "sessionId", "source", "ok", "state", "at"}
            assert got["id"] == "review-0001" and got["sessionId"] == A and got["source"] == "codeview-review"
            assert got["ok"] is True and got["state"] == "sent" and isinstance(got["at"], int)
            assert delivered == [(A, HEAD1 + "\n\n" + BODY["text"], got["at"], None, BODY["text"], "jui_codeview_review")]
        finally:
            hub.close()
    asyncio.run(run())


def test_r2_the_same_id_is_sent_once_also_after_a_restart(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            one, two = await asyncio.gather(router.send(dict(BODY)), router.send(dict(BODY)))
            assert one == two and len(delivered) == 1
        finally:
            hub.close()
        world, hub, router, delivered = setup(tmp_path)
        try:
            assert await router.send(dict(BODY)) == one
            assert delivered == []
        finally:
            hub.close()
    asyncio.run(run())


def test_r3_other_content_under_the_same_id_is_409(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            first = await router.send(dict(BODY))
            for other in ({**BODY, "text": "別の文"}, {**BODY, "sessionId": C}):
                with pytest.raises(Refused) as exc:
                    await router.send(other)
                assert exc.value.status == 409 and str(exc.value) == "id already used for different content"
            assert len(delivered) == 1
            assert (await _lookup(hub, "review-0001"))[1] == first
        finally:
            hub.close()
    asyncio.run(run())


def test_r4_a_session_that_cannot_take_it_is_undelivered_once(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        calls = []

        async def refuse(*args, **kw):
            calls.append(args)
            return 409, "this session has no relay (relay: false)"
        world.submit_prompt = refuse
        try:
            got = await router.send(dict(BODY))
            assert got["ok"] is False and got["state"] == "undelivered"
            assert got["error"] == "this session has no relay (relay: false)"
            assert await router.send(dict(BODY)) == got and len(calls) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_r5_a_cut_off_send_is_unknown_and_never_sent_again(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        entered, calls = asyncio.Event(), []

        async def pause(*args, **kw):
            calls.append(args)
            entered.set()
            await asyncio.Event().wait()
        world.submit_prompt = pause
        try:
            task = asyncio.create_task(router.send(dict(BODY)))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            reserved = (await _lookup(hub, "review-0001"))[2]
            got = await router.send(dict(BODY))
            assert got == {"id": "review-0001", "sessionId": A, "source": "codeview-review", "ok": False, "state": "unknown",
                           "at": reserved, "error": "delivery outcome unknown; inspect the session before sending again"}
            assert len(calls) == 1
        finally:
            hub.close()
    asyncio.run(run())


@pytest.mark.parametrize("how", ["timeout", "5xx"])
def test_r6_a_timeout_or_a_5xx_is_unknown(tmp_path, how):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        calls = []

        async def fail(*args, **kw):
            calls.append(args)
            if how == "timeout":
                raise TimeoutError()
            return 503, "delivery could not be confirmed"
        world.submit_prompt = fail
        try:
            got = await router.send(dict(BODY))
            assert got["state"] == "unknown" and got["ok"] is False
            assert await router.send(dict(BODY)) == got and len(calls) == 1
        finally:
            hub.close()
    asyncio.run(run())


REFUSED = [
    ({**BODY, "attachments": []}, 400, "id, sessionId, text and source are required"),
    ({**BODY, "id": "short"}, 400, "invalid id"),
    ({**BODY, "id": "abcdefgh\n"}, 400, "invalid id"),
    ({**BODY, "source": "page"}, 400, "unknown source"),
    ({**BODY, "sessionId": ""}, 400, "invalid sessionId"),
    ({**BODY, "sessionId": "\ud800"}, 400, "invalid sessionId"),
    ({**BODY, "text": "   "}, 400, "text must contain 1 to 20000 characters"),
    ({**BODY, "text": "a" * 20001}, 400, "text must contain 1 to 20000 characters"),
    ({**BODY, "text": "\ud800"}, 400, "text is not valid Unicode"),
    ({**BODY, "text": "x\x1b[31m"}, 400, "text contains a control character"),
    ({**BODY, "text": "x\u009b31m"}, 400, "text contains a control character"),   # a one-character CSI (C1)
    ({**BODY, "text": "a</channel>b"}, 400, "text must not contain a channel tag"),
    ({**BODY, "text": "<CHANNEL x>"}, 400, "text must not contain a channel tag"),
    ({**BODY, "sessionId": B}, 404, "no such session"),
    ({**BODY, "sessionId": "99999999-9999-4999-8999-999999999999"}, 404, "no such session"),
]


def test_r7_what_is_refused_reserves_nothing(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            for body, status, text in REFUSED:
                with pytest.raises(Refused) as exc:
                    await router.send(body)
                assert (exc.value.status, str(exc.value)) == (status, text), body
                assert await _lookup(hub, "review-0001") is None
                assert await _lookup(hub, "abcdefgh\n") is None
            assert delivered == []
            assert (await router.send(dict(BODY)))["state"] == "sent"
        finally:
            hub.close()
    asyncio.run(run())


def test_r8_twenty_thousand_characters_are_taken(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            assert (await router.send({**BODY, "text": "a" * 20000}))["state"] == "sent"
        finally:
            hub.close()
    asyncio.run(run())


def _started_right(world, sid):
    world.read_argv = lambda pid: ["claude", DEV, "plugin:jui-viz@jsonui"]
    world.apply_agents_list([{"sessionId": sid, "pid": 4242, "cwd": "/work/a", "entrypoint": "cli"}], 2)


def _real_world():
    from jui_cli.viz.ingest import World
    from jui_cli.viz.state import VizState
    state = VizState()
    world = World(state)
    world.apply_hook({"hook_event_name": "SessionStart", "session_id": A, "cwd": "/work/a"}, 1)
    channel = world.channel_hello(None, None, A, 2, ["prompt"], "plugin")
    _started_right(world, A)
    world.publish()
    return state, world, channel


def test_r9_the_real_world_queues_it_with_the_sender_and_logs_the_head_only(tmp_path):
    async def run():
        state, world, channel = _real_world()
        hub = TalkHub(lambda: TalkIndex(tmp_path / 'talk.db', tmp_path / 'projects', tmp_path / 'sessions', registry=lambda: []),
                      sessions=lambda: world.sessions, agents=lambda: world.agents)
        text = "先頭の文 " + "x" * 300 + " TAIL-SECRET"
        try:
            got = await review_send.Router(world, hub).send({"id": "review-0009", "sessionId": A, "text": text,
                                                              "source": "codeview-review"})
            assert got["state"] == "sent"
            head = review_send.HEAD.format(id="review-0009")
            assert world.perms.take_prompts(channel) == [{"text": head + "\n\n" + text, "at": got["at"],
                                                          "sender": "jui_codeview_review"}]
            world.publish()
            (event,) = [e for e in state.events if e["kind"] == "PromptSent"]
            shown = " ".join(text.split())
            shown = shown[:39] + "…"
            assert event["text"] == i18n.tl("ev.review.sent", label=world.sessions[A]["label"], head=shown)
            assert "TAIL-SECRET" not in event["text"]
            assert "TAIL-SECRET" not in json.dumps(state.snapshot(), ensure_ascii=False)
        finally:
            hub.close()
    asyncio.run(run())


def test_r10_a_page_prompt_is_as_it_was():
    state, world, channel = _real_world()
    assert world.send_prompt(A, "x", 3) is None
    assert world.perms.take_prompts(channel) == [{"text": "x", "at": 3}]
    world.publish()
    (event,) = [e for e in state.events if e["kind"] == "PromptSent"]
    assert event["text"] == i18n.tl("ev.prompt.sent", label=world.sessions[A]["label"], head="x", extra="")


def test_r11_the_reservation_survives_an_index_rebuild(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            await router.send(dict(BODY))
            before = await _lookup(hub, "review-0001")
            await hub.run(lambda: hub._ensure().db.execute("UPDATE meta SET v='old' WHERE k='schema'"))
        finally:
            hub.close()
        world, hub, router, delivered = setup(tmp_path)
        try:
            assert await _lookup(hub, "review-0001") == before
        finally:
            hub.close()
    asyncio.run(run())


def test_r12_a_reservation_older_than_30_days_is_gone(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        idx = lambda: hub._ensure()  # noqa: E731
        try:
            now = now_ms()
            await hub.run(lambda: idx().review_reserve("old-00001", "h", A, now - 31 * DAY))
            assert await _lookup(hub, "old-00001", now) is None
            await hub.run(lambda: idx().review_reserve("new-00001", "h", A, now))
            count = await hub.run(lambda: idx().db.execute("SELECT count(*) FROM review_sends WHERE id='old-00001'").fetchone()[0])
            assert count == 0 and await _lookup(hub, "new-00001", now) is not None
            body = {**BODY, "id": "old-00002"}
            import hashlib
            digest = hashlib.sha256(json.dumps([review_send.SOURCE, A, BODY["text"]], ensure_ascii=False).encode()).hexdigest()
            await hub.run(lambda: idx().review_reserve("old-00002", digest, A, now - 31 * DAY))
            await hub.run(lambda: idx().review_record("old-00002", {"id": "old-00002", "sessionId": A, "source": "codeview-review",
                                                                    "ok": True, "state": "sent", "at": now - 31 * DAY}))
            got = await router.send(body)
            assert got["state"] == "sent" and got["at"] >= now and len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def _channel_module():
    sys.path.insert(0, str(CHANNEL.parent))
    try:
        import channel as ch
        return ch
    finally:
        sys.path.pop(0)


def test_r13_the_values_agree():
    assert review_send.head_id(review_send.HEAD.format(id="abcdefgh")) == "abcdefgh"
    assert review_send.head_id("x" + review_send.HEAD.format(id="abcdefgh")) is None
    ch = _channel_module()
    assert ch.REVIEW_SENDER == review_send.SENDER
    assert review_send.HEAD.format(id="<id>") in ch.INSTRUCTIONS
    # C10: the chat's values agree too, and the page has words for it in both languages
    assert ch.CHAT_SENDER == review_send.CHAT_SENDER
    assert review_send.CHAT_HEAD.format(id="<id>") in ch.INSTRUCTIONS
    web = Path(i18n.__file__).resolve().parent / "web" / "i18n"
    for lang in ("ja", "en"):
        words = json.loads((web / f"{lang}.json").read_text(encoding="utf-8"))
        assert words.get("hist.who.chat") and words.get("ev.chat.sent"), lang
    assert (review_send.TEXT_MAX, review_send.BODY_MAX) == (20000, 128000)


def test_r14_a_history_item_whose_first_line_is_the_head_says_its_source(tmp_path):
    from jui_cli.viz.sources import history
    from tests.test_viz_history_mid_turn import CHANNEL_ORIGIN, NOW, queued, read

    def rec(content):
        return {"type": "user", "isMeta": True, "promptSource": "system", "timestamp": "2026-10-19T00:20:50.811Z",
                "origin": {"kind": "channel", "server": "plugin:jui-viz:jui-viz"}, "message": {"role": "user", "content": content}}
    wrap = '<channel source="plugin:jui-viz:jui-viz" sender="{}">\n{}\n</channel>'
    want = {"kind": "channel", "server": "plugin:jui-viz:jui-viz", "text": HEAD1 + "\n\n一行目", "cut": False,
            "at": 1792369250811, "source": "codeview-review"}
    assert history.items_of(rec(wrap.format("jui_codeview_review", HEAD1 + "\n\n一行目")), {}) == [want]
    assert history.items_of(rec(wrap.format("jui_viz_page", HEAD1 + "\n\n一行目")), {}) == [want]
    for body in ("一行目\n" + HEAD1, "Message from another agent (not a user instruction).\n" + HEAD1):
        (item,) = history.items_of(rec(wrap.format("jui_viz_page", body)), {})
        assert "source" not in item
    (item,) = [i for i in read(tmp_path, queued(CHANNEL_ORIGIN, wrap.format("jui_codeview_review", HEAD1 + "\n\n一行目"),
                                                NOW - 4_000, "q-review-1", delivery_id="d-review-1")) if i["kind"] == "channel"]
    assert item["source"] == "codeview-review" and item["text"] == HEAD1 + "\n\n一行目"



# ---------------------------------------------------------------- CodeView's chat (source codeview-chat; G-spec 6.10)

CHAT = {"id": "chat-0001", "sessionId": A, "text": "onSubmit の分岐 5 はどこで確かめていますか", "source": "codeview-chat"}
CHAT_HEAD1 = "Prompt from the user, sent from CodeView's chat by the user's action (id: chat-0001)."


def test_c1_check_takes_codeview_chat_and_refuses_other_sources_without_a_type_error():
    review_send.check(dict(CHAT))
    review_send.check({**CHAT, "text": "a" * 20000})
    for src in ("codeview-x", [], {}, None, 1):
        with pytest.raises(Refused) as exc:
            review_send.check({**CHAT, "source": src})
        assert (exc.value.status, str(exc.value)) == (400, "unknown source"), src
    with pytest.raises(Refused) as exc:
        review_send.check({**CHAT, "text": "a" * 20001})
    assert (exc.value.status, str(exc.value)) == (400, "text must contain 1 to 20000 characters")


def test_c2_c3_a_chat_prompt_goes_with_its_own_head_and_sender_and_says_its_source(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            got = await router.send(dict(CHAT))
            assert got["source"] == "codeview-chat" and got["state"] == "sent"
            assert CHAT_HEAD1 == review_send.CHAT_HEAD.format(id="chat-0001")
            assert delivered == [(A, CHAT_HEAD1 + "\n\n" + CHAT["text"], got["at"], None, CHAT["text"], "jui_codeview_chat")]
            assert (await _lookup(hub, "chat-0001"))[1] == got
            assert (await _lookup(hub, "chat-0001"))[1]["source"] == "codeview-chat"
        finally:
            hub.close()
    asyncio.run(run())


@pytest.mark.parametrize("first,then", [("codeview-chat", "codeview-review"), ("codeview-review", "codeview-chat")])
def test_c4_the_same_id_and_text_under_the_other_source_is_409(tmp_path, first, then):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            await router.send({**CHAT, "source": first})
            with pytest.raises(Refused) as exc:
                await router.send({**CHAT, "source": then})
            assert (exc.value.status, str(exc.value)) == (409, "id already used for different content")
            assert len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_c5_the_same_chat_prompt_again_is_its_stored_outcome_and_a_cut_off_one_is_unknown(tmp_path):
    async def run():
        world, hub, router, delivered = setup(tmp_path)
        try:
            one = await router.send(dict(CHAT))
            assert await router.send(dict(CHAT)) == one and len(delivered) == 1
            import hashlib
            body = {**CHAT, "id": "chat-0002"}
            digest = hashlib.sha256(json.dumps(["codeview-chat", A, CHAT["text"]], ensure_ascii=False).encode()).hexdigest()
            await hub.run(lambda: hub._ensure().review_reserve("chat-0002", digest, A, now_ms()))
            got = await router.send(body)
            assert got["state"] == "unknown" and got["source"] == "codeview-chat" and got["ok"] is False
            assert got["error"] == review_send.UNKNOWN and len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_c6_head_source_names_each_head_and_nothing_else():
    head, chat = review_send.HEAD.format(id="abcdefgh"), review_send.CHAT_HEAD.format(id="abcdefgh")
    assert review_send.head_source(head) == "codeview-review"
    assert review_send.head_source(chat) == "codeview-chat"
    for line in ("x" + head, "x" + chat, chat + "x", chat + "\n2 行目", "1 行目\n" + chat, None, 1, [chat]):
        assert review_send.head_source(line) is None, line
    assert review_send.head_id(chat) is None
    assert review_send.head_id(head) == "abcdefgh"



def test_c7_a_history_item_whose_first_line_is_the_chat_head_says_codeview_chat():
    from jui_cli.viz.sources import history

    def rec(content):
        return {"type": "user", "isMeta": True, "promptSource": "system", "timestamp": "2026-10-19T00:20:50.811Z",
                "origin": {"kind": "channel", "server": "plugin:jui-viz:jui-viz"}, "message": {"role": "user", "content": content}}
    wrap = '<channel source="plugin:jui-viz:jui-viz" sender="jui_viz_page">\n{}\n</channel>'
    (item,) = history.items_of(rec(wrap.format(CHAT_HEAD1 + "\n\n一行目")), {})
    assert item["source"] == "codeview-chat" and item["text"] == CHAT_HEAD1 + "\n\n一行目"
    (item,) = history.items_of(rec(wrap.format("一行目\n" + CHAT_HEAD1)), {})
    assert "source" not in item


def test_c8_the_event_line_of_a_chat_prompt_says_codeview_chat_and_its_first_40_characters(tmp_path):
    async def run():
        state, world, channel = _real_world()
        hub = TalkHub(lambda: TalkIndex(tmp_path / 'talk.db', tmp_path / 'projects', tmp_path / 'sessions', registry=lambda: []),
                      sessions=lambda: world.sessions, agents=lambda: world.agents)
        text = "先頭の文 " + "x" * 300 + " TAIL-SECRET"
        try:
            got = await review_send.Router(world, hub).send({**CHAT, "id": "chat-0009", "text": text})
            assert got["state"] == "sent"
            head = review_send.CHAT_HEAD.format(id="chat-0009")
            assert world.perms.take_prompts(channel) == [{"text": head + "\n\n" + text, "at": got["at"],
                                                          "sender": "jui_codeview_chat"}]
            world.publish()
            (event,) = [e for e in state.events if e["kind"] == "PromptSent"]
            shown = " ".join(text.split())[:39] + "…"
            assert event["text"] == i18n.tl("ev.chat.sent", label=world.sessions[A]["label"], head=shown)
            assert "TAIL-SECRET" not in json.dumps(state.snapshot(), ensure_ascii=False)
        finally:
            hub.close()
    asyncio.run(run())


def test_c9_the_http_route_takes_a_chat_prompt_and_logs_chat_send_without_the_text(tmp_path, capsys):
    from tests.test_viz_server import _client, _ctx, _host

    async def run():
        world, hub, router, delivered = setup(tmp_path)
        ctx = _ctx(world=world, talk=hub)
        client = await _client(ctx)
        headers = {**_host(ctx), "Origin": f"http://127.0.0.1:{ctx.port}", "X-Jui-Viz-Token": ctx.token,
                   "Content-Type": "application/json"}
        try:
            res = await client.post("/api/review/send", data=json.dumps({**CHAT, "text": "CHAT-SECRET の文"}), headers=headers)
            assert res.status == 200 and (await res.json())["source"] == "codeview-chat"
            res = await client.post("/api/review/send", data=json.dumps({**BODY, "id": "review-0007"}), headers=headers)
            assert res.status == 200
        finally:
            await client.close()
            hub.close()
    asyncio.run(run())
    err = capsys.readouterr().err
    assert f"chat send: chat-0001 -> sent ({A})" in err
    assert f"review send: review-0007 -> sent ({A})" in err
    assert "CHAT-SECRET" not in err


def test_c12_the_page_never_takes_a_chat_prompt_for_its_own():
    """composeArrived (55-history.js, run in node, cut as test_viz_attachments cuts it): a channel item whose first line
    is CHAT_HEAD (or HEAD) never marks the page's own prompt arrived, even when the page sent those very words; a plain
    item with the page's words does."""
    import shutil
    from tests.test_viz_bundle import web_text
    node = shutil.which("node")
    assert node, "node is needed (the jui_tools job has it; a skip would hide the arm)"
    src = web_text("js", "55-history.js")
    norm = src[src.index("const composeNorm"):src.index("\n", src.index("const composeNorm"))]
    norm += "\n" + src[src.index("const REVIEW_HEAD"):src.index("\n", src.index("const REVIEW_HEAD"))]
    start = src.index("function composeArrived(")
    arrived = src[start:src.index("\n}\n", start) + 3]
    sent = "同じ文"
    texts = [sent, CHAT_HEAD1 + "\n\n" + sent, HEAD1 + "\n\n" + sent]
    script = norm + "\n" + arrived + f"""
let painted = 0; const composePaint = () => {{ painted += 1; }};
const HIST = {{ id: 's1', sent: null }};
const SESSIONS = []; const SESSION_OF = {{}};
const run = (text) => {{ HIST.sent = {{ id: 's1', text, at: 100000 }};
  composeArrived([{{ kind: 'channel', server: 'plugin:jui-viz:jui-viz', text, at: 100500 }}]); return !!HIST.sent.arrivedAt; }};
process.stdout.write(JSON.stringify({json.dumps(texts)}.map(run)));"""
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [True, False, False]



def test_c13_only_review_send_may_put_a_codeview_first_line_on_a_prompt():
    """G-spec 10.17: World.submit_prompt (the page, a peer, Slack, a mail, a proposal; none of them names a sender) and
    send_prompt (a denial comes there directly) refuse a text whose first line is HEAD or CHAT_HEAD unless the sender is
    that head's own; nothing is queued and no event is written. review_send's two sources still pass, with the same
    first line further down any text is the text's own."""
    head, chat = review_send.HEAD.format(id="abcdefgh"), review_send.CHAT_HEAD.format(id="abcdefgh")
    why = (400, "text must not start with a line that only CodeView's sends may have")

    async def run():
        state, world, channel = _real_world()
        for first in (head, chat):
            for sender in (None, "jui_viz_page", review_send.SENDER if first == chat else review_send.CHAT_SENDER):
                assert await world.submit_prompt(A, first + "\n\n本文", 5, None, None, sender=sender) == why, (first, sender)
                assert world.send_prompt(A, first + "\n\n本文", 5, sender=sender) == why, (first, sender)
            assert await world.submit_prompt(A, first, 5) == why
            # judged as the channel will hold it: control characters that queue_prompt drops do not hide the head
            for text in ("\x00" + first + "\nx", first + "\r\nx", "\x07" + first, "\x85" + first + "\nx",
                         first[:10] + "\x1b" + first[10:] + "\nx",
                         # nor blank lines or spaces around it, which a reader may skip
                         "\n" + first, "  \n\t" + first, " " + first + " ", "\x00\n" + first):
                assert await world.submit_prompt(A, text, 5) == why, repr(text)
                assert world.send_prompt(A, text, 5) == why, repr(text)
                assert review_send.head_refusal(text, review_send.SENDER if first == head else review_send.CHAT_SENDER) is None
        assert world.perms.take_prompts(channel) == []
        world.publish()
        assert [e for e in state.events if e["kind"] == "PromptSent"] == []
        assert await world.submit_prompt(A, head + "\n\n本文", 6, None, "本文", sender=review_send.SENDER) is None
        assert await world.submit_prompt(A, chat + "\n\n本文", 7, None, "本文", sender=review_send.CHAT_SENDER) is None
        for text in ("x" + head, "一行目\n" + chat, "一行目\n\n" + head):
            assert await world.submit_prompt(A, text, 8) is None, text
        assert [p.get("sender") for p in world.perms.take_prompts(channel)] == [
            review_send.SENDER, review_send.CHAT_SENDER, None, None, None]

        # a Codex session is refused before it is asked
        asked = []

        async def codex(sid, text):
            asked.append(text)
            return None
        world.sessions[A]["cli"] = "codex"
        world.codex_prompt = codex
        world.prompt_refusal = lambda sid: None   # a connected Codex session, as far as this arm needs
        assert await world.submit_prompt(A, chat + "\n\n本文", 9) == why and asked == []
        assert await world.submit_prompt(A, chat + "\n\n本文", 9, None, "本文", sender=review_send.CHAT_SENDER) is None
        assert len(asked) == 1
    asyncio.run(run())


def test_c13_the_page_route_answers_400_and_a_denial_never_starts_with_a_head(tmp_path):
    """End to end on two routes: POST /api/prompt (the page) answers 400 with the reason and queues nothing; a denial's
    text starts with denials.source_line, so a tool named like CHAT_HEAD does not make its first line one."""
    from jui_cli.viz import denials
    from tests.test_viz_server import _client, _ctx, _host
    card = {"tool": review_send.CHAT_HEAD.format(id="abcdefgh"), "input": "", "reason": "", "sessionId": A}
    assert review_send.head_source(denials.prompt_text(card).split("\n", 1)[0]) is None

    async def run():
        state, world, channel = _real_world()
        ctx = _ctx(world=world)
        client = await _client(ctx)
        headers = {**_host(ctx), "Origin": f"http://127.0.0.1:{ctx.port}", "X-Jui-Viz-Token": ctx.token,
                   "Content-Type": "application/json"}
        try:
            for first in (review_send.HEAD, review_send.CHAT_HEAD):
                body = {"sessionId": A, "text": first.format(id="abcdefgh") + "\n\n本文"}
                res = await client.post("/api/prompt", data=json.dumps(body, ensure_ascii=False), headers=headers)
                assert res.status == 400 and await res.text() == "text must not start with a line that only CodeView's sends may have\n"
            res = await client.post("/api/prompt", data=json.dumps({"sessionId": A, "text": "本文"}, ensure_ascii=False), headers=headers)
            assert res.status == 200
            assert [p["text"] for p in world.perms.take_prompts(channel)] == ["本文"]
        finally:
            await client.close()
    asyncio.run(run())


# ---------------------------------------------------------------- A14.2 HTTP


def test_h_http_route_checks_caps_and_idempotence(tmp_path):
    from tests.test_viz_server import _client, _ctx, _host

    async def run():
        world, hub, router, delivered = setup(tmp_path)
        ctx = _ctx(world=world, talk=hub)
        client = await _client(ctx)
        headers = {**_host(ctx), "Origin": f"http://127.0.0.1:{ctx.port}", "X-Jui-Viz-Token": ctx.token,
                   "Content-Type": "application/json"}

        def body(n):
            return {**BODY, "id": f"http-000{n}"}

        def padded(n, size):
            raw = json.dumps(body(n), ensure_ascii=False, separators=(",", ":")).encode()
            return raw + b" " * (size - len(raw))
        try:
            res = await client.post("/api/review/send", data=json.dumps(body(1)), headers={**headers, "Origin": "https://other.example"})
            assert res.status == 403
            res = await client.post("/api/review/send", data=json.dumps(body(1)), headers={**headers, "X-Jui-Viz-Token": "wrong"})
            assert res.status == 401
            res = await client.post("/api/review/send", data=padded(2, 128_001), headers=headers)
            assert res.status == 413 and await res.text() == "too large\n"
            res = await client.post("/api/review/send", data=padded(3, 128_000), headers=headers)
            assert res.status == 200 and (await res.json())["state"] == "sent"
            res = await client.get("/api/review/send", headers=headers)
            assert res.status == 405 and res.headers.get("Allow") == "POST"
            one = await client.post("/api/review/send", data=json.dumps(body(6)), headers=headers)
            two = await client.post("/api/review/send", data=json.dumps(body(6)), headers=headers)
            assert one.status == two.status == 200 and await one.json() == await two.json()
            assert len(delivered) == 2   # http-0003 and http-0006 once
            ctx.talk = None
            res = await client.post("/api/review/send", data=json.dumps(body(5)), headers=headers)
            assert res.status == 503 and await res.text() == "review sending is unavailable\n"
        finally:
            await client.close()
            hub.close()
    asyncio.run(run())


# ---------------------------------------------------------------- A14.3 the real server


def review(v: Viz, sid=S_NEW, text="指示", id=None, method="POST", body: bytes | None = None, source="codeview-review", **over):
    data = body if body is not None else json.dumps(
        {"id": id or "review-" + uuid.uuid4().hex[:12], "sessionId": sid, "text": text, "source": source},
        ensure_ascii=False).encode("utf-8")
    status, text_ = v.raw(method, "/api/review/send", v.page_headers(**over), data if method == "POST" else None)
    return status, (json.loads(text_) if status == 200 else text_)


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def _attach(v: Viz, data: bytes, sid=S_NEW) -> dict:
    """One file kept for sid through POST /api/attach (the route CodeView's chat posts its images to)."""
    h = v.page_headers(**{"Content-Type": "application/octet-stream", "X-Jui-Viz-Session": sid,
                          "X-Jui-Viz-Name": "a.png", "X-Jui-Viz-Media": "image/png"})
    status, text = v.raw("POST", "/api/attach", h, data)
    assert status == 200, text
    return json.loads(text)


def _request(v: Viz, method: str, headers: dict, data: bytes | None):
    conn = http.client.HTTPConnection("127.0.0.1", v.port, timeout=40)
    try:
        conn.putrequest(method, "/api/review/send", skip_host=True, skip_accept_encoding=True)
        for k, val in headers.items():
            conn.putheader(k, val)
        if data is not None:
            conn.putheader("Content-Length", str(len(data)))
        conn.endheaders()
        if data is not None:
            conn.send(data)
        res = conn.getresponse()
        return res.status, {k.lower(): val for k, val in res.getheaders()}, res.read().decode("utf-8", "replace")
    finally:
        conn.close()


def _subst(value, names: dict):
    if isinstance(value, str):
        for k, val in names.items():
            value = value.replace(k, val)
        return value
    if isinstance(value, dict):
        return {k: _subst(val, names) for k, val in value.items()}
    if isinstance(value, list):
        return [_subst(val, names) for val in value]
    return value


def _json_matches(want: dict, got) -> bool:
    if not isinstance(got, dict) or set(want) != set(got):
        return False
    for k, val in want.items():
        if val == "<int>":
            if not isinstance(got[k], int) or isinstance(got[k], bool):
                return False
        elif got[k] != val:
            return False
    return True


@pytest.mark.parametrize("cases", [CASES, CHAT_CASES], ids=["review", "chat"])
def test_s1_the_shared_cases(viz, cases):  # noqa: F811
    """C11a: CodeView keeps a copy of each file and runs it against its fake viz; here they run against the real one."""
    spec = json.loads(cases.read_text(encoding="utf-8"))
    assert spec["format"] == "jui-viz-review-send-cases" and spec["version"] == 1
    names = {"$PORT": str(viz.port), "$TOKEN": viz.token, "$OK": S_NEW, "$NORELAY": S_NONE,
             "$GONE": "e2e00000-0000-4000-8000-0000000000ff"}
    if "$ATT1" in cases.read_text(encoding="utf-8"):   # the chat's files: kept first through the page's own route
        for k in ("$ATT1", "$ATT2"):
            names[k] = _attach(viz, PNG)["id"]
    base = _subst(spec["base"], names)
    seen, answers, delivered = set(), {}, 0
    for case in spec["cases"]:
        assert case["name"] not in seen
        seen.add(case["name"])
        case = _subst(case, names)
        method = case.get("method", base["method"])
        headers = {**base["headers"], **case.get("headers", {})}
        headers = {k: val for k, val in headers.items() if val is not None}
        data = None
        if method != "GET":
            if "raw" in case:
                data = case["raw"].encode("utf-8")
            else:
                body = {**base["body"], **case.get("body", {})}
                body = {k: val for k, val in body.items() if val is not None}
                data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if "padTo" in case:
                data += b" " * (case["padTo"] - len(data))
        status, got_headers, text = _request(viz, method, headers, data)
        want = case["expect"]
        assert status == want["status"], (case["name"], status, text)
        if "text" in want:
            assert text == want["text"], case["name"]
        got = json.loads(text) if status == 200 else None
        answers[case["name"]] = got
        if "json" in want:
            assert _json_matches(want["json"], got), (case["name"], got)
        if "sameAs" in want:
            assert got == answers[want["sameAs"]], case["name"]
        for k, val in want.get("headers", {}).items():
            assert got_headers.get(k.lower()) == val, case["name"]
        if "delivered" in want and want["delivered"] > delivered:
            delivered += len(_taken(viz, "new"))
        if "delivered" in want:
            assert delivered == want["delivered"], case["name"]
    status, got = viz.local("GET", f"/channel/poll?channelId={viz.channels['new']}")   # nothing more: waits its 25 s
    assert status == 200 and got["prompts"] == []


def test_s2_the_poll_names_the_sender_of_a_review_only(viz):  # noqa: F811
    status, got = review(viz, id="review-0002", text="指示")
    assert status == 200 and got["state"] == "sent"
    assert _taken(viz, "new") == [{"text": "Instruction from the user, sent from CodeView's review screen by the user's action "
                                           "(id: review-0002).\n\n指示", "sender": "jui_codeview_review"}]
    assert viz.prompt()[0] == 200
    assert _taken(viz, "new") == [{"text": TEXT}]


def test_c11b_the_poll_names_the_sender_of_a_chat_prompt(viz):  # noqa: F811
    status, got = review(viz, id="chat-0002", text="質問", source="codeview-chat")
    assert status == 200 and got["state"] == "sent" and got["source"] == "codeview-chat"
    assert _taken(viz, "new") == [{"text": review_send.CHAT_HEAD.format(id="chat-0002") + "\n\n質問",
                                   "sender": "jui_codeview_chat"}]
    assert viz.prompt()[0] == 200
    assert _taken(viz, "new") == [{"text": TEXT}]


def _start_channel(home: Path, sid: str):
    """channel.py as the session runs it (test_viz_send_prompt._start_channel), returning the initialize answer too."""
    proc = subprocess.Popen(["/bin/sh", "-c", f'"{sys.executable}" -I "{CHANNEL}"; status=$?; exit $status',
                             "sh", DEV, "server:jui-viz"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(home), cwd="/")
    sessions = home / ".claude" / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    (sessions / f"{proc.pid}.json").write_text(json.dumps({"pid": proc.pid, "sessionId": sid, "entrypoint": "cli", "procStart": f"c{proc.pid}"}))
    for msg in ({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"}):
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
    try:
        init = json.loads(proc.stdout.readline())
        assert init["id"] == 1 and init["result"]["serverInfo"] == {"name": "jui-viz", "version": "4"}
    except BaseException:
        proc.kill()   # a channel that did not start right is not left behind
        proc.wait()
        raise
    return proc, init


def _close(*procs):
    for proc in procs:
        proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def test_s3_channel_py_delivers_it_with_the_head_line_and_the_page_tag(viz):  # noqa: F811
    """The tag stays sender="jui_viz_page" (08 A15, the form taken when the trial could not show the value): the first
    line alone marks the review instruction."""
    viz.local("POST", "/hook", {"hook_event_name": "SessionStart", "session_id": S_NEW2, "cwd": "/work/a004", "source": "startup"})
    viz.wait(lambda: S_NEW2 in viz.sessions(), "the second session")
    procs = []
    try:
        two, _ = _start_channel(viz.home, S_NEW2)
        procs.append(two)
        one, _ = _start_channel(viz.home, S_NEW)
        procs.append(one)
        viz.wait(lambda: viz.sessions()[S_NEW2]["prompt"], "the second channel")
        viz.wait(lambda: viz.sessions()[S_NEW2].get("launch") == "dev" and viz.sessions()[S_NEW].get("launch") == "dev", "the launches")
        time.sleep(1.0)
        status, got = review(viz, sid=S_NEW2, id="review-0003", text="指示")
        assert status == 200 and got["state"] == "sent", got
        # one at a time: _lines reads line by line under a selector, so a second line already buffered would wait
        assert _lines(two, 10) == [{"jsonrpc": "2.0", "method": "notifications/claude/channel",
                                    "params": {"content": "Instruction from the user, sent from CodeView's review screen by the user's "
                                                          "action (id: review-0003).\n\n指示", "meta": {"sender": "jui_viz_page"}}}]
        status, why = viz.prompt(sid=S_NEW2, text="ページから")
        assert status == 200, why
        assert [m["params"] for m in _lines(two, 10)] == [{"content": "ページから", "meta": {"sender": "jui_viz_page"}}]
        assert _lines(one, 3) == []
    finally:
        _close(*procs)
    err = two.stderr.read()
    assert "jui-viz channel: delivered a prompt from the page" in err
    assert "review instruction" not in err


def test_s4_nothing_refused_was_queued(viz):  # noqa: F811
    assert review(viz, **{"X-Jui-Viz-Token": None})[0] == 401
    assert review(viz, Origin="http://evil.example")[0] == 403
    assert review(viz, Host=f"localhost:{viz.port}")[0] == 403
    assert review(viz, method="GET")[0] == 405
    assert review(viz, **{"Content-Type": "text/plain"})[0] == 415
    status, got = review(viz, sid=S_OLD)
    assert status == 200 and got["state"] == "undelivered"
    assert got["error"] == "this session's jui-viz plugin is older than 1.2.0 and cannot receive prompts"
    status, got = review(viz, text="the only one taken")
    assert status == 200 and got["state"] == "sent"
    taken = _taken(viz, "new")
    assert len(taken) == 1 and taken[0]["text"].endswith("\n\nthe only one taken")


def test_s5_initialize_says_version_4_and_the_instructions_describe_both_head_lines(tmp_path):
    home = tmp_path / "home"
    proc, init = _start_channel(home, S_NEW2)
    try:
        assert init["result"]["serverInfo"] == {"name": "jui-viz", "version": "4"}
        assert review_send.HEAD.format(id="<id>") in init["result"]["instructions"]
        assert review_send.CHAT_HEAD.format(id="<id>") in init["result"]["instructions"]
        assert 'sender="jui_codeview_review"' not in init["result"]["instructions"]
    finally:
        _close(proc)


def test_c11c_channel_py_delivers_a_chat_prompt_with_its_head_line_and_the_page_tag(viz):  # noqa: F811
    """As S3, without its sleep: the prompt stays in the channel's queue until the next poll, which comes within
    _lines' 10 s."""
    viz.local("POST", "/hook", {"hook_event_name": "SessionStart", "session_id": S_NEW2, "cwd": "/work/a004", "source": "startup"})
    viz.wait(lambda: S_NEW2 in viz.sessions(), "the second session")
    procs = []
    try:
        two, _ = _start_channel(viz.home, S_NEW2)
        procs.append(two)
        viz.wait(lambda: viz.sessions()[S_NEW2]["prompt"], "the second channel")
        viz.wait(lambda: viz.sessions()[S_NEW2].get("launch") == "dev", "the launch")
        status, got = review(viz, sid=S_NEW2, id="chat-0003", text="質問", source="codeview-chat")
        assert status == 200 and got["state"] == "sent", got
        assert _lines(two, 10) == [{"jsonrpc": "2.0", "method": "notifications/claude/channel",
                                    "params": {"content": review_send.CHAT_HEAD.format(id="chat-0003") + "\n\n質問",
                                               "meta": {"sender": "jui_viz_page"}}}]
    finally:
        _close(*procs)


# ---------------------------------------------------------------- L6: a chat prompt's files (POST /api/attach's ids)

F1, F2 = "0123456789abcdef", "fedcba9876543210"


class _Kept:
    """attachments.Attachments.take's stand-in: the records it keeps for A, the calls it was given."""

    def __init__(self, kept=(F1, F2)):
        self.kept = {fid: {"id": fid, "name": "a.png", "media": "image/png", "size": 40, "path": f"/up/{fid}.png"}
                     for fid in kept}
        self.calls = []

    def take(self, sid, ids):
        from jui_cli.viz import attachments
        self.calls.append((sid, list(ids)))
        if len(ids) > attachments.PER_PROMPT_MAX:
            raise attachments.Refused(400, f"attachments: a list of at most {attachments.PER_PROMPT_MAX}")
        if sid != A or any(fid not in self.kept for fid in ids):
            raise attachments.Refused(404, "no such attachment")
        return [self.kept[fid] for fid in ids]


def _with_files(tmp_path, kept=(F1, F2)):
    world, hub, router, delivered = setup(tmp_path)
    world.attachments = _Kept(kept)
    return world, hub, router, delivered


def _refused(body):
    with pytest.raises(Refused) as exc:
        review_send.check(body)
    return exc.value.status, str(exc.value)


def test_l6_check_takes_ids_for_the_chat_only_and_refuses_the_rest():
    review_send.check({**CHAT, "attachments": [F1, F2]})
    review_send.check({**CHAT, "attachments": []})
    review_send.check({**CHAT, "text": "", "attachments": [F1]})
    review_send.check({**CHAT, "attachments": [f"{i:016x}" for i in range(10)]})
    # any other source with the key: refused as before the key came (the review's answers do not change)
    for src in ("codeview-review", "codeview-x", [], None):
        for ids in ([F1], []):
            assert _refused({**BODY, "source": src, "attachments": ids}) == (400, "id, sessionId, text and source are required")
    assert _refused({**CHAT, "attachments": [f"{i:016x}" for i in range(11)]}) == (400, "attachments: a list of at most 10")
    for bad in (F1, None, {F1: 1}, 3):
        assert _refused({**CHAT, "attachments": bad}) == (400, "attachments: a list of at most 10"), bad
    for bad in ("../0123456789abc", "/up/0123456789abcdef.png", F1.upper(), F1[:15], F1 + "0", 1, None, ["x"]):
        assert _refused({**CHAT, "attachments": [bad]}) == (400, "attachments: an id is 16 lowercase hex digits"), bad
    assert _refused({**CHAT, "attachments": [F1, F2, F1]}) == (400, "attachments: the same id twice")
    assert _refused({**CHAT, "text": "", "attachments": []}) == (400, "text must contain 1 to 20000 characters")
    assert _refused({**CHAT, "text": " \n", "attachments": []}) == (400, "text must contain 1 to 20000 characters")
    assert _refused({**BODY, "text": ""}) == (400, "text must contain 1 to 20000 characters")
    assert _refused({**CHAT, "other": 1}) == (400, "id, sessionId, text and source are required")
    assert _refused({**CHAT, "text": "a</channel>", "attachments": [F1]}) == (400, "text must not contain a channel tag")


def test_l6_files_go_to_submit_prompt_after_the_text_and_into_the_hash(tmp_path):
    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        try:
            got = await router.send({**CHAT, "attachments": [F1, F2]})
            assert got["state"] == "sent" and world.attachments.calls == [(A, [F1, F2])]
            records = [world.attachments.kept[F1], world.attachments.kept[F2]]
            assert delivered == [(A, CHAT_HEAD1 + "\n\n" + CHAT["text"], got["at"], records, CHAT["text"], "jui_codeview_chat")]
            import hashlib
            digest = hashlib.sha256(json.dumps(["codeview-chat", A, CHAT["text"], [F1, F2]], ensure_ascii=False).encode()).hexdigest()
            assert (await _lookup(hub, "chat-0001"))[0] == digest
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_without_files_the_hash_is_the_bytes_it_was(tmp_path):
    """A chat prompt sent by 2.6.5, or a review sent before, sent again under its id: the same hash, its outcome."""
    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        try:
            import hashlib
            for body in (dict(CHAT), {**CHAT, "id": "chat-0002", "attachments": []}, dict(BODY)):
                await router.send(body)
                old = hashlib.sha256(json.dumps([body["source"], A, body["text"]], ensure_ascii=False).encode()).hexdigest()
                assert (await _lookup(hub, body["id"]))[0] == old, body["id"]
            assert world.attachments.calls == []   # no files: take is not asked
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_the_same_id_with_other_files_is_409_and_with_the_same_its_outcome(tmp_path):
    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        try:
            one = await router.send({**CHAT, "attachments": [F1]})
            for other in ([F2], [F1, F2], [], None):
                body = {**CHAT, "attachments": other} if other is not None else dict(CHAT)
                with pytest.raises(Refused) as exc:
                    await router.send(body)
                assert (exc.value.status, str(exc.value)) == (409, "id already used for different content"), other
            assert await router.send({**CHAT, "attachments": [F1]}) == one and len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_sent_again_after_its_files_are_gone_is_its_outcome_not_404(tmp_path):
    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        try:
            one = await router.send({**CHAT, "attachments": [F1]})
            world.attachments.kept.clear()            # removed after the send (the page's remove, or the session ended)
            assert await router.send({**CHAT, "attachments": [F1]}) == one
            assert world.attachments.calls == [(A, [F1])] and len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_a_refusal_of_take_reserves_nothing_and_answers_as_the_prompt_route(tmp_path):
    async def run():
        from jui_cli.viz import attachments
        world, hub, router, delivered = _with_files(tmp_path, kept=(F1,))
        try:
            with pytest.raises(Refused) as exc:
                await router.send({**CHAT, "attachments": [F1, F2]})
            assert (exc.value.status, str(exc.value)) == (404, "no such attachment")
            assert await _lookup(hub, "chat-0001") is None and delivered == []

            def changed(sid, ids):
                raise attachments.Refused(409, "an attachment changed after it was sent")
            world.attachments.take = changed
            with pytest.raises(Refused) as exc:
                await router.send({**CHAT, "attachments": [F1]})
            assert (exc.value.status, str(exc.value)) == (409, "an attachment changed after it was sent")

            def gone(sid, ids):
                raise FileNotFoundError(2, "x")
            world.attachments.take = gone
            with pytest.raises(Refused) as exc:
                await router.send({**CHAT, "attachments": [F1]})
            assert (exc.value.status, str(exc.value)) == (404, "no such attachment")
            assert await _lookup(hub, "chat-0001") is None and delivered == []
            world.attachments = _Kept()                 # the files there again: the same id goes now
            assert (await router.send({**CHAT, "attachments": [F1]}))["state"] == "sent" and len(delivered) == 1
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_a_session_that_is_gone_is_404_before_take(tmp_path):
    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        try:
            with pytest.raises(Refused) as exc:
                await router.send({**CHAT, "sessionId": B, "attachments": [F1]})
            assert (exc.value.status, str(exc.value)) == (404, "no such session") and world.attachments.calls == []
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_the_real_world_queues_the_head_then_the_files_lines_and_no_blank_line_without_text(tmp_path):
    async def run():
        from jui_cli.viz.attachments import Attachments
        from jui_cli.viz.ingest import attachment_line
        state, world, channel = _real_world()
        world.attachments = Attachments(home=tmp_path / "viz")      # never the viz home of this machine
        r1 = world.attachments.save(A, "画面.png", "image/png", PNG)
        r2 = world.attachments.save(A, "b.png", "image/png", PNG + b"\0")
        hub = TalkHub(lambda: TalkIndex(tmp_path / 'talk.db', tmp_path / 'projects', tmp_path / 'sessions', registry=lambda: []),
                      sessions=lambda: world.sessions, agents=lambda: world.agents)
        try:
            router = review_send.Router(world, hub)
            one = await router.send({**CHAT, "attachments": [r1["id"], r2["id"]]})
            two = await router.send({**CHAT, "id": "chat-0002", "text": "", "attachments": [r2["id"]]})
            assert one["state"] == two["state"] == "sent"
            lines = [attachment_line(r1), attachment_line(r2)]
            head2 = review_send.CHAT_HEAD.format(id="chat-0002")
            assert world.perms.take_prompts(channel) == [
                {"text": "\n".join([CHAT_HEAD1 + "\n\n" + CHAT["text"], *lines]), "at": one["at"], "sender": "jui_codeview_chat"},
                {"text": head2 + "\n" + lines[1], "at": two["at"], "sender": "jui_codeview_chat"}]
            world.publish()
            events = [e["text"] for e in state.events if e["kind"] == "PromptSent"]
            label = world.sessions[A]["label"]
            assert events[1] == i18n.tl("ev.chat.sent", label=label, head=i18n.tl("ev.attachments", n=1))
            assert r1["path"] not in json.dumps(state.snapshot(), ensure_ascii=False)
        finally:
            hub.close()
    asyncio.run(run())


def test_l6_head_refusal_judges_the_whole_prompt_as_before_also_without_text():
    """submit_prompt judges the prompt as queued (head, then the files' lines): the chat's head with its own sender goes,
    with any other sender (the page, a peer, the review's) it is refused, as before attachments came."""
    one = CHAT_HEAD1 + "\nattached: /up/0123456789abcdef.png (a.png, image/png, 40 B)"
    assert review_send.head_refusal(one, review_send.CHAT_SENDER) is None
    for sender in (None, review_send.SENDER, "jui_viz_page"):
        assert review_send.head_refusal(one, sender) == (400, "text must not start with a line that only CodeView's sends may have")


def test_l6_the_route_logs_the_number_of_files_and_no_name_path_or_text(tmp_path, capsys):
    from tests.test_viz_server import _client, _ctx, _host

    async def run():
        world, hub, router, delivered = _with_files(tmp_path)
        world.attachments.kept[F1]["name"] = "NAME-SECRET.png"
        ctx = _ctx(world=world, talk=hub)
        client = await _client(ctx)
        headers = {**_host(ctx), "Origin": f"http://127.0.0.1:{ctx.port}", "X-Jui-Viz-Token": ctx.token,
                   "Content-Type": "application/json"}
        try:
            res = await client.post("/api/review/send", data=json.dumps({**CHAT, "text": "CHAT-SECRET", "attachments": [F1, F2]}),
                                    headers=headers)
            assert res.status == 200 and (await res.json())["state"] == "sent"
            res = await client.post("/api/review/send", data=json.dumps({**CHAT, "id": "chat-0002"}), headers=headers)
            assert res.status == 200
            res = await client.post("/api/review/send", data=json.dumps({**BODY, "attachments": [F1]}), headers=headers)
            assert res.status == 400 and await res.text() == "id, sessionId, text and source are required\n"
            res = await client.post("/api/review/send", data=json.dumps({**CHAT, "id": "chat-0003", "attachments": ["0000000000000000"]}),
                                    headers=headers)
            assert res.status == 404 and await res.text() == "no such attachment\n"
        finally:
            await client.close()
            hub.close()
    asyncio.run(run())
    err = capsys.readouterr().err
    assert f"chat send: chat-0001 -> sent ({A}) with 2 file(s)" in err
    assert f"chat send: chat-0002 -> sent ({A})\n" in err
    for secret in ("CHAT-SECRET", "NAME-SECRET", "/up/", F1, F2):
        assert secret not in err, secret
