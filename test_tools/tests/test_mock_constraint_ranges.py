"""A value the mock tools make up stays inside the range its schema declares, and `--check` reads the ranges.

Regression: jui-test-mock-generate-ignores-integer-minimum.

The default body, the required fields `--update-default` adds and the value
where a self-reference stops were drawn from the type alone (an integer was
`0`), so a field declared `minimum: 1` came out `0`; a screen that refuses the
out-of-contract value then failed its tests against the tool's own mock. The
check compared types, `enum` and `const` only, so it passed the `0` too — in
generated/ and in a hand-written mock alike. The same held for `maximum`, both
spellings of `exclusiveMinimum` / `exclusiveMaximum`, `multipleOf`, a string's
`minLength` / `maxLength` and an array's `minItems` / `maxItems`.

Every arm below fails on the code before the fix (the value was 0, "string"
or one element; the check found nothing) — each is a positive control.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from jsonui_test_cli.mock.contract import ContractIndex
from jsonui_test_cli.mock.generate import (
    GENERATED_DIR,
    add_missing_required,
    compare_to_schema,
    generate,
    update_default,
)
from jsonui_test_cli.mock.openapi import OpenApiDoc


def _holder(prop: dict) -> dict:
    return {"type": "object", "required": ["v"], "properties": {"v": prop}}


def _doc(components: dict | None = None, openapi: str = "3.0.3") -> OpenApiDoc:
    return OpenApiDoc({"openapi": openapi, "paths": {}, "components": {"schemas": components or {}}})


def _default(prop, components=None, openapi="3.0.3"):
    return _doc(components, openapi).sample_for_schema(_holder(prop))["v"]


def _added(prop, components=None, openapi="3.0.3"):
    body: dict = {}
    add_missing_required(_doc(components, openapi), _holder(prop), body)
    return body["v"]


def _empty(prop, components=None, openapi="3.0.3"):
    return _doc(components, openapi).empty_for_schema(_holder(prop))["v"]


def _findings(prop, value, components=None, openapi="3.0.3") -> list:
    return compare_to_schema(_doc(components, openapi), _holder(prop), {"v": value}).violations


# (name, schema, the value made up, a value the check must name, the line it names it with)
ROWS = {
    "integer minimum": ({"type": "integer", "minimum": 1}, 1, 0, ".v: 0 is below the contract's minimum 1"),
    "integer maximum below 0": ({"type": "integer", "maximum": -1}, -1, 0, ".v: 0 is above the contract's maximum -1"),
    "integer minimum and maximum": ({"type": "integer", "minimum": 10, "maximum": 20}, 10, 21,
                                    ".v: 21 is above the contract's maximum 20"),
    "integer 3.0 exclusiveMinimum": ({"type": "integer", "minimum": 0, "exclusiveMinimum": True}, 1, 0,
                                     ".v: 0 is below the contract's exclusive minimum 0"),
    "integer 3.0 exclusiveMaximum": ({"type": "integer", "maximum": 0, "exclusiveMaximum": True}, -1, 0,
                                     ".v: 0 is above the contract's exclusive maximum 0"),
    "integer 3.1 exclusiveMinimum": ({"type": "integer", "exclusiveMinimum": 0}, 1, 0,
                                     ".v: 0 is below the contract's exclusive minimum 0"),
    "integer 3.1 exclusiveMaximum": ({"type": "integer", "exclusiveMaximum": 0}, -1, 0,
                                     ".v: 0 is above the contract's exclusive maximum 0"),
    "integer multipleOf": ({"type": "integer", "multipleOf": 5, "minimum": 1}, 5, 3,
                           ".v: 3 is not a multiple of 5"),
    "number minimum": ({"type": "number", "minimum": 0.5}, 0.5, 0, ".v: 0 is below the contract's minimum 0.5"),
    "number maximum below 0": ({"type": "number", "maximum": -0.5}, -0.5, 0,
                               ".v: 0 is above the contract's maximum -0.5"),
    "number 3.1 exclusiveMinimum": ({"type": "number", "exclusiveMinimum": 0}, 1, 0,
                                    ".v: 0 is below the contract's exclusive minimum 0"),
    "number multipleOf": ({"type": "number", "multipleOf": 0.25, "minimum": 0.1}, 0.25, 0.3,
                          ".v: 0.3 is not a multiple of 0.25"),
    "string minLength": ({"type": "string", "minLength": 8}, "stringxx", "ab",
                         ".v: 2 characters, the contract's minLength is 8"),
    "string maxLength": ({"type": "string", "maxLength": 3}, "str", "abcd",
                         ".v: 4 characters, the contract's maxLength is 3"),
    "array minItems": ({"type": "array", "minItems": 2, "items": {"type": "integer"}}, [0, 0], [1],
                       ".v: 1 elements, the contract's minItems is 2"),
    "array maxItems": ({"type": "array", "maxItems": 0, "items": {"type": "integer"}}, [], [1],
                       ".v: 1 elements, the contract's maxItems is 0"),
}


@pytest.mark.parametrize("name", list(ROWS))
def test_the_default_body_holds_a_value_inside_the_range(name):
    schema, made_up, _, _ = ROWS[name]
    assert _default(schema) == made_up


@pytest.mark.parametrize("name", list(ROWS))
def test_update_default_adds_a_value_inside_the_range(name):
    schema, made_up, _, _ = ROWS[name]
    assert _added(schema) == made_up


@pytest.mark.parametrize("name", [n for n in ROWS if not n.startswith("array") and not n.startswith("string")])
def test_the_empty_scenario_holds_a_number_inside_the_range(name):
    schema, made_up, _, _ = ROWS[name]
    assert _empty(schema) == made_up


@pytest.mark.parametrize("name", list(ROWS))
def test_the_check_names_a_value_outside_the_range(name):
    schema, made_up, outside, line = ROWS[name]
    assert _findings(schema, outside) == [line]
    # The control: the value the tool makes up passes the same check, so the line above is the range read, not
    # every value refused.
    assert _findings(schema, made_up) == []


def test_zero_stays_where_the_range_holds_it():
    """The plainest value is still 0 when 0 is allowed: only a range that excludes it moves the value."""
    assert _default({"type": "integer", "minimum": -5}) == 0
    assert _default({"type": "integer", "maximum": 5}) == 0
    assert _findings({"type": "integer", "minimum": -5}, -6) == [".v: -6 is below the contract's minimum -5"]


# ---- nullable: a value in generate and --update-default, null in the empty scenario --------------------------

NULLABLE = {
    "3.0 nullable": ({"type": "integer", "nullable": True, "minimum": 1}, "3.0.3"),
    "3.1 type list": ({"type": ["integer", "null"], "minimum": 1}, "3.1.0"),
}


@pytest.mark.parametrize("name", list(NULLABLE))
def test_a_nullable_field_carries_a_value_in_range_and_null_when_empty(name):
    schema, openapi = NULLABLE[name]
    assert _default(schema, openapi=openapi) == 1
    assert _added(schema, openapi=openapi) == 1
    assert _empty(schema, openapi=openapi) is None
    assert _findings(schema, 0, openapi=openapi) == [".v: 0 is below the contract's minimum 1"]
    assert _findings(schema, None, openapi=openapi) == []


# ---- arrays in the empty scenario ----------------------------------------------------------------------------

def test_an_array_that_may_not_be_empty_holds_min_items_empty_elements():
    schema = {"type": "array", "minItems": 2,
              "items": {"type": "object", "properties": {"n": {"type": "integer", "minimum": 1},
                                                         "tags": {"type": "array", "items": {"type": "string"}}}}}
    assert _empty(schema) == [{"n": 1, "tags": []}, {"n": 1, "tags": []}]
    assert _empty({"type": "array", "items": {"type": "integer"}}) == []   # without minItems: empty, as before


# ---- nesting -------------------------------------------------------------------------------------------------

AT_LEAST_ONE = {"type": "integer", "minimum": 1}
NESTS = {
    "$ref": ({"$ref": "#/components/schemas/N"}, {"N": AT_LEAST_ONE}, 1, 0,
             ".v: 0 is below the contract's minimum 1"),
    "$ref beside nullable": ({"$ref": "#/components/schemas/N", "nullable": True}, {"N": AT_LEAST_ONE}, 1, 0,
                             ".v: 0 is below the contract's minimum 1"),
    "allOf [$ref]": ({"allOf": [{"$ref": "#/components/schemas/N"}]}, {"N": AT_LEAST_ONE}, 1, 0,
                     ".v: 0 is below the contract's minimum 1"),
    "allOf of a type and a minimum": ({"allOf": [{"type": "integer"}, {"minimum": 1}]}, {}, 1, 0,
                                      ".v: 0 is below the contract's minimum 1"),
    "oneOf with a null branch": ({"oneOf": [AT_LEAST_ONE, {"type": "null"}]}, {}, 1, 0,
                                 ".v: 0 is below the contract's minimum 1"),
    "array element": ({"type": "array", "items": AT_LEAST_ONE}, {}, [1], [1, 0],
                      ".v[1]: 0 is below the contract's minimum 1"),
    "deep properties": ({"type": "object", "properties": {"a": {"type": "object", "properties": {"b": AT_LEAST_ONE}}}},
                        {}, {"a": {"b": 1}}, {"a": {"b": 0}}, ".v.a.b: 0 is below the contract's minimum 1"),
}


@pytest.mark.parametrize("name", list(NESTS))
def test_a_nested_range_is_honoured_and_checked(name):
    schema, components, made_up, outside, line = NESTS[name]
    assert _default(schema, components) == made_up
    assert _added(schema, components) == made_up
    assert _findings(schema, outside, components) == [line]
    assert _findings(schema, made_up, components) == []


def test_a_self_reference_stops_at_a_value_inside_the_range():
    """Where synthesis has to stop (a schema that refers to itself) the value obeys the range too."""
    from jsonui_test_cli.mock.openapi import _stop_value
    node = {"type": "object", "properties": {
        "depth": {"type": "integer", "minimum": 1},
        "next": {"$ref": "#/components/schemas/Node"}}}
    sample = _doc({"Node": node}).sample_for_schema({"$ref": "#/components/schemas/Node"})
    assert sample["depth"] == 1 and sample["next"] == {}
    assert _stop_value({"type": "integer", "minimum": 3}) == 3


# ---- what this version leaves as it was ----------------------------------------------------------------------

def test_pattern_is_neither_drawn_nor_checked():
    """Out of scope by decision: no value is drawn for a pattern, so checking one would report the generator's own
    "string" as drift. Pinned so a later change is a decision, not an accident."""
    schema = {"type": "string", "pattern": "^[A-Z]{3}$"}
    assert _default(schema) == "string"
    assert _findings(schema, "string") == []


def test_an_example_outside_the_range_is_served_as_written():
    """The author's example (and default) wins over the made-up value, as before."""
    assert _default({"type": "integer", "minimum": 1, "example": 0}) == 0
    assert _default({"type": "integer", "minimum": 1, "default": 7}) == 7


