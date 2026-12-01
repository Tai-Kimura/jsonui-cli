"""The intake: the watcher over inbox/, the schedule, and the status the viz shows (design §1, §7).

process_inbox  each inbox/ file, oldest first: filter adapter -> router adapter -> projects/<id>/ | _unsorted/ |
               deleted (chitchat: nothing written, nothing logged). The inbox file is deleted only after the result
               is written. A filter failure keeps the file in inbox/ and routes nothing; it is tried again when the
               filter config (or the adapter file) changes, or on a fetch asked by hand. A router failure keeps the
               file too and is tried again after RETRY_SEC (or on a fetch asked by hand).
next_run       the schedule: slots every schedule.everyHours hours anchored on schedule.at (local time); a slot
               missed while the server was down runs at once. everyHours 0 = by hand only.
retry          a scheduled fetch that failed (an error from Slack or the connector, or the run raised) is tried again
               RETRY_AFTER_SEC[n] after the n+1-th failure in a row (1, 2, 4, 8, 16 minutes), then at the slots;
               an answer without an error ends it. lastRun stays the last run, as before; the steps are the status's
               ``retry`` ({failures, nextTryAt}). A fetch by hand is as it was (a success ends the steps too). Until
               jsonui-cli 2.5.33 a failed slot waited for the next slot (hours), and a run that raised was tried again
               on every pass (ticket 2026-11-13-viz-weather-waits-30-min-after-a-failure, its family).
Service        the asyncio side for ``jui viz serve``: one loop polls inbox/ every WATCH_SEC and runs the schedule;
               fetch_now() is the API's 今すぐ取る. The work (HTTP, the child adapters, claude) runs off the loop.
               With source.mode "socket" it also keeps one Socket Mode connection per workspace (socket_mode.py),
               started, restarted and stopped as slack.json changes; a message pushed there is written to inbox/
               and the loop is woken to process it at once.

slack.json is only read here (stage 2/3 write router.prompt and taskPrompt); it is read again on every pass, so an
edit applies without a restart. The state the intake keeps is <orchestrationDir>/.state/status.json.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable

from . import config as C
from . import fetch as F
from . import filters, gmail, proposals, routers, socket_mode, store

WATCH_SEC = 2.0
RETRY_SEC = 600.0
#: A failed scheduled fetch: tried again this long after the 1st, 2nd, ... failure in a row; past the end, at the slots.
RETRY_AFTER_SEC = (60.0, 120.0, 240.0, 480.0, 960.0)
ERRORS_KEPT = 20

#: What the intake is doing this moment, for the sorting factory's robot (slack_room.py reads it on its 2 s pass):
#: {"stage": "fetch" | "filter" | "route", "done", "total", "since"}, {} between passes. Counts only: no path, no text.
#: One left by a pass that raised is dropped after WORK_STALE_SEC (each message sets it again: one route is well under).
_WORK: dict = {"now": {}}
WORK_STALE_SEC = 300


def now_ms() -> int:
    return int(time.time() * 1000)


def work() -> dict:
    now = _WORK["now"]
    return dict(now) if now and now_ms() - now["since"] < WORK_STALE_SEC * 1000 else {}


def _work(stage: str | None, done: int = 0, total: int = 0) -> None:
    _WORK["now"] = {"stage": stage, "done": done, "total": total, "since": now_ms()} if stage else {}


def _filter_fingerprint(filter_cfg: dict) -> str:
    raw = json.dumps(filter_cfg or {}, sort_keys=True, ensure_ascii=False)
    adapter = (filter_cfg or {}).get("adapter") or "builtin"
    if adapter != "builtin":
        try:
            raw += f"|{os.stat(os.path.expanduser(adapter)).st_mtime_ns}"
        except OSError:
            raw += "|missing"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class Status:
    """<orchestrationDir>/.state/status.json: {lastRun, failed: {name: {...}}, errors: [...], lastProcessed}."""

    def __init__(self, root: Path):
        self.path = root / store.STATE / "status.json"
        got = store.read_json(self.path, {})
        self.data: dict = got if isinstance(got, dict) else {}
        self.data.setdefault("failed", {})
        self.data.setdefault("errors", [])

    def save(self) -> None:
        store.write_json(self.path, self.data)

    def error(self, text: str) -> None:
        """Newest first, at most ERRORS_KEPT. The same text again is one entry: its count grows, its ``at`` moves to
        now (``firstAt`` keeps the first), and it comes to the front, so one error repeating every pass never pushes
        the others out."""
        at = now_ms()
        errors = [e for e in self.data["errors"] if isinstance(e, dict)]
        same = next((e for e in errors if e.get("error") == text), None)
        entry = {"at": at, "error": text, "count": 1, "firstAt": at}
        if same is not None:
            errors.remove(same)
            entry["count"] = int(same.get("count") or 1) + 1
            entry["firstAt"] = same.get("firstAt") or same.get("at") or at
        self.data["errors"] = ([entry] + errors)[:ERRORS_KEPT]


def process_inbox(cfg: dict, root: Path, *, force: bool = False, now: float | None = None,
                  route=routers.route, apply_filter=filters.apply) -> dict:
    """{"projects", "unsorted", "chitchat", "failed", "waiting", "followed"}: counts of this pass (followed: replies
    sent where their thread went, also counted in projects or unsorted)."""
    now = time.time() if now is None else now
    store.ensure(root)
    status = Status(root)
    failed: dict = status.data["failed"]
    filter_cfg = cfg.get("filter") or {}
    router_cfg = cfg.get("router") or {}
    fp = _filter_fingerprint(filter_cfg)
    known = set(router_cfg.get("prompt", {}).get("projects") or {})
    out = {"projects": 0, "unsorted": 0, "chitchat": 0, "failed": 0, "waiting": 0, "followed": 0, "quarantined": 0}
    held_threads: set[str] = set()    # a Gmail thread whose older mail is still in inbox/: its newer ones wait
    routes = store.KeyedState(root, "routes.json")
    watch = F.watch_from(cfg, now)
    if watch is not None:
        routes.prune(watch)
    seen = set()
    files = store.inbox_files(root)
    for k, path in enumerate(files):
        name = path.name
        seen.add(name)
        prior = failed.get(name)
        if prior and not force:
            waits = (prior.get("stage") == "filter" and prior.get("fingerprint") == fp) or \
                    (prior.get("stage") == "router" and now < prior.get("retryAt", 0) / 1000)
            if waits:
                out["waiting"] += 1
                if "-gmail-" in name:     # its thread's newer mail waits behind it
                    held = _gmail_thread_key(store.read_json(path))
                    if held is not None:
                        held_threads.add(held)
                continue
        record = store.read_json(path)
        gkey = _gmail_thread_key(record)
        if gkey is not None and gkey in held_threads:
            out["waiting"] += 1      # an older mail of its thread is still in the inbox (failed or waiting)
            continue
        if isinstance(record, dict) and _waits_for_parent(record, root):
            out["waiting"] += 1      # its thread's first message is still in the inbox (failed or not yet read)
            continue
        if gkey is not None:
            held_threads.add(gkey)   # released again below once this file has left the inbox
        if not isinstance(record, dict):
            failed[name] = {"stage": "read", "error": "not a JSON object", "at": now_ms(), "fingerprint": fp}
            out["failed"] += 1
            continue
        _work("filter", k, len(files))
        try:
            message = apply_filter(record, filter_cfg)
        except Exception as exc:  # noqa: BLE001 — any failure keeps this file and lets the others through
            failed[name] = {"stage": "filter", "error": _said(exc, filters.FilterError), "at": now_ms(), "fingerprint": fp}
            status.error(f"filter: {name}: {_said(exc, filters.FilterError)}")
            out["failed"] += 1
            continue
        if message.get("spam") and not message.get("released"):
            # spam is held for the person (design §9.14.4): not routed, not told to the robot, not forwarded
            store.write_json(root / store.QUARANTINE / name, message)
            out["quarantined"] += 1
            path.unlink(missing_ok=True)
            failed.pop(name, None)
            held_threads.discard(gkey)
            continue
        if proposals.wants(cfg, message):
            # the proposals' copy (design 2026-12-01 §1.1): after the quarantine fork, before the router, so a mail
            # the router drops as chitchat is still read; its failure stops nothing here
            try:
                proposals.take(root, name, message)
            except OSError as exc:
                status.error(f"proposals: {name}: {type(exc).__name__}")
        conf_min = router_cfg.get("confidenceMin", 0.6)
        if message.get("source") == "gmail":
            thread_key = gkey
            is_reply = True          # any mail of a thread routed before follows it
        else:
            thread_key = store.KeyedState.key(str(message["workspace"]), str(message["channel"]), str(message["threadTs"]))
            is_reply = message["threadTs"] != message["ts"]
        followed = routes.get(thread_key) if is_reply else None
        if isinstance(followed, dict) and (followed.get("to") == store.UNSORTED or followed.get("to") in known):
            # a reply goes where its thread went, without the router
            verdict = {"adapter": "thread", "choice": followed.get("choice"), "confidence": followed.get("confidence")}
            to = followed["to"]
            out["followed"] += 1
        else:
            # a thread's first message, or a reply whose thread was chitchat (never recorded) or is not known
            _work("route", k, len(files))
            try:
                verdict = route(message, router_cfg)
                choice, confidence = verdict["choice"], float(verdict["confidence"])
            except Exception as exc:  # noqa: BLE001 — retried later; the next message is not held up
                failed[name] = {"stage": "router", "error": _said(exc, routers.RouterError), "at": now_ms(),
                                "retryAt": int((now + RETRY_SEC) * 1000)}
                status.error(f"router: {name}: {_said(exc, routers.RouterError)}")
                out["failed"] += 1
                continue
            if choice == routers.CHITCHAT and verdict["confidence"] >= conf_min:
                to = None
            elif choice in known and C.safe_name(choice) and verdict["confidence"] >= conf_min:
                to = choice
            else:
                to = store.UNSORTED
            if to is not None:
                entry = {"to": to, "choice": choice, "confidence": verdict["confidence"]}
                if message.get("source") == "gmail":
                    entry["at"] = float(message["ts"])     # a Gmail key ends in a thread id, not a ts (store.prune)
                routes.set(thread_key, entry)
        message["router"] = verdict
        if to is None:
            out["chitchat"] += 1     # nothing written, nothing logged
        elif to == store.UNSORTED:
            store.write_json(root / store.UNSORTED / name, message)
            out["unsorted"] += 1
        else:
            store.write_json(root / store.PROJECTS / to / name, message)
            out["projects"] += 1
        routes.save()
        path.unlink(missing_ok=True)
        failed.pop(name, None)
        held_threads.discard(gkey)
    for name in list(failed):
        if name not in seen:
            failed.pop(name)
    routes.save()
    _work(None)
    status.data["lastProcessed"] = {"at": now_ms(), **out}
    status.save()
    return out


#: The words the hand-off's note starts with, by kind (the person edits them in the preview).
NOTE_KEYS = {"incident": "srv.proposals.note.incident", "remind": "srv.proposals.note.remind", "route": "srv.proposals.note.route"}
#: The proposals' pass (judging, snoozes, reminders) runs at most this often, and at once after a fetch or a press.
PROPOSALS_EVERY_SEC = 20.0


def run_proposals(cfg: dict, root: Path, propose=None) -> dict:
    """One proposals pass; its time and errors on the status (counts only)."""
    try:
        got = proposals.tick(cfg, root, **({"call": propose} if propose else {}))
    except Exception as exc:  # noqa: BLE001 — the proposals' fault stops nothing of the intake
        got = {"changed": False, "judged": 0, "errors": [f"proposals: unexpected {type(exc).__name__}: {exc}"]}
    status = Status(root)
    status.data["proposals"] = {"at": now_ms(), "judged": got["judged"], "errors": got["errors"][:5]}
    for err in got["errors"]:
        status.error(err)
    status.save()
    return got


def _write_proposals_config(out: dict) -> None:
    """A stop by sender, category or rule, or a learned recovery, into slack.json as the person wrote it."""
    file = C.path()
    raw = json.loads(file.read_text(encoding="utf-8"))
    if proposals.config_change(raw, out):
        C.save(raw, file)


def _said(exc: BaseException, expected: type) -> str:
    """An adapter's own error as it said it; anything else with its type, since it is a fault, not an answer."""
    return str(exc) if isinstance(exc, expected) else f"unexpected {type(exc).__name__}: {exc}"


