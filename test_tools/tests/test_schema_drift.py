"""Cross-repo drift guard: validator constants (jsonui-cli) must match the
canonical JSON Schemas (jsonui-test-runner).

Validation is driven entirely by the Python constants in
``jsonui_test_cli.schema`` / ``jsonui_test_cli.report`` — no schema file decides
whether a test file is valid — so the constants and the canonical schemas can
silently drift apart. These tests load the vendored copies of the schemas (see
``schema_fixtures/VENDOR.md``) and assert the two still agree. A failure means a
real drift: fix the constants or re-vendor + reconcile, never loosen the test.

``mock.schema.json`` is the one schema the CLI ships rather than vendors:
``mock generate`` writes it next to the mocks so their ``$schema`` line
resolves in an editor. It is still not read to validate anything, and the gate
below reads the shipped copy, so the bytes a project receives are the bytes
under test.
"""

import json
from pathlib import Path

import pytest

from jsonui_test_cli import schema as sc
from jsonui_test_cli import report as rp

FIXTURES = Path(__file__).parent / "schema_fixtures"


def _load(name):
    return json.loads((FIXTURES / f"{name}.schema.json").read_text("utf-8"))


def _load_mock_schema():
    """The mock schema is read from the copy the CLI actually ships.

    Unlike the other five, this one is not test-only: `mock generate` places
    it next to the mocks so their `$schema` line resolves. Vendoring a second
    test-only copy would leave the shipped bytes ungated — the exact hole
    this file exists to close — so the gate is pointed at the shipped copy
    and there are exactly two: canonical (jsonui-test-runner) and bundled.
    """
    from jsonui_test_cli.mock.generate import editor_schema_text
    return json.loads(editor_schema_text())


def _consts_from_actions(actions_schema):
    """Extract action consts, assert consts, and launch keys from actions.schema.json."""
    actions, asserts = set(), set()
    for d in actions_schema["definitions"].values():
        props = d.get("properties", {})
        if "action" in props and "const" in props["action"]:
            actions.add(props["action"]["const"])
        if "assert" in props and "const" in props["assert"]:
            asserts.add(props["assert"]["const"])
    launch = set((actions_schema["definitions"]["launch"].get("properties") or {}).keys())
    return actions, asserts, launch


def _top_props(schema):
    return set((schema.get("properties") or {}).keys())


def _responsive_variants(actions_schema):
    """Split #/definitions/responsive oneOf into (bucket-enum variant, constraint-object variant)."""
    one_of = actions_schema["definitions"]["responsive"]["oneOf"]
    named = next(v for v in one_of if v.get("type") == "string")
    constraint = next(v for v in one_of if v.get("type") == "object")
    return named, constraint


def _result_item_props(results_schema):
    return (
        results_schema["properties"]["suites"]["items"]["properties"]["results"]
        ["items"]["properties"]
    )


# --- actions.schema.json <-> schema.py -------------------------------------

def test_actions_match_supported_actions():
    actions, _, _ = _consts_from_actions(_load("actions"))
    assert actions == set(sc.SUPPORTED_ACTIONS), (
        "actions.schema.json action consts drifted from SUPPORTED_ACTIONS.\n"
        f"  only in schema: {sorted(actions - set(sc.SUPPORTED_ACTIONS))}\n"
        f"  only in const : {sorted(set(sc.SUPPORTED_ACTIONS) - actions)}"
    )


def test_assertions_match_supported_assertions():
    _, asserts, _ = _consts_from_actions(_load("actions"))
    assert asserts == set(sc.SUPPORTED_ASSERTIONS), (
        "actions.schema.json assert consts drifted from SUPPORTED_ASSERTIONS.\n"
        f"  only in schema: {sorted(asserts - set(sc.SUPPORTED_ASSERTIONS))}\n"
        f"  only in const : {sorted(set(sc.SUPPORTED_ASSERTIONS) - asserts)}"
    )


def test_launch_keys_match():
    _, _, launch = _consts_from_actions(_load("actions"))
    assert launch == set(sc.VALID_LAUNCH_KEYS), (
        "actions.schema.json launch props drifted from VALID_LAUNCH_KEYS.\n"
        f"  only in schema: {sorted(launch - set(sc.VALID_LAUNCH_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_LAUNCH_KEYS) - launch)}"
    )


