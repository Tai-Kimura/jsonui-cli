"""The talk view's probes (tools/cc_watch/probes.py: talk_send_input, talk_msg_id, talk_origin, talk_envelope).

They read the machine's own transcripts (the watcher passes the config folder's projects/ with --live). Here a
folder written in the measured shapes gives the green shape; each shape the talk code reads, renamed, changes the
probe's value (the watcher's red); without a folder they report skipped, like the session probes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from cc_watch import probes as P  # noqa: E402
from cc_watch import watch as W  # noqa: E402

GREEN = {
    "talk_send_input": {"to": "all", "message": "all", "summary": "seen"},
    "talk_msg_id": {"result_has_msg_id": True, "origin_has_msg_id": True, "uuid_like": "all", "both_sides": True},
    "talk_origin": {"peer": {k: "seen" if k in P.OPTIONAL_PEER_ORIGIN_KEYS else "all" for k in P.PEER_ORIGIN_KEYS},
                    # no record came through Remote Control's bridge in these shapes (test_viz_talk_bridge_records)
                    "bridge": {k: "unseen" for k in P.BRIDGE_ORIGIN_KEYS},
                    "child": {k: "all" for k in P.CHILD_ORIGIN_KEYS},
                    "coordinator": "seen", "queued_command": "all"},
    "talk_envelope": {"cross_session": "all", "closed": "all", "agent_message": "seen"},
}
MID = "0b7c1f2a-1111-4222-8333-444455556666"


def records():
    return _stamped({
        "send": {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "toolu_1", "name": "SendMessage",
                                                               "input": {"to": "peer-b", "message": "本文", "summary": "要約"}}]}},
        "result": {"type": "user", "toolUseResult": {"success": True, "msg_id": MID},
                   "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}},
        "peer": {"type": "user", "isMeta": True, "origin": {"kind": "peer", "msg_id": MID, "from": "uds:/tmp/s/1.sock",
                                                              "verifiedPeerPid": 1, "name": "peer-a", "body": "本文"}},
        "queued": {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "x",
                                                        "origin": {"kind": "peer", "msg_id": MID, "from": "uds:/tmp/s/1.sock",
                                                                   "verifiedPeerPid": 1, "name": "peer-a", "body": "本文"}}},
        "child": {"type": "user", "isMeta": True, "origin": {"kind": "peer", "senderTaskId": "a1b2c3", "from": "a1b2c3", "body": "報告"}},
        "coord": {"type": "attachment", "attachment": {"type": "queued_command", "prompt": "指示", "origin": {"kind": "coordinator"}}},
        "enqueue": {"type": "queue-operation", "operation": "enqueue",
                    "content": '<cross-session-message from="uds:/tmp/s/1.sock" from-name="peer-a">\n本文\n</cross-session-message>'},
        "agent_msg": {"type": "queue-operation", "operation": "enqueue", "content": '<agent-message from="a1b2c3">\n報告\n</agent-message>'},
    })


#: every record carries the CLI's ISO timestamp; the receipt is read 0.2 s before the sender's result (measured 12-01..14)
AT = "2026-12-14T03:43:57.068Z"
RECEIPT_AT = "2026-12-14T03:43:56.898Z"


def _stamped(recs: dict) -> dict:
    for kind, r in recs.items():
        r["timestamp"] = RECEIPT_AT if kind in ("peer", "queued") else AT
    return recs


def folder(tmp_path, recs) -> Path:
    projects = tmp_path / "projects"
    (projects / "-work").mkdir(parents=True)
    (projects / "-work" / "s.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs.values()))
    return projects


def shapes(projects):
    ctx = P.Context(run=lambda argv: (0, ""), transcripts=projects)
    return {name: P.PROBES[name](ctx) for name in GREEN}


def test_the_measured_shapes_are_green(tmp_path):
    assert shapes(folder(tmp_path, records())) == GREEN


def test_without_a_folder_the_talk_probes_are_skipped():
    ctx = P.Context(run=lambda argv: (0, ""))
    for name in GREEN:
        assert P.PROBES[name](ctx) == {"skipped": "no transcripts folder (run with --live)"}


def _rename(recs, kind, path, new):
    rec = recs[kind]
    *head, last = path
    for k in head:
        rec = rec[k]
    rec[new] = rec.pop(last)
    return recs


@pytest.mark.parametrize("kind,path,probe", [
    ("send", ["message", "content", 0, "input", "to"], "talk_send_input"),
    ("result", ["toolUseResult", "msg_id"], "talk_msg_id"),
    ("peer", ["origin", "msg_id"], "talk_origin"),
    ("peer", ["origin", "body"], "talk_origin"),
    ("child", ["origin", "senderTaskId"], "talk_origin"),
])
def test_a_renamed_field_changes_its_probe(tmp_path, kind, path, probe):
    recs = _rename(records(), kind, path, "renamed")
    assert shapes(folder(tmp_path, recs))[probe] != GREEN[probe]


def test_an_optional_key_is_whether_any_record_carries_it(tmp_path):
    """verifiedPeerPid: the readers use it when there and do without (talk.py), and its share went all -> some -> all on
    10-21..23 with nothing broken. Gone from one record: the same shape; gone from every record: none, a change."""
    one = records()
    del one["peer"]["origin"]["verifiedPeerPid"]
    assert shapes(folder(tmp_path / "one", one))["talk_origin"] == GREEN["talk_origin"]
    every = records()
    for kind in ("peer", "queued"):
        origin = every[kind]["origin"] if kind == "peer" else every[kind]["attachment"]["origin"]
        del origin["verifiedPeerPid"]
    got = shapes(folder(tmp_path / "every", every))["talk_origin"]
    assert got["peer"]["verifiedPeerPid"] == "none" and W.worse(GREEN["talk_origin"], got)


def test_a_changed_envelope_changes_its_probe(tmp_path):
    recs = records()
    recs["enqueue"]["content"] = '<cross-session-message from="uds:/tmp/s/1.sock" sender="peer-a">本文</cross-session-message>'
    assert shapes(folder(tmp_path, recs))["talk_envelope"] != GREEN["talk_envelope"]


def test_msg_ids_that_stop_matching_change_the_probe(tmp_path):
    recs = records()
    recs["peer"]["origin"]["msg_id"] = recs["queued"]["attachment"]["origin"]["msg_id"] = "ffffffff-1111-4222-8333-444455556666"
    assert shapes(folder(tmp_path, recs))["talk_msg_id"]["both_sides"] is False


def test_the_watcher_hands_the_folder_to_the_probes_only_when_live(tmp_path):
    seen = []
    real = P.talk_send_input

    def spy(ctx):
        seen.append(ctx.transcripts)
        return real(ctx)

    P.PROBES["talk_send_input"] = spy
    try:
        projects = folder(tmp_path, records())
        fake = lambda argv: (0, "2.1.300 (Claude Code)" if argv == ["--version"] else "")  # noqa: E731
        W.run(tmp_path / "repo", tmp_path / "state", live=False, runner=fake, fetch=lambda url: "{}", notify=lambda t: [])
        W.run(tmp_path / "repo", tmp_path / "state2", live=True, runner=fake, fetch=lambda url: "{}", notify=lambda t: [],
              session_maker=lambda cli, work: P.Session(config_dir=work), transcripts=lambda: projects)
    finally:
        P.PROBES["talk_send_input"] = real
    assert seen == [None, projects]


# ---- the window (ticket 2026-10-22-cc-dependency-watch-red: two reds of the window, not of Claude Code) -------------
DENIED = "Permission for this action was denied by the Claude Code auto mode classifier. Reason: [Merge Without Review]"


def _denial(text: str) -> dict:
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_9", "is_error": True,
                                                     "content": text}]}}


def _files(tmp_path, by_age: list[list[dict]]) -> Path:
    """One transcript per list, the first the oldest (an hour apart, all within the window)."""
    import os
    import time
    projects = tmp_path / "projects"
    (projects / "-work").mkdir(parents=True)
    now = time.time()
    for i, recs in enumerate(by_age):
        f = projects / "-work" / f"s{i}.jsonl"
        f.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
        os.utime(f, (now - (len(by_age) - i) * 3600, now - (len(by_age) - i) * 3600))
    return projects


def _ctx(projects):
    return P.Context(run=lambda argv: (0, ""), transcripts=projects)


def test_a_denial_in_a_large_files_head_is_seen(tmp_path, monkeypatch):
    """The day before's denials sat in a 61 MB file's head, past the 16 MB tail read: the shape said unseen. The
    denials are read from every file of the window, whole."""
    monkeypatch.setattr(P, "TALK_FILE_BYTES", 4096)
    filler = [{"type": "user", "message": {"content": "x" * 200}} for _ in range(100)]   # ~30 KB after the denial
    projects = _files(tmp_path, [[_denial(DENIED)] + filler])
    assert P.auto_mode_denial(_ctx(projects)) == {"known": "all", "reason": "all", "no_verdict": "unseen"}


def test_the_artifact_lookup_retry_is_a_known_transient_form(tmp_path):
    """10-31's red: an Artifact call whose owner lookup failed (2.1.312, 10-30) — not a denial, the call may be made
    again, like the no-verdict form."""
    retry = ("This is not a judgement against Artifact. Repeat the identical Artifact call once now; it will be reviewed "
             "afresh. (The server-side auto mode classifier reviewed this call, but Claude Code could not look up whose "
             "artifact this is or who can see it — the lookup got HTTP 404)")
    projects = _files(tmp_path, [[_denial(DENIED), _denial(retry)]])
    assert P.auto_mode_denial(_ctx(projects)) == {"known": "all", "reason": "all", "no_verdict": "unseen"}


#: 12-07, 2.1.336: an Artifact call that people outside the user's organization can open, sent back to be made again
CALL_DID_NOT_RUN = ("The call did not run. People from outside the user's organization, such as invited guests, can open "
                    "this artifact, and Auto mode had not taken that into account. Send the same call again with the same "
                    "slug. If it is refused again, tell the user.")


def test_the_call_did_not_run_form_is_a_known_transient_form(tmp_path):
    """12-08's red (known all -> some): not a denial, the call may be made again. A denial beside it still counts."""
    projects = _files(tmp_path, [[_denial(DENIED), _denial(CALL_DID_NOT_RUN)]])
    assert P.auto_mode_denial(_ctx(projects)) == {"known": "all", "reason": "all", "no_verdict": "unseen"}


