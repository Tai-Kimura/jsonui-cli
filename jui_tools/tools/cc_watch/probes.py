"""One probe per ledger entry: the current shape of what we rely on, as a small JSON value.

A probe never judges; the watcher compares its shape with the one saved last time, and any difference (or a probe
that raised) is red. Two kinds:

* help probes read the CLI's own help text (``claude --help``, ``claude plugin --help``, ``claude mcp --help``):
  read-only, no session, no quota;
* session probes read what one short throwaway session left behind (Session, from watch.live_session): its transcript,
  the hook inputs and environment its own hooks recorded, the statusLine input, and whether SIGTERM ended it with a
  SessionEnd. Without a session (the watcher run without --live, and every test) they report ``{"skipped": ...}``,
  which is a shape like any other: a probe that stops being run is a change too.

Each shape lists only what our code reads (the keys, flags, events and sub-commands named here), so a release that
adds things we do not use stays green, and one that renames or drops something we use turns red.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

#: Options of the main command our code passes or tells the user to pass (sources/launch.py, viz_cmd.py, the page).
CLI_FLAGS = ["-n", "--name", "-p", "--print", "-r", "--resume", "--settings", "--setting-sources", "--plugin-dir",
             "--mcp-config", "--session-id", "--channels", "--dangerously-load-development-channels",
             "--output-format", "--verbose", "--permission-mode", "--tools", "--allowedTools", "--disallowedTools",
             "--model"]   # from --output-format on: the Slack intake's connector (viz/slack/fetch.py)
PLUGIN_SUBCOMMANDS = ["marketplace", "install", "update", "list", "enable", "disable"]
MCP_SUBCOMMANDS = ["add", "get", "list", "remove"]
#: Transcript record fields read by viz (sources/transcripts.py, sources/history.py, ingest usage).
TRANSCRIPT_KEYS = {"*": ["type", "timestamp", "message", "sessionId", "cwd", "uuid"],
                   "assistant": ["message.id", "message.content", "message.usage", "message.model"],
                   "user": ["message.content", "isMeta"]}
CONTENT_BLOCKS = ["text", "tool_use", "tool_result", "thinking", "image"]
#: Hook payload fields read by forward.py / ingest.py / the session-recovery and agents hooks.
HOOK_KEYS = {"*": ["session_id", "transcript_path", "cwd", "hook_event_name", "permission_mode"],
             "SessionStart": ["source"], "SessionEnd": ["reason"], "UserPromptSubmit": ["prompt"],
             "PreToolUse": ["tool_name", "tool_input", "tool_use_id"],
             "PostToolUse": ["tool_name", "tool_input", "tool_response", "tool_use_id"], "Stop": []}
#: CLAUDECODE: set by the CLI for what it starts; vitest picks its agent reporter on it (test_tools branch_tests.py).
ENV_NAMES = ["CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE"]
STATUSLINE_KEYS = ["session_id", "transcript_path", "cwd", "model", "workspace", "version"]
CONFIG_PATHS = ["settings.json", "projects", "sessions", "plugins"]
#: Tool names viz keys on (robots.py, questions.py, permissions.py, config.py, the page): present in the session's tools.
TOOL_NAMES = ["AskUserQuestion", "Bash", "Edit", "Write", "Read", "NotebookEdit", "Agent", "SendMessage", "TodoWrite",
              "WebFetch", "WebSearch", "Glob", "Grep"]


@dataclass
class Session:
    """What one throwaway session left: its config folder, its hook inputs and env, its statusLine input, its end."""
    config_dir: Path
    hook_inputs: list[dict] = field(default_factory=list)
    hook_env: dict[str, str] = field(default_factory=dict)
    statusline: dict | None = None
    #: one {"exit": <code or None>, "session_end": <bool>} per SIGTERM run (watch.SIGTERM_RUNS of them; none when the
    #: first run failed or leaked)
    sigterm_runs: list[dict] = field(default_factory=list)
    result: dict | None = None          # the -p run's outcome: ok, result text, terminal_reason, cost, usage
    init: dict | None = None            # the stream's system/init record: tools, mcp_servers, …


@dataclass
class Context:
    run: Callable[[list[str]], tuple[int, str]]      # argv -> (exit code, stdout + stderr); the watcher's is a subprocess
    session: Session | None = None
    #: The machine's own transcripts folder (the config folder's projects/), read only by the talk probes: SendMessage
    #: needs two live sessions, which a throwaway -p session cannot be, while this machine's sessions send hundreds a
    #: day with the installed CLI (measured 10-20: 688 in 24 h). None (every test, and the watcher without --live):
    #: the talk probes report skipped.
    transcripts: Path | None = None
    _talk: dict | None = None
    _receipts: list | None = None


def _help_options(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w-])(--?[a-zA-Z][\w-]*)", text))


def _subcommands(text: str) -> set[str]:
    lines = text.split("Commands:", 1)[1].splitlines() if "Commands:" in text else []
    return {m.group(1) for ln in lines if (m := re.match(r"\s{2,}([a-z][\w-]*)", ln))}


def cli_flags(ctx: Context):
    rc, text = ctx.run(["--help"])
    found = _help_options(text)
    return {"exit": rc, "flags": {f: f in found for f in CLI_FLAGS}}


def plugin_cli(ctx: Context):
    rc, text = ctx.run(["plugin", "--help"])
    found = _subcommands(text)
    return {"exit": rc, "subcommands": {c: c in found for c in PLUGIN_SUBCOMMANDS}}


def mcp_cli(ctx: Context):
    rc, text = ctx.run(["mcp", "--help"])
    found = _subcommands(text)
    return {"exit": rc, "subcommands": {c: c in found for c in MCP_SUBCOMMANDS}}


def channels_flags(ctx: Context):
    rc, text = ctx.run(["--help"])
    found = _help_options(text)
    return {"exit": rc, "flags": {f: f in found for f in ("--channels", "--dangerously-load-development-channels")}}


def _skipped(ctx: Context):
    return None if ctx.session is not None else {"skipped": "no session (run with --live)"}


def _has(record: dict, dotted: str) -> bool:
    cur = record
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def transcript_shape(ctx: Context):
    if (s := _skipped(ctx)) is not None:
        return s
    files = sorted((ctx.session.config_dir / "projects").glob("*/*.jsonl"))
    records = [json.loads(ln) for f in files for ln in f.read_text().splitlines() if ln.strip()]
    shape = {"files": len(files) > 0, "keys": {}}
    for kind, keys in TRANSCRIPT_KEYS.items():
        chosen = [r for r in records if kind == "*" or r.get("type") == kind]
        shape["keys"][kind] = {k: bool(chosen) and all(_has(r, k) for r in chosen) for k in keys} if kind != "*" else \
            {k: any(_has(r, k) for r in chosen) for k in keys}
    blocks = {b.get("type") for r in records for b in ((r.get("message") or {}).get("content") or [])
              if isinstance((r.get("message") or {}).get("content"), list) and isinstance(b, dict)}
    shape["blocks_seen"] = sorted(b for b in CONTENT_BLOCKS if b in blocks)
    return shape


def hook_input_shape(ctx: Context):
    if (s := _skipped(ctx)) is not None:
        return s
    by_event: dict[str, dict] = {}
    for payload in ctx.session.hook_inputs:
        by_event.setdefault(payload.get("hook_event_name", "?"), payload)
    shape = {}
    for event, keys in HOOK_KEYS.items():
        if event == "*":
            shape["*"] = {k: all(k in p for p in ctx.session.hook_inputs) and bool(ctx.session.hook_inputs) for k in keys}
        else:
            p = by_event.get(event)
            shape[event] = None if p is None else {k: k in p for k in keys}
    return shape


def env_vars(ctx: Context):
    if (s := _skipped(ctx)) is not None:
        return s
    return {name: name in ctx.session.hook_env for name in ENV_NAMES}


def statusline_input(ctx: Context):
    if (s := _skipped(ctx)) is not None:
        return s
    data = ctx.session.statusline
    return None if data is None else {k: k in data for k in STATUSLINE_KEYS}


#: Probes that take several samples: only a move to "none" (or false, or a key gone) is worse, all <-> some is not.
#: sigterm_session_end: one SIGTERM right after SessionStart missed its SessionEnd 3 times in 14 with 2.1.311 and
#: 3 in 20 with 2.1.314 (measured 10-31, isolated, not logged in), and one such miss filed a ticket (2026-10-31).
SAMPLED = frozenset({"sigterm_session_end"})


def sigterm_session_end(ctx: Context):
    """Over the SIGTERM runs: whether they ended, and whether their SessionEnd ran — all / some / none."""
    if (s := _skipped(ctx)) is not None:
        return s
    runs = ctx.session.sigterm_runs
    return {"exited": _all_any(runs, lambda r: r["exit"] is not None),
            "session_end": _all_any(runs, lambda r: bool(r["session_end"]))}


def config_paths(ctx: Context):
    if (s := _skipped(ctx)) is not None:
        return s
    return {p: (ctx.session.config_dir / p).exists() for p in CONFIG_PATHS}


def agents_cli(ctx: Context):
    """`claude agents --json` (sources/agents_cli.py): the sub-command and its --json option."""
    rc, text = ctx.run(["agents", "--help"])
    return {"exit": rc, "json": "--json" in _help_options(text)}


def bg_stop(ctx: Context):
    """`claude stop <id>` (viz/clockout.py, a background session's 退勤) and the --bg flag that starts such a session."""
    rc, text = ctx.run(["stop", "--help"])
    rc2, text2 = ctx.run(["--help"])
    return {"exit": rc, "takes_id": "stop <id>" in text, "bg_flag": rc2 == 0 and "--bg" in _help_options(text2)}


def tool_names(ctx: Context):
    """The tools the session offers (the stream's init record), by the names viz keys on; and that MCP tools are still
    named mcp__<server>__<tool> (only when the session has an MCP server: otherwise None)."""
    if (s := _skipped(ctx)) is not None:
        return s
    tools = (ctx.session.init or {}).get("tools")
    if not isinstance(tools, list):
        return {"tools": None}
    mcp = [t for t in tools if isinstance(t, str) and t.startswith("mcp__")]
    return {"tools": {t: t in tools for t in TOOL_NAMES},
            "mcp_prefix": (all(t.count("__") >= 2 for t in mcp) if mcp else None)}


# ------------------------------------------------------------------ the talk view (viz/talk.py, sources/talk_records.py)
#: How far back and how much the talk probes read: records of the last TALK_DAYS days. The senders' side (SendMessage,
#: its result, the envelope, the Skill calls, the receivers' origins) from the newest files' tails, the newest TALK_KEEP
#: of each kind. The auto mode denials from every file of those days, whole: a few a day at most, and a window cut by
#: bytes saw none of them on a day the newest files were large (ticket 2026-10-22-cc-dependency-watch-red: the day
#: before's sat in a 61 MB file's head, past its 16 MB tail), which read as the wording gone. The origins stay in the
#: window: over a whole week they are thousands, and rare old forms (10-17's inbound_origin without msg_id) would
#: decide the shape for a week.
TALK_DAYS = 7
TALK_FILES = 80
TALK_BYTES = 256 * 1_048_576
TALK_FILE_BYTES = 16 * 1_048_576
TALK_KEEP = 40
#: The pairing (talk_msg_id's both_sides): each msg_id sent in the window is looked for among the receiver records of
#: the last PAIR_DAYS days, every file whole (12-17: 2300 files, 9.3 GB, 9 s with this needle). A receipt within PAIR_S
#: seconds of a send is a candidate for its other side (measured 12-01..14: 2816 of 2816 pairs, the receipt 0.2 s
#: before the sender's result): candidates with no msg_id in common are false (the key changed, red); no candidate at
#: all is "unseen" (no evidence: 12-14..17 no session sent one, and the window read only the senders' files).
PAIR_DAYS = 14
PAIR_S = 120
#: the kinds read from every file of the window (_week_needle picks their lines). The coordinator's records (the
#: parent's send to a subagent) are only in subagents' files, which sort after the large main transcripts: the byte
#: budget ran out before them and read as "unseen" (ticket 2026-11-09-cc-dependency-watch-red: 41 records on 11-08,
#: rank 28 and later of the window).
WEEK_KINDS = ("denied", "coordinator")
SEND_INPUT_KEYS = ["to", "message", "summary"]
PEER_ORIGIN_KEYS = ["kind", "msg_id", "from", "verifiedPeerPid", "name", "body"]
#: A message that came through Remote Control's bridge (from "bridge:session_…") carries no msg_id and no
#: verifiedPeerPid (measured 11-08: 35 of 35); talk.py matches it by the body and the bridge's session. Its own shape,
#: so its missing msg_id does not read as the uds form's msg_id going "some" (the ticket above).
BRIDGE_PREFIX = "bridge:"
BRIDGE_ORIGIN_KEYS = ["kind", "from", "name", "body"]
#: Keys the readers use when there and do without (talk.py: the sender by pid, else by from / name): whether any record
#: carries one, not whether all do — its share went all -> some -> all on 10-21..23 with nothing broken.
OPTIONAL_PEER_ORIGIN_KEYS = {"verifiedPeerPid"}
CHILD_ORIGIN_KEYS = ["kind", "senderTaskId", "from", "body"]
_ENVELOPE = re.compile(r'^<cross-session-message\b[^>]*\bfrom-name="[^"]*"[^>]*>\n')


def _kinds() -> dict:
    return {"sends": [], "results": [], "peer_results": [], "result_at": [], "peer": [], "queued": [], "child": [], "coordinator": [],
            "enqueue": [], "agent_msg": [], "denied": [], "skills": [], "skill_results": []}


#: SendMessage's recipient_kind for another session (measured 12-06..20: session 1163, name 1015; agent 475 and main
#: 108 are the session's own subagents and its parent, whose results never carry a msg_id).
PEER_RECIPIENT_KINDS = ("session", "name")
#: A subagent's id, as SendMessage's ``to`` names it when recipient_kind is absent (measured 12-06..20: agent 475 of
#: 475 "a" and 16 hex digits). Any other all-hex ``to`` (one 8-digit session id as name) is not taken for another
#: session either: a doubtful send goes to the unseen side, never to the result_has_msg_id judgement.
AGENT_ID_TO = re.compile(r"a[0-9a-f]{16}")
_HEX_TO = re.compile(r"[0-9a-f]+")


def _to_another_session(i: dict) -> bool:
    """A SendMessage that delivers a message to another session: the one whose result carries msg_id (12-06..20: 2167
    of 2167 such sends that succeeded). Not a send to a subagent or the parent, not a notify_when_idle alone (no
    message, no msg_id), and without recipient_kind (an older CLI) only a ``to`` that is plainly not a subagent."""
    if not isinstance(i.get("message"), str):
        return False
    kind = i.get("recipient_kind")
    if kind is not None:
        return kind in PEER_RECIPIENT_KINDS
    to = i.get("to")
    return (isinstance(to, str) and bool(to) and to != "main" and not AGENT_ID_TO.fullmatch(to)
            and not _HEX_TO.fullmatch(to))


def _take(r: dict, got: dict, sends: set, skills: set) -> None:
    """One record, put under its kinds."""
    t = r.get("type")
    if t == "assistant":
        for b in (r.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "SendMessage":
                sends.add(b.get("id"))
                if isinstance(b.get("input"), dict) and _to_another_session(b["input"]):
                    sends.add(("peer", b.get("id")))
                got["sends"].append(b.get("input") if isinstance(b.get("input"), dict) else {})
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill":
                skills.add(b.get("id"))
                got["skills"].append(b.get("input") if isinstance(b.get("input"), dict) else {})
    elif t == "user":
        content = (r.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in sends:
                got["results"].append(r.get("toolUseResult"))
                tur = r.get("toolUseResult")
                if ("peer", b.get("tool_use_id")) in sends and isinstance(tur, dict) and tur.get("success") is True:
                    got["peer_results"].append(tur)
                mid = (r.get("toolUseResult") or {}).get("msg_id") if isinstance(r.get("toolUseResult"), dict) else None
                if isinstance(mid, str):
                    got["result_at"].append((mid, _epoch(r.get("timestamp"))))
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in skills:
                got["skill_results"].append(r.get("toolUseResult"))
            if isinstance(b, dict) and b.get("type") == "tool_result":   # an auto mode denial (viz/denials.py)
                text = b.get("content")
                if isinstance(text, list):
                    text = "".join(x.get("text", "") for x in text if isinstance(x, dict))
                # a result that starts by naming the classifier (not a file or an output quoting it: a command's
                # own error output starts "Exit code N", and one quoted "auto mode" near its start)
                if (b.get("is_error") is True and isinstance(text, str) and "auto mode" in text[:150].lower()
                        and not text.startswith("Exit code ")):
                    got["denied"].append(text[:300])
        o = r.get("origin")
        if isinstance(o, dict) and o.get("kind") == "peer" and not o.get("handback"):
            got["child" if o.get("senderTaskId") else "peer"].append(o)
        elif isinstance(o, dict) and o.get("kind") == "coordinator":
            got["coordinator"].append(o)
    elif t == "attachment":
        a = r.get("attachment") or {}
        if a.get("type") == "queued_command" and isinstance(a.get("origin"), dict):
            got["queued"].append(a)
    elif t == "queue-operation" and r.get("operation") == "enqueue" and isinstance(r.get("content"), str):
        c = r["content"]
        if c.startswith("<cross-session-message"):
            got["enqueue"].append(c)
        elif c.startswith("<agent-message"):
            got["agent_msg"].append(c)


def _epoch(ts) -> float | None:
    """A record's ISO timestamp ("2026-12-14T03:43:57.068Z") as epoch seconds; None when absent or not a time."""
    if not isinstance(ts, str):
        return None
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _receipt_needle(line: bytes) -> bool:
    return b'"msg_id"' in line and b'"origin"' in line


def _receipts_scan(ctx: Context) -> list:
    """Every receiver record of the last PAIR_DAYS days, whole files: (origin.msg_id, epoch of the record) of a peer
    message read (an isMeta user record's origin or a queued_command attachment's; not a subagent's; the bridge's
    carry no msg_id).
    The other side of a send is another session's file, often past the talk window's newest files: the pairing looks
    for each sent msg_id here (ticket 2026-12-17-cc-dependency-watch-red)."""
    if ctx._receipts is not None:
        return ctx._receipts
    import os
    import time
    root, since = Path(ctx.transcripts), time.time() - PAIR_DAYS * 86_400
    got: list = []
    for pattern in ("*/*.jsonl", "*/*/subagents/**/agent-*.jsonl"):
        for f in root.glob(pattern):
            try:
                if f.is_symlink() or f.lstat().st_mtime < since:
                    continue
                fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as fh:
                    for line in fh:
                        if not _receipt_needle(line):
                            continue
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        o = r.get("origin") if r.get("type") == "user" else None
                        if r.get("type") == "attachment" and (r.get("attachment") or {}).get("type") == "queued_command":
                            o = r["attachment"].get("origin")
                        if (isinstance(o, dict) and o.get("kind") == "peer" and not o.get("senderTaskId")
                                and isinstance(o.get("msg_id"), str)):
                            got.append((o["msg_id"], _epoch(r.get("timestamp"))))
            except OSError:
                continue
    ctx._receipts = got
    return got


def _week_needle(line: bytes) -> bool:
    return (b"uto mode" in line and b'"is_error"' in line) or (b'"coordinator"' in line and b'"origin"' in line)


def _talk_scan(ctx: Context) -> dict | None:
    """This machine's transcripts' talk records, by kind (read once per run, only lines with a needle parsed; the
    bodies are looked at only to compare the two sides, never kept in a shape). Each kind's list is oldest first."""
    if ctx.transcripts is None:
        return None
    if ctx._talk is not None:
        return ctx._talk
    import os
    import time
    root, since = Path(ctx.transcripts), time.time() - TALK_DAYS * 86_400
    files = []
    for pattern in ("*/*.jsonl", "*/*/subagents/**/agent-*.jsonl"):
        for f in root.glob(pattern):
            try:
                st = f.lstat()
            except OSError:
                continue
            if not f.is_symlink() and st.st_mtime >= since:
                files.append((st.st_mtime, f))
    files.sort(reverse=True)
    batches = []          # one per file, newest file first
    sends: set = set()
    skills: set = set()   # the Skill calls' ids (viz/ingest.py: a skill in use, the spirit)
    read = 0
    for _m, f in files[:TALK_FILES]:
        if read >= TALK_BYTES:
            break
        try:
            fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as fh:          # the newest records: the file's tail
                size = os.fstat(fh.fileno()).st_size
                want = min(size, TALK_FILE_BYTES, TALK_BYTES - read)
                fh.seek(size - want)
                data = fh.read(want)
        except OSError:
            continue
        read += len(data)
        lines = data.split(b"\n")
        if len(data) < size:
            lines = lines[1:]                           # the first line is cut
        got = _kinds()
        for line in lines:
            if not (b'"SendMessage"' in line or b'"origin"' in line or b'"enqueue"' in line
                    or ((sends or skills) and b'"tool_result"' in line) or b"uto mode" in line or b'"Skill"' in line):
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            _take(r, got, sends, skills)
        batches.append(got)
    # the newest TALK_KEEP of each kind: the newest files' records (it kept the oldest files' before: the ticket)
    every = {k: [x for got in reversed(batches) for x in got[k]] for k in _kinds()}
    talk = {k: v[-TALK_KEEP:] for k, v in every.items()}
    # the pairing reads every msg_id of the window: the newest 40 sent and the newest 40 received are mostly not the
    # same messages (the other side of a send is another session's file)
    talk["sent_ids"] = {r["msg_id"] for r in every["results"] if isinstance(r, dict) and isinstance(r.get("msg_id"), str)}
    talk["sent_at"] = dict(every["result_at"])
    talk["seen_ids"] = {o.get("msg_id") for o in every["peer"] + [a["origin"] for a in every["queued"]
                                                                  if a["origin"].get("kind") == "peer"]
                        if isinstance(o.get("msg_id"), str)}
    week = _kinds()
    for _m, f in reversed(files):                      # every file of the window, whole, oldest first
        try:
            fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as fh:
                for line in fh:
                    if not _week_needle(line):
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    _take(r, week, set(), set())
        except OSError:
            continue
    week["coordinator"] += [a["origin"] for a in week["queued"] if a["origin"].get("kind") == "coordinator"]
    talk.update({k: week[k][-TALK_KEEP:] if k == "coordinator" else week[k] for k in WEEK_KINDS})
    ctx._talk = talk
    return ctx._talk


def _talk_skipped(ctx: Context):
    return {"skipped": "no transcripts folder (run with --live)"} if _talk_scan(ctx) is None else None


def _all_any(items: list, test) -> str:
    """'all' / 'some' / 'none' / 'unseen' (no record of the kind in the window): a shape, not a judgement."""
    if not items:
        return "unseen"
    n = sum(1 for i in items if test(i))
    return "all" if n == len(items) else "some" if n else "none"


def _seen_any(items: list, key: str) -> str:
    """'seen' (a record carries the key) / 'none' (records, none carries it) / 'unseen' (no record)."""
    if not items:
        return "unseen"
    return "seen" if any(key in i for i in items) else "none"


def talk_send_input(ctx: Context):
    """SendMessage's tool input as talk_records reads it: to, message (the body), summary."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    sends = [i for i in ctx._talk["sends"] if "message" in i]
    shape = {k: _all_any(sends, lambda i, k=k: k in i) for k in SEND_INPUT_KEYS if k != "summary"}
    # summary is optional (measured 10-19: 156 sends without one): only whether it is still written at all
    shape["summary"] = "unseen" if not sends else "seen" if any("summary" in i for i in sends) else "none"
    return shape


def talk_msg_id(ctx: Context):
    """The match key: toolUseResult.msg_id on the sender's result and origin.msg_id on the receiver's record, the same
    value (one msg_id seen on both sides in the window: every msg_id the window read, not only the newest kept).
    result_has_msg_id reads the newest TALK_KEEP sends that delivered a message to another session and succeeded:
    true when one carries msg_id, false when they carry none (the key gone: red), "unseen" when the window has none.
    It read every SendMessage's result before, and when the newest 40 were all sends to subagents (which never carry
    one) it read false with nothing changed (ticket 2026-12-20-cc-dependency-watch-red)."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    peer_results = ctx._talk["peer_results"]
    sent = {r["msg_id"] for r in peer_results if isinstance(r.get("msg_id"), str)}
    origins = ctx._talk["peer"] + [a["origin"] for a in ctx._talk["queued"] if a["origin"].get("kind") == "peer"]
    seen = {o.get("msg_id") for o in origins if isinstance(o.get("msg_id"), str)}
    return {"result_has_msg_id": bool(sent) if peer_results else "unseen", "origin_has_msg_id": bool(seen),
            "uuid_like": _all_any(sorted(sent | seen), lambda v: re.fullmatch(r"[0-9a-f-]{36}", v) is not None),
            "both_sides": _both_sides(ctx) if sent else "unseen"}


def _both_sides(ctx: Context):
    """True: a msg_id sent in the window is on a receiver record of the last PAIR_DAYS days. False: receipts within
    PAIR_S of a send, none with its msg_id. "unseen": no receipt near any send (no evidence either way)."""
    sent_at = ctx._talk["sent_at"]
    receipts = _receipts_scan(ctx)
    if set(sent_at) & ({m for m, _ in receipts} | ctx._talk["seen_ids"]):
        return True
    sends = sorted(t for t in sent_at.values() if t is not None)
    import bisect
    for _m, t in receipts:
        if t is None:
            continue
        i = bisect.bisect_left(sends, t - PAIR_S)
        if i < len(sends) and sends[i] <= t + PAIR_S:
            return False
    return "unseen"


#: The blocks a queued prompt holds when it is not a string, and viz reads (history.py: the words and the pictures).
QUEUED_PROMPT_BLOCKS = ("text", "image")


def _queued_prompt_is_read(a: dict) -> bool:
    """A queued_command viz reads: its origin, and its prompt as a string; or the requester's prompt with a picture,
    which is a list of blocks (measured 11-06: 215 in 45 days, since 2.1.286, every one human, image then text; no peer,
    channel or coordinator). The talk view takes a coordinator's body only from a string, so a list on another kind, or
    a block viz does not read, is still a change."""
    if not isinstance(a.get("origin"), dict):
        return False
    prompt = a.get("prompt")
    if isinstance(prompt, str):
        return True
    return (isinstance(prompt, list) and bool(prompt) and a["origin"].get("kind") == "human"
            and all(isinstance(b, dict) and b.get("type") in QUEUED_PROMPT_BLOCKS for b in prompt))


def talk_origin(ctx: Context):
    """The receiver's record of a message read: origin {kind peer: msg_id, from, verifiedPeerPid, name, body} on an
    isMeta user record or a queued_command attachment; a subagent's send to main (senderTaskId); the parent's send to
    a subagent (kind coordinator, the queued prompt the body)."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    peer = ctx._talk["peer"] + [a["origin"] for a in ctx._talk["queued"] if a["origin"].get("kind") == "peer" and not a["origin"].get("senderTaskId")]
    peer = [o for o in peer if "members" not in o]
    bridge = [o for o in peer if str(o.get("from", "")).startswith(BRIDGE_PREFIX)]
    peer = [o for o in peer if not str(o.get("from", "")).startswith(BRIDGE_PREFIX)]
    queued = ctx._talk["queued"]
    return {"peer": {k: (_seen_any(peer, k) if k in OPTIONAL_PEER_ORIGIN_KEYS else _all_any(peer, lambda o, k=k: k in o))
                     for k in PEER_ORIGIN_KEYS},
            "bridge": {k: _all_any(bridge, lambda o, k=k: k in o) for k in BRIDGE_ORIGIN_KEYS},
            "child": {k: _all_any(ctx._talk["child"], lambda o, k=k: k in o) for k in CHILD_ORIGIN_KEYS},
            "coordinator": "seen" if ctx._talk["coordinator"] or any(a["origin"].get("kind") == "coordinator" for a in queued) else "unseen",
            "queued_command": _all_any(queued, _queued_prompt_is_read)}


def talk_envelope(ctx: Context):
    """The enqueue of a message: <cross-session-message … from-name="…">, the body between two newlines (the arrival
    is matched by it); a subagent's to main: <agent-message …>."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    env = ctx._talk["enqueue"]
    return {"cross_session": _all_any(env, lambda c: _ENVELOPE.match(c) is not None),
            "closed": _all_any(env, lambda c: c.rstrip().endswith("\n</cross-session-message>")),
            "agent_message": "seen" if ctx._talk["agent_msg"] else "unseen"}


def session_ran(ctx: Context):
    """Whether the throwaway session ran at all (a lost login turns every session probe into an empty shape)."""
    if (s := _skipped(ctx)) is not None:
        return s
    r = ctx.session.result or {}
    if r.get("leaks"):     # the session reached the user's real state: red, whatever else it did
        return {"ok": False, "leaks": r["leaks"]}
    return {"ok": bool(r.get("ok"))} if r.get("ok") else {"ok": False, "result": r.get("result"),
                                                         "terminal_reason": r.get("terminal_reason")}


def _price_table() -> dict:
    """The table viz prices responses with: the shipped one and the user's (<viz home>/prices.json) together."""
    import sys
    tools_root = str(Path(__file__).resolve().parents[2])        # jui_tools
    if tools_root not in sys.path:
        sys.path.insert(0, tools_root)
    from jui_cli.viz import prices
    book = prices.PriceBook()
    book.read_now()
    return book.table


def price_table_models(ctx: Context, table: dict | None = None):
    """The models the session's responses name (message.model, its own and its subagents' transcripts) that the price
    table of the bill over a robot (jui_cli/viz/prices.py) has no row for: a new model is red until it is priced."""
    if (s := _skipped(ctx)) is not None:
        return s
    table = _price_table() if table is None else table
    models: set[str] = set()
    for f in sorted((ctx.session.config_dir / "projects").rglob("*.jsonl")):
        for ln in f.read_text(errors="replace").splitlines():
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            msg = rec.get("message") if isinstance(rec, dict) and rec.get("type") == "assistant" else None
            model = msg.get("model") if isinstance(msg, dict) else None
            if isinstance(model, str) and model and not model.startswith("<"):    # <synthetic>: no API call
                models.add(model)
    return {"responses": bool(models), "unpriced": sorted(m for m in models if m not in table)}


NO_VERDICT = "The server-side auto mode classifier gave no verdict"
#: The transient forms that name the classifier and are not a denial (the call may be made again): NO_VERDICT, and
#: the one of an Artifact call whose owner lookup failed, seen 10-30 with 2.1.312 ("This is not a judgement against
#: Artifact. Repeat the identical Artifact call once now; it will be reviewed afresh. (The server-side auto mode
#: classifier reviewed this call, but Claude Code could not look up whose artifact this is …)").
TRANSIENT = (NO_VERDICT, "This is not a judgement against ")
#: Another transient form, seen 12-07 with 2.1.336 (an Artifact call that people outside the user's organization can
#: open, not yet weighed by auto mode): "The call did not run. People from outside the user's organization, such as
#: invited guests, can open this artifact, and Auto mode had not taken that into account. Send the same call again
#: with the same slug. If it is refused again, tell the user …". Known by its fixed parts only, the start and the ask
#: to send the call again (both within the 300 characters kept), never the artifact or the organization it names.
CALL_DID_NOT_RUN = ("The call did not run. ", "Send the same call again")


def is_transient(text: str) -> bool:
    """One of the transient forms (not a denial; the call may be made again)."""
    return text.startswith(TRANSIENT) or (text.startswith(CALL_DID_NOT_RUN[0]) and CALL_DID_NOT_RUN[1] in text)


def auto_mode_denial(ctx: Context):
    """The is_error tool_results that start by naming the auto mode classifier, as viz/denials.py reads them: a denial
    starts with DENIED_PREFIX and then "Reason: "; the transient forms (is_transient, not a denial) are the only other
    forms known. A record of another form makes "known" some / none: the wording changed. What it cannot see: a
    wording without "auto mode" in its first 150 characters (then no card either, and nothing here turns red)."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    from_viz = Path(__file__).resolve().parents[2] / "jui_cli" / "viz" / "denials.py"
    prefix = re.search(r'DENIED_PREFIX = "([^"]+)"', from_viz.read_text(encoding="utf-8")).group(1)
    got = ctx._talk["denied"]
    denied = [t for t in got if t.startswith(prefix)]
    return {"known": _all_any(got, lambda t: t.startswith(prefix) or is_transient(t)),
            "reason": _all_any(denied, lambda t: t[len(prefix):].lstrip().startswith("Reason: ")),
            "no_verdict": "seen" if any(t.startswith(NO_VERDICT) for t in got) else "unseen"}


def skill_tool_shape(ctx: Context):
    """The Skill tool as viz/ingest.py reads it (a skill in use: the spirit): its input names the skill in "skill" (a
    string), and its result is the inline form {success, commandName} or the forked one {status: "forked", agentId}.
    What it cannot see: the hook's own payload (viz reads PreToolUse's tool_input, assumed to be the call's input)."""
    if (s := _talk_skipped(ctx)) is not None:
        return s
    got = ctx._talk
    inline = lambda r: isinstance(r, dict) and "commandName" in r                          # noqa: E731
    forked = lambda r: isinstance(r, dict) and r.get("status") == "forked" and "agentId" in r  # noqa: E731
    return {"input_skill": _all_any(got["skills"], lambda i: isinstance(i.get("skill"), str) and bool(i["skill"])),
            "result_known": _all_any(got["skill_results"], lambda r: inline(r) or forked(r)),
            "forked": "seen" if any(forked(r) for r in got["skill_results"]) else "unseen"}


PROBES: dict[str, Callable[[Context], object]] = {
    "cli_flags": cli_flags, "plugin_cli": plugin_cli, "mcp_cli": mcp_cli, "channels_flags": channels_flags,
    "transcript_shape": transcript_shape, "hook_input_shape": hook_input_shape, "env_vars": env_vars,
    "statusline_input": statusline_input, "sigterm_session_end": sigterm_session_end, "config_paths": config_paths,
    "session_ran": session_ran, "agents_cli": agents_cli, "bg_stop": bg_stop, "tool_names": tool_names,
    "price_table_models": price_table_models,
    "talk_send_input": talk_send_input, "talk_msg_id": talk_msg_id, "talk_origin": talk_origin,
    "talk_envelope": talk_envelope, "auto_mode_denial": auto_mode_denial, "skill_tool_shape": skill_tool_shape,
}