# --- condition + responsive <-> schema.py -----------------------------------

def test_condition_keys_match():
    props = set(_load("actions")["definitions"]["condition"]["properties"].keys())
    assert props == set(sc.VALID_CONDITION_KEYS), (
        "actions.schema.json condition props drifted from VALID_CONDITION_KEYS.\n"
        f"  only in schema: {sorted(props - set(sc.VALID_CONDITION_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_CONDITION_KEYS) - props)}"
    )


def test_responsive_bucket_enum_matches():
    named, _ = _responsive_variants(_load("actions"))
    buckets = set(named["enum"])
    assert buckets == set(sc.RESPONSIVE_BUCKETS), (
        "actions.schema.json responsive bucket enum drifted from RESPONSIVE_BUCKETS.\n"
        f"  only in schema: {sorted(buckets - set(sc.RESPONSIVE_BUCKETS))}\n"
        f"  only in const : {sorted(set(sc.RESPONSIVE_BUCKETS) - buckets)}"
    )


def test_responsive_constraint_keys_match():
    _, constraint = _responsive_variants(_load("actions"))
    keys = set(constraint["properties"].keys())
    assert keys == set(sc.RESPONSIVE_CONSTRAINT_KEYS), (
        "actions.schema.json responsive constraint props drifted from RESPONSIVE_CONSTRAINT_KEYS.\n"
        f"  only in schema: {sorted(keys - set(sc.RESPONSIVE_CONSTRAINT_KEYS))}\n"
        f"  only in const : {sorted(set(sc.RESPONSIVE_CONSTRAINT_KEYS) - keys)}"
    )


def test_responsive_orientation_enum_matches():
    _, constraint = _responsive_variants(_load("actions"))
    orientation = set(constraint["properties"]["orientation"]["enum"])
    assert orientation == set(sc.RESPONSIVE_ORIENTATIONS), (
        "actions.schema.json responsive orientation enum drifted from RESPONSIVE_ORIENTATIONS"
    )


def test_set_orientation_action_enum_matches():
    schema = _load("actions")
    action = next(
        d for d in schema["definitions"].values()
        if (d.get("properties") or {}).get("action", {}).get("const") == "setOrientation"
    )
    orientation = set(action["properties"]["orientation"]["enum"])
    assert orientation == set(sc.RESPONSIVE_ORIENTATIONS), (
        "actions.schema.json setOrientation orientation enum drifted from RESPONSIVE_ORIENTATIONS"
    )


# --- screen-test / flow-test top-level <-> per-type key sets ----------------
# One set per type (not the union): the union let flow-only keys pass silently
# in screen tests, which is exactly the wrong-type mistake worth catching.

def test_screen_top_level_keys_match():
    props = _top_props(_load("screen-test"))
    assert props == set(sc.VALID_SCREEN_TOP_LEVEL_KEYS), (
        "screen-test top-level props drifted from VALID_SCREEN_TOP_LEVEL_KEYS.\n"
        f"  only in schema: {sorted(props - set(sc.VALID_SCREEN_TOP_LEVEL_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_SCREEN_TOP_LEVEL_KEYS) - props)}"
    )


def test_flow_top_level_keys_match():
    props = _top_props(_load("flow-test"))
    assert props == set(sc.VALID_FLOW_TOP_LEVEL_KEYS), (
        "flow-test top-level props drifted from VALID_FLOW_TOP_LEVEL_KEYS.\n"
        f"  only in schema: {sorted(props - set(sc.VALID_FLOW_TOP_LEVEL_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_FLOW_TOP_LEVEL_KEYS) - props)}"
    )


# --- screen-test case objects <-> VALID_CASE_KEYS ---------------------------

def test_screen_case_keys_match():
    props = set(_load("screen-test")["properties"]["cases"]["items"]["properties"].keys())
    assert props == set(sc.VALID_CASE_KEYS), (
        "screen-test.schema.json case props drifted from VALID_CASE_KEYS.\n"
        f"  only in schema: {sorted(props - set(sc.VALID_CASE_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_CASE_KEYS) - props)}"
    )


