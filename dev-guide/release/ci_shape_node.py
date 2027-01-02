#!/usr/bin/env python3
"""The node run-suites.sh gives the python suite in CI's shape: the one ci.yml's python-suite installs.

The plural table's test compares it with node's Intl, and Intl's rules are those of the CLDR node was built with. That
is the build's, not the version's: the official node 26.15.1 has CLDR 48.0 and Homebrew's 26.15.1 (its own ICU) has
49.0. The test skips on another CLDR than the table's, and the collection census refuses the skip, so this leg was red
on a machine whose PATH has Homebrew's node (ticket jui-tools-plural-table-cldr-48-skips-on-node-with-cldr-49).

The version is written once, in .github/python-suite.node-version: ci.yml reads it (setup-node's node-version-file) and
so does this. The official build for this machine is looked for in $JSONUI_CI_NODE_DIR, else in
~/resource/triage-gate/node-v<version>. Nothing is downloaded here, and the machine's own node is left as it is.

    ci_shape_node.py <checkout>     prints the directory to put first on PATH

Exit 1, with how to put it there in one line, when it is absent, of another version, or of another CLDR than the table's.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

VERSION_FILE = ".github/python-suite.node-version"
TABLE = "jui_tools/jui_cli/viz/plural_rules.json"


def how_to(version: str, home: Path) -> str:
    arch = {"arm64": "arm64", "aarch64": "arm64"}.get(platform.machine(), "x64")
    name = f"node-v{version}-{'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}.tar.gz"
    return (f"put it there: download https://nodejs.org/dist/v{version}/{name}, check its sha256 against SHASUMS256.txt "
            f"beside it, then: mkdir -p {home} && tar xzf {name} -C {home} --strip-components=1")


def find(checkout: Path, environ=os.environ) -> tuple[Path | None, str]:
    """(the bin directory, "") or (None, what is wrong and how to put it right)."""
    version = (checkout / VERSION_FILE).read_text(encoding="utf-8").strip()
    table = json.loads((checkout / TABLE).read_text(encoding="utf-8"))["cldr"]
    home = Path(environ.get("JSONUI_CI_NODE_DIR") or Path.home() / "resource" / "triage-gate" / f"node-v{version}")
    node = home / "bin" / "node"
    if not node.is_file():
        return None, f"no node at {node} (CI's is {version}) — {how_to(version, home)}"
    run = subprocess.run([str(node), "-p", "process.versions.node + ' ' + process.versions.cldr"], capture_output=True,
                         text=True)
    if run.returncode != 0 or len(run.stdout.split()) != 2:
        return None, f"{node} does not run: {(run.stderr or run.stdout).strip()[:200]} — {how_to(version, home)}"
    got, cldr = run.stdout.split()
    if got != version:
        return None, f"{node} is {got}, CI's is {version} — {how_to(version, home)}"
    if cldr != table:
        return None, (f"{node} has CLDR {cldr}, the plural table {table} — {how_to(version, home)} (an official build "
                      f"with another CLDR than the table's: {VERSION_FILE} and {TABLE} change together)")
    return node.parent, ""


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: ci_shape_node.py <checkout>", file=sys.stderr)
        return 2
    found, why = find(Path(argv[0]))
    print(found if found else why)
    return 0 if found else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