def test_the_call_did_not_run_form_is_known_by_its_fixed_parts_only(tmp_path):
    """Only the start and the ask to send the call again: the same start without the ask is a form not known."""
    assert P.is_transient(CALL_DID_NOT_RUN)
    assert P.is_transient(CALL_DID_NOT_RUN.replace("this artifact", "the page").replace("the same slug", "the same name"))
    alone = "The call did not run. Auto mode stopped it for another reason."
    assert not P.is_transient(alone)
    projects = _files(tmp_path, [[_denial(DENIED), _denial(alone)]])
    assert P.auto_mode_denial(_ctx(projects))["known"] == "some"


def test_a_denial_and_the_call_did_not_run_form_are_not_taken_for_each_other(tmp_path):
    """Both ways: a denial that quotes the transient form's words is still a denial (its reason is read, and one
    without "Reason: " makes reason some), and the transient form (no "Reason: ") is not read as a denial."""
    quoting = f"{DENIED[:DENIED.index(' Reason: ')]} The call did not run. Send the same call again."
    assert not P.is_transient(quoting)
    projects = _files(tmp_path, [[_denial(DENIED), _denial(quoting)]])
    assert P.auto_mode_denial(_ctx(projects)) == {"known": "all", "reason": "some", "no_verdict": "unseen"}
    projects = _files(tmp_path / "b", [[_denial(DENIED), _denial(CALL_DID_NOT_RUN)]])
    assert P.auto_mode_denial(_ctx(projects))["reason"] == "all"