# --- description.schema.json <-> VALID_DESCRIPTION_KEYS ---------------------

def test_description_keys_match():
    props = _top_props(_load("description"))
    assert props == set(sc.VALID_DESCRIPTION_KEYS), (
        "description.schema.json props drifted from VALID_DESCRIPTION_KEYS.\n"
        f"  only in schema: {sorted(props - set(sc.VALID_DESCRIPTION_KEYS))}\n"
        f"  only in const : {sorted(set(sc.VALID_DESCRIPTION_KEYS) - props)}"
    )


# --- results.schema.json <-> report.py (the three-point results contract) --

def test_results_status_enum_matches():
    schema = _load("results")
    status = set(_result_item_props(schema)["status"]["enum"])
    assert status == set(rp.VALID_RESULT_STATUSES), (
        "results.schema.json status enum drifted from report.VALID_RESULT_STATUSES"
    )


def test_results_platform_enum_matches():
    schema = _load("results")
    platform = set(schema["properties"]["platform"]["enum"])
    assert platform == set(rp.VALID_RESULT_PLATFORMS), (
        "results.schema.json platform enum drifted from report.VALID_RESULT_PLATFORMS"
    )


def test_results_top_level_keys_match():
    schema = _load("results")
    top = set(schema["properties"].keys())
    assert top == set(rp.VALID_RESULTS_TOP_LEVEL_KEYS), (
        "results.schema.json top-level props drifted from report.VALID_RESULTS_TOP_LEVEL_KEYS.\n"
        f"  only in schema: {sorted(top - set(rp.VALID_RESULTS_TOP_LEVEL_KEYS))}\n"
        f"  only in const : {sorted(set(rp.VALID_RESULTS_TOP_LEVEL_KEYS) - top)}"
    )


def test_results_skip_reason_enum_matches():
    schema = _load("results")
    reasons = set(_result_item_props(schema)["skipReason"]["enum"])
    assert reasons == set(rp.VALID_SKIP_REASONS), (
        "results.schema.json skipReason enum drifted from report.VALID_SKIP_REASONS.\n"
        f"  only in schema: {sorted(reasons - set(rp.VALID_SKIP_REASONS))}\n"
        f"  only in const : {sorted(set(rp.VALID_SKIP_REASONS) - reasons)}"
    )


def test_results_failure_reason_enum_matches():
    schema = _load("results")
    reasons = set(_result_item_props(schema)["failureReason"]["enum"])
    assert reasons == set(rp.VALID_FAILURE_REASONS), (
        "results.schema.json failureReason enum drifted from report.VALID_FAILURE_REASONS.\n"
        f"  only in schema: {sorted(reasons - set(rp.VALID_FAILURE_REASONS))}\n"
        f"  only in const : {sorted(set(rp.VALID_FAILURE_REASONS) - reasons)}"
    )


def test_results_version_is_const_1():
    schema = _load("results")
    assert schema["properties"]["version"] == {"const": 1}, (
        "results.schema.json version const drifted (skipReason landed as an "
        "optional field on version 1; a bump must be encoded in report.RESULTS_VERSION)"
    )
    assert rp.RESULTS_VERSION == 1


def test_results_orientation_enums_match():
    """Both orientation fields, in both directions.

    They are a pair, so a schema that grew one of them and a constant that
    knows only the other is the drift worth catching here — the halves are
    checked separately rather than as a set, so `only in schema` names which
    one moved.
    """
    props = _result_item_props(_load("results"))
    for field in ("declaredOrientation", "observedOrientation"):
        assert field in props, (
            f"results.schema.json lost {field}; report.VALID_RESULT_KEYS still "
            f"lists it, so a driver writing it would validate against a schema "
            f"that rejects it"
        )
        assert set(props[field]["enum"]) == set(rp.VALID_RESULT_ORIENTATIONS), (
            f"results.schema.json {field} enum drifted from "
            f"report.VALID_RESULT_ORIENTATIONS"
        )


def test_results_item_keys_match():
    schema = _load("results")
    keys = set(_result_item_props(schema).keys())
    assert keys == set(rp.VALID_RESULT_KEYS), (
        "results.schema.json result-item props drifted from report.VALID_RESULT_KEYS.\n"
        f"  only in schema: {sorted(keys - set(rp.VALID_RESULT_KEYS))}\n"
        f"  only in const : {sorted(set(rp.VALID_RESULT_KEYS) - keys)}"
    )


