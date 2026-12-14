"""The ledger of what we rely on in Claude Code, and its daily watcher (ticket 2026-10-19-claude-dependency-watch).

The gate: every scanned file a mark finds is listed in tools/cc_watch/ledger.json, every entry names a probe that
exists, and every listed repository file still exists and still matches. Each rule has an arm that turns it red; the
mark list has an arm per mark showing a narrowed list leaks a known hit.

The watcher, with a fake CLI, fake fetches and a fake notify: a changed shape files a ticket and notifies, a green
day does nothing but log, the same version never fetches the CHANGELOG, and no temporary folder is left behind.
"""
from __future__ import annotations

import copy
import json
import plistlib
import re
import sys
import tempfile
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from cc_watch import ledger as L  # noqa: E402
from cc_watch import marks as M  # noqa: E402
from cc_watch import probes as P  # noqa: E402
from cc_watch import watch as W  # noqa: E402

ROOT = M.repo_root()


# ------------------------------------------------------------------ the gate
def test_the_tree_is_green():
    assert L.check(ROOT) == []


def test_every_entry_names_a_probe_that_exists():
    assert {e["probe"] for e in L.load()["entries"]} <= set(P.PROBES)


def test_a_file_removed_from_the_ledger_while_it_still_matches_is_red():
    led = L.load()
    victim = "jui_tools/jui_cli/viz/clockout.py"
    for e in led["entries"]:
        e["files"] = [f for f in e["files"] if f != victim]
    problems = L.check(ROOT, ledger=led)
    assert any(victim in p for p in problems), problems


def test_a_new_marked_file_that_is_not_listed_is_red(tmp_path):
    (tmp_path / "tool").mkdir()
    (tmp_path / "tool" / "new_feature.py").write_text("HOOKS = HOME / '.claude/settings.json'\n")
    problems = L.check(tmp_path, ledger={"entries": []}, files=["tool/new_feature.py"])
    assert any("tool/new_feature.py" in p for p in problems), problems


def test_the_denial_entry_names_every_transient_form_the_probe_knows():
    """The ledger says which forms are not a denial; the probe knows the same ones (10-31: the Artifact lookup form)."""
    [entry] = [e for e in L.load()["entries"] if e["probe"] == "auto_mode_denial"]
    for form in ("The server-side auto mode classifier gave no verdict", "This is not a judgement against "):
        assert form in entry["relies_on"]
        assert form in P.TRANSIENT
    for part in P.CALL_DID_NOT_RUN:                      # 12-08: the call-did-not-run form, by its fixed parts
        assert part in entry["relies_on"]


def test_a_probe_name_that_does_not_exist_is_red():
    led = copy.deepcopy(L.load())
    led["entries"][0]["probe"] = "no_such_probe"
    problems = L.check(ROOT, ledger=led)
    assert any("no_such_probe" in p for p in problems), problems


def test_a_listed_file_that_no_longer_matches_is_red():
    led = copy.deepcopy(L.load())
    led["entries"][0]["files"].append("jui_tools/jui_cli/__init__.py")
    problems = L.check(ROOT, ledger=led)
    assert any("jui_tools/jui_cli/__init__.py" in p for p in problems), problems


@pytest.mark.parametrize("mark", sorted(M.SPECIMENS))
def test_a_narrowed_mark_list_leaks_its_specimen(tmp_path, mark):
    rel, text = M.SPECIMENS[mark]
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / rel).write_text(text)
    full = M.scan(tmp_path, files=[rel])
    assert [h[0] for h in full.get(rel, [])] == [mark]
    marks = {k: v for k, v in M.COMPILED.items() if k != mark}
    paths = {k: v for k, v in M.COMPILED_PATHS.items() if k != mark}
    assert rel not in M.scan(tmp_path, marks=marks, path_marks=paths, files=[rel])
    # and through the gate: listed with every mark is green, unlisted is red, narrowed is (wrongly) green
    assert L.check(tmp_path, ledger={"entries": []}, files=[rel])
    assert not L.check(tmp_path, ledger={"entries": []}, files=[rel], marks=marks) or mark in M.PATH_MARKS


def test_every_mark_has_a_specimen():
    assert set(M.SPECIMENS) == set(M.MARKS) | set(M.PATH_MARKS)


# ------------------------------------------------------------------ the watcher
HELP = """Usage: claude [options]
Options:
  -n, --name <name>  -p, --print  -r, --resume  --settings <f>  --setting-sources <s>  --plugin-dir <d>
  --mcp-config <c>  --session-id <id>  --channels <c>  --dangerously-load-development-channels <c>
"""
PLUGIN_HELP = "Commands:\n  marketplace  x\n  install  x\n  update  x\n  list  x\n  enable  x\n  disable  x\n"
MCP_HELP = "Commands:\n  add  x\n  get  x\n  list  x\n  remove  x\n"


def fake_cli(version="2.1.303", help_text=HELP):
    calls = []

    def run(argv):
        calls.append(argv)
        if argv == ["--version"]:
            return 0, f"{version} (Claude Code)\n"
        if argv == ["--help"]:
            return 0, help_text
        if argv == ["plugin", "--help"]:
            return 0, PLUGIN_HELP
        if argv == ["mcp", "--help"]:
            return 0, MCP_HELP
        return 1, "unknown"
    run.calls = calls
    return run


def fake_fetch(latest, changelog="## 2.1.304\n- Hooks: SessionEnd gets a new field\n- Faster startup\n"):
    fetched = []

    def fetch(url):
        fetched.append(url)
        if url == W.REGISTRY:
            return json.dumps({"version": latest})
        if url == W.CHANGELOG:
            return changelog
        raise AssertionError(url)
    fetch.fetched = fetched
    return fetch


