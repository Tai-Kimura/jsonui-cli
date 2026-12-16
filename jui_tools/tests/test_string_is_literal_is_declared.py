"""stringIsLiteral (ticket jui-string-number-attributes-read-as-numbers, 2.6.18).

A decimal string on a number-typed attribute reads as the number it spells,
unless the declaration says `stringIsLiteral: true`. An attribute typed both
number and string is the one where that choice is open, so it must make it
out loud: true or false, never left to a default. fontWeight's strings are
names ("bold", "600") on every section that declares it; weight's "2" is 2.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFINITIONS = ROOT / "shared" / "core" / "attribute_definitions.json"
VECTORS = ROOT / "shared" / "core" / "numeric_string_vectors.json"
RUBY = ROOT / "shared" / "core" / "numeric_string.rb"


def _types(spec: dict) -> list:
    t = spec.get("type")
    return t if isinstance(t, list) else [t]


def _walk(path: str, name: str, spec):
    """A declaration and the ones nested in it (an object's properties, an array's items): TabView tabs[].badge."""
    if not isinstance(spec, dict):
        return
    if "type" in spec:
        yield path, name, spec
    for key, inner in (spec.get("properties") or {}).items():
        yield from _walk(f"{path}.{name}", key, inner)
    items = spec.get("items")
    if isinstance(items, dict):
        if "type" in items:
            yield f"{path}.{name}[]", name, items
        for key, inner in (items.get("properties") or {}).items():
            yield from _walk(f"{path}.{name}[]", key, inner)


def _declarations():
    for section, attrs in json.loads(DEFINITIONS.read_text(encoding="utf-8")).items():
        if not isinstance(attrs, dict):
            continue
        for name, spec in attrs.items():
            yield from _walk(section, name, spec)


def test_every_number_and_string_attribute_says_whether_its_strings_are_literal():
    open_choice = [(s, n, spec.get("stringIsLiteral")) for s, n, spec in _declarations()
                   if "number" in _types(spec) and "string" in _types(spec)]
    assert open_choice, "no attribute is typed both number and string: the check below would pass on nothing"
    unsaid = [(s, n) for s, n, v in open_choice if not isinstance(v, bool)]
    assert not unsaid, f"typed number and string, stringIsLiteral not written as true or false: {unsaid}"


def test_font_weight_strings_are_literal_on_every_section_and_weight_reads_as_a_number():
    font_weight = {s: spec.get("stringIsLiteral") for s, n, spec in _declarations() if n == "fontWeight"}
    assert set(font_weight) >= {"Label", "Button", "CheckBox", "IconLabel"}
    assert all(v is True for v in font_weight.values()), font_weight
    weight = {s: spec.get("stringIsLiteral") for s, n, spec in _declarations() if n == "weight"}
    assert weight == {"common": False}, weight
    badge = {s: spec.get("stringIsLiteral") for s, n, spec in _declarations() if n == "badge"}
    assert badge == {"TabView.tabs[]": True}, badge   # text on the tab: "0" and "007" are drawn as written


def test_string_is_literal_is_only_written_where_a_string_is_a_type():
    stray = [(s, n) for s, n, spec in _declarations() if "stringIsLiteral" in spec and "string" not in _types(spec)]
    assert not stray, f"stringIsLiteral on an attribute that takes no string: {stray}"


def test_the_vectors_and_the_ruby_reader_spell_one_pattern():
    vectors = json.loads(VECTORS.read_text(encoding="utf-8"))
    pattern = re.compile(vectors["pattern"])
    for case in vectors["accept"]:
        assert pattern.fullmatch(case["string"]), case
        assert float(case["string"]) == case["number"], case
        assert ("." not in case["string"]) == case["integral"], case
    for s in vectors["reject"]:
        assert not pattern.fullmatch(s), s
    # the Ruby reader's PATTERN is the vectors' pattern, anchored with \A \z
    ruby = RUBY.read_text(encoding="utf-8")
    body = vectors["pattern"].removeprefix("^").removesuffix("$")
    assert f"PATTERN = /\\A{body}\\z/" in ruby