def test_a_commands_own_output_quoting_auto_mode_is_not_a_denial(tmp_path):
    quoted = "Exit code 2\nREFUSE: not an additive conflict:\n  POST /api/denial    a card of a call stopped by auto mode"
    projects = _files(tmp_path, [[_denial(DENIED), _denial(quoted)]])
    assert P.auto_mode_denial(_ctx(projects))["known"] == "all"


def test_the_newest_records_are_kept_not_the_oldest(tmp_path, monkeypatch):
    """The window kept the last TALK_KEEP appended, and the newest file is read first: it kept the oldest files'
    records. An old form (no name) in the oldest file decides nothing once newer records fill the keep."""
    monkeypatch.setattr(P, "TALK_KEEP", 2)
    peer = records()["peer"]
    old = json.loads(json.dumps(peer))
    del old["origin"]["name"]
    projects = _files(tmp_path, [[old], [peer, peer]])
    assert P.talk_origin(_ctx(projects))["peer"]["name"] == "all"
    projects2 = _files(tmp_path / "b", [[peer, peer], [old]])                   # the old form is the newest: seen
    assert P.talk_origin(_ctx(projects2))["peer"]["name"] == "some"


def test_the_two_sides_pair_on_every_msg_id_of_the_window(tmp_path, monkeypatch):
    """The newest TALK_KEEP sent and the newest received are mostly other messages (the other side of a send is in
    another session's file): the pairing reads every msg_id the window read."""
    monkeypatch.setattr(P, "TALK_KEEP", 1)
    r = records()
    other = json.loads(json.dumps(r["peer"]))
    other["origin"]["msg_id"] = "ffffffff-1111-4222-8333-444455556666"
    # the matching receipt between two others: neither the oldest kept nor the newest kept is it
    projects = _files(tmp_path, [[other], [r["send"], r["result"]], [r["peer"]], [other]])
    assert P.talk_msg_id(_ctx(projects))["both_sides"] is True


