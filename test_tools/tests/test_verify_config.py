"""`test.verify` in jui.config.json: the strict reader and the lenient one (06 §3)."""
from __future__ import annotations

import getpass
import json
from pathlib import Path

import pytest

from jsonui_test_cli.verify import config
from jsonui_test_cli.verify.config import VerifyConfigError, VerifyNotConfigured


def _app(tmp_path: Path, verify=None, *, extra=None, dirs=("src",)) -> Path:
    doc = {"spec_directory": "docs/screens/json", "platforms": {"web": {"root": "."}}}
    if verify is not None:
        doc["test"] = {"verify": verify}
    doc.update(extra or {})
    (tmp_path / "jui.config.json").write_text(json.dumps(doc), encoding="utf-8")
    for d in dirs:
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    return tmp_path


def _error(tmp_path, verify, platform="web", **kw) -> str:
    app = _app(tmp_path, verify, **kw)
    with pytest.raises(VerifyConfigError) as e:
        config.load(app, platform)
    return e.value.args[0]


# --- step 1: the file ---

def test_no_config(tmp_path):
    with pytest.raises(VerifyConfigError) as e:
        config.load(tmp_path, "web")
    assert e.value.args[0] == f"no jui.config.json in {tmp_path}"


def test_only_the_test_runner_config_is_not_an_app(tmp_path):
    (tmp_path / "jsonui-test.config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(VerifyConfigError) as e:
        config.load(tmp_path, "web")
    assert e.value.args[0] == f"no jui.config.json in {tmp_path}"


def test_broken_json(tmp_path):
    (tmp_path / "jui.config.json").write_text("{", encoding="utf-8")
    with pytest.raises(VerifyConfigError) as e:
        config.load(tmp_path, "web")
    assert e.value.args[0].startswith("jui.config.json is not valid JSON: ")


def test_not_an_object(tmp_path):
    (tmp_path / "jui.config.json").write_text("[]", encoding="utf-8")
    with pytest.raises(VerifyConfigError, match="^jui.config.json must be an object$"):
        config.load(tmp_path, "web")


# --- steps 2-3 ---

def test_absent_is_not_configured(tmp_path):
    app = _app(tmp_path)
    with pytest.raises(VerifyNotConfigured) as e:
        config.load(app, "web")
    assert e.value.args[0] == "web"
    app = _app(tmp_path, {"android": {"task": ":app:testDebugUnitTest", "package": "p"}})
    with pytest.raises(VerifyNotConfigured):
        config.load(app, "web")


def test_verify_must_be_an_object(tmp_path):
    assert _error(tmp_path, []) == "test.verify must be an object"


def test_mutate_is_reserved(tmp_path):
    app = _app(tmp_path, {"web": {}, "mutate": {"anything": 1}, "_note": "x"})
    assert config.load(app, "web").platform == "web"
    assert _error(tmp_path, {"web": {}, "mutate": "x"}) == "test.verify.mutate must be an object"
    assert _error(tmp_path, {"web": {}, "mutate": None}) == "test.verify.mutate must be an object"
    assert _error(tmp_path, {"web": {}, "mutat": {}}) == "test.verify.mutat: no such platform (web, android, ios)"


# --- steps 4-7 ---

def test_unknown_key(tmp_path):
    assert _error(tmp_path, {"web": {"generatedDirr": "x"}}) == "test.verify.web.generatedDirr: unknown key"
    app = _app(tmp_path, {"web": {"_comment": "ok"}})
    config.load(app, "web")


def test_unknown_key_inside_jacoco(tmp_path):
    msg = _error(tmp_path, {"android": {"task": ":app:testDebugUnitTest", "package": "p",
                                        "jacoco": {"exe": "x"}}}, "android", dirs=("app/src/main/java",))
    assert msg == "test.verify.android.jacoco.exe: unknown key"


@pytest.mark.parametrize("key,value", [
    ("timeoutSec", 0), ("timeoutSec", True), ("timeoutSec", "60"), ("conditionControls", "yes"),
    ("sourceRoots", []), ("sourceRoots", [""]), ("vitestArgs", "x"), ("generatedDir", ""),
    ("methodExtents", {"register": {"onTap": 1}}), ("coverageInclude", []),
])
def test_wrong_type_names_the_key(tmp_path, key, value):
    msg = _error(tmp_path, {"web": {key: value}})
    assert msg.startswith(f"test.verify.web.{key}: expected ")


def test_required(tmp_path):
    assert _error(tmp_path, {"android": {"package": "p"}}, "android") == "test.verify.android.task is required"
    assert _error(tmp_path, {"ios": {"scheme": "S", "testTarget": "T", "module": "M"}}, "ios") \
        == "test.verify.ios.destination is required"


def test_android_task_shape(tmp_path):
    msg = _error(tmp_path, {"android": {"task": "assembleDebug", "package": "p"}}, "android")
    assert msg.startswith("test.verify.android.task: ")


@pytest.mark.parametrize("value", ["pkgs", "./pkgs", "../pkgs", "~jsonui-no-such-user/pkgs"])
def test_ios_packages_dir_must_be_absolute_or_from_home(tmp_path, value):
    """A relative value would put xcodebuild's package copies inside the project (06 §3.1)."""
    ios = {"scheme": "S", "testTarget": "T", "module": "M", "destination": {"name": "n"}, "clonedPackagesDir": value}
    assert _error(tmp_path, {"ios": ios}, "ios") == (
        "test.verify.ios.clonedPackagesDir: expected an absolute path or a path starting with ~")


@pytest.mark.parametrize("value", ["~/Library/Caches/pkgs", "/tmp/pkgs", f"~{getpass.getuser()}/pkgs"])
def test_ios_packages_dir_accepted(tmp_path, value):
    ios = {"scheme": "S", "testTarget": "T", "module": "M", "destination": {"name": "n"}, "clonedPackagesDir": value}
    app = _app(tmp_path, {"ios": ios}, extra={"platforms": {"ios": {"root": "."}}})
    assert config.load(app, "ios").raw["clonedPackagesDir"] == value


def test_ios_project_and_workspace(tmp_path):
    ios = {"scheme": "S", "testTarget": "T", "module": "M", "destination": {"name": "n"},
           "project": "A.xcodeproj", "workspace": "A.xcworkspace"}
    assert _error(tmp_path, {"ios": ios}, "ios").startswith("test.verify.ios.project: ")


@pytest.mark.parametrize("dest", [{}, {"udid": "u", "name": "n"}, {"id": "u"}, {"name": ""}])
def test_ios_destination(tmp_path, dest):
    ios = {"scheme": "S", "testTarget": "T", "module": "M", "destination": dest}
    assert _error(tmp_path, {"ios": ios}, "ios").startswith("test.verify.ios.destination: expected ")


# --- steps 8-9 ---

def test_cwd_must_exist(tmp_path):
    msg = _error(tmp_path, {"web": {"cwd": "web"}})
    assert msg == f"test.verify.web.cwd: {(tmp_path / 'web').resolve()} does not exist"


def test_generated_dir_outside_app(tmp_path):
    assert _error(tmp_path, {"web": {"generatedDir": "../x"}}).startswith("test.verify.web.generatedDir: ")
    assert _error(tmp_path, {"web": {"harnessDir": "/abs"}}).startswith("test.verify.web.harnessDir: ")


def test_web_generated_dir_under_cwd(tmp_path):
    msg = _error(tmp_path, {"web": {"cwd": "web"}}, dirs=("web/src",))
    assert msg == (f"test.verify.web.generatedDir: tests/unit/generated is not under cwd {(tmp_path / 'web').resolve()} "
                   "(it is relative to the app directory, like --out-dir)")
    app = _app(tmp_path, {"web": {"cwd": "web", "generatedDir": "web/tests/unit/generated"}}, dirs=("web/src",))
    assert config.load(app, "web").generated_dir == "web/tests/unit/generated"


def test_source_roots_none_exists(tmp_path):
    msg = _error(tmp_path, {"web": {"sourceRoots": ["lib", "app"]}})
    assert msg == "test.verify.web.sourceRoots: none of lib, app exists"


# --- defaults ---

def test_web_defaults(tmp_path):
    cfg = config.load(_app(tmp_path, {"web": {}}), "web")
    assert cfg.cwd == tmp_path.resolve()
    assert (cfg.generated_dir, cfg.harness_dir) == ("tests/unit/generated", "tests/unit/branch-harness")
    assert cfg.condition_controls is False and cfg.timeout_sec == 600 and cfg.method_extents == {}
    assert cfg.source_roots == ((tmp_path / "src").resolve(),)
    assert cfg.raw == {"vitestArgs": [], "coverageInclude": ["src/**/*.ts", "src/**/*.tsx"]}


def test_cwd_defaults_to_the_platform_root(tmp_path):
    app = _app(tmp_path, {"android": {"task": ":app:testDevDebugUnitTest", "package": "p"}},
               extra={"platforms": {"android": {"root": "android"}}}, dirs=("android/app/src/main/kotlin",))
    cfg = config.load(app, "android")
    assert cfg.cwd == (tmp_path / "android").resolve()
    assert cfg.source_roots == ((tmp_path / "android/app/src/main/kotlin").resolve(),)


def test_android_defaults_from_the_task(tmp_path):
    app = _app(tmp_path, {"android": {"task": ":app:testDevDebugUnitTest", "package": "p"}},
               dirs=("app/src/main/java",))
    cfg = config.load(app, "android")
    assert (cfg.generated_dir, cfg.harness_dir, cfg.timeout_sec) == ("app/src/test/java", "app/src/test/java", 1800)
    assert cfg.raw["resultsDir"] == "app/build/test-results/testDevDebugUnitTest"
    assert cfg.raw["jacoco"] == {
        "exec": "app/build/outputs/unit_test_code_coverage/devDebugUnitTest/testDevDebugUnitTest.exec",
        "classDirs": ["app/build/tmp/kotlin-classes/devDebug",
                      "app/build/intermediates/javac/devDebug/compileDevDebugJavaWithJavac/classes"]}
    assert cfg.raw["gradleArgs"] == []


def test_android_root_project_task():
    t = config.android_task(":testDebugUnitTest")
    assert (t.project_path, t.module, t.task_name, t.variant_cap, t.variant) == (
        ":", ".", "testDebugUnitTest", "Debug", "debug")
    t = config.android_task(":feature:app:testDevDebugUnitTest")
    assert (t.project_path, t.module) == (":feature:app", "feature/app")


def test_ios_defaults(tmp_path):
    ios = {"scheme": "S", "testTarget": "T", "module": "M", "destination": {"udid": "U"}}
    cfg = config.load(_app(tmp_path, {"ios": ios}), "ios")
    assert (cfg.generated_dir, cfg.harness_dir, cfg.timeout_sec) == ("Tests/Generated", "Tests/Generated", 3600)
    assert cfg.source_roots == (tmp_path.resolve(),)
    assert cfg.raw["xcodebuildArgs"] == []


def test_harness_dir_follows_generated_dir_on_android(tmp_path):
    app = _app(tmp_path, {"android": {"task": ":app:testDebugUnitTest", "package": "p",
                                      "generatedDir": "app/src/test/kotlin"}}, dirs=("app/src/main/java",))
    assert config.load(app, "android").harness_dir == "app/src/test/kotlin"


# --- branch_layout (§3.4) ---

def test_branch_layout_without_config(tmp_path):
    assert config.branch_layout(tmp_path, "android") == config.BranchLayout(
        "app/src/test/java", "app/src/test/java", None, None, False)
    (tmp_path / "jui.config.json").write_text("{broken", encoding="utf-8")
    assert config.branch_layout(tmp_path, "web") == config.BranchLayout(
        "tests/unit/generated", "tests/unit/branch-harness", None, None, False)


def test_branch_layout_without_verify(tmp_path):
    _app(tmp_path)
    assert config.branch_layout(tmp_path, "ios").generated_dir == "Tests/Generated"
    _app(tmp_path, [])
    assert config.branch_layout(tmp_path, "ios").generated_dir == "Tests/Generated"


def test_branch_layout_value_by_value(tmp_path):
    _app(tmp_path, {"android": {"generatedDir": "gen", "package": 3, "module": "M", "conditionControls": "yes"},
                    "web": {"generatedDir": "web/gen", "conditionControls": True}})
    assert config.branch_layout(tmp_path, "android") == config.BranchLayout("gen", "gen", None, "M", False)
    assert config.branch_layout(tmp_path, "web") == config.BranchLayout(
        "web/gen", "tests/unit/branch-harness", None, None, True)


def test_project_platforms(tmp_path):
    _app(tmp_path)
    assert config.project_platforms(tmp_path) == ["web"]
    _app(tmp_path, extra={"platforms": ["ios", "web"]})
    assert config.project_platforms(tmp_path) == ["ios", "web"]
    _app(tmp_path, extra={"platforms": {}})
    assert config.project_platforms(tmp_path) is None


@pytest.mark.parametrize("test_value", [None, [], "x"])
def test_test_must_be_an_object_even_null(tmp_path, test_value):
    app = _app(tmp_path, extra={"test": test_value})
    with pytest.raises(VerifyConfigError, match="^test.verify must be an object$"):
        config.load(app, "web")


def test_verify_null_is_an_error(tmp_path):
    app = _app(tmp_path, extra={"test": {"verify": None}})
    with pytest.raises(VerifyConfigError, match="^test.verify must be an object$"):
        config.load(app, "web")
