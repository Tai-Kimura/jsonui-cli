"""The committed conformance/manifest.json was generated from the definitions
that are committed beside it.

`generatedFrom` in conformance/manifest.json is the sha256 of
shared/core/attribute_definitions.json at the time `jui conformance generate`
last ran. A commit that edits the definitions without regenerating leaves the
manifest naming an older file. test_conformance_generator.py cannot see that:
it regenerates into a temporary directory and checks what it wrote, never the
committed manifest. Until now only CI's "Fixture freshness" job (and the
fixture-freshness segment of run-suites) noticed, after the push.

This reads the two committed files and compares them, so the local pytest run
says the same thing first. No network, no Gradle, no regeneration.
"""

import json
from pathlib import Path

from jui_cli.conformance.fixture_generator import _sha256_file

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFINITIONS = REPO_ROOT / "shared" / "core" / "attribute_definitions.json"
MANIFEST = REPO_ROOT / "conformance" / "manifest.json"


def test_committed_manifest_names_the_committed_definitions():
    generated_from = json.loads(MANIFEST.read_text(encoding="utf-8")).get("generatedFrom")
    current = _sha256_file(DEFINITIONS)
    assert generated_from == current, (
        f"conformance/manifest.json generatedFrom is {generated_from!r}, but "
        f"shared/core/attribute_definitions.json hashes to {current!r}. The "
        "definitions changed without regenerating the conformance suite: run "
        "`jui conformance generate` (and `jui generate attr-bindings --lang all`, "
        "without --out) and commit what changes under conformance/ and "
        "build/attr_codegen/manifest.json with the definitions."
    )
