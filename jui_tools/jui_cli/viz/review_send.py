"""What CodeView sends to one session (POST /api/review/send).

CodeView, the viewer on this machine, sends two things here: review instructions from its review screen, after its own
confirmation (requester's ruling, 2026-12-02: "CodeView のレビュー画面からの指示は、確認ダイアログの後に viz 経由で送ってよい"),
and prompts from its chat panel, without one (requester's ruling, 2026-12-04: "送る前の確認ダイアログはいらない"). Each source
has its own first line (HEAD, CHAT_HEAD) and poll sender (SENDER, CHAT_SENDER). The checks are the
message route's (server.prompt_checks with BODY_MAX). The id is reserved in talk.db's review_sends before sending: the same id
with the same content returns the stored outcome, other content is 409, an interrupted send stays 'unknown' and is never
retried here. The text goes the way a prompt typed in the page goes (World.submit_prompt), after one fixed line (HEAD) the
server puts first, and the channel's poll names SENDER. 'sent' means queued for the session's channel, not read.
The text is never stored: talk.db keeps the id, a hash, the time, the session id and the outcome.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import sqlite3
import time

from . import channel_guard
from .messaging import ID, Refused

SOURCE = "codeview-review"
SENDER = "jui_codeview_review"
HEAD = "Instruction from the user, sent from CodeView's review screen by the user's action (id: {id})."
CHAT_SOURCE = "codeview-chat"
CHAT_SENDER = "jui_codeview_chat"
CHAT_HEAD = "Prompt from the user, sent from CodeView's chat by the user's action (id: {id})."
TEXT_MAX = 20_000
BODY_MAX = 128_000
SESSION_MAX = 100
UNKNOWN = "delivery outcome unknown; inspect the session before sending again"
_HEAD_RE = re.compile(r"Instruction from the user, sent from CodeView's review screen by the user's action "
                      r"\(id: ([A-Za-z0-9_-]{8,100})\)\.")
_CHAT_HEAD_RE = re.compile(r"Prompt from the user, sent from CodeView's chat by the user's action \(id: ([A-Za-z0-9_-]{8,100})\)\.")
_SOURCES = {SOURCE: (HEAD, SENDER), CHAT_SOURCE: (CHAT_HEAD, CHAT_SENDER)}
_CONTROL = channel_guard.CONTROL
_TAG = channel_guard.TAG
_KEYS = {"id", "sessionId", "text", "source"}
_UNAVAILABLE = "review sending is unavailable"


def head_id(line: str) -> str | None:
    """The id of HEAD when line is HEAD itself (the history marks such a channel item), else None."""
    m = _HEAD_RE.fullmatch(line) if isinstance(line, str) else None
    return m.group(1) if m else None


def head_source(line: str) -> str | None:
    """SOURCE when line is HEAD itself, CHAT_SOURCE when it is CHAT_HEAD itself, else None (not a str: None)."""
    if not isinstance(line, str):
        return None
    if _HEAD_RE.fullmatch(line):
        return SOURCE
    if _CHAT_HEAD_RE.fullmatch(line):
        return CHAT_SOURCE
    return None


def head_refusal(text, sender) -> tuple[int, str] | None:
    """(400, why) when text's first line is HEAD or CHAT_HEAD and sender is not that head's own (SENDER, CHAT_SENDER):
    only Router.send puts those lines first, so a text from the page, a peer, Slack, a mail, a proposal or a denial that
    starts with one is refused (G-spec 10.17: the history names its source by that line alone). The line is judged as
    the channel will hold it (channel_guard.neutral, which queue_prompt and the Codex gate apply), so a control
    character that is dropped there (NUL before the head, CR at its end, C1) cannot hide it here; and the first line
    that is not blank, stripped, since a reader may skip blank lines and spaces around it. Else None."""
    if not isinstance(text, str):
        return None
    first = next((line.strip() for line in channel_guard.neutral(text).split("\n") if line.strip()), "")
    src = head_source(first)
    if src is not None and sender != _SOURCES[src][1]:
        return 400, "text must not start with a line that only CodeView's sends may have"
    return None


def _utf8(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:   # a lone surrogate: the hash below could not be taken
        return False
    return True


def check(body: dict) -> None:
    """The request's keys and values, in order; the first one that fails refuses (400)."""
    if not isinstance(body, dict) or set(body) != _KEYS:
        raise Refused(400, "id, sessionId, text and source are required")
    mid, sid, text = body["id"], body["sessionId"], body["text"]
    if not isinstance(mid, str) or not ID.fullmatch(mid):
        raise Refused(400, "invalid id")
    src = body["source"]
    if not isinstance(src, str) or src not in _SOURCES:   # isinstance first: `[] in dict` is a TypeError
        raise Refused(400, "unknown source")
    if not isinstance(sid, str) or not sid or len(sid) > SESSION_MAX or not _utf8(sid):
        raise Refused(400, "invalid sessionId")
    if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
        raise Refused(400, "text must contain 1 to 20000 characters")
    if not _utf8(text):
        raise Refused(400, "text is not valid Unicode")
    if _CONTROL.search(text):
        raise Refused(400, "text contains a control character")
    if _TAG.search(text):
        raise Refused(400, "text must not contain a channel tag")


