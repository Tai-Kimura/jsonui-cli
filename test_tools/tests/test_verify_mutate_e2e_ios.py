"""`verify mutate` end to end on the shared app's iOS side (07 §17.4), EXECUTED with xcodebuild.

The shared app is copied into a throwaway git repository and given ios/Package.swift by _verify_native. The device
`verify mutate` copies (type and runtime) is one this test makes (tests/_ios_simulators.RunDevices), handed over
through JSONUI_TEST_VERIFY_IOS_UDID and deleted at the end; `verify mutate` makes, boots and deletes its own.
Records, the Swift packages folder and work directories go under tmp_path. Without xcrun or an iOS runtime the
test skips, naming why; with CI or JSONUI_REQUIRE_IOS_SIMULATORS set it fails. Slow (several minutes).
"""
from __future__ import annotations

import json

import pytest

from jsonui_test_cli.verify import runners
from tests import _ios_simulators as sims
from tests import _verify_native as native
from tests._verify_mutate_e2e import check_register
from tests._verify_project import isolate
from tests.test_verify_run_executes_ios import NEED, _runtime

# Out of the safety net (tests/conftest.py): this test runs the real Gradle / simulators, and verify mutate's real
# clean-up must run for what it checks. That clean-up goes only through the work directory's guarded functions (the
# run's own marked JVMs and recorded children; simulators through Workdir.delete_simulator, by checked UDID and this
# run's name) and the engine; what is left behind is checked only by this test's own run tokens (_verify_mutate_e2e).
pytestmark = pytest.mark.real_processes

VM = "ios/Sources/VerifyApp/RegisterViewModel.swift"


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
    monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(tmp_path / "work"))
    root = native.copy_app(tmp_path / "app")
    native.ios_package(root)
    native.commit_native(root)
    return root


def _own_simulators(tokens: set[str]) -> list[str]:
    """Devices this test's runs made for themselves (07 §7.5.1, named jsonui-verify-mutate-<pid>-<token>)."""
    listed = json.loads(sims.xcrun("simctl", "list", "devices", "-j").stdout or "{}")
    return [d["name"] for group in listed.get("devices", {}).values() for d in group
            if d.get("name", "").startswith("jsonui-verify-mutate-") and d["name"].rsplit("-", 1)[-1] in tokens]


def test_register_ios(app, device, tmp_path, monkeypatch):   # app first: isolate() clears the UDID
    check_register(app, tmp_path / "work", monkeypatch, "ios", VM, guard="data.isSubmitting",
                   anchor="    func onPasswordChanged(_ value: String) {\n", comment="        // unchanged behaviour\n",
                   left_behind=_own_simulators)