def _queued_shape(tmp_path, attachment):
    """talk_origin's queued_command over the green records and one more."""
    recs = records()
    recs["extra"] = {"type": "attachment", "attachment": {"type": "queued_command", **attachment}}
    return shapes(folder(tmp_path, recs))["talk_origin"]["queued_command"]


IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "aGk="}}
WORDS = {"type": "text", "text": "今これ"}


def test_the_requesters_prompt_with_a_picture_is_a_form_viz_reads(tmp_path):
    """Ticket 2026-11-06-cc-dependency-watch-red: 215 such records in 45 days; the day the newest 40 held one, it read as a change."""
    assert _queued_shape(tmp_path, {"prompt": [IMAGE, WORDS], "origin": {"kind": "human"}}) == "all"


@pytest.mark.parametrize("name, attachment", [
    ("a list on another session's message", {"prompt": [WORDS], "origin": {"kind": "peer", "msg_id": MID, "from": "uds:/tmp/s/1.sock",
                                                                            "name": "peer-a", "body": "本文"}}),
    ("a list on the parent's message: the talk view reads only a string", {"prompt": [WORDS], "origin": {"kind": "coordinator"}}),
    ("a block viz does not read", {"prompt": [IMAGE, {"type": "document"}], "origin": {"kind": "human"}}),
    ("something that is not a block", {"prompt": ["今これ"], "origin": {"kind": "human"}}),
    ("an empty list", {"prompt": [], "origin": {"kind": "human"}}),
    ("no prompt", {"origin": {"kind": "human"}}),
    ("a prompt of another type", {"prompt": {"text": "x"}, "origin": {"kind": "human"}}),
])
def test_any_other_form_is_still_a_change(tmp_path, name, attachment):
    assert _queued_shape(tmp_path, attachment) == "some", name


def test_a_prompt_with_no_origin_is_not_read_whatever_it_holds():
    """The scan keeps only records with an origin; this says so of the test on its own."""
    assert P._queued_prompt_is_read({"prompt": "x"}) is False
    assert P._queued_prompt_is_read({"prompt": "x", "origin": "human"}) is False


# ---- the pairing past the window (ticket 2026-12-17-cc-dependency-watch-red: 61 sent and 61 read in the window, none of
# them the same message — the other sides were in older files; no session had sent one since 12-14) -----------------
OTHER = "ffffffff-1111-4222-8333-444455556666"


def test_a_match_only_past_the_window_is_both_sides(tmp_path, monkeypatch):
    """(a) The window reads the newest file only (the sender's); the receipt is in an older session's file: true."""
    monkeypatch.setattr(P, "TALK_FILES", 1)
    r = records()
    projects = _files(tmp_path, [[r["peer"]], [r["send"], r["result"]]])
    ctx = _ctx(projects)
    got = P.talk_msg_id(ctx)
    assert not (ctx._talk["sent_ids"] & ctx._talk["seen_ids"])      # the window alone has no pair
    assert got["both_sides"] is True


def test_msg_ids_that_really_differ_are_false_and_red(tmp_path):
    """(b) The receipt of the send (read 0.2 s before its result) carries another msg_id: false, a move the watcher
    files."""
    r = records()
    r["peer"]["origin"]["msg_id"] = OTHER
    projects = _files(tmp_path, [[r["peer"]], [r["send"], r["result"]]])
    got = P.talk_msg_id(_ctx(projects))
    assert got["both_sides"] is False
    assert W.worse(GREEN["talk_msg_id"], got)


