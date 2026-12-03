"""jui-viz installed twice (the plugin and `jui viz relay install`): each session runs two channel.py, and the CLI hands
text only to the one named at launch (ticket 2026-12-03-viz-two-channels-per-session-picks-wrong-one). The channel a
prompt goes to, and the one the launch is told by, is the one the launch names, whichever said hello last; doctor and
the page say it is in twice and never suggest relay install while the plugin is there.

No process is read or started here: the argv comes from a stand-in reader, the pids are random numbers."""

from __future__ import annotations

import random

import pytest

from jui_cli.commands import viz_cmd
from jui_cli.viz import server as viz_server
from jui_cli.viz.ingest import World
from jui_cli.viz.permissions import PermissionBook
from jui_cli.viz.sources import launch
from jui_cli.viz.state import VizState

DEV = "--dangerously-load-development-channels"


def _world(argv: list[str], order: tuple[str, ...]):
    world = World(VizState())
    world.apply_hook({"hook_event_name": "SessionStart", "session_id": "s1", "cwd": "/w"}, 1)
    ids = {}
    for i, via in enumerate(order):
        ids[via] = world.perms.channels[world.channel_hello(None, None, "s1", 2 + i, ["prompt"], via)]
    world.read_argv = lambda pid: list(argv)
    pid = random.randint(10**6, 4 * 10**6)
    world.apply_agents_list([{"sessionId": "s1", "pid": pid, "procStart": f"t{random.random()}", "cwd": "/w", "entrypoint": "cli"}], 10)
    return world, ids


@pytest.mark.parametrize("order", [("plugin", "mcp"), ("mcp", "plugin")])
def test_a_channels_launch_goes_to_the_plugin_channel_whichever_said_hello_last(order):
    world, ids = _world(["claude", "--channels", "plugin:jui-viz@jsonui", "-n", "x"], order)
    assert world.launch_of("s1") == "channels"
    assert world.prompt_channel("s1") is ids["plugin"]
    assert world.prompt_refusal("s1") is None
    assert world.send_prompt("s1", "hello", 20) is None
    assert [m["text"] for m in ids["plugin"].inbox] == ["hello"] and ids["mcp"].inbox == []


@pytest.mark.parametrize("order", [("plugin", "mcp"), ("mcp", "plugin")])
def test_a_server_launch_goes_to_the_mcp_channel(order):
    world, ids = _world(["claude", DEV, "server:jui-viz"], order)
    assert world.launch_of("s1") == "dev"
    assert world.send_prompt("s1", "hi", 20) is None
    assert [m["text"] for m in ids["mcp"].inbox] == ["hi"] and ids["plugin"].inbox == []


def test_with_no_channel_named_the_last_seen_is_kept():
    """Nothing in the argv names either: as before, the most recently seen (and the launch says why it cannot take one)."""
    world, ids = _world(["claude"], ("plugin", "mcp"))
    assert world.prompt_channel("s1") is ids["mcp"]
    assert world.launch_of("s1") == "no-flag"


def test_the_book_alone_picks_the_named_via_and_falls_back():
    book = PermissionBook()
    a = book.hello("s", 1, True, "plugin")
    b = book.hello("s", 2, True, "mcp")
    old = book.hello("s", 3, True, None)
    assert book.prompt_channel("s") is old
    assert book.prompt_channel("s", {"plugin"}) is a
    assert book.prompt_channel("s", {"mcp"}) is b
    assert book.prompt_channel("s", {"plugin", "mcp"}) is b
    assert book.prompt_channel("s", set()) is old
    assert book.prompt_channel("other", {"plugin"}) is None


def test_named_vias_reads_both_flags():
    v = launch.named_vias
    assert v(["claude", "--channels", "plugin:jui-viz@jsonui"]) == {"plugin"}
    assert v(["claude", f"{DEV}=server:jui-viz"]) == {"mcp"}
    assert v(["claude", DEV, "plugin:jui-viz@jsonui", "server:jui-viz"]) == {"plugin", "mcp"}
    assert v(["claude", "--channels", "plugin:jui-viz@other", "plugin:x@jsonui"]) == set()
    assert v(["claude"]) == set() and v(None) == set() and v([]) == set()


def test_doctor_says_installed_twice_and_never_suggests_relay_install_with_the_plugin():
    ok, text = viz_cmd._relay_row(True, "jui-viz@jsonui")
    assert not ok and "twice" in text and "jui viz relay uninstall" in text
    ok, text = viz_cmd._relay_row(False, "jui-viz@jsonui")
    assert ok and "relay install" not in text and "jui-viz@jsonui" in text
    ok, text = viz_cmd._relay_row(None, "jui-viz@jsonui")
    assert ok and "unknown" in text
    # no plugin: as before
    assert viz_cmd._relay_row(False, None) == (True, "permission relay: not registered (jui viz relay install)")
    assert viz_cmd._relay_row(True, None) == (True, "permission relay: registered")


def test_the_server_slice_says_whether_the_plugin_is_enabled(monkeypatch):
    from jui_cli.viz import hooks_installer

    class Ctx:
        version, port = "x", 1

    monkeypatch.setattr(hooks_installer, "plugin_enabled", lambda data=None: "jui-viz@jsonui")
    assert viz_server.server_slice(Ctx(), 0)["plugin"] is True
    monkeypatch.setattr(hooks_installer, "plugin_enabled", lambda data=None: None)
    assert viz_server.server_slice(Ctx(), 0)["plugin"] is False