# --- mock.schema.json <-> validation/mock.py -------------------------------
# The mock schema was outside this guard until 2026-08-25, and it showed:
# `bodyFile` and `contentType` reached the CLI constant and the schema
# separately, by hand, and `contractViolations` nearly did the same. The
# scenario object is closed in the schema, so a key the CLI accepts but the
# schema omits is a red squiggle in the author's editor over a file the tool
# says is fine.

def test_mock_scenario_keys_match():
    schema = _load_mock_schema()
    from jsonui_test_cli.validation import mock as mk
    props = set(schema["properties"]["scenarios"]["additionalProperties"]["properties"].keys())
    assert props == set(mk.VALID_SCENARIO_KEYS), (
        "mock.schema.json scenario props drifted from validation.mock.VALID_SCENARIO_KEYS.\n"
        f"  only in schema: {sorted(props - set(mk.VALID_SCENARIO_KEYS))}\n"
        f"  only in const : {sorted(set(mk.VALID_SCENARIO_KEYS) - props)}"
    )


def test_mock_scenario_object_stays_closed():
    """A closed object is what makes the key list load-bearing in an editor."""
    schema = _load_mock_schema()
    scenario = schema["properties"]["scenarios"]["additionalProperties"]
    assert scenario.get("additionalProperties") is False


def test_mock_contract_violations_categories_match():
    schema = _load_mock_schema()
    from jsonui_test_cli.mock.generate import _VIOLATION_CATEGORIES
    declared = set(
        schema["properties"]["scenarios"]["additionalProperties"]
        ["properties"]["contractViolations"]["properties"].keys()
    ) - {"reason"}
    assert declared == set(_VIOLATION_CATEGORIES), (
        "mock.schema.json contractViolations categories drifted from "
        "generate._VIOLATION_CATEGORIES.\n"
        f"  only in schema: {sorted(declared - set(_VIOLATION_CATEGORIES))}\n"
        f"  only in const : {sorted(set(_VIOLATION_CATEGORIES) - declared)}"
    )


# --- the gate itself ---------------------------------------------------------
# Pointing the mock assertions at the shipped copy is only worth anything if a
# shipped copy that disagrees with the constants actually turns them red. This
# drifts the bundled bytes on purpose and measures that it does.

def test_a_drifted_bundle_turns_the_gate_red(monkeypatch):
    from jsonui_test_cli.mock import generate as gen

    drifted = _load_mock_schema()
    scenario = drifted["properties"]["scenarios"]["additionalProperties"]
    removed = scenario["properties"].pop("contractViolations")
    assert removed, "fixture assumption: the key is in the shipped schema"
    monkeypatch.setattr(gen, "editor_schema_text", lambda: json.dumps(drifted))

    with pytest.raises(AssertionError, match="only in const"):
        test_mock_scenario_keys_match()


def test_a_bundle_that_opens_the_scenario_object_turns_the_gate_red(monkeypatch):
    from jsonui_test_cli.mock import generate as gen

    drifted = _load_mock_schema()
    drifted["properties"]["scenarios"]["additionalProperties"]["additionalProperties"] = True
    monkeypatch.setattr(gen, "editor_schema_text", lambda: json.dumps(drifted))

    with pytest.raises(AssertionError):
        test_mock_scenario_object_stays_closed()


def test_driver_requirements_match_the_schemas():
    """`x-requires-driver` in the schemas <-> KEY_DRIVER_REQUIREMENTS.

    Pinned in both directions so that adding a key to the schema without
    stating its runtime requirement, or stating one the schema does not
    carry, is a red test rather than a declaration that validates green and
    is then ignored by an older driver in silence.
    """
    from_schema = _schema_driver_requirements()
    assert from_schema == sc.KEY_DRIVER_REQUIREMENTS, (
        "driver requirements drifted from the schemas.\n"
        f"    only in schema: {sorted(from_schema.keys() - sc.KEY_DRIVER_REQUIREMENTS.keys())}\n"
        f"    only in const : {sorted(sc.KEY_DRIVER_REQUIREMENTS.keys() - from_schema.keys())}"
    )