@pytest.fixture
def world(tmp_path, monkeypatch):
    repo, state, temp = tmp_path / "repo", tmp_path / "state", tmp_path / "temp"
    repo.mkdir(); temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    notified = []
    return repo, state, temp, notified


def go(world, cli, fetch):
    repo, state, _temp, notified = world
    return W.run(repo, state, live=False, runner=cli, fetch=fetch, notify=lambda t: notified.append(t) or ["fake"])


def tickets(repo):
    return sorted((repo / "docs" / "bugs").glob("*.md")) if (repo / "docs" / "bugs").exists() else []


def test_a_green_day_writes_nothing_but_the_log(world):
    repo, state, temp, notified = world
    go(world, fake_cli(), fake_fetch("2.1.303"))           # first run: the baseline
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert r["changed"] == [] and not r["baseline"]
    assert tickets(repo) == [] and notified == []
    assert len((state / "watch.log").read_text().splitlines()) == 2
    assert list(temp.iterdir()) == []                        # every temporary folder removed


def test_the_same_version_never_fetches_the_changelog(world):
    fetch = fake_fetch("2.1.303")
    go(world, fake_cli("2.1.303"), fetch)
    assert fetch.fetched == [W.REGISTRY]


def test_a_new_version_fetches_the_changelog_and_keeps_the_ledger_lines(world):
    fetch = fake_fetch("2.1.304")
    r = go(world, fake_cli("2.1.303"), fetch)
    assert fetch.fetched == [W.REGISTRY, W.CHANGELOG]
    assert r["changelog_lines"] == 1                         # the hooks line, not "Faster startup"


def test_an_update_since_the_last_run_fetches_the_changelog(world):
    """Updated between two runs, the installed version is the latest again: the lines between the last run's version
    and today's are read (10-22: 2.1.305 the day before, 2.1.307 that day, and the ticket said no version changed)."""
    go(world, fake_cli("2.1.303"), fake_fetch("2.1.303"))
    fetch = fake_fetch("2.1.304")
    r = go(world, fake_cli("2.1.304"), fetch)
    assert fetch.fetched == [W.REGISTRY, W.CHANGELOG] and r["changelog_lines"] == 1


def test_a_changed_shape_files_a_ticket_and_notifies(world):
    repo, state, temp, notified = world
    go(world, fake_cli(), fake_fetch("2.1.304"))
    renamed = HELP.replace("-n, --name <name>", "--title <name>")
    r = go(world, fake_cli(help_text=renamed), fake_fetch("2.1.304"))
    assert r["changed"] == ["cli_flags"]
    [ticket] = tickets(repo)
    assert notified == [ticket]
    text = ticket.read_text()
    assert "cli_flags" in text and "起動の引数" in text and "jui_tools/jui_cli/viz/sources/launch.py" in text
    assert '"--name": true' in text and '"--name": false' in text
    assert "SessionEnd gets a new field" in text
    assert (state / "shapes.json").exists() and list(state.glob("shapes-*-before.json"))
    # the change is filed once: the next day with the same shape is green
    go(world, fake_cli(help_text=renamed), fake_fetch("2.1.304"))
    assert len(tickets(repo)) == 1 and len(notified) == 1
    assert list(temp.iterdir()) == []


def test_a_probe_that_raises_is_red(world, monkeypatch):
    repo, _state, _temp, notified = world
    go(world, fake_cli(), fake_fetch("2.1.303"))
    def boom(ctx):
        raise RuntimeError("help text gone")
    monkeypatch.setitem(P.PROBES, "mcp_cli", boom)
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert r["changed"] == ["mcp_cli"] and len(notified) == 1


def test_the_session_folder_is_removed_even_when_the_session_fails(world):
    repo, state, temp, notified = world
    def failing(cli, work):
        (work / "config").mkdir()
        raise RuntimeError("no login")
    with pytest.raises(RuntimeError):
        W.run(repo, state, live=True, runner=fake_cli(), fetch=fake_fetch("2.1.303"), notify=lambda t: [],
              session_maker=failing)
    assert list(temp.iterdir()) == []


def test_session_probes_read_a_recorded_session(tmp_path):
    cfg = tmp_path / "cfg"
    (cfg / "projects" / "p").mkdir(parents=True)
    (cfg / "sessions").mkdir(); (cfg / "plugins").mkdir(); (cfg / "settings.json").write_text("{}")
    rec = {"type": "assistant", "timestamp": "t", "sessionId": "s", "cwd": "/", "uuid": "u",
           "message": {"id": "m", "model": "x", "usage": {}, "content": [{"type": "text", "text": "ok"}]}}
    (cfg / "projects" / "p" / "s.jsonl").write_text(json.dumps(rec) + "\n")
    s = P.Session(config_dir=cfg, hook_inputs=[{"hook_event_name": "SessionEnd", "session_id": "s", "reason": "other",
                                                "transcript_path": "x", "cwd": "/", "permission_mode": "default"}],
                  hook_env={"CLAUDE_PROJECT_DIR": "/"}, statusline={"session_id": "s"},
                  sigterm_runs=[{"exit": 143, "session_end": True}] * 3)
    ctx = P.Context(run=fake_cli(), session=s)
    assert P.config_paths(ctx) == {p: True for p in P.CONFIG_PATHS}
    assert P.transcript_shape(ctx)["keys"]["assistant"] == {k: True for k in P.TRANSCRIPT_KEYS["assistant"]}
    assert P.hook_input_shape(ctx)["SessionEnd"] == {"reason": True}
    assert P.env_vars(ctx)["CLAUDE_PROJECT_DIR"] is True
    assert P.sigterm_session_end(ctx) == {"exited": "all", "session_end": "all"}
    assert P.transcript_shape(P.Context(run=fake_cli()))["skipped"]