def record_error(root: Path, text: str) -> None:
    try:
        store.ensure(root)
        status = Status(root)
        status.error(text)
        status.save()
    except OSError:
        pass       # the folder cannot be written: nothing else can be either, and the loop goes on


def record_failure(root: Path, trigger: str, schedule: dict) -> None:
    """A run that raised: the retry steps go on (record_outcome) — without this, lastRun stayed where it was and the
    slot stayed due, so a scheduled run that raised ran again on every pass."""
    try:
        store.ensure(root)
        status = Status(root)
        record_outcome(status.data, trigger, True, now_ms(), schedule)
        status.save()
    except OSError:
        pass


_QUARANTINE_NAME = re.compile(r"^\d{1,12}\.\d{1,9}-gmail-[A-Za-z0-9._-]+-[0-9a-f]{6,32}\.json$")


class QuarantineError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def quarantine_act(root: Path, op, name) -> dict:
    """The page's 通す (release) and 消す (delete) on one held mail (design §9.14.4). ``name`` is a file name in
    _quarantine/ (nothing else: no path). Released, it goes back to inbox/ marked released (spam stays true), and is
    then routed like any mail; the robot is told it with its spam mark; it is never forwarded without a press."""
    if op not in ("release", "delete"):
        raise QuarantineError(400, "op must be release or delete")
    if not isinstance(name, str) or not _QUARANTINE_NAME.match(name):
        raise QuarantineError(400, "file must be a held mail's file name")
    path = root / store.QUARANTINE / name
    if not path.is_file():
        raise QuarantineError(404, "no such held mail")
    if op == "delete":
        path.unlink(missing_ok=True)
        return {"ok": True, "deleted": name}
    held = store.read_json(path)
    if not isinstance(held, dict):
        raise QuarantineError(409, "the held mail cannot be read")
    record = {"source": "gmail", "workspace": held.get("workspace"), "channel": held.get("channel"), "ts": held.get("ts"),
              "threadTs": held.get("threadTs"), "id": held.get("id"), "spam": True, "released": True,
              "permalink": held.get("permalink") or "", "via": held.get("via") or "", "fetchedAt": now_ms(),
              "message": {"user": held.get("user") or "", "subject": held.get("subject") or "", "text": held.get("text") or "",
                          "files": [{"name": "(removed)"}] * int(held.get("removedFiles") or 0)}}
    store.write_json(root / store.INBOX / name, record)
    path.unlink(missing_ok=True)
    return {"ok": True, "released": name}