# ---- end to end: the three commands, and the request side of mock serve -------------------------------------

SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "t", "version": "1"},
    "paths": {"/api/boxes": {
        "get": {"operationId": "listBoxes",
                "parameters": [{"name": "per_page", "in": "query", "schema": {"type": "integer", "minimum": 1,
                                                                             "maximum": 100}}],
                "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {
                    "$ref": "#/components/schemas/BoxList"}}}}}},
        "post": {"operationId": "createBox",
                 "requestBody": {"required": True, "content": {"application/json": {"schema": {
                     "$ref": "#/components/schemas/Box"}}}},
                 "responses": {"201": {"description": "ok", "content": {"application/json": {"schema": {
                     "$ref": "#/components/schemas/Box"}}}}}},
    }},
    "components": {"schemas": {
        "Box": {"type": "object", "required": ["id", "capacity", "slots"], "properties": {
            "id": {"type": "string", "format": "uuid"},
            "capacity": {"type": "integer", "nullable": True, "minimum": 1},
            "ratio": {"type": "number", "minimum": 0, "exclusiveMinimum": True, "maximum": 1},
            "code": {"type": "string", "minLength": 2, "maxLength": 4},
            "slots": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 1}}}},
        "BoxList": {"type": "object", "required": ["total", "boxes"], "properties": {
            "total": {"type": "integer", "minimum": 0},
            "boxes": {"type": "array", "items": {"$ref": "#/components/schemas/Box"}}}},
    }},
}