def test_the_launch_agent_runs_the_watch_daily_with_the_live_session(tmp_path):
    out = subprocess.run([sys.executable, str(W.HERE / "watch.py"), "print-plist", "--repo", str(tmp_path / "repo"),
                          "--state", str(tmp_path / "state")], capture_output=True, timeout=30, check=True).stdout
    agent = plistlib.loads(out)
    assert agent["Label"] == W.LABEL and "Hour" in agent["StartCalendarInterval"]
    assert agent["ProgramArguments"][2:4] == ["run", "--repo"] and agent["ProgramArguments"][-1] == "--live"
    out = subprocess.run([sys.executable, str(W.HERE / "watch.py"), "print-plist", "--repo", str(tmp_path / "repo"),
                          "--no-live"], capture_output=True, timeout=30, check=True).stdout
    assert "--live" not in plistlib.loads(out)["ProgramArguments"]


def test_changelog_lines_keep_only_the_range_and_the_ledger_words():
    text = "## 2.1.305\n- New hook event\n## 2.1.304\n- statusLine gets cost\n- UI polish\n## 2.1.303\n- hooks old\n"
    assert W.changelog_lines(text, "2.1.303", "2.1.304") == ["2.1.304: - statusLine gets cost"]


# ------------------------------------------------------------------ the orchestrator's side: the hook, "seen", the notice
import os  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402


def hook_output(repo):
    p = subprocess.run(["sh", str(W.HOOK), str(repo)], capture_output=True, text=True, timeout=10)
    assert p.returncode == 0, p.stderr
    return p.stdout


def red_ticket(repo, name, status="open — 自動起票"):
    (repo / "docs" / "bugs").mkdir(parents=True, exist_ok=True)
    path = repo / "docs" / "bugs" / name
    path.write_text(f"---\nlibrary: jsonui-cli\nstatus: {status}\n---\n# x\n")
    return path


def test_the_hook_names_a_new_red_ticket(tmp_path):
    red_ticket(tmp_path, "2026-10-20-other-bug.md")
    t = red_ticket(tmp_path, "2026-10-20-cc-dependency-watch-red.md")
    out = hook_output(tmp_path)
    assert t.name in out and "other-bug" not in out


def test_a_seen_or_old_ticket_and_no_ticket_say_nothing(tmp_path):
    assert hook_output(tmp_path) == ""                               # no docs/bugs at all
    (tmp_path / "docs" / "bugs").mkdir(parents=True)
    started = time.monotonic()
    assert hook_output(tmp_path) == ""                               # no tickets
    assert time.monotonic() - started < 1.0
    red_ticket(tmp_path, "2026-10-01-cc-dependency-watch-red.md", status="closed — 直した")
    t = red_ticket(tmp_path, "2026-10-20-cc-dependency-watch-red.md")
    assert t.name in hook_output(tmp_path)
    assert W.mark_seen(t) and not W.mark_seen(t)
    assert "status: seen" in t.read_text()
    assert hook_output(tmp_path) == ""


def test_the_hook_reads_the_ticket_the_watcher_writes(world):
    repo, *_ = world
    go(world, fake_cli(), fake_fetch("2.1.303"))
    go(world, fake_cli(help_text=HELP.replace("--plugin-dir <d>", "")), fake_fetch("2.1.303"))
    [ticket] = tickets(repo)
    assert ticket.name in hook_output(repo)
    W.mark_seen(ticket)
    assert hook_output(repo) == ""


def test_the_desktop_notice_names_the_ticket(tmp_path):
    t = tmp_path / "2026-10-20-cc-dependency-watch-red-2.md"
    assert f"docs/bugs/{t.name}" in W.notice_text(t)


def test_add_hook_merges_once_and_keeps_the_rest(tmp_path):
    f = tmp_path / ".claude" / "settings.local.json"
    f.parent.mkdir()
    f.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}, "hooks": {"Stop": [{"hooks": []}]}}))
    assert W.add_hook(f, tmp_path) and not W.add_hook(f, tmp_path)
    data = json.loads(f.read_text())
    assert data["permissions"] == {"allow": ["Bash(ls)"]} and "Stop" in data["hooks"]
    [entry] = data["hooks"]["UserPromptSubmit"]
    assert entry["hooks"][0]["command"].endswith(f"red_ticket_hook.sh {tmp_path}")


# ------------------------------------------------------------------ the throwaway session, against a fake CLI
FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, signal, subprocess, sys, time
args = sys.argv[1:]
settings = json.load(open(args[args.index("--settings") + 1]))
mode = os.environ.get("FAKE_MODE", "ok")
def fire(event, extra):
    for e in settings["hooks"].get(event, []):
        for h in e["hooks"]:
            payload = dict(session_id="s", transcript_path="t", cwd=os.getcwd(), hook_event_name=event, **extra)
            subprocess.run(h["command"], shell=True, input=json.dumps(payload), text=True,
                           env={**os.environ, "CLAUDE_PROJECT_DIR": os.getcwd()})
