"""`contracts coverage`'s per-status partition and the record's `responses` (06 §13, §21.8)."""
from __future__ import annotations

import copy
import json

import pytest

from jsonui_test_cli.contracts_coverage import run_coverage, to_json
from jsonui_test_cli.verify import record, run, runners
from tests._verify_project import (
    CONFIG,
    MOCK,
    SPEC,
    FakeWebRunner,
    coverage_b,
    isolate,
    make_project,
    raw_results,
    regenerate,
    write,
)

STATUSES = [
    {"status": "201", "state": "covered", "by": None, "reason": None, "branch": 3},
    {"status": "409", "state": "covered", "by": None, "reason": None, "branch": 4},
    {"status": "422", "state": "covered", "by": None, "reason": None, "branch": 5},
    {"status": "500", "state": "excluded", "by": "unreachable", "reason": "サーバーは 500 を返さない", "branch": None},
    {"status": "503", "state": "covered", "by": None, "reason": None, "branch": 5},
]


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = make_project(tmp_path / "app")
    monkeypatch.setitem(runners.RUNNERS, "web", FakeWebRunner(
        root, results=lambda job: raw_results(root, statuses={}), exit_code=0, coverage=coverage_b(root)))
    return root


def _statuses(app):
    doc = to_json(run_coverage(app, platforms=["web"], screen="register"))
    return doc["platforms"][0]["screens"][0]["statuses"]


def _responses(app):
    summary = run.run_verify(app, screens=["register"], platforms=["web"], coverage=True, timeout=None,
                             lock_wait=1, keep_temp=False, progress=None)
    pair = summary.platforms[0].screens[0]
    if pair.record is None:
        return summary, None
    return summary, json.loads(open(pair.record, encoding="utf-8").read())


def _spec(app, change):
    spec = copy.deepcopy(SPEC)
    change(spec)
    write(app / "docs/screens/json/register.spec.json", spec)
    regenerate(app)


def test_status_items(app):
    items = _statuses(app)
    assert len(items) == 5
    assert [(i["method"], i["op"], i["route_method"], i["route_path"], i["status"], i["state"]) for i in items] == [
        ("onSubmit", "createUser", "POST", "/members", s["status"], s["state"]) for s in STATUSES]


def test_record_responses(app):
    summary, doc = _responses(app)
    assert summary.exit == 0
    assert doc["responses"] == {
        "measured": True,
        "openapi": [{"path": "docs/api/openapi.json", "sha256": record.sha256_file(app / "docs/api/openapi.json")}],
        "ops": [{"op": "createUser", "method": "POST", "path": "/members", "viewModelMethod": "onSubmit",
                 "statuses": STATUSES}]}


def test_without_the_exclusion_500_is_partial(app):
    _spec(app, lambda s: s["branchContracts"]["methods"]["onSubmit"].pop("excludedOutcomes"))
    _summary, doc = _responses(app)
    s500 = doc["responses"]["ops"][0]["statuses"][3]
    assert s500 == {"status": "500", "state": "uncovered", "by": None, "reason": "partial", "branch": None}


def test_without_row_5(app):
    def drop(spec):
        spec["branchContracts"]["methods"]["onSubmit"]["branches"].pop(4)
    _spec(app, drop)
    _summary, doc = _responses(app)
    states = {s["status"]: s["state"] for s in doc["responses"]["ops"][0]["statuses"]}
    assert states["422"] == "uncovered" and states["503"] == "uncovered"


def test_mock_without_503(app):
    mock = copy.deepcopy(MOCK)
    del mock["scenarios"]["error_503"]
    write(app / "tests/mocks/generated/createUser.mock.json", mock)
    s503 = [i for i in _statuses(app) if i["status"] == "503"]
    assert [(i["state"], i["reason"]) for i in s503] == [("unmeasured", "no scenario")]
    summary, doc = _responses(app)
    assert doc is None and summary.exit == 2


def test_without_swagger(app):
    config = copy.deepcopy(CONFIG)
    del config["mock"]["swagger"]
    write(app / "jui.config.json", config)
    summary, doc = _responses(app)
    assert doc["responses"] == {"measured": False, "openapi": [], "ops": []}
    assert summary.exit == 3
    assert any(n.startswith("responses: mock.swagger is not declared") for n in summary.platforms[0].screens[0].notes)


def test_unreached_ops(app):
    write(app / "tests/mocks/generated/deleteUser.mock.json", {
        "source": {"method": "DELETE", "path": "/members/{id}", "operationId": "deleteUser"},
        "activeScenario": "default", "scenarios": {"default": {"status": 204}}})
    openapi = json.loads((app / "docs/api/openapi.json").read_text())
    openapi["paths"]["/members/{id}"] = {"delete": {"operationId": "deleteUser",
                                                    "responses": {"204": {"description": "x"}}}}
    write(app / "docs/api/openapi.json", openapi)

    def add(spec):
        spec["dataFlow"]["repositories"][0]["methods"].append({"name": "deleteUser", "endpoint": "DELETE /members/{id}"})
        spec["branchContracts"]["unreachedOps"] = {"api.deleteUser": {"reason": "この画面からは呼ばない"}}
    _spec(app, add)
    _summary, doc = _responses(app)
    op = [o for o in doc["responses"]["ops"] if o["op"] == "deleteUser"]
    assert op == [{"op": "deleteUser", "method": "DELETE", "path": "/members/{id}", "viewModelMethod": None,
                   "statuses": [{"status": "204", "state": "excluded", "by": None, "reason": "この画面からは呼ばない",
                                 "branch": None}]}]


def test_openapi_change_moves_only_its_sha(app):
    _s, first = _responses(app)
    openapi = json.loads((app / "docs/api/openapi.json").read_text())
    openapi["info"]["version"] = "2"
    write(app / "docs/api/openapi.json", openapi)
    _s, second = _responses(app)
    assert second["inputs"]["hash"] == first["inputs"]["hash"]
    assert second["responses"]["openapi"][0]["sha256"] != first["responses"]["openapi"][0]["sha256"]


def test_screen_without_branch_contracts(app):
    spec = copy.deepcopy(SPEC)
    spec.pop("branchContracts")
    write(app / "docs/screens/json/register.spec.json", spec)
    summary, doc = _responses(app)
    assert doc["responses"] == {"measured": False, "openapi": [], "ops": []}
    assert summary.exit == 0