def _project(tmp_path: Path) -> tuple[str, Path]:
    swagger = tmp_path / "api.json"
    swagger.write_text(json.dumps(SPEC))
    return str(swagger), tmp_path / "mocks"


def _generated(mocks: Path, op_id: str) -> dict:
    return json.loads(next((mocks / GENERATED_DIR).rglob(f"{op_id}.mock.json")).read_text())


def test_generate_writes_bodies_inside_the_ranges_and_check_passes_them(tmp_path):
    swagger, mocks = _project(tmp_path)
    generate([swagger], mocks)
    listed = _generated(mocks, "listBoxes")["scenarios"]
    assert listed["default"]["body"] == {"total": 0, "boxes": [
        {"id": "00000000-0000-0000-0000-000000000000", "capacity": 1, "ratio": 1, "code": "stri", "slots": [1]}]}
    assert listed["empty"]["body"] == {"total": 0, "boxes": []}
    report = generate([swagger], mocks, check=True)
    assert report.compared > 0 and report.bodies == []


def test_check_names_a_hand_written_value_outside_the_range(tmp_path):
    swagger, mocks = _project(tmp_path)
    generate([swagger], mocks)
    definition = _generated(mocks, "listBoxes")
    definition["scenarios"]["default"]["body"]["boxes"][0].update({"capacity": 0, "slots": []})
    hand = mocks / "boxes" / "listBoxes.mock.json"
    hand.parent.mkdir(parents=True)
    hand.write_text(json.dumps(definition))
    report = generate([swagger], mocks, check=True)
    text = "\n".join(str(b) for b in report.bodies)
    assert ".boxes[0].capacity: 0 is below the contract's minimum 1" in text
    assert ".boxes[0].slots: 0 elements, the contract's minItems is 1" in text