class Router:
    def __init__(self, world, talk):
        self.world, self.talk = world, talk
        self.lock = asyncio.Lock()

    async def send(self, body: dict) -> dict:
        check(body)
        mid, sid, text = body["id"], body["sessionId"], body["text"]
        src = body["source"]
        head, sender = _SOURCES[src]
        # a review's digest is the same bytes as before codeview-chat came (its src is SOURCE), so stored hashes still match
        digest = hashlib.sha256(json.dumps([src, sid, text], ensure_ascii=False).encode()).hexdigest()
        now = int(time.time() * 1000)
        async with self.lock:
            try:
                row = await self.talk.run(lambda: self.talk._ensure().review_lookup(mid, now))
            except (OSError, sqlite3.Error) as exc:
                raise Refused(503, _UNAVAILABLE) from exc
            if row is not None:
                stored_hash, stored, at = row
                if stored_hash != digest:
                    raise Refused(409, "id already used for different content")
                if stored is not None:
                    return stored
                # reserved, never recorded: the earlier send was cut off; nothing is sent again
                return {"id": mid, "sessionId": sid, "source": src, "ok": False, "state": "unknown", "at": at,
                        "error": UNKNOWN}
            session = self.world.sessions.get(sid)
            if session is None or session.get("status") == "ended":
                raise Refused(404, "no such session")
            try:
                await self.talk.run(lambda: self.talk._ensure().review_reserve(mid, digest, sid, now))
            except (OSError, sqlite3.Error) as exc:
                raise Refused(503, _UNAVAILABLE) from exc
            # from here on the reservation stays, whatever happens
            result = {"id": mid, "sessionId": sid, "source": src, "ok": False, "state": "undelivered", "at": now}
            try:
                refusal = await self.world.submit_prompt(sid, head.format(id=mid) + "\n\n" + text, now, None, text,
                                                         sender=sender)
                if refusal is None:
                    result.update(ok=True, state="sent")
                else:
                    result["error"] = refusal[1]
                    if refusal[0] >= 500:
                        result["state"] = "unknown"
            except (OSError, TimeoutError, ConnectionError):
                result["state"] = "unknown"
                result["error"] = UNKNOWN
            except asyncio.CancelledError:
                # the reservation stays without an outcome: the same id is answered 'unknown', never sent twice
                raise
            try:
                await self.talk.run(lambda: self.talk._ensure().review_record(mid, result))
            except (OSError, sqlite3.Error):
                pass   # the outcome is still returned; the same id later reads 'unknown'
            return result