def prune_quarantine(root: Path, days: float, now: float) -> None:
    folder = root / store.QUARANTINE
    try:
        files = [p for p in folder.iterdir() if p.suffix == ".json" and not p.name.startswith(".")]
    except OSError:
        return
    for p in files:
        try:
            if now - p.stat().st_mtime > days * 86400:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def _gmail_thread_key(record) -> str | None:
    if not isinstance(record, dict) or store.source_of(record) != "gmail":
        return None
    return f"gmail/{record.get('workspace')}/{record.get('threadTs')}"


def _waits_for_parent(record: dict, root: Path) -> bool:
    if store.source_of(record) != "slack":
        return False
    message = record.get("message") if isinstance(record.get("message"), dict) else {}
    parent = message.get("thread_ts")
    if not store.valid_ts(parent) or parent == record.get("ts"):
        return False
    name = store.file_name(parent, str(record.get("workspace")), str(record.get("channel")))
    return (root / store.INBOX / name).exists()


def next_run(last_ms: int | None, now: float, schedule: dict) -> float | None:
    """Epoch seconds of the next scheduled fetch (<= now means due now), or None when by hand only."""
    every = float((schedule or {}).get("everyHours") or 0)
    at = C.parse_at((schedule or {}).get("at")) or (9, 0)
    if every <= 0:
        return None
    step = every * 3600
    today = dt.datetime.fromtimestamp(now).replace(hour=at[0], minute=at[1], second=0, microsecond=0).timestamp()
    if last_ms is None:
        k = -(-(now - today) // step)        # the first slot at or after now
        return today + k * step
    last = last_ms / 1000
    k = (last - today) // step + 1           # the first slot after the last run
    return today + k * step


def record_outcome(data: dict, trigger: str, failed: bool, at_ms: int, schedule: dict) -> None:
    """The retry steps in the status's *data* after a run (see the module's ``retry``)."""
    if not failed:
        data.pop("retry", None)
        return
    if trigger not in ("schedule", "retry"):
        return                                     # by hand: as it was
    n = int((data.get("retry") or {}).get("failures") or 0) + 1
    if n <= len(RETRY_AFTER_SEC):
        nxt = at_ms + int(RETRY_AFTER_SEC[n - 1] * 1000)
    else:
        slot = next_run(at_ms, at_ms / 1000, schedule)
        nxt = int(slot * 1000) if slot is not None else None
    data["retry"] = {"failures": n, "nextTryAt": nxt}


def due_trigger(data: dict | None, base: int | None, now: float, schedule: dict) -> str | None:
    """What a pass at *now* starts: "retry" when a retry step is due, "schedule" when a slot is due and no retry step
    is waiting, else None. *base*: schedule_base."""
    retry_at = ((data or {}).get("retry") or {}).get("nextTryAt")
    if isinstance(retry_at, (int, float)):
        if now * 1000 >= retry_at:
            return "retry"
        return None                                # a step is waiting: the slot does not run before it
    nxt = next_run(base, now, schedule)
    return "schedule" if nxt is not None and nxt <= now else None


def schedule_base(status: "Status | None") -> int | None:
    """What the schedule counts from: the last run, else when the intake first saw the folder."""
    if status is None:
        return None
    return (status.data.get("lastRun") or {}).get("at") or status.data.get("since")


def start_schedule(root: Path) -> None:
    store.ensure(root)
    status = Status(root)
    status.data.setdefault("since", now_ms())
    status.save()


def run_once(cfg: dict, root: Path, trigger: str, only: str | None = None, **kw) -> dict:
    """Fetch, then process inbox/ (a fetch by hand also retries the failed files). Records each source's lastRun.

    ``only``: "slack" or "gmail" for that source's retry step; None (a slot, or by hand) fetches every source that is
    on. Slack's lastRun and retry stay where they were (status.lastRun, status.retry); Gmail's are under
    status.sources.gmail, with its own retry steps: one failing source is not fetched again for the other's sake."""
    fetched, errors = 0, []
    if only in (None, "slack"):
        _work("fetch")
        try:
            got = F.fetch(cfg, root, **{k: v for k, v in kw.items() if k in ("get", "popen", "now")})
        finally:
            _work(None)
        status = Status(root)
        at = now_ms()
        status.data["lastRun"] = {"at": at, "trigger": trigger, "mode": (cfg.get("source") or {}).get("mode"),
                                  "fetched": got["fetched"], "errors": got["errors"][:ERRORS_KEPT]}
        record_outcome(status.data, trigger, bool(got["errors"]), at, cfg.get("schedule") or {})
        for err in got["errors"]:
            status.error(f"fetch: {err}")
        status.save()
        fetched, errors = got["fetched"], list(got["errors"])
    if only in (None, "gmail") and C.gmail_on(cfg):
        _work("fetch")
        try:
            got = gmail.fetch(cfg, root, **{k: v for k, v in kw.items() if k in ("now", "popen", "http")})
        except Exception as exc:  # noqa: BLE001 — Gmail's fault is Gmail's; Slack's run above stands
            got = {"fetched": 0, "errors": [f"gmail: unexpected {type(exc).__name__}: {exc}"], "inbox": 0, "spam": 0,
                   "left": 0, "spamState": "error", "spamError": None}
        finally:
            _work(None)
        status = Status(root)
        at = now_ms()
        src = status.data.setdefault("sources", {}).setdefault("gmail", {})
        src["lastRun"] = {"at": at, "trigger": trigger, "fetched": got["fetched"], "inbox": got["inbox"],
                          "spam": got["spam"], "left": got["left"], "errors": got["errors"][:ERRORS_KEPT]}
        src["spam"] = {"state": got["spamState"], "error": got["spamError"], "at": at}
        prune_quarantine(root, float((cfg.get("gmail") or {}).get("quarantineDays") or 30), time.time())
        record_outcome(src, trigger, bool(got["errors"]), at, cfg.get("schedule") or {})
        for err in got["errors"]:
            status.error(f"fetch: {err}")
        status.save()
        fetched += got["fetched"]
        errors += got["errors"]
    processed = process_inbox(cfg, root, force=(trigger == "manual"),
                              **{k: v for k, v in kw.items() if k in ("route", "apply_filter", "now")})
    return {"fetched": fetched, "errors": errors, **processed}


def snapshot(cfg: dict | None, cfg_error: str | None, running: bool, now: float | None = None,
             sockets: dict | None = None) -> dict:
    """The `slack` slice and GET /api/slack/status: no key, no message text, no path under the home (written from ~,
    the way every slice writes one: the talk e2e reads /api/snapshot for the home's path). ``sockets``: with mode
    socket, {workspace: {connected, since, lastEventAt, error, errorAt}} (socket_mode.State.public)."""
    snap = _snapshot(cfg, cfg_error, running, now)
    if snap.get("mode") == "socket":
        snap["socket"] = sockets or {}
    return _from_tilde(snap)


#: A Slack or Anthropic key's shape: never in an error the page shows (a fetch error is Slack's words, but kept safe).
#: A URL's query is cut the same way (socket_mode.without_url_query: Slack's one-time ticket rides in one).
KEY_SHAPE = re.compile(r"\b(?:xox[a-z]-|xapp-|sk-ant-|GOCSPX-|ya29\.)[A-Za-z0-9_.-]+|\b1//[A-Za-z0-9_-]{10,}")


def _from_tilde(value):
    if isinstance(value, str):
        home = str(Path.home()).rstrip(os.sep)
        value = socket_mode.without_url_query(KEY_SHAPE.sub("…", value))
        return re.sub(re.escape(home) + r"(?![\w.-])", "~", value) if home else value
    if isinstance(value, dict):
        return {k: _from_tilde(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_tilde(v) for v in value]
    return value


def _snapshot(cfg: dict | None, cfg_error: str | None, running: bool, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    if cfg_error:
        return {"configured": False, "error": cfg_error, "running": running, "configPath": str(C.path())}
    if cfg is None:
        return {"configured": False, "running": running, "configPath": str(C.path())}
    root = C.orchestration_dir(cfg)
    status = Status(root) if (root / store.STATE).is_dir() else None
    last = (status.data.get("lastRun") if status else None) or None
    nxt = next_run(schedule_base(status), now, cfg.get("schedule") or {})
    retry = (status.data.get("retry") if status else None) or None
    if retry and isinstance(retry.get("nextTryAt"), (int, float)):
        nxt = retry["nextTryAt"] / 1000            # the next fetch is the retry step
    mode = (cfg.get("source") or {}).get("mode")
    failed = (status.data.get("failed") if status else {}) or {}
    return {
        "configured": True, "running": running, "configPath": str(C.path()),
        "orchestrationDir": str(root), "mode": mode,
        "modeNote": C.mode_note() if mode == "connector" else None,
        "filterAdapter": (cfg.get("filter") or {}).get("adapter") or "builtin",
        "routerAdapter": (cfg.get("router") or {}).get("adapter") or "haiku",
        "schedule": cfg.get("schedule"),
        "lastRun": last, "nextRun": int(nxt * 1000) if nxt is not None else None, "retry": retry,
        "counts": store.counts(root),
        "failed": [{"file": k, "stage": v.get("stage"), "error": v.get("error"), "at": v.get("at")} for k, v in sorted(failed.items())],
        "errors": (status.data.get("errors") if status else []) or [],
        "lastProcessed": status.data.get("lastProcessed") if status else None,
        "sources": _sources(cfg, status),
        "proposals": _proposals(cfg, root, status),
    }


def _proposals(cfg: dict, root: Path, status: "Status | None") -> dict | None:
    """Numbers only (the header's chip): new, hot (shown since the board was last looked at), snoozed; the last
    judging pass's time and errors."""
    got = proposals.counts(cfg, root) if (root / store.STATE).is_dir() else None
    if got is None:
        return None
    last = ((status.data.get("proposals") if status else None) or {})
    return {**got, "lastAt": last.get("at"), "errors": (last.get("errors") or [])[:5]}


def _sources(cfg: dict, status: "Status | None") -> dict:
    """Each source that is on, beside Slack's own fields above: Gmail's last run, its retry, the spam folder's key
    state ("ok" | "noKey" | "expired" | "error" | "off" | "never" before its first run), counts and errors only — no subject, no sender, no text."""
    out: dict = {}
    if C.gmail_on(cfg):
        gm = cfg.get("gmail") or {}
        src = ((status.data.get("sources") or {}).get("gmail") if status else None) or {}
        spam = src.get("spam") if isinstance(src.get("spam"), dict) else {}
        if not gm.get("includeSpam", True):
            state = "off"
        elif C.spam_key(cfg) is None:
            state = "noKey"                       # whatever the last run said: the key is not there now
        else:
            state = spam.get("state") if spam.get("state") in ("ok", "expired", "error") else "never"
        out["gmail"] = {"enabled": True, "name": gm.get("name") or "gmail", "includeSpam": bool(gm.get("includeSpam", True)),
                        "modeNote": C.gmail_note(), "lastRun": src.get("lastRun"), "retry": src.get("retry"),
                        "spam": {"state": state, "error": spam.get("error") if state in ("expired", "error") else None,
                                 "at": spam.get("at")}}
    return out


class Service:
    """The intake inside ``jui viz serve``. on_change(snapshot) is called on the loop after anything changes."""

    def __init__(self, on_change: Callable[[dict], None] | None = None, *, watch_sec: float = WATCH_SEC,
                 loader: Callable[[], dict | None] = C.load, work_kw: dict | None = None,
                 socket_kw: dict | None = None):
        self.on_change = on_change
        self.watch_sec = watch_sec
        self.loader = loader
        self.work_kw = work_kw or {}
        self.running = False
        self._last: dict | None = None
        self._task: asyncio.Task | None = None
        self.socket_kw = socket_kw or {}       # socket_mode.Client's api_base / backoff (a test's fake server)
        self.sockets: dict[str, tuple[tuple, socket_mode.Client, asyncio.Task]] = {}
        self._team_urls: dict[str, str] = {}
        self._wake: asyncio.Event | None = None
        self._proposals_at = 0.0

    def poke_proposals(self) -> None:
        """A press on the page changed the book: judge and publish on the next pass, not in a minute."""
        self._proposals_at = 0.0
        if self._wake is not None:
            self._wake.set()

    def _config(self) -> tuple[dict | None, str | None]:
        try:
            return self.loader(), None
        except C.ConfigError as exc:
            return None, str(exc)

    def status(self) -> dict:
        cfg, err = self._config()
        return snapshot(cfg, err, self.running, sockets={n: c.state.public() for n, (_k, c, _t) in self.sockets.items()})

    # ---------------------------------------------------------------- Socket Mode

    def _reconcile_sockets(self, cfg: dict | None) -> None:
        """One connection per workspace while mode is socket; a workspace whose appToken, channels or token changed
        is reconnected, one gone (or mode no longer socket) is closed."""
        want = socket_mode.plan(cfg)
        for name in list(self.sockets):
            key, _client, task = self.sockets[name]
            if want.get(name) != key or task.done():
                task.cancel()
                del self.sockets[name]
                self._team_urls.pop(name, None)
        workspaces = {str(ws.get("name")): ws for ws in ((cfg or {}).get("source") or {}).get("workspaces") or []
                      if isinstance(ws, dict)}
        for name, key in want.items():
            if name not in self.sockets:
                client = socket_mode.Client(workspaces[name], self._on_socket_message, self._publish, **self.socket_kw)
                self.sockets[name] = (key, client, asyncio.get_running_loop().create_task(client.run()))

    def _stop_sockets(self) -> None:
        for _key, _client, task in self.sockets.values():
            task.cancel()
        self.sockets.clear()

    async def _on_socket_message(self, workspace: str, event: dict) -> None:
        cfg, _err = self._config()
        if cfg is None or (cfg.get("source") or {}).get("mode") != "socket":
            return
        ws = next((w for w in cfg["source"].get("workspaces") or [] if isinstance(w, dict) and w.get("name") == workspace), None)
        if ws is None or event.get("channel") not in (ws.get("channels") or []):
            return
        root = C.orchestration_dir(cfg)
        get = self.work_kw.get("get", F.api_get)

        def write() -> bool:
            store.ensure(root)
            url = self._team_urls.get(workspace)
            if url is None and ws.get("token"):
                try:
                    url = str(get("auth.test", ws["token"], {}).get("url") or "")
                    self._team_urls[workspace] = url
                except F.FetchError:
                    url = ""       # asked again with the next message
            link = F.permalink(url or "", event["channel"], event["ts"], event.get("thread_ts"))
            return F.write_message(root, workspace, event["channel"], dict(event), link, "socket")

        if await asyncio.get_running_loop().run_in_executor(None, write) and self._wake is not None:
            self._wake.set()       # processed now, not on the next poll

    def _publish(self) -> None:
        snap = self.status()
        if snap != self._last:
            self._last = snap
            if self.on_change:
                self.on_change(snap)

    async def fetch_now(self, trigger: str = "manual", reserved: bool = False, only: str | None = None) -> tuple[int, dict]:
        """(status code, body): 409 while a fetch runs, 409 without a usable config. ``reserved``: start_fetch has
        already set ``running`` (so a second press made before this task runs is refused)."""
        if self.running and not reserved:
            return 409, {"error": "a fetch is running"}
        cfg, err = self._config()
        if cfg is None:
            self.running = False
            return 409, {"error": err or f"no {C.path()}"}
        self.running = True
        self._publish()
        loop = asyncio.get_running_loop()
        try:
            got = await loop.run_in_executor(None, lambda: run_once(cfg, C.orchestration_dir(cfg), trigger, only, **self.work_kw))
            return 200, got
        except Exception as exc:  # noqa: BLE001 — said on the status; the schedule and the next press go on
            text = f"{trigger} fetch: unexpected {type(exc).__name__}: {exc}"
            await loop.run_in_executor(None, lambda: record_error(C.orchestration_dir(cfg), text))
            await loop.run_in_executor(None, lambda: record_failure(C.orchestration_dir(cfg), trigger,
                                                                    cfg.get("schedule") or {}))
            return 500, {"error": text}
        finally:
            self.running = False
            self._proposals_at = 0.0       # what the fetch brought is judged on the next pass
            self._publish()

    async def quarantine(self, body: dict) -> tuple[int, dict]:
        cfg, err = self._config()
        if cfg is None:
            return 409, {"error": err or f"no {C.path()}"}
        root = C.orchestration_dir(cfg)
        try:
            got = await asyncio.get_running_loop().run_in_executor(
                None, lambda: quarantine_act(root, body.get("op"), body.get("file")))
        except QuarantineError as exc:
            return exc.status, {"error": str(exc)}
        if self._wake is not None:
            self._wake.set()       # a released mail is routed now
        self._publish()
        return 200, got

    async def proposals(self, body: dict, world=None, room=None) -> tuple[int, dict]:
        """POST /api/slack/proposals (design 2026-12-01 §4, §5): list, preview, handoff, task, and the presses that only
        change the book (proposals.act). handoff sends through the jui-viz channel (World.submit_prompt) only with the
        preview's rev; task writes a draft through the sorting factory (slack_room.task_from_proposal)."""
        cfg, err = self._config()
        if cfg is None:
            return 409, {"error": err or f"no {C.path()}"}
        root = C.orchestration_dir(cfg)
        loop = asyncio.get_running_loop()
        op = body.get("op")
        from .. import i18n
        try:
            if op == "list":
                got = await loop.run_in_executor(None, lambda: proposals.listing(cfg, root, with_audit=body.get("audit") is True))
                got["targets"] = room.targets() if room is not None else []
                got["projects"] = [{"id": k} for k in sorted((((cfg.get("router") or {}).get("prompt") or {}).get("projects") or {}))]
                return 200, _from_tilde(got)
            if op == "detail":
                got = await loop.run_in_executor(None, lambda: proposals.detail(cfg, root, body.get("id")))
                return 200, _from_tilde(got)
            if op == "preview":
                got = await loop.run_in_executor(None, lambda: proposals.handoff_prepare(cfg, root, body.get("id"), body.get("withBody") is True))
                got["lead"] = i18n.tl("srv.proposals.lead")
                got["note"] = i18n.tl(NOTE_KEYS.get(got["kind"], "srv.proposals.note.remind"))
                got["targets"] = room.targets() if room is not None else []
                return 200, _from_tilde(got)
            if op == "handoff":
                if world is None:
                    return 503, {"error": "no sessions"}
                sid = body.get("sessionId")
                allowed = {t["sessionId"]: t for t in (room.targets() if room is not None else [])}
                if not isinstance(sid, str) or sid not in allowed:
                    return 400, {"error": "choose a session to hand it to"}
                pid, rev, with_body = body.get("id"), body.get("rev"), body.get("withBody") is True
                note = body.get("note") if isinstance(body.get("note"), str) else ""
                await loop.run_in_executor(None, lambda: proposals.check_rev(root, pid, rev))
                prep = await loop.run_in_executor(None, lambda: proposals.handoff_prepare(cfg, root, pid, with_body))
                text = proposals.handoff_text(note, prep["block"], i18n.tl("srv.proposals.lead"))
                refused = await world.submit_prompt(sid, text, now_ms(), shown=i18n.tl("srv.proposals.shown", id=prep["id"]))
                if refused is not None:
                    return refused[0], {"error": refused[1]}
                name = allowed[sid].get("title") or allowed[sid].get("label") or sid[:8]
                await loop.run_in_executor(None, lambda: proposals.mark_handed(root, pid, rev, sid, name, len(text), with_body))
                self.poke_proposals()
                return 200, {"ok": True, "sent": len(text)}
            if op == "route":
                got = await loop.run_in_executor(None, lambda: proposals.route_to(cfg, root, body.get("id"), body.get("project")))
                self.poke_proposals()
                return 200, got
            if op == "task":
                if room is None:
                    return 503, {"error": "the sorting factory is unavailable"}
                pid = body.get("id")
                fields = await loop.run_in_executor(None, lambda: proposals.task_fields(
                    cfg, root, pid, i18n.tl("srv.proposals.lead"), i18n.tl("srv.proposals.note.task"),
                    str(body.get("title") or "")[:120]))
                if "existing" in fields:
                    return 200, {"ok": True, "existing": fields["existing"]}
                made = await loop.run_in_executor(None, lambda: room.task_from_proposal(fields, now_ms()))
                task_id = made.get("task") or made.get("existing")
                await loop.run_in_executor(None, lambda: proposals.mark_tasked(root, pid, task_id))
                self.poke_proposals()
                return 200, {"ok": True, **made}
            got = await loop.run_in_executor(None, lambda: proposals.act(cfg, root, body))
            if got.get("mute") or got.get("learnRule"):
                await loop.run_in_executor(None, lambda: _write_proposals_config(got))
            self.poke_proposals()
            return 200, got
        except proposals.ProposalError as exc:
            return exc.status, {"error": str(exc)}

    def start_fetch(self) -> tuple[int, dict]:
        """The API's 今すぐ取る: start a fetch on the loop and answer at once (202), or why not (409)."""
        if self.running:
            return 409, {"error": "a fetch is running"}
        cfg, err = self._config()
        if cfg is None:
            return 409, {"error": err or f"no {C.path()}"}
        self.running = True    # at once: the task below runs later, and a second press must see it
        self._task = asyncio.get_running_loop().create_task(self.fetch_now("manual", reserved=True))
        return 202, {"started": True}

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        try:
            await self._loop(loop)
        finally:
            self._stop_sockets()

    async def _loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Every pass; an exception in one is written to status.errors (counted when it repeats) and the next pass
        runs as usual: a long-running serve never stops taking messages over one fault."""
        while True:
            cfg = None
            try:
                cfg, _err = self._config()
                self._reconcile_sockets(cfg)
                await self._pass(cfg, loop)
                self._publish()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                if cfg is not None:
                    text = f"intake: unexpected {type(exc).__name__}: {exc}"
                    await loop.run_in_executor(None, lambda: record_error(C.orchestration_dir(cfg), text))
                try:
                    self._publish()
                except Exception:  # noqa: BLE001 — the view only
                    pass
            try:
                async with asyncio.timeout(self.watch_sec):
                    await self._wake.wait()
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def _pass(self, cfg: dict | None, loop: asyncio.AbstractEventLoop) -> None:
        if cfg is not None and not self.running:
            root = C.orchestration_dir(cfg)
            status = Status(root) if (root / store.STATE).is_dir() else None
            base = schedule_base(status)
            due = due_trigger(status.data if status else None, base, time.time(), cfg.get("schedule") or {})
            gmail_retry = (((status.data.get("sources") or {}).get("gmail") or {}).get("retry") or {}) if status else {}
            gmail_due = C.gmail_on(cfg) and isinstance(gmail_retry.get("nextTryAt"), (int, float)) \
                and time.time() * 1000 >= gmail_retry["nextTryAt"]
            if base is None:
                # never run: make the folders and note when the schedule starts counting
                await loop.run_in_executor(None, lambda: start_schedule(root))
            elif due == "schedule":
                await self.fetch_now(due)
            elif due == "retry":
                await self.fetch_now(due, only="slack")
            elif gmail_due:
                await self.fetch_now("retry", only="gmail")
            elif store.inbox_files(root):
                kw = {k: v for k, v in self.work_kw.items() if k in ("route", "apply_filter")}
                await loop.run_in_executor(None, lambda: process_inbox(cfg, root, **kw))
            if proposals.on(cfg) and time.time() >= self._proposals_at:
                await loop.run_in_executor(None, lambda: run_proposals(cfg, root, **{k: v for k, v in self.work_kw.items() if k == "propose"}))
                self._proposals_at = time.time() + PROPOSALS_EVERY_SEC