def test_update_default_adds_required_fields_inside_the_range(tmp_path):
    swagger, mocks = _project(tmp_path)
    generate([swagger], mocks)
    definition = _generated(mocks, "listBoxes")
    definition["scenarios"]["default"]["body"] = {"total": 3, "boxes": [{"id": "b-1"}]}
    hand = mocks / "boxes" / "listBoxes.mock.json"
    hand.parent.mkdir(parents=True)
    hand.write_text(json.dumps(definition))
    update_default([swagger], mocks)
    box = json.loads(hand.read_text())["scenarios"]["default"]["body"]["boxes"][0]
    assert box == {"id": "b-1", "capacity": 1, "slots": [1]}


def test_mock_serve_records_a_request_outside_the_range(tmp_path):
    """The request side reads the same ranges: a query parameter and a body field outside them are violations."""
    swagger, _ = _project(tmp_path)
    index = ContractIndex.load([swagger])
    assert index.check("GET", "/api/boxes", {"per_page": ["0"]}, None) == [
        "query 'per_page': 0 is below the contract's minimum 1"]
    assert index.check("GET", "/api/boxes", {"per_page": ["20"]}, None) == []
    body = {"id": "b-1", "capacity": 1, "slots": [1], "ratio": 0}
    assert index.check("POST", "/api/boxes", {}, body) == [
        "body.ratio: 0 is below the contract's exclusive minimum 0"]
    assert index.check("POST", "/api/boxes", {}, {**body, "ratio": 0.5}) == []
