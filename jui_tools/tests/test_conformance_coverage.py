"""Tests for the attribute-coverage ratchet (`jui conformance coverage`).

The hole this closes: conformance compares each platform's screenshot against
that same platform's previous screenshot, so an attribute that no converter
reads renders blank, matches its blank baseline, and passes. `Button.image`
and `View.flexWrap` both survived every gate that way.

Covers:

- read detection across the forms converters actually use (bracket, alias
  helpers, dig/fetch/key?)
- platform / mode scoping, including UIKit's deliberate exclusion
- non-renderer attributes (metadata, structural) staying out of scope
- the ratchet in both directions: a new gap fails, a closed gap left in the
  ledger fails
- ledger determinism and reason preservation across regeneration
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jui_cli.conformance import coverage


def _defs(**components) -> dict:
    return {"_comment": "test", **components}


class ScanReadsTests(unittest.TestCase):
    def _scan(self, source: str, filename: str = "converter.rb", defs: dict | None = None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            (root / "nested").mkdir(parents=True)
            (root / "nested" / filename).write_text(source, encoding="utf-8")
            return coverage.scan_reads(root, defs)

    def test_finds_bracket_reads_for_every_receiver(self):
        keys = self._scan(
            "attributes['a']\n@component['b']\njson_data['c']\njson['d']\nattrs['e']\n"
        )
        self.assertEqual({coverage.SHARED: {"a", "b", "c", "d", "e"}}, keys)

    def test_a_comment_about_a_read_is_not_a_read(self):
        """Prose describing the scanner's own patterns is not code.

        Converters explain fixed bugs by quoting the read that caused them,
        and the generated attribute tables document an alias by quoting the
        builder line that reads it. Counting those keeps an attribute
        "implemented" after the code that read it is gone — six spellings
        were in that state, two of them declared attributes.
        """
        keys = self._scan(
            "# attributes['centerVertical'] was a truthiness test\n"
            "  ## json_data['edges'] || json_data['safeAreaInsetPositions']\n"
            "attributes['real']\n"
        )
        self.assertEqual({coverage.SHARED: {"real"}}, keys)

    def test_a_trailing_comment_does_not_hide_the_code_before_it(self):
        keys = self._scan("attributes['a']  # attributes['b'] is the old name\n")
        self.assertIn("a", keys[coverage.SHARED])

    def test_frozen_trees_are_not_scanned(self):
        """KJUI XML mode is frozen; a read there ships to nobody."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            (root / "xml").mkdir(parents=True)
            (root / "compose").mkdir(parents=True)
            (root / "xml" / "c.rb").write_text("attributes['frozen']", encoding="utf-8")
            (root / "compose" / "c.rb").write_text("attributes['live']", encoding="utf-8")
            self.assertEqual(
                {coverage.SHARED: {"live"}},
                coverage.scan_reads(root, platform="android"),
            )
            # Scoped to android: an `xml/` tree in another tool still counts.
            self.assertEqual(
                {coverage.SHARED: {"frozen", "live"}},
                coverage.scan_reads(root, platform="web"),
            )

    def test_a_validators_read_is_not_a_converter_read(self):
        """The validators in core/ read a name to warn about it; that does not
        make any converter read it. The Button / View animate and animation
        gaps closed this way before a converter read them.
        """
        for root_name, core in (("lib", "core"), ("tool", "lib/core")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / root_name
                (root / core).mkdir(parents=True)
                (root / "compose").mkdir(parents=True)
                for name in ("attribute_validator_core.rb", "binding_validator.rb",
                             "layout_validator.rb"):
                    (root / core / name).write_text(
                        "return unless component.key?('warned')", encoding="utf-8"
                    )
                (root / core / "control_accessibility.rb").write_text(
                    "attributes['helper']", encoding="utf-8"
                )
                (root / "compose" / "c.rb").write_text("attributes['live']", encoding="utf-8")
                self.assertEqual(
                    {coverage.SHARED: {"helper", "live"}},
                    coverage.scan_reads(root, platform="android"),
                    root_name,
                )

    def test_a_validator_named_file_elsewhere_still_counts(self):
        # The rule names core/ exactly: a file of that name in a converter
        # tree, or below core/, is not a validator of this kind.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            (root / "compose").mkdir(parents=True)
            (root / "core" / "nested").mkdir(parents=True)
            (root / "compose" / "value_validator.rb").write_text(
                "attributes['a']", encoding="utf-8"
            )
            (root / "core" / "nested" / "x_validator.rb").write_text(
                "attributes['b']", encoding="utf-8"
            )
            self.assertEqual({coverage.SHARED: {"a", "b"}}, coverage.scan_reads(root))

    def test_a_name_only_a_validator_reads_is_a_gap(self):
        defs = _defs(View={"warned": {"type": "boolean"}})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            (root / "core").mkdir(parents=True)
            (root / "core" / "attribute_validator_core.rb").write_text(
                "return unless component.key?('warned')", encoding="utf-8"
            )
            reads = {p: coverage.scan_reads(root, defs, p) for p in coverage.PLATFORMS}
        self.assertEqual(
            ["View.warned [android]", "View.warned [ios]", "View.warned [web]"],
            sorted(str(g) for g in coverage.find_gaps(defs, reads)),
        )

    def test_finds_both_names_of_an_alias_helper(self):
        # highlightColor/hilightColor is read through one call, not two lookups.
        keys = self._scan("attr_with_alias('highlightColor', 'hilightColor')")
        self.assertEqual({coverage.SHARED: {"highlightColor", "hilightColor"}}, keys)
        keys = self._scan("Core::Normalization.attr_lookup(json_data, 'a', 'b')")
        self.assertEqual({coverage.SHARED: {"a", "b"}}, keys)

    def test_finds_dig_fetch_and_key_predicate(self):
        keys = self._scan(
            "json_data.dig('x')\nattributes.fetch('y')\n@component.key?('z')\n"
        )
        self.assertEqual({coverage.SHARED: {"x", "y", "z"}}, keys)

    def test_ignores_non_ruby_files_and_missing_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lib"
            root.mkdir()
            (root / "notes.md").write_text("attributes['ignored']", encoding="utf-8")
            self.assertEqual({}, coverage.scan_reads(root))
        self.assertEqual({}, coverage.scan_reads(Path(tmp) / "gone"))

    def test_component_files_own_their_reads(self):
        # A read in button_converter.rb credits Button, and ONLY Button —
        # the false-green this closes: Label.highlightColor reported
        # implemented on web because button_converter.rb read the name.
        defs = _defs(Button={"image": {"type": "string"}})
        keys = self._scan("attributes['image']", filename="button_converter.rb", defs=defs)
        self.assertEqual({"Button": {"image"}}, keys)

    def test_file_naming_quirks_normalize_to_the_component(self):
        defs = _defs(TextField={"text": {"type": "string"}})
        for name in ("text_field_converter.rb", "textfield_converter.rb", "textfield_component.rb"):
            keys = self._scan("attributes['text']", filename=name, defs=defs)
            self.assertEqual({"TextField": {"text"}}, keys, name)

    def test_unmapped_component_like_files_stay_shared(self):
        # SHARED satisfies every pair, so a mapping miss can only hide a gap
        # (the pre-pair-scan behaviour), never invent a false one.
        keys = self._scan("attributes['x']", filename="collection_stack_component.rb", defs=_defs())
        self.assertEqual({coverage.SHARED: {"x"}}, keys)


class ScopingTests(unittest.TestCase):
    def test_no_platform_field_means_every_platform(self):
        self.assertEqual(coverage.PLATFORMS, coverage.applicable_platforms({}))

    def test_platform_tag_narrows_and_keeps_canonical_order(self):
        self.assertEqual(("web",), coverage.applicable_platforms({"platform": "react"}))
        self.assertEqual(
            ("ios", "android"),
            coverage.applicable_platforms({"platform": ["kotlin", "swift"]}),
        )

    def test_uikit_mode_is_out_of_scope(self):
        # UIKit applies attributes in the SwiftJsonUI Swift runtime straight
        # off the layout JSON — no Ruby converter is expected to read them.
        self.assertEqual((), coverage.applicable_platforms({"mode": "uikit"}))
        self.assertEqual(
            (), coverage.applicable_platforms({"platform": "swift", "mode": "uikit"})
        )

    def test_unknown_platform_tokens_fail_loudly(self):
        # Silently dropping a token either shrinks the declared surface or
        # (all tokens unknown -> scope None) widens it to every platform.
        with self.assertRaises(ValueError):
            coverage.applicable_platforms({"platform": "web"})
        with self.assertRaises(ValueError):
            coverage.applicable_platforms({"platform": ["swift", "webb"]})

    def test_swiftui_and_compose_modes_narrow_to_their_platform(self):
        self.assertEqual(("ios",), coverage.applicable_platforms({"mode": "swiftui"}))
        self.assertEqual(("android",), coverage.applicable_platforms({"mode": "compose"}))

    def test_metadata_and_structural_attributes_are_not_renderer_attributes(self):
        self.assertFalse(coverage.in_scope("common", "type", {"type": "string"}))
        self.assertFalse(coverage.in_scope("common", "child", {"type": "array"}))
        self.assertFalse(coverage.in_scope("common", "$jui", {"type": "string"}))
        self.assertFalse(coverage.in_scope("View", "style", {"type": "string"}))

    def test_deprecation_narrows_the_platforms_it_names_only(self):
        # `deprecated` carries the same language/mode tokens as `platform`.
        # Reading it as a boolean excused every platform for one platform's
        # deprecation — how Slider.trackTintColor (deprecated on swift, live
        # and unread on android+web) stayed invisible to this check.
        defn = {"type": "string", "deprecated": "swift"}
        self.assertTrue(coverage.in_scope("Slider", "trackTintColor", defn))
        self.assertEqual(("android", "web"), coverage.applicable_platforms(defn))

    def test_mode_deprecation_resolves_through_the_mode_table(self):
        self.assertEqual(
            ("android", "web"),
            coverage.applicable_platforms({"type": "string", "deprecated": "swiftui"}),
        )
        # uikit is not hosted, so deprecating there takes nothing away.
        self.assertEqual(
            coverage.PLATFORMS,
            coverage.applicable_platforms({"type": "string", "deprecated": "uikit"}),
        )

    def test_an_unrecognised_deprecation_token_drops_the_whole_attribute(self):
        # Conservative on purpose: a vocabulary miss must not WIDEN the
        # universe and flood the gate with gaps nobody has adjudicated.
        defn = {"type": "string", "deprecated": True}
        self.assertEqual((), coverage.applicable_platforms(defn))
        defn_all = {"type": "string", "deprecated": ["swift", "kotlin", "react"]}
        self.assertEqual((), coverage.applicable_platforms(defn_all))

    def test_deprecated_platform_is_not_reported_as_a_gap(self):
        defs = _defs(Slider={"trackTintColor": {"type": "string", "deprecated": "swift"}})
        gaps = coverage.find_gaps(defs, {"ios": {}, "android": {}, "web": {}})
        self.assertEqual(
            ["Slider.trackTintColor [android]", "Slider.trackTintColor [web]"],
            sorted(str(g) for g in gaps),
        )

    def test_callbacks_stay_in_scope(self):
        # Hard to *fixture*, but a converter absolutely does read them.
        self.assertTrue(coverage.in_scope("View", "onClick", {"type": "string"}))


class FindGapsTests(unittest.TestCase):
    def test_reports_only_the_platforms_that_miss_the_attribute(self):
        defs = _defs(Button={"image": {"type": "string"}})
        gaps = coverage.find_gaps(
            defs,
            {
                "ios": {"Button": {"image"}},
                "android": {},
                "web": {coverage.SHARED: {"image"}},
            },
        )
        self.assertEqual(["Button.image [android]"], [str(g) for g in gaps])

    def test_platform_scoped_attribute_is_only_checked_there(self):
        defs = _defs(Button={"buttonType": {"type": "string", "platform": "react"}})
        gaps = coverage.find_gaps(defs, {"ios": {}, "android": {}, "web": {}})
        self.assertEqual(["Button.buttonType [web]"], [str(g) for g in gaps])

    def test_a_sibling_components_read_no_longer_satisfies_the_pair(self):
        # The filed bug: Label.highlightColor [web] closed because
        # button_converter.rb read the name.
        defs = _defs(
            Button={"highlightColor": {"type": "string"}},
            Label={"highlightColor": {"type": "string"}},
        )
        reads = {"ios": {"Button": {"highlightColor"}},
                 "android": {"Button": {"highlightColor"}},
                 "web": {"Button": {"highlightColor"}}}
        gaps = {str(g) for g in coverage.find_gaps(defs, reads)}
        self.assertEqual(
            {"Label.highlightColor [ios]", "Label.highlightColor [android]",
             "Label.highlightColor [web]"},
            gaps,
        )

    def test_alias_closure_lets_the_alias_named_file_serve_the_canonical(self):
        # sjui routes `Switch, Toggle` to toggle_converter.rb: the CANONICAL
        # component's reads live in the alias-named file.
        defs = _defs(
            Switch={"isOn": {"type": "boolean"}},
            Toggle={"_alias_of": "Switch", "isOn": {"type": "boolean"}},
        )
        reads = {"ios": {"Toggle": {"isOn"}},
                 "android": {"Toggle": {"isOn"}},
                 "web": {"Toggle": {"isOn"}}}
        self.assertEqual([], coverage.find_gaps(defs, reads))

    def test_common_attributes_are_satisfied_tree_wide(self):
        defs = _defs(common={"padding": {"type": "number"}})
        reads = {"ios": {"Button": {"padding"}},
                 "android": {coverage.SHARED: {"padding"}},
                 "web": {"Label": {"padding"}}}
        self.assertEqual([], coverage.find_gaps(defs, reads))


class BindingLaneTests(unittest.TestCase):
    """The bound form of a declared attribute has to be MEASURED somewhere.

    Reading an attribute and handling its `@{...}` form are different facts:
    rjui read `height` and dropped a bound one on the floor (plan 36). The
    read scan cannot see that, so this lane asks whether any fixture writes
    the bound form at all — without one, no platform's behaviour on it is
    known and a silent drop has nowhere to surface.
    """

    def _manifest(self, *entries):
        return {"fixtures": list(entries)}

    def _fixture(self, component, attribute, case, value=None, platforms=None):
        return {
            "id": f"{component}/{attribute}__{case}",
            "component": component,
            "attribute": attribute,
            "case": case,
            "value": value,
            "platforms": list(platforms or coverage.PLATFORMS),
        }

    def test_declares_binding_reads_both_type_spellings(self):
        self.assertTrue(coverage.declares_binding({"type": "binding"}))
        self.assertTrue(coverage.declares_binding({"type": ["number", "binding"]}))
        self.assertTrue(
            coverage.declares_binding({"type": ["string", {"enum": ["a"]}, "binding"]})
        )
        self.assertFalse(coverage.declares_binding({"type": "string"}))
        self.assertFalse(coverage.declares_binding({"type": ["number", "string"]}))
        self.assertFalse(coverage.declares_binding("not a definition"))

    def test_a_binding_case_counts_as_coverage(self):
        manifest = self._manifest(
            self._fixture("Label", "text", "binding_initial", "@{v}"),
        )
        self.assertEqual(
            coverage.binding_fixture_coverage(manifest),
            {("Label", "text"): set(coverage.PLATFORMS)},
        )

    def test_a_bound_value_counts_even_without_a_binding_case_name(self):
        manifest = self._manifest(
            self._fixture("View", "height", "static", "@{barHeight}", ["web"]),
        )
        self.assertEqual(
            coverage.binding_fixture_coverage(manifest), {("View", "height"): {"web"}}
        )

    def test_a_literal_fixture_is_not_binding_coverage(self):
        manifest = self._manifest(self._fixture("View", "height", "static", 140))
        self.assertEqual(coverage.binding_fixture_coverage(manifest), {})

    def test_unmeasured_bound_form_is_a_gap_per_platform(self):
        defs = _defs(common={"height": {"type": ["number", "binding"]}})
        gaps = coverage.find_binding_gaps(defs, {("common", "height"): {"web"}})
        self.assertEqual(
            ["common.height [ios]", "common.height [android]"],
            [str(g) for g in gaps],
        )

    def test_a_non_binding_attribute_is_not_in_this_lane(self):
        defs = _defs(common={"width": {"type": "number"}})
        self.assertEqual(coverage.find_binding_gaps(defs, {}), [])

    def test_platform_scope_and_deprecation_still_apply(self):
        defs = _defs(
            Button={
                "buttonType": {"type": ["string", "binding"], "platform": "react"},
                "hilight": {"type": ["string", "binding"], "deprecated": "swift"},
            }
        )
        self.assertEqual(
            ["Button.buttonType [web]"],
            [str(g) for g in coverage.find_binding_gaps(defs, {})
             if g.attribute == "buttonType"],
        )
        self.assertEqual(
            ["Button.hilight [android]", "Button.hilight [web]"],
            [str(g) for g in coverage.find_binding_gaps(defs, {})
             if g.attribute == "hilight"],
        )

    def test_the_plan_36_specimen_is_caught_by_construction(self):
        # rjui returned '' for `"height": "@{barHeight}"` while `jui build`
        # stayed at zero warnings. No fixture writes a bound dimension, which
        # is exactly why nothing noticed.
        defs = _defs(
            common={
                "height": {"type": ["number", {"enum": ["matchParent"]}, "binding"]},
                "maxHeight": {"type": ["number", "binding"]},
            }
        )
        gaps = coverage.find_binding_gaps(defs, {}, platforms=("web",))
        self.assertEqual(
            ["common.height [web]", "common.maxHeight [web]"], [str(g) for g in gaps]
        )


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.defs = _defs(
            Button={
                "image": {"type": "string"},
                "hilightColor": {"type": "string"},
                "highlightColor": {"type": "string", "aliases": ["hilightColor"]},
            }
        )
        self.reads = {
            "ios": {coverage.SHARED: {"highlightColor"}},
            "android": {},
            "web": {},
        }

    def test_ledger_is_deterministic_and_sorted(self):
        gaps = coverage.find_gaps(self.defs, self.reads)
        first = coverage.render_ledger(gaps, definitions=self.defs)
        second = coverage.render_ledger(gaps, definitions=self.defs)
        self.assertEqual(first, second)
        doc = json.loads(first)
        names = [f"{e['component']}.{e['attribute']}" for e in doc["entries"]]
        self.assertEqual(sorted(names), names)
        self.assertEqual(coverage.SCHEMA_VERSION, doc["schemaVersion"])

    def test_platforms_are_merged_into_one_entry_in_canonical_order(self):
        gaps = coverage.find_gaps(self.defs, self.reads)
        doc = json.loads(coverage.render_ledger(gaps, definitions=self.defs))
        image = next(e for e in doc["entries"] if e["attribute"] == "image")
        self.assertEqual(["ios", "android", "web"], image["platforms"])

    def test_an_alias_is_classified_as_legacy_not_unimplemented(self):
        # L1 normalization rewrites an alias to its canonical spelling, so no
        # converter is ever expected to read one. That is a fact the machine
        # CAN establish, so it is allowed to write the reason.
        #
        # Everything else is not: this arm used to assert that a non-alias gap
        # came out as "unimplemented", which pinned the behaviour that let
        # `--update` absorb a brand-new gap behind a plausible machine-written
        # reason. The subject of the arm — aliases are special-cased — is
        # unchanged; what a non-alias gets is now the `unreviewed` marker the
        # check rejects.
        gaps = coverage.find_gaps(self.defs, self.reads)
        doc = json.loads(coverage.render_ledger(gaps, definitions=self.defs))
        alias = next(e for e in doc["entries"] if e["attribute"] == "hilightColor")
        self.assertEqual("legacy", alias["reason"])
        image = next(e for e in doc["entries"] if e["attribute"] == "image")
        self.assertEqual(coverage.UNREVIEWED, image["reason"])
        self.assertNotEqual(alias["reason"], image["reason"],
                            "the alias special case must still be a special case")

    def test_regenerating_preserves_a_hand_set_reason_and_note(self):
        gaps = coverage.find_gaps(self.defs, self.reads)
        with tempfile.TemporaryDirectory() as tmp:
            path = coverage.coverage_path(tmp)
            path.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "entries": [
                            {
                                "component": "Button",
                                "attribute": "image",
                                "platforms": ["ios", "android", "web"],
                                "reason": "platform-na",
                                "note": "decided in review",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            existing = coverage.load_ledger(path)
            doc = json.loads(
                coverage.render_ledger(gaps, existing=existing, definitions=self.defs)
            )
        image = next(e for e in doc["entries"] if e["attribute"] == "image")
        self.assertEqual("platform-na", image["reason"])
        self.assertEqual("decided in review", image["note"])

    def test_every_default_reason_is_a_known_reason(self):
        gaps = coverage.find_gaps(self.defs, self.reads)
        doc = json.loads(coverage.render_ledger(gaps, definitions=self.defs))
        for entry in doc["entries"]:
            self.assertIn(entry["reason"], coverage.REASONS)


class RatchetTests(unittest.TestCase):
    """`check()` must fail in both directions, never silently pass."""

    def _run(self, defs, sources, ledger_entries):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for platform, src in sources.items():
                d = root / coverage.SOURCE_ROOTS[platform]
                d.mkdir(parents=True)
                (d / "conv.rb").write_text(src, encoding="utf-8")
            conf = root / "conformance"
            conf.mkdir()
            coverage.coverage_path(conf).write_text(
                json.dumps({"schemaVersion": 1, "entries": ledger_entries}),
                encoding="utf-8",
            )
            return coverage.check(defs, root, conf)

    def test_a_recorded_gap_passes(self):
        result = self._run(
            _defs(Button={"image": {"type": "string"}}),
            {"ios": "", "android": "", "web": ""},
            [
                {
                    "component": "Button",
                    "attribute": "image",
                    "platforms": ["ios", "android", "web"],
                    "reason": "unimplemented",
                }
            ],
        )
        self.assertTrue(result.ok)
        self.assertEqual({"unimplemented": 3}, result.by_reason)

    def test_a_newly_declared_attribute_nobody_wired_up_fails(self):
        result = self._run(
            _defs(Button={"image": {"type": "string"}}),
            {"ios": "", "android": "", "web": ""},
            [],
        )
        self.assertFalse(result.ok)
        self.assertEqual(3, len(result.unrecorded))
        self.assertIn("Button.image [ios]", [str(g) for g in result.unrecorded])

    def test_closing_a_gap_without_dropping_its_entry_fails(self):
        # Otherwise the ledger rots into a list of things that used to be
        # broken, and stops meaning anything.
        result = self._run(
            _defs(Button={"image": {"type": "string"}}),
            {"ios": "attributes['image']", "android": "attributes['image']",
             "web": "attributes['image']"},
            [
                {
                    "component": "Button",
                    "attribute": "image",
                    "platforms": ["ios", "android", "web"],
                    "reason": "unimplemented",
                }
            ],
        )
        self.assertFalse(result.ok)
        self.assertEqual(3, len(result.stale))

    def test_an_entry_for_a_deleted_attribute_is_stale(self):
        result = self._run(
            _defs(Button={"text": {"type": "string"}}),
            {"ios": "attributes['text']", "android": "attributes['text']",
             "web": "attributes['text']"},
            [
                {
                    "component": "Button",
                    "attribute": "gone",
                    "platforms": ["web"],
                    "reason": "unimplemented",
                }
            ],
        )
        self.assertFalse(result.ok)
        self.assertEqual(["Button.gone [web]"], result.stale)

    def test_platform_filter_ignores_other_platforms_entirely(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for platform in coverage.PLATFORMS:
                d = root / coverage.SOURCE_ROOTS[platform]
                d.mkdir(parents=True)
                (d / "conv.rb").write_text("", encoding="utf-8")
            (root / coverage.SOURCE_ROOTS["web"] / "conv.rb").write_text(
                "attributes['image']", encoding="utf-8"
            )
            conf = root / "conformance"
            conf.mkdir()
            coverage.coverage_path(conf).write_text(
                json.dumps({"schemaVersion": 1, "entries": []}), encoding="utf-8"
            )
            result = coverage.check(
                _defs(Button={"image": {"type": "string"}}), root, conf,
                platforms=("web",),
            )
        self.assertTrue(result.ok)


class RealRepositoryTests(unittest.TestCase):
    """The committed ledger must match the committed converters."""

    def test_repository_ledger_is_current(self):
        repo_root = Path(__file__).resolve().parents[2]
        definitions = json.loads(
            (repo_root / "shared" / "core" / "attribute_definitions.json").read_text(
                encoding="utf-8"
            )
        )
        result = coverage.check(definitions, repo_root, repo_root / "conformance")
        self.assertEqual(
            [], [str(g) for g in result.unrecorded],
            "unrecorded attribute gaps — run `jui conformance coverage --update`",
        )
        self.assertEqual(
            [], result.stale,
            "stale ledger entries — run `jui conformance coverage --update`",
        )

    def test_update_cannot_absorb_a_new_gap(self):
        """`--update` must not be able to accept a gap nobody has read.

        The failure message points at `--update` and then says, in
        parentheses, "then set a reason in coverage.json". Nothing required
        the second half: `default_reason` filled in "unimplemented" — a real,
        plausible reason, written by the machine — so running the command the
        error suggested made the gate go quiet, and no later reader could
        tell a considered entry from an automatic one.

        The sibling command learned this already: `baseline update` rewrites
        the whole manifest, so "a regression that gets absorbed stops being a
        regression", and it grew `--only-new`. This is the same lesson as a
        vocabulary term, so the CHECK enforces it instead of a habit.

        Measured before the fix, on a probe attribute nobody reads:
            check            rc=1   (the ratchet works)
            --update         rc=0   reason written: "unimplemented"
            check again      rc=0   <- the hole: absorbed
        and after:
            check again      rc=1   reported under `unreviewed`
        """
        definitions = {
            "TextField": {
                "zzzNobodyReadsThis": {
                    "type": "boolean", "description": "probe", "platform": "swift",
                },
            },
        }
        gap = coverage.Gap(component="TextField",
                           attribute="zzzNobodyReadsThis",
                           platform="ios")
        reason, note = coverage.default_reason(gap, definitions, {})
        self.assertEqual(coverage.UNREVIEWED, reason,
                         "a machine-written entry must not claim a real reason")
        self.assertTrue(note, "the marker has to say what the reader must do")

    def test_an_unreviewed_entry_fails_exactly_like_an_unrecorded_one(self):
        """Recorded, but by the machine. The entry exists so the reader can
        see WHAT to rule on — not so the gate stops asking."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "conformance").mkdir()
            (root / "conformance" / "coverage.json").write_text(json.dumps({
                "schemaVersion": 1,
                "entries": [{
                    "component": "View", "attribute": "probeAttr",
                    "platforms": ["ios"], "reason": coverage.UNREVIEWED,
                }],
            }), encoding="utf-8")
            for platform, rel in coverage.SOURCE_ROOTS.items():
                (root / rel).mkdir(parents=True, exist_ok=True)
            definitions = {"View": {"probeAttr": {"type": "boolean",
                                                  "description": "probe",
                                                  "platform": "swift"}}}
            result = coverage.check(definitions, root, root / "conformance",
                                    platforms=("ios",))
            self.assertEqual(
                ["View.probeAttr"], [g.key for g in result.unrecorded],
                "an `unreviewed` entry must fail like an unrecorded gap")
            self.assertEqual([], result.stale)

    def test_a_real_reason_is_accepted(self):
        """Control for the two arms above: the same ledger with a considered
        reason passes. Without this, `unreviewed` failing proves only that
        SOMETHING fails."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "conformance").mkdir()
            (root / "conformance" / "coverage.json").write_text(json.dumps({
                "schemaVersion": 1,
                "entries": [{
                    "component": "View", "attribute": "probeAttr",
                    "platforms": ["ios"], "reason": "unimplemented",
                }],
            }), encoding="utf-8")
            for platform, rel in coverage.SOURCE_ROOTS.items():
                (root / rel).mkdir(parents=True, exist_ok=True)
            definitions = {"View": {"probeAttr": {"type": "boolean",
                                                  "description": "probe",
                                                  "platform": "swift"}}}
            result = coverage.check(definitions, root, root / "conformance",
                                    platforms=("ios",))
            self.assertEqual([], [g.key for g in result.unrecorded])

    def test_the_two_unrecorded_states_give_different_instructions(self):
        """A gap that has never been seen and a gap `--update` already wrote
        both reach the same failure branch. Before this split they printed
        the SAME action line — "record it with `--update`" — which sends the
        second reader back to where they already are. The states differed
        only by a count in the summary, and a count is not an instruction.

        Measured on a probe attribute:
            never seen   -> "Implement it, narrow platform/mode ... or record
                            it with `jui conformance coverage --update`"
            unreviewed   -> "Open coverage.json and replace each `unreviewed`
                            ... Running `--update` again will not change them;
                            it is what wrote them."
        """
        # Read the FILE, not `inspect.getsource` of the module — the strings
        # are split across source lines by the formatter, so a check against
        # the joined sentence fails even when the sentence is there. (It did:
        # the first version of this arm went red on a correct implementation.)
        src = (Path(__file__).resolve().parents[1]
               / "jui_cli" / "commands" / "conformance_cmd.py").read_text(encoding="utf-8")
        flat = " ".join(src.split())

        # ⚠️ Assert on fragments that do not cross a source-line boundary.
        # Python joins adjacent string literals, so `"...will not change "`
        # and `"them; ..."` are one sentence at runtime and two tokens in the
        # file — a check for the joined form fails on a correct
        # implementation. That happened twice writing this arm.
        self.assertIn("Running `--update` again will not change", flat)
        self.assertIn("still carry the `{cov.UNREVIEWED}`", flat)
        # And the original instruction must still exist for the other state —
        # removing it would leave a first-time gap with no route at all.
        self.assertIn("record it with `jui conformance coverage --update`", flat)

    def test_the_shipped_ledger_has_no_machine_written_entries(self):
        """The repository's own ledger, not a fixture. An `unreviewed` row
        reaching main means somebody ran `--update` and stopped there."""
        repo_root = Path(__file__).resolve().parents[2]
        ledger = json.loads(
            (repo_root / "conformance" / "coverage.json").read_text(encoding="utf-8"))
        unreviewed = [f"{e['component']}.{e['attribute']}"
                      for e in ledger["entries"]
                      if e.get("reason") == coverage.UNREVIEWED]
        self.assertEqual([], unreviewed)

    def test_button_image_is_no_longer_a_gap(self):
        # The regression that motivated this check.
        repo_root = Path(__file__).resolve().parents[2]
        defs = json.loads(
            (repo_root / "shared" / "core" / "attribute_definitions.json").read_text(
                encoding="utf-8"
            )
        )
        reads = {
            p: coverage.scan_reads(repo_root / coverage.SOURCE_ROOTS[p], defs)
            for p in coverage.PLATFORMS
        }
        sources = coverage._readers_for("Button", defs)
        for platform in coverage.PLATFORMS:
            self.assertTrue(
                coverage._is_read("image", sources, reads[platform]), platform
            )
        self.assertTrue(
            coverage._is_read(
                "flexWrap", coverage._readers_for("View", defs), reads["web"]
            )
        )


if __name__ == "__main__":
    unittest.main()