open(os.path.join(os.environ["FAKE_LOG"], "argv-%d" % time.time_ns()), "w").write(json.dumps(
    {"argv": args, "cwd": os.getcwd(), "config": os.environ.get("CLAUDE_CONFIG_DIR"),
     "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"), "leaked": sorted(k for k in os.environ if k.startswith("CLAUDE")
     and k not in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN"))}))
counting = "Count" in " ".join(args)
if counting:
    # the handler is set before the SessionStart hook runs: the watcher sends its SIGTERM once that hook has written,
    # and a handler set after it lost that race now and then (exit -15, no SessionEnd), even on an idle machine
    # "flaky": the second SIGTERM run ends without its SessionEnd (as 10-31's one sample did)
    counts = [f for f in os.listdir(os.environ["FAKE_LOG"]) if "Count" in open(os.path.join(os.environ["FAKE_LOG"], f)).read()]
    missed = mode == "flaky" and len(counts) == 2
    signal.signal(signal.SIGTERM, lambda *a: (None if missed else fire("SessionEnd", {"reason": "other"}), sys.exit(143)))
fire("SessionStart", {"source": "startup"})
leak = os.environ.get("FAKE_LEAK_DIR")
if leak and "Count" not in " ".join(args):
    # "foreign": another lane rewrites a watched file; "own": our session id reaches the user's real state
    body = "s-123 was here" if mode == "own" else "another lane's session 135b315a"
    with open(os.path.join(leak, "active.json"), "w") as f:
        f.write(body)
if mode == "nologin":
    fire("SessionEnd", {"reason": "other"})
    print(json.dumps({"type": "result", "is_error": True, "result": "Not logged in · Please run /login", "terminal_reason": "api_error",
                      "total_cost_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}))
    sys.exit(1)
if counting:
    time.sleep(30)
    sys.exit(0)
fire("UserPromptSubmit", {"prompt": "p", "permission_mode": "default"})
fire("SessionEnd", {"reason": "other"})
print(json.dumps({"type": "system", "subtype": "init", "session_id": "s-123",
                  "tools": ["Bash", "Edit", "AskUserQuestion", "mcp__srv__do"]}))
print("not json: a stray line")
print(json.dumps({"type": "result", "is_error": False, "result": "ok", "session_id": "s-123", "total_cost_usd": 0.01,
                  "usage": {"input_tokens": 5, "output_tokens": 1}}))
'''


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    cli = tmp_path / "fake-claude"
    cli.write_text(FAKE_CLI)
    cli.chmod(0o755)
    log = tmp_path / "log"
    log.mkdir()
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "the-parent-session")   # must not reach the throwaway session
    work = tmp_path / "work"
    work.mkdir()
    real = tmp_path / "real-state"      # stands for session-recovery and the rest: the guard reads only this
    real.mkdir()
    (real / "active.json").write_text("before")
    monkeypatch.setenv("FAKE_LEAK_DIR", str(real))
    monkeypatch.setattr(W, "default_watched", lambda: [real])
    return cli, log, work


def launched(log):
    return [json.loads(p.read_text()) for p in sorted(log.iterdir())]


def test_the_live_session_runs_isolated_and_sigterms_its_own_child_three_times(fake_claude):
    cli, log, work = fake_claude
    s = W.live_session(str(cli), work, token=lambda: "SECRET-TOKEN-123", watched=lambda: [work.parent / "real-state"])
    runs = launched(log)
    assert len(runs) == 1 + W.SIGTERM_RUNS == 4
    for r in runs:
        assert r["config"] == str(work / "config") and r["cwd"] == str(work / "cwd") and r["leaked"] == []
        # the token reaches the CLI through the child's environment only, never its argv
        assert r["token"] == "SECRET-TOKEN-123" and not any("SECRET-TOKEN" in a for a in r["argv"])
        assert r["argv"][:4] == ["--setting-sources", "", "--settings", str(work / "settings.json")]
    assert "CLAUDE_CODE_OAUTH_TOKEN" in s.hook_env                  # the hooks saw it, by name only
    on_disk = [f for f in work.rglob("*") if f.is_file() and b"SECRET-TOKEN" in f.read_bytes()]
    assert on_disk == []
    assert s.result["ok"] and s.result["cost_usd"] == 0.01 and s.result["usage"]["input_tokens"] == 5
    assert s.sigterm_runs == [{"exit": 143, "session_end": True}] * 3
    events = {h["hook_event_name"] for h in s.hook_inputs}
    assert events == {"SessionStart", "UserPromptSubmit", "SessionEnd"}
    assert "CLAUDE_PROJECT_DIR" in s.hook_env
    assert P.session_ran(P.Context(run=fake_cli(), session=s)) == {"ok": True}
    names = P.tool_names(P.Context(run=fake_cli(), session=s))
    assert names["tools"]["AskUserQuestion"] and not names["tools"]["Write"] and names["mcp_prefix"] is True


def test_a_lost_login_is_one_red_shape_and_no_second_run(fake_claude, monkeypatch):
    cli, log, work = fake_claude
    monkeypatch.setenv("FAKE_MODE", "nologin")
    s = W.live_session(str(cli), work, token=lambda: None, watched=lambda: [work.parent / "real-state"])
    assert len(launched(log)) == 1 and launched(log)[0]["token"] is None
    assert s.sigterm_runs == []
    assert P.session_ran(P.Context(run=fake_cli(), session=s)) == {
        "ok": False, "result": "Not logged in · Please run /login", "terminal_reason": "api_error"}


def test_one_sigterm_run_without_its_session_end_is_some_and_files_nothing(fake_claude, monkeypatch, world):
    """10-31: one SIGTERM run that missed its SessionEnd filed a ticket (2.1.311 misses it as often as 2.1.314). Three
    runs, one of them without: some, and some is no change; only none of the three is."""
    cli, log, work = fake_claude
    monkeypatch.setenv("FAKE_MODE", "flaky")
    s = W.live_session(str(cli), work, token=lambda: None, watched=lambda: [work.parent / "real-state"])
    assert [r["session_end"] for r in s.sigterm_runs] == [True, False, True]
    shape = P.sigterm_session_end(P.Context(run=fake_cli(), session=s))
    assert shape == {"exited": "all", "session_end": "some"}
    repo, state, _temp, notified = world
    state.mkdir()
    (state / "shapes.json").write_text(json.dumps({"sigterm_session_end": {"exited": True, "session_end": True}}))  # 10-27's
    got = {"v": shape}
    monkeypatch.setitem(P.PROBES, "sigterm_session_end", lambda ctx: got["v"])
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert "sigterm_session_end" not in r["changed"] and tickets(repo) == []
    got["v"] = {"exited": "all", "session_end": "none"}
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert "sigterm_session_end" in r["changed"] and len(tickets(repo)) == 1


@pytest.mark.parametrize("old,new,is_worse", [
    ("all", "some", False), ("some", "all", False), (True, "all", False), (True, "some", False),
    ("some", "none", True), ("all", "none", True), (True, "none", True), ("unseen", "none", False),
    ({"session_end": True}, {"session_end": "some"}, False), ({"session_end": True}, {}, True),
])
def test_a_sampled_probe_is_worse_only_at_none(old, new, is_worse):
    assert W.worse(old, new, sampled=True) is is_worse
    assert P.SAMPLED == {"sigterm_session_end"}


def test_a_foreign_change_to_the_watched_state_passes_the_guard(fake_claude):
    cli, log, work = fake_claude      # FAKE_MODE ok: the fake rewrites active.json with another lane's id
    s = W.live_session(str(cli), work, token=lambda: None, watched=lambda: [work.parent / "real-state"])
    assert (work.parent / "real-state" / "active.json").read_text().startswith("another lane")
    assert s.result["leaks"] == [] and len(launched(log)) == 1 + W.SIGTERM_RUNS


def test_our_own_session_id_in_the_watched_state_stops_the_second_run(fake_claude, monkeypatch):
    cli, log, work = fake_claude
    monkeypatch.setenv("FAKE_MODE", "own")
    s = W.live_session(str(cli), work, token=lambda: None, watched=lambda: [work.parent / "real-state"])
    assert s.result["leaks"] == [str(work.parent / "real-state" / "active.json")]
    assert len(launched(log)) == 1 and s.sigterm_runs == []
    assert P.session_ran(P.Context(run=fake_cli(), session=s))["leaks"]


def test_our_temp_path_as_a_new_folder_name_is_a_leak(tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    before = W.watched_state([root])
    work = tmp_path / "cc-watch-x"
    (root / re.sub(r"[^A-Za-z0-9-]", "-", str(work))).mkdir()
    (root / "-Users-someone-else").mkdir()
    hits = W.own_traces(before, W.watched_state([root]), [str(work), re.sub(r"[^A-Za-z0-9-]", "-", str(work))])
    assert len(hits) == 1 and "cc-watch-x" in hits[0]


def test_the_printed_login_steps_never_put_the_token_in_an_argument():
    out = subprocess.run([sys.executable, str(W.HERE / "watch.py"), "token-help"], capture_output=True, text=True,
                         timeout=30).stdout
    assert out.strip() == W.TOKEN_HELP.strip()
    commands = re.findall(r"`([^`]*add-generic-password[^`]*)`", out)
    assert commands, out
    for c in commands:
        assert c.split()[-1] == "-w", c      # -w last, with no value: security asks for the token at a prompt


def test_a_lost_login_ticket_carries_the_login_steps(world):
    repo, *_ = world
    t = W.write_ticket(repo, "2026-10-20", "2.1.303", "2.1.303",
                       {"session_ran": ({"ok": True}, {"ok": False, "result": "Not logged in"})}, [])
    assert W.TOKEN_HELP in t.read_text()


# ------------------------------------------------------------------ the widened marks (the independent check's survey, 10-19)
@pytest.mark.parametrize("line", M.SURVEY)
def test_every_surveyed_shape_hits_a_mark(line):
    assert [k for k, rx in M.COMPILED.items() if rx.search(line)], line


@pytest.mark.parametrize("line", M.NOT_RELYING)
def test_prose_and_our_own_generic_names_hit_nothing(line):
    assert [k for k, rx in M.COMPILED.items() if rx.search(line)] == [], line


# ------------------------------------------------------------------ default-deny in the areas that face the CLI
def tree(tmp_path, files):
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return list(files)


ENTRY = {"id": "x", "name": "x", "relies_on": "x", "probe": "cli_flags", "impact": "x", "files": []}


def test_a_new_unmarked_file_in_a_facing_area_is_red(tmp_path):
    files = tree(tmp_path, {"jui_tools/jui_cli/viz/new_part.py": "VALUE = 1\n"})
    assert M.scan(tmp_path, files=files) == {}                             # the marks see nothing
    problems = L.check(tmp_path, ledger={"entries": []}, files=files)
    assert any("jui_tools/jui_cli/viz/new_part.py" in p and "not_relying with a reason" in p for p in problems), problems
    assert L.check(tmp_path, ledger={"entries": [], "not_relying": {"jui_tools/jui_cli/viz/new_part.py": "a constant"}},
                   files=files) == []
    assert L.check(tmp_path, ledger={"entries": [dict(ENTRY, files=["jui_tools/jui_cli/viz/new_part.py"])]},
                   files=files) == []


def test_a_not_relying_entry_with_no_reason_is_red(tmp_path):
    files = tree(tmp_path, {"plugins/jui-viz/README.txt": "hi\n"})
    problems = L.check(tmp_path, ledger={"entries": [], "not_relying": {"plugins/jui-viz/README.txt": " "}}, files=files)
    assert any("no reason" in p for p in problems), problems


def test_a_stale_not_relying_path_is_red(tmp_path):
    problems = L.check(tmp_path, ledger={"entries": [], "not_relying": {"jui_tools/jui_cli/viz/gone.py": "was a helper"}},
                       files=[])
    assert any("gone.py" in p and "does not exist" in p for p in problems), problems


def test_a_file_in_both_lists_is_red(tmp_path):
    files = tree(tmp_path, {"jui_tools/jui_cli/viz/web/vendor/lib.js": "x\n"})
    led = {"entries": [dict(ENTRY, files=["jui_tools/jui_cli/viz/web/vendor/lib.js"])],
           "not_relying": {"jui_tools/jui_cli/viz/web/vendor/": "third-party"}}
    problems = L.check(tmp_path, ledger=led, files=files)
    assert any("both in a ledger entry and in not_relying" in p for p in problems), problems


def test_the_real_ledger_decides_every_facing_file():
    led = L.load()
    facing = [f for f in M.tracked_files(ROOT) if M.FACING.search(f)]
    assert facing and all(f in L.listed(led) or any(f == p or (p.endswith("/") and f.startswith(p))
                                                    for p in led["not_relying"]) for f in facing)


def test_the_agents_probe_reads_the_json_option():
    run = lambda argv: (0, "Options:\n  --json  print JSON\n") if argv == ["agents", "--help"] else (1, "")  # noqa: E731
    assert P.agents_cli(P.Context(run=run)) == {"exit": 0, "json": True}


def test_the_bg_stop_probe_reads_the_stop_help_and_the_bg_flag():
    def run(argv):
        return {("stop", "--help"): (0, "Usage: claude stop <id>\n"), ("--help",): (0, "Options:\n  --bg, --background  go\n")}.get(tuple(argv), (1, ""))
    assert P.bg_stop(P.Context(run=run)) == {"exit": 0, "takes_id": True, "bg_flag": True}
    assert P.bg_stop(P.Context(run=lambda argv: (1, ""))) == {"exit": 1, "takes_id": False, "bg_flag": False}


def test_an_untracked_plant_in_a_facing_area_is_red(tmp_path):
    """A file not yet added to git is seen too (git ls-files --others --exclude-standard), so the local suite is red
    before the commit, not only CI after it; an ignored file is not a file of the repository."""
    git = lambda *a: subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, text=True, check=True)  # noqa: E731
    git("init", "-q")
    (tmp_path / ".gitignore").write_text("*.pyc\n")
    tree(tmp_path, {"jui_tools/jui_cli/viz/planted_helper.py": "VALUE = 1\n", "jui_tools/jui_cli/viz/cache.pyc": "x"})
    assert "jui_tools/jui_cli/viz/planted_helper.py" in M.tracked_files(tmp_path)
    assert "jui_tools/jui_cli/viz/cache.pyc" not in M.tracked_files(tmp_path)
    problems = L.check(tmp_path, ledger={"entries": []})
    assert any("planted_helper.py" in p and "not_relying with a reason" in p for p in problems), problems


# ------------------------------------------------------------------ install: the installed copy, state outside it
class FakeLaunchctl:
    def __init__(self):
        self.calls = []

    def __call__(self, argv):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0)


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("JSONUI_CLI_DIR", raising=False)
    monkeypatch.delenv("JSONUI_INSTALL_DIR", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    home = tmp_path / "home" / ".jsonui-cli"
    here = home / "jui_tools" / "tools" / "cc_watch"
    here.mkdir(parents=True)
    work = tmp_path / "resource" / "jsonui-cli"
    work.mkdir(parents=True)
    return home, here, work


def test_install_from_a_worktree_is_refused(installed, tmp_path, capsys):
    home, _here, work = installed
    worktree = tmp_path / "resource" / "wt" / "some-branch" / "jui_tools" / "tools" / "cc_watch"
    worktree.mkdir(parents=True)
    fake = FakeLaunchctl()
    rc = W.install(work, W.default_state(), True, here=worktree, target=tmp_path / "agent.plist", launchctl=fake)
    assert rc == 2 and fake.calls == [] and not (tmp_path / "agent.plist").exists()
    assert "run the one bootstrap installed" in capsys.readouterr().err


def test_install_from_the_installed_copy_runs_it_with_live(installed, tmp_path):
    home, here, work = installed
    fake = FakeLaunchctl()
    target = tmp_path / "agent.plist"
    assert W.install(work, W.default_state(), True, here=here, target=target, launchctl=fake) == 0
    agent = plistlib.loads(target.read_bytes())
    args = agent["ProgramArguments"]
    assert args[1] == str(here / "watch.py") and args[args.index("--repo") + 1] == str(work) and args[-1] == "--live"
    assert fake.calls and fake.calls[0][:2] == ["launchctl", "bootstrap"]


def test_the_install_dir_follows_bootstrap(installed, tmp_path, monkeypatch):
    home, _here, _work = installed
    assert W.install_dir() == home
    monkeypatch.setenv("JSONUI_INSTALL_DIR", str(tmp_path / "base"))
    assert W.install_dir() == tmp_path / "base" / "jsonui-cli"
    monkeypatch.setenv("JSONUI_CLI_DIR", str(tmp_path / "exact"))
    assert W.install_dir() == tmp_path / "exact"


def test_the_default_state_is_outside_the_install_dir(installed, tmp_path, monkeypatch):
    home, here, work = installed
    assert not W._under(W.default_state(), home)
    assert W.default_state() == tmp_path / "home" / ".local" / "state" / "cc-dependency-watch"
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert W.default_state() == tmp_path / "xdg" / "cc-dependency-watch"
    fake = FakeLaunchctl()
    assert W.install(work, home / "state", True, here=here, target=tmp_path / "a.plist", launchctl=fake) == 2


def test_the_repo_must_be_given_and_is_not_the_install_dir(installed, tmp_path):
    home, here, _work = installed
    fake = FakeLaunchctl()
    assert W.install(home, W.default_state(), True, here=here, target=tmp_path / "a.plist", launchctl=fake) == 2
    p = subprocess.run([sys.executable, str(W.HERE / "watch.py"), "print-plist"], capture_output=True, text=True,
                       timeout=30)
    assert p.returncode == 2 and "--repo" in p.stderr


def test_the_hook_finds_the_repo_by_its_absolute_path_from_any_working_folder(tmp_path, monkeypatch):
    """The orchestrator's session starts in another project: the written command must not depend on the working folder, and a
    folder name with a space must survive the shell."""
    repo = tmp_path / "my repo" / "jsonui-cli"
    t = red_ticket(repo, "2026-10-20-cc-dependency-watch-red.md")
    elsewhere = tmp_path / "JsonUI-Agents"
    (elsewhere / ".claude").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "my repo")
    settings = elsewhere / ".claude" / "settings.local.json"
    assert W.add_hook(settings, Path("jsonui-cli"))                       # relative, from where cd stands
    [entry] = json.loads(settings.read_text())["hooks"]["UserPromptSubmit"]
    command = entry["hooks"][0]["command"]
    assert str(repo.resolve()) in command.replace("'", "")
    monkeypatch.chdir(elsewhere)
    p = subprocess.run(command, shell=True, cwd=elsewhere, capture_output=True, text=True, timeout=10,
                       env={k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"})
    assert p.returncode == 0 and t.name in p.stdout, (p.stdout, p.stderr)
    assert not W.add_hook(settings, repo)                                 # the same hook, absolute or relative


# ------------------------------------------------------------------ only a move toward worse is filed
# (ticket 2026-10-23-cc-dependency-watch-red: the transcript probes count what this machine happened to do in the window,
# and their shapes went back and forth on 10-22 and 10-23 with nothing broken; each move filed a ticket)


@pytest.mark.parametrize("old,new,is_worse", [
    ("all", "some", True), ("some", "none", True), ("all", "none", True), (True, False, True),
    ("seen", "none", True), ({"a": "all"}, {}, True), ({"a": "x"}, {"a": "y"}, True), ({"a": 1}, None, True),
    ("some", "all", False), ("none", "all", False), (False, True, False), ("none", "seen", False),
    ("unseen", "all", False), ("all", "unseen", False), ("unseen", "seen", False), ("seen", "unseen", False),
    (None, {"a": "all"}, False), ({"a": "all"}, {"a": "all", "b": "some"}, False), ("all", "all", False),
])
def test_worse_is_a_move_toward_broken_only(old, new, is_worse):
    assert W.worse(old, new) is is_worse


def test_the_moves_of_10_23_are_not_worse():
    """The four probes the ticket of 10-23 named, as the watcher saved them that morning."""
    moves = {
        "auto_mode_denial": ({"known": "unseen", "no_verdict": "unseen", "reason": "unseen"},
                             {"known": "all", "no_verdict": "seen", "reason": "all"}),
        "skill_tool_shape": (None, {"forked": "seen", "input_skill": "all", "result_known": "all"}),
        "talk_msg_id": ({"both_sides": False, "origin_has_msg_id": True, "result_has_msg_id": True, "uuid_like": "all"},
                        {"both_sides": True, "origin_has_msg_id": True, "result_has_msg_id": True, "uuid_like": "all"}),
    }
    assert {k: W.worse(*v) for k, v in moves.items()} == dict.fromkeys(moves, False)


def test_a_better_day_is_logged_and_files_nothing_a_worse_one_is_filed(world, monkeypatch):
    repo, state, _temp, notified = world
    shape = {"v": {"known": "unseen"}}
    monkeypatch.setitem(P.PROBES, "auto_mode_denial", lambda ctx: dict(shape["v"]))
    go(world, fake_cli(), fake_fetch("2.1.303"))                       # the baseline
    shape["v"] = {"known": "all"}                                      # seen for the first time: better
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert r["changed"] == [] and r["improved"] == ["auto_mode_denial"] and tickets(repo) == [] and notified == []
    assert json.loads((state / "shapes.json").read_text())["auto_mode_denial"] == {"known": "all"}   # the new baseline
    shape["v"] = {"known": "some"}                                     # a wording the reader does not know: worse
    r = go(world, fake_cli(), fake_fetch("2.1.303"))
    assert r["changed"] == ["auto_mode_denial"] and len(tickets(repo)) == 1 and len(notified) == 1


# ------------------------------------------------------------------ lists in a shape, and a run that crashes
# (ticket 2026-12-14-cc-watch-list-shape-crash-is-silent: a list leaf reached the rank lookup and the run of 12-11
# ended in TypeError, filing nothing)
@pytest.mark.parametrize("old,new,is_worse", [
    # a list of things seen: an element gone is worse, one only added is not (transcript_shape's depth)
    ({"files": True, "blocks_seen": ["text", "tool_use"]}, {"files": True, "blocks_seen": ["text"]}, True),
    ({"files": True, "blocks_seen": ["text"]}, {"files": True, "blocks_seen": ["text", "tool_use"]}, False),
    # a list of problems (_PROBLEM_LISTS): one more is worse, one fewer is not (price_table_models' depth)
    ({"responses": True, "unpriced": []}, {"responses": True, "unpriced": ["model-new"]}, True),
    ({"responses": True, "unpriced": ["model-a", "model-b"]}, {"responses": True, "unpriced": ["model-a"]}, False),
    # a list under a name not in the table follows the general rule
    ({"other": ["a", "b"]}, {"other": ["a"]}, True),
    ({"other": ["a"]}, {"other": ["a", "b"]}, False),
    # the ticket's two calls, at the top (no key)
    (["a", "b"], ["a"], True),
    (["a"], ["a", "b"], False),
    # unhashable elements compare by ==
    ([{"k": 1}, {"k": 2}], [{"k": 1}], True),
])
def test_a_list_is_worse_by_the_side_it_loses(old, new, is_worse):
    assert W.worse(old, new) is is_worse


def test_a_list_in_a_sampled_probe_follows_the_list_rule():
    assert W.worse({"seen": ["a", "b"]}, {"seen": ["a"]}, sampled=True) is True
    assert W.worse({"seen": ["a"]}, {"seen": ["a", "b"]}, sampled=True) is False
    assert W.worse({"unpriced": []}, {"unpriced": ["m"]}, sampled=True) is True


def test_the_problem_lists_are_the_list_probes_of_problems():
    assert W._PROBLEM_LISTS == {"unpriced"}


def _crash_in_compare(monkeypatch):
    def boom(*a, **k):
        raise TypeError("unhashable type: 'list'\nsecond line")
    monkeypatch.setattr(W, "worse", boom)


def test_a_run_that_crashes_files_a_ticket_and_keeps_the_saved_shapes(world, monkeypatch):
    repo, state, temp, notified = world
    go(world, fake_cli(), fake_fetch("2.1.303"))                       # the baseline
    before = (state / "shapes.json").read_bytes()
    renamed = HELP.replace("-n, --name <name>", "--title <name>")     # a moved shape, so the comparison runs
    _crash_in_compare(monkeypatch)
    with pytest.raises(TypeError):
        go(world, fake_cli(help_text=renamed), fake_fetch("2.1.303"))
    [ticket] = tickets(repo)
    assert "-cc-dependency-watch-red" in ticket.name and "crashed" in ticket.name   # the hook's glob names it
    assert notified == [ticket]
    text = ticket.read_text()
    assert "compare" in text and "TypeError" in text and "unhashable type: 'list'" in text
    assert "second line" not in text and "status: open" in text
    assert (state / "shapes.json").read_bytes() == before
    last = json.loads((state / "watch.log").read_text().splitlines()[-1])
    assert last["crashed"] == {"stage": "compare", "type": "TypeError", "line": "unhashable type: 'list'"}
    assert last["ticket"] == str(ticket)
    assert list(temp.iterdir()) == []


def test_a_crash_whose_notice_fails_still_raises_the_first_exception(world, monkeypatch):
    repo, state, _temp, _notified = world
    go(world, fake_cli(), fake_fetch("2.1.303"))
    renamed = HELP.replace("-n, --name <name>", "--title <name>")
    _crash_in_compare(monkeypatch)
    def failing_notify(ticket):
        raise OSError("no notifier")
    with pytest.raises(TypeError):
        W.run(repo, state, live=False, runner=fake_cli(help_text=renamed), fetch=fake_fetch("2.1.303"),
              notify=failing_notify)
    last = json.loads((state / "watch.log").read_text().splitlines()[-1])
    assert last["crashed"]["stage"] == "compare" and "OSError" in last["ticket_failed"]


def test_a_crash_in_the_session_names_the_probes_stage(world):
    repo, state, _temp, notified = world
    def failing(cli, work):
        raise RuntimeError("no login")
    with pytest.raises(RuntimeError):
        W.run(repo, state, live=True, runner=fake_cli(), fetch=fake_fetch("2.1.303"),
              notify=lambda t: notified.append(t) or [], session_maker=failing)
    [ticket] = tickets(repo)
    assert "probes" in ticket.read_text() and notified == [ticket]
    assert not (state / "shapes.json").exists()


@pytest.mark.parametrize("old,new,is_worse", [
    (["a"], "seen", True),              # a list became a word
    ("all", ["a"], True),               # a word became a list
    (["a"], {"error": "x"}, True),      # a list became an error shape
    (["a"], "unseen", False),           # no evidence either way
])
def test_a_list_on_one_side_only_is_a_changed_value(old, new, is_worse):
    assert W.worse(old, new) is is_worse
    assert W.worse({"k": old}, {"k": new}) is is_worse          # at a dict's depth too


def test_a_list_on_one_side_only_in_a_sampled_probe():
    assert W.worse({"k": ["a"]}, {"k": "none"}, sampled=True) is True
    assert W.worse({"k": "unseen"}, {"k": ["a"]}, sampled=True) is False


def test_the_crash_ticket_reads_the_runs_clock(world, monkeypatch):
    import datetime as dt
    repo, state, _temp, _notified = world
    go(world, fake_cli(), fake_fetch("2.1.303"))
    _crash_in_compare(monkeypatch)
    renamed = HELP.replace("-n, --name <name>", "--title <name>")
    when = dt.datetime(2031, 5, 6, 7, 8)
    with pytest.raises(TypeError):
        W.run(repo, state, live=False, runner=fake_cli(help_text=renamed), fetch=fake_fetch("2.1.303"),
              notify=lambda t: [], now=when)
    [ticket] = tickets(repo)
    assert ticket.name.startswith("2031-05-06-") and "reported_at: 2031-05-06 07:08" in ticket.read_text()