def test_no_receipt_near_any_send_is_unseen_not_red(tmp_path):
    """(c) Receipts of other messages only, hours from every send (or none at all): no evidence either way — unseen,
    which the watcher does not file (the other keys keep their own rules: no receipt at all is origin_has_msg_id
    false, as before)."""
    r = records()
    far = json.loads(json.dumps(r["peer"]))
    far["origin"]["msg_id"] = OTHER
    far["timestamp"] = "2026-12-14T09:00:00.000Z"
    for name, recs in (("far", [[far], [r["send"], r["result"]]]), ("none", [[r["send"], r["result"]]])):
        got = P.talk_msg_id(_ctx(_files(tmp_path / name, recs)))
        assert got["both_sides"] == "unseen", name
        assert not W.worse(GREEN["talk_msg_id"]["both_sides"], got["both_sides"]), name


# ---- result_has_msg_id reads sends to another session only (ticket 2026-12-20-cc-dependency-watch-red: the newest 40
# SendMessage results were all sends to subagents, which never carry msg_id; 2167 of 2167 sends to another session that
# succeeded did, 12-06..20) ------------------------------------------------------------------------------------------
def _send(n: int, to: str, kind: str | None, result: dict, message: str | None = "本文") -> list[dict]:
    i = {"to": to}
    if message is not None:
        i["message"] = message
    if kind is not None:
        i["recipient_kind"] = kind
    return [{"type": "assistant", "timestamp": AT,
             "message": {"content": [{"type": "tool_use", "id": f"toolu_{n}", "name": "SendMessage", "input": i}]}},
            {"type": "user", "timestamp": AT, "toolUseResult": result,
             "message": {"content": [{"type": "tool_result", "tool_use_id": f"toolu_{n}", "content": "ok"}]}}]


SUBAGENT = "a802da059e99b1c2d"            # the measured shape of a subagent's id: "a" and 16 hex digits
TO_SUBAGENT = {"success": True, "message": "sent", "pin": "x"}


def test_sends_to_subagents_do_not_hide_an_older_send_to_another_session(tmp_path):
    r = records()
    newer = [x for n in range(P.TALK_KEEP + 5) for x in _send(100 + n, SUBAGENT, "agent", TO_SUBAGENT)]
    newer += _send(200, "main", "main", {"success": True, "message": "sent"})
    projects = _files(tmp_path, [[r["peer"]], [r["send"], r["result"]], newer])
    got = P.talk_msg_id(_ctx(projects))
    assert got["result_has_msg_id"] is True
    assert got["both_sides"] is True


def test_only_sends_to_subagents_is_unseen_not_red(tmp_path):
    for name, kind in (("agent", "agent"), ("no kind", None)):
        recs = (_send(1, SUBAGENT, kind, TO_SUBAGENT) + _send(2, "main", None, {"success": True, "message": "sent"})
                + [records()["peer"]])           # messages still read (the ticket: origin_has_msg_id stayed true)
        got = P.talk_msg_id(_ctx(_files(tmp_path / name.replace(" ", "_"), [recs])))
        assert got["result_has_msg_id"] == "unseen", name
        assert got["both_sides"] == "unseen", name
        assert not W.worse(GREEN["talk_msg_id"], got), name


def test_a_send_to_another_session_without_msg_id_is_false_and_red(tmp_path):
    for name, to, kind in (("session", "uds:/tmp/s/1.sock", "session"), ("name", "peer-b", "name"),
                           ("no kind", "peer-b", None)):
        recs = _send(1, to, kind, {"success": True, "message": "sent"})
        got = P.talk_msg_id(_ctx(_files(tmp_path / name.replace(" ", "_"), [recs])))
        assert got["result_has_msg_id"] is False, name
        assert W.worse(GREEN["talk_msg_id"], got), name


def test_failed_sends_notices_alone_and_doubtful_ids_are_not_judged(tmp_path):
    recs = (_send(1, "peer-b", "name", {"success": False, "message": "No agent named 'peer-b' is reachable."})
            + _send(2, "uds:/tmp/s/1.sock", "session", {"success": True, "message": "Subscribed"}, message=None)
            + _send(3, "5ee6cfe7", None, {"success": True, "message": "sent"}))       # all hex: not taken for a session
    got = P.talk_msg_id(_ctx(_files(tmp_path, [recs])))
    assert got["result_has_msg_id"] == "unseen"
