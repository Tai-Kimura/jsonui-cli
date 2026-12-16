"""`verify run` on the shared app's iOS side, EXECUTED with xcodebuild (06 §19.4).

The shared app is copied into a throwaway git repository and given ios/Package.swift by _verify_native
(ios_package, then commit_native). The run uses a simulator this test makes (tests/_ios_simulators.RunDevices),
handed over through JSONUI_TEST_VERIFY_IOS_UDID, and deletes it at the end. Without xcrun or an iOS runtime the
test skips, naming why; with CI or JSONUI_REQUIRE_IOS_SIMULATORS set it fails. Records and the Swift packages
folder go under tmp_path (JSONUI_TEST_VERIFY_DIR).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli.verify import record, run, runners
from tests import _ios_simulators as sims
from tests import _verify_native as native
from tests._verify_project import git_env, isolate

VM = "ios/Sources/VerifyApp/RegisterViewModel.swift"
NEED = "JSONUI_REQUIRE_IOS_SIMULATORS"


def _status(app: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(app), "status", "--porcelain"], check=True, env=git_env(),
                         capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def _runtime() -> dict:
    if shutil.which("xcrun") is None:
        native._missing("no xcrun; verify run (iOS) is UNMEASURED here", NEED)
    listed = sims.xcrun("simctl", "list", "runtimes", "-j")
    rts = [r for r in json.loads(listed.stdout or "{}").get("runtimes", [])
           if r.get("isAvailable") and r.get("platform", r.get("name", "")).startswith("iOS")
           and any(t.get("productFamily") == "iPhone" for t in r.get("supportedDeviceTypes", []))]
    if not rts:
        native._missing("no available iOS simulator runtime; verify run (iOS) is UNMEASURED here", NEED)
    return sorted(rts, key=lambda r: [int(x) for x in r["version"].split(".")])[-1]


@pytest.fixture
def device(monkeypatch):
    devices = sims.RunDevices()
    devices.sweep()
    udid = devices.device(_runtime(), lambda why: native._missing(why, NEED))
    monkeypatch.setenv(runners.UDID_ENV, udid)
    try:
        yield udid
    finally:
        devices.release()


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = native.copy_app(tmp_path / "app")
    native.ios_package(root)
    native.commit_native(root)
    return root


def _state(udid: str) -> str:
    listed = json.loads(sims.xcrun("simctl", "list", "devices", "-j").stdout)
    return next(d["state"] for group in listed["devices"].values() for d in group if d["udid"] == udid)


def test_register(app, device, tmp_path):
    assert _state(device) == "Shutdown"
    summary = run.run_verify(app, screens=["register"], platforms=["ios"], coverage=True, timeout=None, lock_wait=60,
                             keep_temp=False, progress=None)
    assert summary.exit == 0, run.to_json(summary)
    pair = summary.platforms[0].screens[0]
    doc = json.loads(Path(pair.record).read_text(encoding="utf-8"))
    assert record.validate_record(doc, strict=True) is None
    assert len(doc["tests"]) == 14 and all(t["status"] == "passed" for t in doc["tests"]), doc["tests"]
    # 06 §6.9: the split from the XCTest suite lines of stdout.log and the .xctestrun's time
    phases = doc["run"]["phases"]
    assert phases["testMs"] is not None and phases["buildMs"] is not None, phases
    print("phases (ios):", phases, run.to_json(summary)["platforms"][0]["sharedMs"])
    assert VM in [r["path"] for r in doc["scope"]["real"]]
    assert doc["unexecuted"]["measured"] is True
    # 06 §6.5: the record names the pair's test-without-building (the packages folder is on the build's argv,
    # test_verify_coverage_ios); its -derivedDataPath is the kept one, so the profile stays where it was (§6.8)
    command = doc["run"]["command"]
    assert command[:3] == ["xcodebuild", "test-without-building", "-xctestrun"], command
    assert command[command.index("-derivedDataPath") + 1] == str(runners.kept_derived_dir(app)), command
    assert list((tmp_path / "base" / "_tmp").iterdir()) == []
    assert _state(device) == "Shutdown"           # it was not booted before the run, so the run stopped it
    assert _status(app) == []
