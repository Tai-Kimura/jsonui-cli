"""Tests for `jui conformance generate` (fixture generator + rules).

Covers the plan-01 acceptance criteria on the generator side:

- classification (assertable / visual / untestable-with-reason)
- alias double-generation (canonical + alias spelling, same expectation)
- enum expansion incl. case-insensitive filename dedup (macOS-safe)
- determinism / idempotency (two runs -> byte-identical tree)
- zero silent drops (every attribute is a fixture or a reasoned skip)
- @generated markers on every emitted file
- generated tests conform to the jsonui-test-runner screen-test shape
- v2: interactive fixtures (binding/callback promotion, conformanceState
  contract in the manifest, case-insensitive path dedup)
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from jui_cli.conformance import fixture_generator, interactive_rules, rules
from jui_cli.conformance.fixture_generator import generate_conformance

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_DEFINITIONS = REPO_ROOT / "shared" / "core" / "attribute_definitions.json"
REAL_CONFORMANCE_DIR = REPO_ROOT / "conformance"

#: Small synthetic definitions exercising every classification branch.
SYNTHETIC_DEFS = {
    "_comment": "synthetic definitions for conformance generator tests",
    "common": {
        "_comment": "common attributes",
        "type": {"type": "string", "required": True, "description": "Component type"},
        "visibility": {
            "type": ["string", "binding"],
            "enum": ["visible", "invisible", "gone"],
            "description": "View visibility state",
        },
        "hidden": {"type": ["boolean", "binding"], "description": "Hidden flag"},
        "opacity": {
            "type": ["number", "binding"],
            "description": "Opacity",
            "aliases": ["alpha"],
        },
        "background": {"type": ["string", "binding"], "description": "Background color"},
        "onclick": {"type": ["string", "array"], "description": "Click handler"},
        "someBinding": {"type": "binding", "description": "Binding-only attribute"},
        "width": {
            "type": ["number", {"enum": ["matchParent", "wrapContent"]}, "binding"],
            "required": True,
            "description": "Width",
        },
    },
    "Label": {
        "text": {"type": ["string", "binding"], "description": "Text content"},
        "textAlign": {
            "type": ["string", "binding"],
            "enum": ["Left", "left"],
            "description": "Alignment with duplicate spellings",
        },
        "onTextChange": {"type": "callback", "description": "Change callback"},
        # Deliberately not a real attribute name: this case is about the
        # composite -> skip MECHANISM, and naming a real attribute made the
        # test fail the moment that attribute gained a representative value.
        "compositeAttrs": {
            "type": "object",
            "description": "Composite object without representative value",
        },
    },
    "Embed": {
        "screen": {"type": "string", "required": True, "description": "Embedded screen"},
    },
}


def _write_defs(tmp: Path, defs: dict) -> Path:
    path = tmp / "attribute_definitions.json"
    path.write_text(json.dumps(defs, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _tree_digest(root: Path) -> dict[str, str]:
    """Relative path -> sha256, for byte-level idempotency comparison."""
    digest = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            digest[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


class ConformanceGeneratorTest(unittest.TestCase):
    """Generator behavior on the synthetic definition set."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.defs_path = _write_defs(tmp, SYNTHETIC_DEFS)
        cls.out_dir = tmp / "conformance"
        cls.summary = generate_conformance(cls.defs_path, cls.out_dir)
        cls.manifest = json.loads((cls.out_dir / "manifest.json").read_text(encoding="utf-8"))
        cls.by_id = {f["id"]: f for f in cls.manifest["fixtures"]}
        cls.skips = {
            (s["component"], s["attribute"]): s["reason"] for s in cls.manifest["skipped"]
        }

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    # ---------------- classification ---------------- #

    def test_text_is_assertable_with_text_assertion(self):
        fixture = self.by_id["Label/text__static"]
        self.assertEqual(fixture["class"], "assertable")
        test = json.loads((self.out_dir / fixture["test"]).read_text(encoding="utf-8"))
        steps = test["cases"][0]["steps"]
        self.assertIn(
            {"assert": "text", "id": "target", "equals": rules.CONFORMANCE_TEXT}, steps
        )

    def test_visibility_enum_expands_with_matching_assertions(self):
        # Not drawn: notVisible (the viewport's) and hidden (wherever it is).
        expectations = {
            "common/visibility__visible": ["visible"],
            "common/visibility__invisible": ["notVisible", "hidden"],
            "common/visibility__gone": ["notVisible", "hidden"],
        }
        for fixture_id, expected_asserts in expectations.items():
            fixture = self.by_id[fixture_id]
            self.assertEqual(fixture["class"], "assertable")
            test = json.loads((self.out_dir / fixture["test"]).read_text(encoding="utf-8"))
            asserts = [s.get("assert") for s in test["cases"][0]["steps"] if "assert" in s]
            self.assertEqual(asserts, expected_asserts, fixture_id)

    def test_hidden_boolean_generates_true_and_false_cases(self):
        self.assertIn("common/hidden__true", self.by_id)
        self.assertIn("common/hidden__false", self.by_id)

    def test_visual_attribute_gets_screenshot_only(self):
        fixture = self.by_id["common/background__static"]
        self.assertEqual(fixture["class"], "visual")
        test = json.loads((self.out_dir / fixture["test"]).read_text(encoding="utf-8"))
        steps = test["cases"][0]["steps"]
        self.assertEqual(steps[-1]["action"], "screenshot")
        self.assertNotIn("assert", [k for s in steps for k in s])

    def test_untestable_attributes_are_skipped_with_reasons(self):
        # common/onclick has an interactive rule -> promoted, NOT skipped.
        self.assertNotIn(("common", "onclick"), self.skips)
        # Label/onTextChange has no interactive rule (only TextField/TextView do).
        self.assertEqual(self.skips[("Label", "onTextChange")], rules.REASON_CALLBACK)
        self.assertEqual(self.skips[("common", "someBinding")], rules.REASON_BINDING_ONLY)
        self.assertEqual(self.skips[("common", "type")], rules.REASON_METADATA)
        self.assertEqual(
            self.skips[("Label", "compositeAttrs")], rules.REASON_COMPOSITE
        )
        self.assertIn(("Embed", "screen"), self.skips)
        # $-prefixed harness/normalizer markers (e.g. $jui) are metadata.
        self.assertEqual(
            rules._untestable_reason("common", "$jui", {"type": "object"}),
            rules.REASON_METADATA,
        )

    def test_no_silent_drops(self):
        covered = set(self.by_id and {(f["component"], f["attribute"]) for f in self.manifest["fixtures"]})
        covered |= set(self.skips)
        for section, attrs in SYNTHETIC_DEFS.items():
            if section == "_comment":
                continue
            for attribute in attrs:
                self.assertIn(
                    (section, attribute), covered, f"{section}.{attribute} silently dropped"
                )

    # ---------------- enum / width / alias ---------------- #

    def test_enum_dedup_is_case_insensitive_and_deterministic(self):
        self.assertIn("Label/textAlign__left", self.by_id)
        self.assertIn("Label/textAlign__left_2", self.by_id)
        self.assertEqual(self.by_id["Label/textAlign__left"]["value"], "Left")
        self.assertEqual(self.by_id["Label/textAlign__left_2"]["value"], "left")

    def test_width_generates_number_and_enum_cases(self):
        self.assertIn("common/width__static", self.by_id)
        self.assertIn("common/width__matchparent", self.by_id)
        self.assertIn("common/width__wrapcontent", self.by_id)

    def test_alias_fixture_mirrors_canonical_case(self):
        canonical = self.by_id["common/opacity__static"]
        alias = self.by_id["common/opacity__alias_alpha"]
        self.assertEqual(alias["aliasOf"], "common/opacity__static")
        self.assertEqual(alias["writtenKey"], "alpha")
        self.assertEqual(alias["value"], canonical["value"])
        layout = json.loads((self.out_dir / alias["layout"]).read_text(encoding="utf-8"))
        target = self._find_target(layout)
        self.assertIn("alpha", target)
        self.assertNotIn("opacity", target)

    def _find_target(self, layout: dict) -> dict:
        for child in layout.get("child", []):
            if child.get("id") == "target":
                return child
        self.fail("target node not found")

    # ---------------- markers / determinism ---------------- #

    def test_generated_markers_everywhere(self):
        for fixture in self.manifest["fixtures"]:
            layout = json.loads((self.out_dir / fixture["layout"]).read_text(encoding="utf-8"))
            self.assertEqual(layout["_generated"]["sentinel"], "@generated", fixture["id"])
            test = json.loads((self.out_dir / fixture["test"]).read_text(encoding="utf-8"))
            self.assertIn("@generated", test["metadata"]["generatedBy"], fixture["id"])
        self.assertEqual(self.manifest["_generated"]["sentinel"], "@generated")

    def test_no_timestamps_in_output(self):
        for path in sorted(self.out_dir.rglob("*.json")):
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("generatedAt", content, path.name)

    def test_generate_twice_is_byte_identical(self):
        before = _tree_digest(self.out_dir)
        generate_conformance(self.defs_path, self.out_dir)
        self.assertEqual(before, _tree_digest(self.out_dir))

    def test_generate_into_fresh_dir_matches(self):
        with tempfile.TemporaryDirectory() as other:
            other_dir = Path(other) / "conformance"
            generate_conformance(self.defs_path, other_dir)
            self.assertEqual(_tree_digest(self.out_dir), _tree_digest(other_dir))

    def test_stale_fixtures_are_removed_on_regeneration(self):
        stale = self.out_dir / "fixtures" / "Label" / "zzz__stale.layout.json"
        stale.write_text("{}", encoding="utf-8")
        generate_conformance(self.defs_path, self.out_dir)
        self.assertFalse(stale.exists())

    # ---------------- manifest content ---------------- #

    def test_manifest_hash_matches_definitions_file(self):
        expected = hashlib.sha256(self.defs_path.read_bytes()).hexdigest()
        self.assertEqual(self.manifest["generatedFrom"], expected)

    def test_every_family_tallies_assertable_by_class(self):
        """No family may count its entries as assertable with `len(...)`.

        `summary.assertable_count += len(entries)` is correct exactly while a
        family is uniformly assertable, and wrong the moment it is not — the
        manifest then claims one more assertable fixture than it lists. Two
        families carried that line; the first declaration-only entry added to
        one of them produced `assertable 28 != 27`.

        A source gate, because the arithmetic is invisible until some future
        family stops being uniform: `test_manifest_counts_are_consistent`
        catches it only for families that ALREADY hold a non-assertable
        entry, so it cannot speak for the ones that do not yet.
        """
        source = (
            pathlib.Path(__file__).resolve().parents[1]
            / "jui_cli" / "conformance" / "fixture_generator.py"
        ).read_text(encoding="utf-8")
        offenders = [
            line.strip()
            for line in source.splitlines()
            if "assertable_count" in line and "+= len(" in line
        ]
        self.assertEqual(
            offenders, [],
            "count assertable entries by class, not by family size:\n  "
            + "\n  ".join(offenders))

    def test_manifest_counts_are_consistent(self):
        counts = self.manifest["counts"]
        fixtures = self.manifest["fixtures"]
        self.assertEqual(counts["fixtures"], len(fixtures))
        self.assertEqual(counts["skipped"], len(self.manifest["skipped"]))
        self.assertEqual(
            counts["assertable"], sum(1 for f in fixtures if f["class"] == "assertable")
        )
        # A control carries class "visual" too — the runner has to screenshot
        # it — so the visual tally is the non-control ones.
        self.assertEqual(
            counts["visual"],
            sum(1 for f in fixtures if f["class"] == "visual" and not f.get("isControl")),
        )
        self.assertEqual(
            counts["control"], sum(1 for f in fixtures if f.get("isControl"))
        )

    def test_every_visual_fixture_has_a_control(self):
        """Without one, a dropped attribute renders the default, matches the
        default it recorded last time, and passes forever."""
        controls = {f["id"] for f in self.manifest["fixtures"] if f.get("isControl")}
        self.assertTrue(controls, "no control fixtures were generated")
        for f in self.manifest["fixtures"]:
            if f["class"] != "visual" or f.get("isControl"):
                continue
            self.assertIn(f.get("control"), controls, f["id"])

    def test_control_differs_from_the_fixture_in_the_attribute_under_test(self):
        """The control has to be a different input, or the comparison is empty.

        Usually that means the control simply lacks the attribute. When the
        attribute is one of the host's BASE attributes (`background` on View),
        the control keeps the base value and the fixture overrides it — still a
        difference, but only if the two values are not equal. A fixture whose
        test value happens to match the base value would render identically to
        its control and be indistinguishable from a dropped attribute.
        """
        by_id = {f["id"]: f for f in self.manifest["fixtures"]}
        for f in self.manifest["fixtures"]:
            if f["class"] != "visual" or f.get("isControl"):
                continue
            control = by_id[f["control"]]
            layout = json.loads(
                (self.out_dir / control["layout"]).read_text(encoding="utf-8")
            )
            target = next(c for c in layout["child"] if c.get("id") == "target")
            self.assertEqual(target["type"], f["host"], f["id"])
            key = f["writtenKey"]
            if key in target:
                self.assertNotEqual(target[key], f["value"], f["id"])

    def test_screen_test_shape(self):
        """Structural conformance with the screen-test schema (no jsonschema dep)."""
        for fixture in self.manifest["fixtures"]:
            test = json.loads((self.out_dir / fixture["test"]).read_text(encoding="utf-8"))
            self.assertEqual(test["type"], "screen", fixture["id"])
            self.assertIn("layout", test["source"])
            self.assertIn("name", test["metadata"])
            self.assertGreaterEqual(len(test["cases"]), 1)
            for case in test["cases"]:
                self.assertTrue(case["name"])
                self.assertGreaterEqual(len(case["steps"]), 1)
                for step in case["steps"]:
                    self.assertTrue(
                        ("action" in step) ^ ("assert" in step),
                        f"step must be an action xor assertion: {step}",
                    )


