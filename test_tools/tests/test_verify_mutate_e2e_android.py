"""`verify mutate` end to end on the shared app's Android side (07 §17.4), EXECUTED with Gradle.

The shared app is copied into a throwaway git repository and given its Gradle files by _verify_native (as
test_verify_run_executes_android does, with gradleArgs that leave no daemon behind); records and work directories
go under tmp_path. Gradle runs --offline: a cache that lacks something skips here, naming why, and fails with CI or
JSONUI_REQUIRE_ANDROID_GRADLE set. Slow (several minutes): one Gradle test task per mutant.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from tests import _verify_native as native
from tests._verify_mutate_e2e import check_register
from tests._verify_project import isolate
from tests.test_verify_run_executes_android import GRADLE_ARGS

# Out of the safety net (tests/conftest.py): this test runs the real Gradle / simulators, and verify mutate's real
# clean-up must run for what it checks. That clean-up goes only through the work directory's guarded functions (the
# run's own marked JVMs and recorded children; simulators through Workdir.delete_simulator, by checked UDID and this
# run's name) and the engine; what is left behind is checked only by this test's own run tokens (_verify_mutate_e2e).
pytestmark = pytest.mark.real_processes

VM = "android/app/src/main/java/com/example/verifyapp/RegisterViewModel.kt"


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(tmp_path / "work"))
    root = native.copy_app(tmp_path / "app")
    native.android_project(root)
    cfg_path = root / "jui.config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["test"]["verify"]["android"]["gradleArgs"] = GRADLE_ARGS
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    native.commit_native(root)
    return root


def _marked_jvms(tokens: set[str]) -> list[str]:
    """Processes carrying this test's runs' marker (07 §7.4.1): none may outlive the run."""
    out = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if any(f"-Djui.verify.mutate.run={t}" in line for t in tokens)]


def test_register_android(app, tmp_path, monkeypatch):
    check_register(app, tmp_path / "work", monkeypatch, "android", VM, guard="data.isSubmitting",
                   anchor="    fun onPasswordChanged(value: String) {\n", comment="        // unchanged behaviour\n",
                   left_behind=_marked_jvms)
