"""`verify run` on the shared app's Android side, EXECUTED with Gradle (06 §19.4).

The shared app is copied into a throwaway git repository and given its Gradle files by _verify_native
(android_project, then commit_native). The copy's test.verify.android.gradleArgs is
["--no-daemon", "-Pkotlin.compiler.execution.strategy=in-process"], so neither a Gradle nor a Kotlin daemon is
left behind (00 §7.1; the default [] is checked by argv in test_verify_run_cli.py). Gradle runs --offline:
a cache that lacks something skips here, naming the first coordinate, and fails with CI or
JSONUI_REQUIRE_ANDROID_GRADLE set. Records go under tmp_path (JSONUI_TEST_VERIFY_DIR).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli.verify import record, run
from tests import _verify_native as native
from tests._verify_project import git_env, isolate

GRADLE_ARGS = ["--no-daemon", "-Pkotlin.compiler.execution.strategy=in-process"]
VM = "android/app/src/main/java/com/example/verifyapp/RegisterViewModel.kt"


def _status(app: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(app), "status", "--porcelain"], check=True, env=git_env(),
                         capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = native.copy_app(tmp_path / "app")
    native.android_project(root)
    cfg_path = root / "jui.config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["test"]["verify"]["android"]["gradleArgs"] = GRADLE_ARGS
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    native.commit_native(root)
    return root


def _verify(app):
    return run.run_verify(app, screens=["register"], platforms=["android"], coverage=True, timeout=None,
                          lock_wait=60, keep_temp=False, progress=None)


def _offline_gap(pair) -> str | None:
    """The first coordinate Gradle could not find offline, from the pair's Gradle log, if that is why it failed."""
    for note in pair.notes or []:
        gap = native._gap_in(note)
        if gap:
            return gap
    return None


def _check_cache(summary):
    pair = summary.platforms[0].screens[0]
    gap = _offline_gap(pair)
    if gap:
        native._missing(f"the Gradle cache lacks {gap} — run test_verify_run_executes_android.py once with "
                        f"{native.ONLINE}=1", "JSONUI_REQUIRE_ANDROID_GRADLE")
    return pair


def test_register_twice(app, tmp_path):
    first = _verify(app)
    pair = _check_cache(first)
    assert first.exit == 0, run.to_json(first)
    doc = json.loads(Path(pair.record).read_text(encoding="utf-8"))
    assert record.validate_record(doc, strict=True) is None
    assert len(doc["tests"]) == 14 and all(t["status"] == "passed" for t in doc["tests"]), doc["tests"]
    # 06 §6.9: the split from the classes' TEST-*.xml; the test JVM's start is in testMs, so no launch
    phases = doc["run"]["phases"]
    assert phases["testMs"] is not None and phases["launchMs"] is None, phases
    print("phases (android):", phases)
    command = doc["run"]["command"]
    assert "--rerun" in command and "--tests" in command
    assert command[1:3] == GRADLE_ARGS
    assert VM in [r["path"] for r in doc["scope"]["real"]]
    assert doc["unexecuted"]["measured"] is True

    second = _verify(app)
    assert second.exit == 0, run.to_json(second)
    doc2 = json.loads(Path(second.platforms[0].screens[0].record).read_text(encoding="utf-8"))
    assert doc2["run"]["at"] > doc["run"]["at"]
    xml = app / "android/app/build/test-results/testDebugUnitTest/TEST-com.example.branchtests.RegisterBranchesTest.xml"
    from datetime import datetime, timezone
    started = datetime.strptime(doc2["run"]["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    assert xml.stat().st_mtime >= started - 2

    assert _status(app) == []
    assert list((tmp_path / "base" / "_tmp").iterdir()) == []


@pytest.mark.parametrize("pin, lacks", [
    ({"AGP": "8.13.999"}, "com.android.application:com.android.application.gradle.plugin:8.13.999"),
    ({"KOTLIN": "2.2.999"}, "org.jetbrains.kotlin.android:org.jetbrains.kotlin.android.gradle.plugin:2.2.999"),
    ({"MAIN_LIBS": [("com.squareup.okhttp3/okhttp", "4.999.0")]}, "com.squareup.okhttp3:okhttp:4.999.0"),
    ({"ANDROID_ALL": "15-robolectric-0"}, "org.robolectric:android-all-instrumented:15-robolectric-0"),
], ids=["agp", "kotlin", "library", "android-all"])
def test_what_the_gradle_cache_lacks_is_named(tmp_path, monkeypatch, pin, lacks):
    """06 §19.3: a pinned version no cache has stops the project with its coordinate and how to fill the cache."""
    for name, value in pin.items():
        monkeypatch.setattr(native, name, value)
    monkeypatch.delenv(native.ONLINE, raising=False)
    monkeypatch.setenv("JSONUI_REQUIRE_ANDROID_GRADLE", "1")
    if "AGP" in pin:   # its aapt2 is looked for before Gradle is asked
        aapt2 = tmp_path / "cache" / "com.android.tools.build" / "aapt2" / f"{pin['AGP']}-0"
        aapt2.mkdir(parents=True)
        monkeypatch.setattr(native, "GRADLE_CACHE", tmp_path / "cache")
    root = native.copy_app(tmp_path / "app")
    with pytest.raises(pytest.fail.Exception) as stopped:
        native.android_project(root)
    assert str(stopped.value) == (f"the Gradle cache lacks {lacks} — run test_verify_run_executes_android.py once with "
                                  f"{native.ONLINE}=1")