class ConformanceInteractiveTest(unittest.TestCase):
    """v2 interactive fixtures on the synthetic definition set."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.defs_path = _write_defs(tmp, SYNTHETIC_DEFS)
        cls.out_dir = tmp / "conformance"
        cls.summary = generate_conformance(cls.defs_path, cls.out_dir)
        cls.manifest = json.loads((cls.out_dir / "manifest.json").read_text(encoding="utf-8"))
        cls.by_id = {f["id"]: f for f in cls.manifest["fixtures"]}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _load(self, fixture: dict, kind: str) -> dict:
        return json.loads((self.out_dir / fixture[kind]).read_text(encoding="utf-8"))

    # ---------------- promotion out of the skip list ---------------- #

    def test_callback_attribute_is_promoted_to_interactive(self):
        fixture = self.by_id["common/onclick__callback_fire"]
        self.assertEqual(fixture["class"], "interactive")
        self.assertEqual(fixture["promotedFrom"], rules.REASON_CALLBACK)
        self.assertEqual(self.manifest["counts"]["promoted"], {"callback": 1})
        self.assertEqual(
            self.manifest["counts"]["interactive"], self.summary.interactive_count
        )

    def test_static_fixture_entries_carry_null_state(self):
        fixture = self.by_id["Label/text__static"]
        self.assertIsNone(fixture["state"])
        self.assertIsNone(fixture["promotedFrom"])

    # ---------------- conformanceState contract in the manifest ---------------- #

    def test_callback_fire_state_contract(self):
        fixture = self.by_id["common/onclick__callback_fire"]
        self.assertEqual(
            fixture["state"],
            {
                "vars": [
                    {
                        "name": interactive_rules.RESULT_VAR,
                        "class": "String",
                        "defaultValue": interactive_rules.RESULT_BEFORE,
                    }
                ],
                "handlers": [
                    {
                        "name": interactive_rules.FIRE_HANDLER,
                        "set": {
                            "var": interactive_rules.RESULT_VAR,
                            "value": interactive_rules.RESULT_AFTER,
                        },
                    }
                ],
            },
        )

    def test_interactive_layout_declares_data_section_and_mirror(self):
        fixture = self.by_id["common/onclick__callback_fire"]
        layout = self._load(fixture, "layout")
        self.assertEqual(layout["orientation"], "vertical")
        self.assertEqual(
            layout["data"],
            [
                {
                    "name": interactive_rules.RESULT_VAR,
                    "class": "String",
                    "defaultValue": interactive_rules.RESULT_BEFORE,
                },
                # The handler is a data property too — the codegens read
                # `data.conformanceFire` whether the layout writes a bare
                # selector or `@{...}`. No defaultValue: the closure comes
                # from the host through the manifest state contract.
                {
                    "name": interactive_rules.FIRE_HANDLER,
                    "class": interactive_rules.HANDLER_VOID,
                },
            ],
        )
        by_node_id = {c["id"]: c for c in layout["child"]}
        self.assertEqual(
            by_node_id["target"]["onclick"], interactive_rules.FIRE_HANDLER
        )
        self.assertEqual(
            by_node_id["mirror"]["text"], f"@{{{interactive_rules.RESULT_VAR}}}"
        )

    def test_callback_fire_test_steps(self):
        fixture = self.by_id["common/onclick__callback_fire"]
        steps = self._load(fixture, "test")["cases"][0]["steps"]
        self.assertEqual(
            steps,
            [
                {"action": "waitFor", "id": "root"},
                {"assert": "text", "id": "mirror", "equals": interactive_rules.RESULT_BEFORE},
                {"action": "tap", "id": "target"},
                {"assert": "text", "id": "mirror", "equals": interactive_rules.RESULT_AFTER},
            ],
        )

    # ---------------- binding fixture types ---------------- #

    def test_binding_initial_asserts_data_default_on_target(self):
        fixture = self.by_id["Label/text__binding_initial"]
        self.assertEqual(fixture["class"], "interactive")
        self.assertIsNone(fixture["promotedFrom"])  # text was already testable
        steps = self._load(fixture, "test")["cases"][0]["steps"]
        self.assertIn(
            {"assert": "text", "id": "target", "equals": interactive_rules.BOUND_INITIAL},
            steps,
        )
        layout = self._load(fixture, "layout")
        target = next(c for c in layout["child"] if c["id"] == "target")
        self.assertEqual(target["text"], f"@{{{interactive_rules.TEXT_VAR}}}")

    def test_unprovisioned_key_is_declared_with_no_default_value(self):
        """A declared name the runtime must NOT resolve.

        The `??`-default fixtures measure what happens when the key is
        missing. Declaring it gives the codegens a typed property (the web
        host's Data class had no room for it and the generated tree failed
        `tsc`); omitting `defaultValue` keeps it unprovisioned, because every
        dynamic path skips an entry that has none.
        """
        for case in ("binding_default_double", "binding_unresolved_flat"):
            layout = self._load(self.by_id[f"Label/text__{case}"], "layout")
            self.assertEqual(
                layout["data"],
                [{"name": interactive_rules.MISSING_KEY, "class": "String"}],
                case,
            )

    def test_dot_path_fixture_declares_the_shape_it_traverses(self):
        """`@{missing.name}` reads a child — a String has no room for one."""
        layout = self._load(self.by_id["Label/text__binding_unresolved_path"], "layout")
        self.assertEqual(
            layout["data"],
            [{"name": interactive_rules.MISSING_KEY, "class": "Object"}],
        )

    def test_visibility_binding_sweep_covers_all_enum_values(self):
        expectations = {
            "common/visibility__binding_visible": ["visible"],
            "common/visibility__binding_invisible": ["notVisible", "hidden"],
            "common/visibility__binding_gone": ["notVisible", "hidden"],
        }
        for fixture_id, expected_asserts in expectations.items():
            fixture = self.by_id[fixture_id]
            self.assertEqual(fixture["class"], "interactive", fixture_id)
            steps = self._load(fixture, "test")["cases"][0]["steps"]
            asserts = [s["assert"] for s in steps if "assert" in s]
            self.assertEqual(asserts, expected_asserts, fixture_id)
            # the swept enum value is the data default
            layout = self._load(fixture, "layout")
            self.assertEqual(
                layout["data"][0]["defaultValue"], fixture_id.rsplit("_", 1)[-1]
            )

    # ---------------- handler declarations ---------------- #

    def test_handler_class_matches_what_the_converters_hand_it(self):
        """The declared closure is the VALUE type, not the platform event.

        Every converter unwraps its event and calls the handler with the
        changed value (`e.target.value` / `e.target.checked`), so a signature
        taken from type_mapping.json's event types would contradict the call
        site it is supposed to type.
        """
        expected = {
            ("common", "onclick"): interactive_rules.HANDLER_VOID,
            ("common", "onClick"): interactive_rules.HANDLER_VOID,
            ("common", "onAppear"): interactive_rules.HANDLER_VOID,
            ("common", "onPan"): interactive_rules.HANDLER_EVENT,
            ("TextField", "onTextChange"): interactive_rules.HANDLER_TEXT,
            ("TextView", "onTextChange"): interactive_rules.HANDLER_TEXT,
            ("SelectBox", "onValueChange"): interactive_rules.HANDLER_TEXT,
            ("Switch", "onValueChange"): interactive_rules.HANDLER_BOOL,
            ("CheckBox", "onValueChange"): interactive_rules.HANDLER_BOOL,
        }
        for key, cls in expected.items():
            specs = interactive_rules.INTERACTIVE_SPECS[key]
            handlers = [h for spec in specs for h in spec.handlers]
            self.assertEqual([h.cls for h in handlers], [cls], key)

    def test_every_declared_handler_is_a_known_closure_type(self):
        known = {
            interactive_rules.HANDLER_VOID,
            interactive_rules.HANDLER_TEXT,
            interactive_rules.HANDLER_BOOL,
            interactive_rules.HANDLER_EVENT,
        }
        for key, specs in interactive_rules.INTERACTIVE_SPECS.items():
            for spec in specs:
                for handler in spec.handlers:
                    self.assertIn(handler.cls, known, key)

    def test_handler_declaration_carries_no_default_value(self):
        """The closure is injected by the host, never defaulted by the layout."""
        for fixture in self.manifest["fixtures"]:
            if fixture["class"] != "interactive":
                continue
            layout = self._load(fixture, "layout")
            for entry in layout.get("data", []):
                if entry["name"] == interactive_rules.FIRE_HANDLER:
                    self.assertNotIn("defaultValue", entry, fixture["id"])

    # ---------------- case-insensitive path dedup ---------------- #

    def test_case_colliding_attributes_get_distinct_file_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            defs = {
                "common": {
                    "onclick": {"type": ["string", "array"], "description": "selector"},
                    "onClick": {"type": "binding", "description": "binding"},
                }
            }
            defs_path = _write_defs(Path(tmp), defs)
            out_dir = Path(tmp) / "out"
            generate_conformance(defs_path, out_dir)
            manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
            layouts = [f["layout"].lower() for f in manifest["fixtures"]]
            self.assertEqual(len(layouts), len(set(layouts)))
            for fixture in manifest["fixtures"]:
                self.assertTrue((out_dir / fixture["layout"]).is_file(), fixture["id"])
                self.assertTrue((out_dir / fixture["test"]).is_file(), fixture["id"])

    def test_control_shape_names_stay_path_safe(self):
        """A base-attribute value must not decide whether the control fixture's
        filename is safe to glob, quote or check out on another filesystem."""
        name = fixture_generator.shape_name({"text": "Clear me", "hint": 'a/b:"c"'})
        self.assertNotRegex(name, r"[^A-Za-z0-9._-]")
        # Distinct values still produce distinct names.
        self.assertNotEqual(
            fixture_generator.shape_name({"text": "a b"}),
            fixture_generator.shape_name({"text": "a c"}),
        )

    def test_every_control_fixture_on_disk_has_a_path_safe_name(self):
        for path in (REAL_CONFORMANCE_DIR / "fixtures" / "__control").glob("*.json"):
            self.assertRegex(path.name, r"^[A-Za-z0-9._-]+$", path.name)

    # ---------------- rule table hygiene ---------------- #

    def test_interactive_rule_table_matches_real_definitions(self):
        """Every rule-table key must exist in the real SSoT (no dead rules)."""
        defs = json.loads(REAL_DEFINITIONS.read_text(encoding="utf-8"))
        for section, attribute in interactive_rules.INTERACTIVE_SPECS:
            self.assertIn(attribute, defs.get(section, {}), f"{section}.{attribute}")

    def test_interactive_steps_stay_inside_runner_vocabulary(self):
        allowed_actions = {"waitFor", "tap", "input", "longPress", "selectOption", "swipe"}
        allowed_asserts = {"text", "visible", "notVisible", "hidden"}
        for specs in interactive_rules.INTERACTIVE_SPECS.values():
            for spec in specs:
                for step in spec.steps:
                    if "action" in step:
                        self.assertIn(step["action"], allowed_actions, step)
                    else:
                        self.assertIn(step["assert"], allowed_asserts, step)


class ConformanceGeneratorRealDefinitionsTest(unittest.TestCase):
    """Smoke tests against the repo's real attribute_definitions.json."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls._tmp.name) / "conformance"
        cls.summary = generate_conformance(REAL_DEFINITIONS, cls.out_dir)
        cls.manifest = json.loads((cls.out_dir / "manifest.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_full_coverage_no_silent_drops(self):
        defs = json.loads(REAL_DEFINITIONS.read_text(encoding="utf-8"))
        covered = {(f["component"], f["attribute"]) for f in self.manifest["fixtures"]}
        covered |= {(s["component"], s["attribute"]) for s in self.manifest["skipped"]}
        for section, attrs in defs.items():
            if section == "_comment" or not isinstance(attrs, dict):
                continue
            if isinstance(attrs.get("_alias_of"), str):
                # Component alias sections (B1) are covered by a single
                # section-level ledger entry — the canonical section owns
                # the per-attribute coverage.
                self.assertIn((section, "*"), covered)
                continue
            for attribute in attrs:
                self.assertIn((section, attribute), covered)

    def test_reasonable_volume(self):
        self.assertGreater(self.summary.fixture_count, 500)
        self.assertGreater(self.summary.assertable_count, 20)
        self.assertGreater(self.summary.skipped_count, 100)

    def test_interactive_volume_and_promotions(self):
        # 11 attributes promoted out of `callback` (v1 had 50; onPan joined
        # 2026-07 when `swipe` was recognized as a pan trigger; Toggle/Check
        # onValueChange left with the B1 alias collapse — the canonical
        # Switch/CheckBox rules carry the coverage; Web.onLoadFailed joined
        # 2026-09 as the 12th, firing on a page that fails; SelectBox
        # onValueChanged left in 1.9.6 when it became onValueChange's declared
        # alias, the 11th); every interactive fixture carries a state contract.
        self.assertEqual(self.summary.promoted, {"callback": 11})
        self.assertGreaterEqual(self.summary.interactive_count, 19)
        for fixture in self.manifest["fixtures"]:
            if fixture["class"] == "interactive":
                self.assertIsInstance(fixture["state"], dict, fixture["id"])
                self.assertIn("vars", fixture["state"], fixture["id"])
                self.assertIn("handlers", fixture["state"], fixture["id"])

    def test_tapbackground_is_also_drawn_on_a_view_with_a_tap(self):
        """tapBackground's second host (rules.COMMON_EXTRA_HOSTS, ruling (a),
        jsonui-cli 1.9.0): a View with a tap. Its binding case also gates the
        tap with a bound canTap, and the handler and the gate are declared, so
        the codegen hosts compile both forms of the pressed stage. The Button
        host's fixtures do not change."""
        common = self.out_dir / "fixtures" / "common"

        def load(name):
            return json.loads((common / f"{name}.layout.json").read_text(encoding="utf-8"))

        def target(layout):
            return next(c for c in layout["child"] if c.get("id") == rules.TARGET_ID)

        static, bound = load("tapBackground_on_View__static"), load("tapBackground_on_View__binding")
        self.assertEqual(target(static)["type"], "View")
        self.assertEqual(target(static)["onClick"], "@{conformanceTap}")
        self.assertNotIn("canTap", target(static))
        self.assertEqual(target(bound)["canTap"], "@{conformanceTapGate}")
        self.assertEqual(target(bound)["tapBackground"], "@{boundTapBackground}")
        data = {e["name"]: e for e in bound["data"]}
        # A handler is declared with no default; the codegens emit it as an
        # optional callback member.
        self.assertEqual(data["conformanceTap"], {"name": "conformanceTap", "class": "() -> Void"})
        self.assertEqual(data["conformanceTapGate"]["class"], "Boolean")

        button = target(load("tapBackground__binding"))
        self.assertEqual(button["type"], "Button")
        self.assertNotIn("canTap", button)
        self.assertNotIn("onClick", button)

    def test_disabledbackground_is_also_drawn_on_the_text_inputs_a_selectbox_and_a_view(self):
        """disabledBackground's second hosts (rules.COMMON_EXTRA_HOSTS, ticket
        textfield-textview-disabledbackground-narrower-than-common; the SelectBox
        and the View: ios-android-disabledbackground-four-older-differences): a fixed
        colour under a literal `enabled: false`, a bound one under a bound
        `enabled` whose value is false, on every platform."""
        entries = {f["id"]: f for f in self.manifest["fixtures"]}
        for host in ("TextField", "TextView", "SelectBox", "View"):
            self.assertNotIn(f"{host}/disabledBackground__static", entries)
            for case, colour, enabled in (("static", "#FF0000", False),
                                          ("binding", "@{boundDisabledBackground}", "@{conformanceEnabled}")):
                fixture_id = f"common/disabledBackground_on_{host}__{case}"
                self.assertEqual(entries[fixture_id]["platforms"], ["ios", "android", "web"], fixture_id)
                layout = json.loads((self.out_dir / "fixtures" / f"{fixture_id}.layout.json").read_text(encoding="utf-8"))
                target = next(c for c in layout["child"] if c.get("id") == rules.TARGET_ID)
                self.assertEqual((target["type"], target["disabledBackground"], target["enabled"]), (host, colour, enabled))
                if case == "binding":
                    data = {e["name"]: e for e in layout["data"]}
                    self.assertEqual((data["conformanceEnabled"]["class"], data["conformanceEnabled"]["defaultValue"]), ("Boolean", False))

    def test_unique_ids_and_case_insensitive_paths(self):
        ids = [f["id"] for f in self.manifest["fixtures"]]
        self.assertEqual(len(ids), len(set(ids)))
        lowered = [f["layout"].lower() for f in self.manifest["fixtures"]]
        self.assertEqual(len(lowered), len(set(lowered)), "macOS filename collision")

    def test_jsonui_test_validate_passes(self):
        """The fixtures this generator emits validate — against the
        `jsonui_test_cli` in THIS checkout.

        It used to run `jsonui-test` off `PATH`, which is the previously
        released build. Two releases were tagged with red CI because local
        suites were measuring that build: one where a new `[WARN]` line
        moved `Warnings:` off zero, and this assertion is on `Warnings: 0`.
        The trap has two doors — `subprocess` + `PATH`, and `import` +
        `sys.path` — and closing one does not close the other.

        Measured, not assumed: adding a warning to the checkout's screen
        validator left this test green while CI went red on the same change.

        `-m jsonui_test_cli.cli` with `PYTHONPATH` at the sibling tree is
        what makes the version under test the version being changed. The
        skip is gone with it: it was conditioned on the CLI being installed,
        which is a fact about the machine and not about this repository.
        """
        test_tools = REPO_ROOT / "test_tools"
        self.assertTrue((test_tools / "jsonui_test_cli" / "cli.py").is_file(),
                        f"no jsonui_test_cli to validate against in {test_tools}")
        env = {**os.environ, "PYTHONPATH": str(test_tools)}

        # Asserted, not implied by how the argv is built. "It runs the
        # checkout" is exactly the claim both burnt releases believed about
        # their local suites, and the only thing that separates believing it
        # from knowing it is asking where the import landed.
        where = subprocess.run(
            [sys.executable, "-c",
             "import jsonui_test_cli, sys; sys.stdout.write(jsonui_test_cli.__file__)"],
            capture_output=True, text=True, cwd=str(test_tools), env=env)
        self.assertTrue(where.stdout.startswith(str(REPO_ROOT)),
                        f"validating against {where.stdout!r}, not this checkout")

        proc = subprocess.run(
            [sys.executable, "-m", "jsonui_test_cli.cli", "validate",
             str(self.out_dir / "fixtures")],
            capture_output=True,
            text=True,
            cwd=str(test_tools),
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # The one warning a fixture may carry: a step key's driver floor that
        # cannot be checked here — the hosts vendor their drivers, so there is
        # no installed one to read (`within`, one line per platform). Any
        # other warning is a fixture's, and fails.
        warns = [line for line in proc.stdout.splitlines() if line.startswith("[WARN]")]
        floor = re.compile(r"^\[WARN\] 'within' requires the (android|ios|web) driver [0-9.]+ or newer; "
                           r"the installed version could not be read")
        self.assertEqual([w for w in warns if not floor.match(w)], [], proc.stdout)
        self.assertEqual(sorted(floor.match(w).group(1) for w in warns), ["android", "ios", "web"], proc.stdout)
        self.assertIn(f"Errors: 0, Warnings: {len(warns)}", proc.stdout)


class ConformanceCommandTest(unittest.TestCase):
    """`jui conformance` argparse dispatch."""

    def test_generate_subcommand_returns_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            defs_path = _write_defs(Path(tmp), SYNTHETIC_DEFS)
            from jui_cli.commands.conformance_cmd import cmd_conformance

            args = argparse.Namespace(
                conformance_target="generate",
                definitions=str(defs_path),
                out=str(Path(tmp) / "out"),
            )
            self.assertEqual(cmd_conformance(args), 0)
            self.assertTrue((Path(tmp) / "out" / "manifest.json").is_file())

    def test_missing_subcommand_prints_usage(self):
        from jui_cli.commands.conformance_cmd import cmd_conformance

        self.assertEqual(cmd_conformance(argparse.Namespace(conformance_target=None)), 1)


class RulesTableHygieneTest(unittest.TestCase):
    """The value tables are long dict literals — a repeated key is silent."""

    def test_no_duplicate_keys_in_the_value_tables(self):
        # A second `("TabView", "tabs")` shadowed the first with no error and
        # no diff in the generated fixture: the edit looked applied and was
        # not. Python cannot catch this, so the source is parsed for it.
        import ast
        from pathlib import Path as _Path

        from jui_cli.conformance import rules as rules_mod

        source = _Path(rules_mod.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if not isinstance(node.value, ast.Dict) or not names:
                continue
            seen: dict[str, int] = {}
            for key in node.value.keys:
                if key is None:  # ``**spread``
                    continue
                try:
                    literal = repr(ast.literal_eval(key))
                except ValueError:
                    continue
                seen[literal] = seen.get(literal, 0) + 1
            dupes = sorted(k for k, n in seen.items() if n > 1)
            self.assertEqual(dupes, [], f"{names[0]} has duplicate key(s): {dupes}")


if __name__ == "__main__":
    unittest.main()
