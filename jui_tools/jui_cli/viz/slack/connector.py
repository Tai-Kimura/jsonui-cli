"""``claude -p`` reading through one claude.ai connector with its read tools only (design 2026-11-02 §9.7, §9.14.2).

Measured 12-01 (a temporary CLAUDE_CONFIG_DIR, a fake MCP server with one read and two write tools):
  * ``--allowedTools <server>`` (the server's name alone) lets every tool of it run, the write tools too;
  * an allow by name loses to a broad allow in the person's settings, even with ``--permission-mode dontAsk``;
  * a tool named in ``--disallowedTools`` is gone from the session's tool list, whatever the settings say.
So: dontAsk, the read tools allowed by name, the server's other tools refused by name, ``--tools ""`` (no Bash, no
Write, no WebFetch), and the stream-json init read before the model does anything: a missing read tool, a tool of the
server that is neither allowed nor refused (one the connector gained since the list was written), or any built-in tool
stops the run.

The person's claude.ai login is used (the connector is theirs); no key of the intake is passed to claude.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_SEC = 900.0


class ConnectorError(Exception):
    pass


@dataclass(frozen=True)
class Tools:
    server: str                  # "mcp__claude_ai_Gmail"
    label: str                   # "Gmail", in the messages
    read: tuple[str, ...]        # bare tool names
    denied: tuple[str, ...]

    def full(self, names) -> list[str]:
        return [f"{self.server}__{n}" for n in names]


def permission_args(tools: Tools) -> list[str]:
    return ["--permission-mode", "dontAsk", "--tools", "",
            "--allowedTools", ",".join(tools.full(tools.read)),
            "--disallowedTools", ",".join(tools.full(tools.denied))]


def check_tools(listed, tools: Tools) -> None:
    """The init's tool list, before the model has done anything."""
    if not isinstance(listed, list):
        raise ConnectorError("claude printed no tool list")
    mine = {t for t in listed if isinstance(t, str) and t.startswith(tools.server + "__")}
    missing = [n for n in tools.read if f"{tools.server}__{n}" not in mine]
    if missing:
        raise ConnectorError(f"the {tools.label} connector has no {', '.join(missing)} (connect {tools.label} again on claude.ai)")
    known = set(tools.full(tools.read)) | set(tools.full(tools.denied))
    unknown = sorted(t.split("__")[-1] for t in mine - known)
    if unknown:
        raise ConnectorError(f"the {tools.label} connector has tools this fetch does not know: {', '.join(unknown)}; not run")
    builtin = sorted(t for t in listed if isinstance(t, str) and not t.startswith("mcp__"))
    if builtin:
        raise ConnectorError("claude offered built-in tools: " + ", ".join(builtin[:5]) + "; not run")


def argv(command: str, prompt: str, tools: Tools, model: str | None) -> list[str]:
    out = [command, "-p", prompt, "--output-format", "stream-json", "--verbose", *permission_args(tools)]
    if model:
        out += ["--model", model]
    return out


def run(args: list[str], cwd: Path, tools: Tools, popen=subprocess.Popen, timeout: float = TIMEOUT_SEC) -> str:
    """The result's text. Stops claude as soon as its init shows a tool it should not have."""
    try:
        proc = popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     text=True, cwd=str(cwd))
    except OSError as exc:
        raise ConnectorError(str(exc)) from None
    timer = threading.Timer(timeout, proc.kill)
    timer.daemon = True
    timer.start()
    result, checked, refused = None, False, None
    try:
        for line in proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "system" and event.get("subtype") == "init" and not checked:
                checked = True
                try:
                    check_tools(event.get("tools"), tools)
                except ConnectorError as exc:
                    refused = exc
                    proc.kill()
                    break
            elif event.get("type") == "result":
                if not checked:
                    refused = ConnectorError("claude printed no tool list")
                    proc.kill()
                    break
                result = event
    finally:
        timer.cancel()
        try:
            proc.stdout.close()
        except Exception:  # noqa: BLE001
            pass
        code = proc.wait()
    if refused is not None:
        raise refused
    if result is None:
        raise ConnectorError(f"claude exited {code} without an answer" if code else "claude gave no answer")
    if result.get("is_error"):
        raise ConnectorError(f"claude: {str(result.get('result') or result.get('subtype') or 'error')[:200]}")
    text = result.get("result")
    if not isinstance(text, str):
        raise ConnectorError("no result text")
    return text


_ARRAY = re.compile(r"\[[\s\S]*\]")


def json_array(text: str) -> list[dict]:
    m = _ARRAY.search(text)
    if not m:
        raise ConnectorError("no JSON array in the answer")
    try:
        items = json.loads(m.group(0))
    except ValueError:
        raise ConnectorError("the array is not JSON") from None
    if not isinstance(items, list):
        raise ConnectorError("not an array")
    return [i for i in items if isinstance(i, dict)]