def _requirement_key(key, spec):
    """A step definition's floor is keyed by the step it defines
    (`action:setSliderValue`, `assert:value`), the name a test file uses;
    any other definition (`within`) by its own name."""
    props = spec.get("properties", {})
    for kind in ("action", "assert"):
        const = props.get(kind, {}).get("const") if isinstance(props.get(kind), dict) else None
        if isinstance(const, str):
            return f"{kind}:{const}"
    return key


def _schema_driver_requirements(schemas=None):
    """`x-requires-driver` per key, read where the schemas declare it: the
    top level of screen-test and flow-test, a screen-test case, and a step
    key's definition in actions (`within`, which a step and a condition
    reference).

    KEY_DRIVER_REQUIREMENTS is keyed by name alone, and
    `runtime_support.collect_declared_keys` counts a case-level declaration
    under the same name, so every place a key is declared has to carry the
    same floor. Two different floors for one name are an AssertionError here
    rather than the last one read silently winning — which is what the first
    version of this loop did across the two schemas.
    """
    schemas = schemas or {name: _load(name) for name in ("screen-test", "flow-test", "actions")}
    found: dict = {}
    for name, schema in schemas.items():
        places = [("", schema.get("properties", {}))]
        if name == "screen-test":
            places.append((".cases[]", schema["properties"]["cases"]["items"]["properties"]))
        if name == "actions":
            places = [(".definitions", schema.get("definitions", {}))]
        for where, props in places:
            for key, spec in props.items():
                if isinstance(spec, dict) and "x-requires-driver" in spec:
                    found.setdefault(_requirement_key(key, spec), []).append(
                        (f"{name}{where}", spec["x-requires-driver"]))
    merged = {}
    for key, seen in found.items():
        floors = {json.dumps(req, sort_keys=True) for _, req in seen}
        assert len(floors) == 1, (
            f"'{key}' carries different x-requires-driver floors: {seen} — "
            "KEY_DRIVER_REQUIREMENTS holds one per key")
        merged[key] = seen[0][1]
    return merged


def test_case_level_driver_requirements_are_read():
    """The case-level `initialState` carries a floor in screen-test, and it
    is read: a case declaration is a declaration of the key."""
    case_props = _load("screen-test")["properties"]["cases"]["items"]["properties"]
    case_keys = {k for k, v in case_props.items()
                 if isinstance(v, dict) and "x-requires-driver" in v}
    assert case_keys, "screen-test cases carry no x-requires-driver — the case pin reads nothing"
    assert case_keys <= sc.KEY_DRIVER_REQUIREMENTS.keys()
    for key in case_keys:
        assert case_props[key]["x-requires-driver"] == sc.KEY_DRIVER_REQUIREMENTS[key]


def test_two_floors_for_one_key_are_refused():
    """A case floor that differs from the file's is an error, not overwritten."""
    screen = json.loads(json.dumps(_load("screen-test")))
    case_props = screen["properties"]["cases"]["items"]["properties"]
    case_props["initialState"]["x-requires-driver"] = {"ios": "9.9.9"}
    with pytest.raises(AssertionError, match="different x-requires-driver floors"):
        _schema_driver_requirements({"screen-test": screen, "flow-test": _load("flow-test")})


def test_results_suite_keys_match():
    schema = _load("results")
    suite = set(schema["properties"]["suites"]["items"]["properties"].keys())
    assert suite == set(rp.VALID_SUITE_KEYS), (
        "results.schema.json suite props drifted from report.VALID_SUITE_KEYS.\n"
        f"  only in schema: {sorted(suite - set(rp.VALID_SUITE_KEYS))}\n"
        f"  only in const : {sorted(set(rp.VALID_SUITE_KEYS) - suite)}"
    )


def test_results_run_pattern_matches():
    schema = _load("results")
    assert schema["properties"]["run"]["pattern"] == rp.RUN_ID.pattern


# --- verify-record.schema.json <-> verify/record.py (01 §14.1 T12) -----------

