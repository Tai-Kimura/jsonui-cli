"""The committed build/attr_codegen/manifest.json names what the emitters write now.

SwiftJsonUI and KotlinJsonUI CI check their vendored attribute tables against
this manifest at a pinned jsonui-cli ref. A change to an emitter (or to the
definitions) without `jui generate attr-bindings --lang all` leaves it naming
the old output; CI's "manifest committed and current" step saw that only after
the push (Button / View animation's nested TypeValue, 6c85dceeb, was committed
with the manifest still naming the refused `Type`).

This emits into a temporary directory and compares every file's sha256, and
the definitions' sha256, with the committed manifest. No network, no build.
"""

import hashlib
import json
import tempfile
from argparse import Namespace
from pathlib import Path

from jui_cli.commands.generate_cmd import _cmd_generate_attr_bindings

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = REPO_ROOT / "build" / "attr_codegen" / "manifest.json"
DEFINITIONS = REPO_ROOT / "shared" / "core" / "attribute_definitions.json"
REGENERATE = (
    "run `jui generate attr-bindings --lang all` (without --out) and commit "
    "build/attr_codegen/manifest.json with the change"
)


def test_committed_manifest_names_what_the_emitters_write():
    committed = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert committed["source"]["sha256"] == hashlib.sha256(DEFINITIONS.read_bytes()).hexdigest(), (
        f"build/attr_codegen/manifest.json names other definitions: {REGENERATE}"
    )
    with tempfile.TemporaryDirectory() as tmp:
        assert _cmd_generate_attr_bindings(Namespace(lang="all", out=tmp, definitions=None)) == 0
        emitted = {
            p.relative_to(tmp).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(tmp).rglob("*")
            if p.is_file()
        }
    stale = sorted(k for k in set(emitted) | set(committed["files"]) if emitted.get(k) != committed["files"].get(k))
    assert not stale, f"build/attr_codegen/manifest.json differs from the emit in {stale}: {REGENERATE}"