#: Where the schema holds an enum -> the record.py constant that mirrors it.
VERIFY_ENUMS = {
    "platform": "PLATFORMS",
    "inputFile.role": "ROLES",
    "test.status": "TEST_STATUSES",
    "unitResult.status": "UNIT_STATUSES",
    "owner.kind": "OWNER_KINDS",
    "scopeMocked.method": "HTTP_METHODS",
    "suppressed.rule": "SUPPRESS_RULES",
    "unexecutedBranch.kind": "BRANCH_KINDS",
    "unexecutedBranch.precision": "PRECISIONS",
    "unexecutedBranch.tags[]": "TAGS",
    "responseStatus.state": "RESPONSE_STATES",
    "responseStatus.by": "EXCLUSION_BY",
    "responseOp.method": "HTTP_METHODS",
    "mutant.operator": "OPERATORS",
    "mutant.status": "MUTANT_STATUSES",
    "mutationRow.detected": "ROW_DETECTED",
    "mutationUnit.detected": "UNIT_DETECTED",
}
LIMIT_WORDS = ("minimum", "maxLength", "minLength", "minItems", "maxItems")


def _verify_schema():
    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        assert len(keys) == len(set(keys)), f"a key written twice: {keys}"
        return dict(pairs)
    return json.loads((FIXTURES / "verify-record.schema.json").read_text("utf-8"),
                      object_pairs_hook=no_duplicates)


def _verify_places(defs):
    """(place, node) for every $defs entry and each of its direct properties
    (and an array property's items as "<place>[]"); if / then / else stay out."""
    for name, node in defs.items():
        yield name, node
        for key, prop in (node.get("properties") or {}).items():
            yield f"{name}.{key}", prop
            if isinstance(prop.get("items"), dict):
                yield f"{name}.{key}[]", prop["items"]


def _verify_conditions(defs):
    found = []
    for name, node in defs.items():
        for cond in ([node] if "if" in node else []) + node.get("allOf", []):
            (key,) = cond["if"]["required"]
            assert list(cond["if"]["properties"]) == [key]
            found.append((name, key, cond["if"]["properties"][key]["const"],
                          cond.get("then"), cond.get("else")))
    return found


def test_t12_verify_record_schema_matches_the_constants():
    from jsonui_test_cli.verify import record as vr

    schema = _verify_schema()
    defs = schema["$defs"]
    assert [d["$ref"] for d in schema["oneOf"]] == ["#/$defs/runRecord", "#/$defs/mutationRecord"]

    objects = {n: d for n, d in defs.items() if d.get("type") == "object"}
    assert set(objects) == set(vr.KEYS)
    for name, node in objects.items():
        assert node["required"] == vr.KEYS[name], name
        assert list(node["properties"]) == vr.KEYS[name] + vr.OPTIONAL_KEYS.get(name, []), name
        assert node["additionalProperties"] is False, name
    assert set(vr.OPTIONAL_KEYS) <= set(objects)

    kinds = tuple(defs[n]["properties"]["kind"]["const"] for n in ("runRecord", "mutationRecord"))
    assert kinds == vr.KINDS
    for n in ("runRecord", "mutationRecord"):
        assert defs[n]["properties"]["format"]["const"] == vr.FORMAT
        assert defs[n]["properties"]["version"]["const"] == vr.VERSION

    places = list(_verify_places(defs))
    enums = {p: tuple(n["enum"]) for p, n in places if "enum" in n}
    assert set(enums) == set(VERIFY_ENUMS)
    for place, values in enums.items():
        assert values == getattr(vr, VERIFY_ENUMS[place]), place

    patterns = {p: n["pattern"] for p, n in places if "pattern" in n}
    assert patterns == vr.PATTERNS

    limits = {p: {w: n[w] for w in LIMIT_WORDS if w in n} for p, n in places}
    assert {p: v for p, v in limits.items() if v} == vr.LIMITS

    def nullable(node):
        t = node.get("type")
        return ((isinstance(t, list) and "null" in t)
                or any(alt.get("type") == "null" for alt in node.get("oneOf", [])))
    assert {p for p, n in places if nullable(n)} == vr.NULLABLE

    assert _verify_conditions(defs) == list(vr.CONDITIONS)


def test_verify_record_types_match_the_schema():
    """What else the checker reads per key: the type, the $ref, the array items."""
    from jsonui_test_cli.verify import record as vr

    defs = _verify_schema()["$defs"]

    def describe(node):
        if "$ref" in node:
            return ("ref", node["$ref"].rsplit("/", 1)[1])
        if "const" in node:
            return ("const", node["const"])
        if "oneOf" in node:
            alts = node["oneOf"]
            if len(alts) == 2 and alts[0] == {"type": "null"}:
                return ("nullor", alts[1]["$ref"].rsplit("/", 1)[1])
            return ("killedBy",)
        if "enum" in node:
            return ("enum", tuple(node["enum"]))
        t = node["type"]
        t = [x for x in t if x != "null"][0] if isinstance(t, list) else t
        if t == "array":
            return ("array", describe(node["items"]))
        return {"string": ("str",), "integer": ("int",), "boolean": ("bool",)}[t]

    def ours(desc):
        if desc[0] == "enum":
            return ("enum", desc[1])
        if desc[0] == "array":
            return ("array", ours(desc[1]))
        return desc

    for name, node in defs.items():
        spec = vr.TYPES[name]
        if node.get("type") == "object":
            assert set(spec) == set(node["properties"]), name
            for key, prop in node["properties"].items():
                assert ours(spec[key]) == describe(prop), f"{name}.{key}"
        else:
            assert ours(spec) == describe(node), name
    assert set(vr.TYPES) == set(defs)


#: Where each object of a run record sits -> its $defs name (06 §19.2).
_RUN_RECORD_OBJECTS = {
    "": "runRecord", "tool": "tool", "run": "run", "run.phases": "runPhases", "inputs": "inputs", "inputs.files[]": "inputFile",
    "tests[]": "test", "tests[].failure": "failure", "expected[]": "rowKey", "unit[]": "unitResult",
    "unit[].failure": "failure", "scope": "scope", "scope.real[]": "scopeReal", "scope.mocked[]": "scopeMocked",
    "extents[]": "extent", "extents[].owner": "owner", "unexecuted": "unexecuted",
    "unexecuted.branches[]": "unexecutedBranch", "unexecuted.branches[].start": "position",
    "unexecuted.branches[].end": "position", "unexecuted.branches[].owner": "owner",
    "unexecuted.branches[].suppressed": "suppressed", "responses": "responses",
    "responses.openapi[]": "openapiFile", "responses.ops[]": "responseOp",
    "responses.ops[].statuses[]": "responseStatus",
}


def _objects(value, place=""):
    if isinstance(value, dict):
        yield place, value
        for k, v in value.items():
            yield from _objects(v, f"{place}.{k}" if place else k)
    elif isinstance(value, list):
        for v in value:
            yield from _objects(v, f"{place}[]")


def test_a_written_run_record_has_the_schema_keys(tmp_path, monkeypatch):
    """`verify run`'s record, object by object, against the schema's `required` lists."""
    from jsonui_test_cli.verify import run, runners
    from tests._verify_project import isolate, FakeWebRunner, coverage_b, make_project, raw_results

    isolate(monkeypatch, tmp_path / "base")
    app = make_project(tmp_path / "app")
    defs = _verify_schema()["$defs"]
    seen = set()
    # One run with a failed test (failure objects), one that passes (extents and arms).
    for statuses in (None, {}):
        monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
            app, results=lambda job: raw_results(app, statuses=statuses), exit_code=1, coverage=coverage_b(app)))
        summary = run.run_verify(app, screens=["register"], platforms=["web"], coverage=True, timeout=None,
                                 lock_wait=1, keep_temp=False, progress=None)
        doc = json.loads(Path(summary.platforms[0].screens[0].record).read_text("utf-8"))
        for place, obj in _objects(doc):
            name = _RUN_RECORD_OBJECTS.get(place)
            assert name is not None, f"an object at {place} the table does not know"
            # an optional key (01 §6.1 run.phases) follows the required ones
            optional = [k for k in defs[name]["properties"] if k not in defs[name]["required"] and k in obj]
            assert list(obj) == defs[name]["required"] + optional, (place, list(obj))
            seen.add(name)
    assert seen == set(_RUN_RECORD_OBJECTS.values())
