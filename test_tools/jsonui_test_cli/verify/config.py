"""`test.verify` in jui.config.json: reading and checking it (06 §3).

`load` is the strict reader `verify run` / `verify status` use; it raises
`VerifyConfigError` with one English line naming the key. `branch_layout` is
the lenient reader `generate branch-tests` uses for the values it shares with
`test.verify` (§3.4): it never raises and falls back one value at a time.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

PLATFORMS = ("web", "android", "ios")

#: The per-platform default of (generatedDir, harnessDir) — the defaults
#: `generate branch-tests` has always used (06 §3.4).
_BRANCH_DIR_DEFAULTS = {
    "web": ("tests/unit/generated", "tests/unit/branch-harness"),
    "android": ("app/src/test/java", "app/src/test/java"),
    "ios": ("Tests/Generated", "Tests/Generated"),
}

_TIMEOUT_DEFAULTS = {"web": 600, "android": 1800, "ios": 3600}

_ANDROID_TASK = re.compile(r"^(?::[A-Za-z0-9_.\-]+)*:test[A-Za-z0-9]*UnitTest$")


class VerifyConfigError(Exception):
    """args[0] is one English line naming the key."""


class VerifyNotConfigured(Exception):
    """test.verify.<platform> is absent. args[0] is the platform name."""


@dataclass(frozen=True)
class BranchLayout:
    generated_dir: str
    harness_dir: str
    package: str | None
    module: str | None
    condition_controls: bool


@dataclass(frozen=True)
class AndroidTask:
    """What a Gradle unit-test task path gives (06 §3.1, the Android table)."""
    project_path: str   # ":app", or ":" for the root project
    module: str         # "app", or "." for the root project
    task_name: str      # "testDevDebugUnitTest"
    variant_cap: str    # "DevDebug"
    variant: str        # "devDebug"


@dataclass(frozen=True)
class PlatformConfig:
    platform: str
    cwd: Path                 # absolute
    generated_dir: str        # relative to the app directory (the value given to the generator)
    harness_dir: str
    condition_controls: bool
    source_roots: tuple[Path, ...]   # absolute, existing ones only
    timeout_sec: int
    method_extents: dict      # screen -> {contract key: function name}
    raw: dict                 # the platform's own keys, checked, defaults filled in
    #: Not in the chapter's table: the app directory and the unit-test
    #: directories (platforms.<p>.root + unitTestsDir) the test-file filter of
    #: 06 §9.2 needs. Defaults keep the documented constructor working.
    app_dir: Path | None = None
    unit_test_dirs: tuple[Path, ...] = field(default_factory=tuple)


def android_task(task: str) -> AndroidTask:
    """projectPath, module, taskName and the variant from `:app:testDevDebugUnitTest`."""
    project_path, _, task_name = task.rpartition(":")
    project_path = project_path or ":"
    module = project_path.replace(":", "/").lstrip("/") or "."
    variant_cap = task_name[len("test"):-len("UnitTest")]
    variant = variant_cap[:1].lower() + variant_cap[1:]
    return AndroidTask(project_path, module, task_name, variant_cap, variant)


# --- reading the file ---


def read_app_config(app_dir: Path) -> dict:
    """Step 1 of 06 §3.2: jui.config.json as an object, or VerifyConfigError.

    `load_project_config` is not used: it turns a broken file into {} and also
    reads jsonui-test.config.json, which never decides the app directory here.
    """
    path = Path(app_dir) / "jui.config.json"
    if not path.is_file():
        raise VerifyConfigError(f"no jui.config.json in {app_dir}")
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (ValueError, OSError) as e:
        raise VerifyConfigError(f"jui.config.json is not valid JSON: {e}") from None
    if not isinstance(doc, dict):
        raise VerifyConfigError("jui.config.json must be an object")
    return doc


def _read_lenient(app_dir: Path) -> dict | None:
    try:
        return read_app_config(app_dir)
    except VerifyConfigError:
        return None


def project_platforms(app_dir: Path) -> list[str] | None:
    """The config's `platforms`: an object's keys or a list's items; None when absent."""
    doc = _read_lenient(app_dir)
    if doc is None:
        return None
    platforms = doc.get("platforms")
    if isinstance(platforms, dict):
        platforms = list(platforms)
    if not isinstance(platforms, list) or not platforms:
        return None
    return [p for p in platforms if isinstance(p, str)] or None


def mock_config(app_dir: Path) -> dict:
    """The `mock` section read the way `_load_mock_config` reads it; `swagger` as a list."""
    doc = _read_lenient(app_dir) or {}
    config = doc.get("mock", doc)
    config = dict(config) if isinstance(config, dict) else {}
    swagger = config.get("swagger")
    if isinstance(swagger, str):
        config["swagger"] = [swagger]
    elif not isinstance(swagger, list):
        config["swagger"] = []
    return config


def mocks_dir(app_dir: Path) -> str:
    value = mock_config(app_dir).get("mockDir")
    return value if isinstance(value, str) and value else "tests/mocks"


# --- the lenient reader for generate branch-tests ---


def branch_layout(app_dir: Path, platform: str) -> BranchLayout:
    """The five values `generate branch-tests` shares with `test.verify.<platform>`.

    Never raises. Everything falls back to the default when the file is
    missing or unreadable or any of test / test.verify / test.verify.<p> is not
    an object; otherwise each value falls back alone when absent or mistyped.
    """
    gen_default, harness_default = _BRANCH_DIR_DEFAULTS.get(platform, _BRANCH_DIR_DEFAULTS["web"])
    defaults = BranchLayout(gen_default, harness_default, None, None, False)
    doc = _read_lenient(Path(app_dir))
    if doc is None:
        return defaults
    test = doc.get("test")
    verify = test.get("verify") if isinstance(test, dict) else None
    entry = verify.get(platform) if isinstance(verify, dict) else None
    if not isinstance(entry, dict):
        return defaults

    def text(key):
        value = entry.get(key)
        return value if isinstance(value, str) and value else None

    generated = text("generatedDir")
    harness = text("harnessDir")
    if harness is None:
        harness = generated if (generated is not None and platform != "web") else harness_default
    controls = entry.get("conditionControls")
    return BranchLayout(
        generated_dir=generated or gen_default,
        harness_dir=harness,
        package=text("package"),
        module=text("module"),
        condition_controls=controls if isinstance(controls, bool) else False,
    )


# --- the strict reader ---

# Type tags: "str" non-empty string, "bool", "int>=1", "strs" array of
# non-empty strings (may be empty), "strs+" non-empty array of non-empty
# strings, "obj" handled by name.
_COMMON_KEYS = {
    "cwd": "str", "generatedDir": "str", "harnessDir": "str", "conditionControls": "bool",
    "sourceRoots": "strs+", "timeoutSec": "int>=1", "methodExtents": "extents",
}
_PLATFORM_KEYS = {
    "web": {"vitestArgs": "strs", "coverageInclude": "strs+"},
    "android": {"task": "str", "package": "str", "resultsDir": "str", "jacoco": "jacoco",
                "gradleArgs": "strs"},
    "ios": {"project": "str", "workspace": "str", "scheme": "str", "testTarget": "str", "module": "str",
            "destination": "destination", "xcodebuildArgs": "strs", "clonedPackagesDir": "str"},
}
_REQUIRED = {"web": (), "android": ("task", "package"), "ios": ("scheme", "testTarget", "module", "destination")}
_JACOCO_KEYS = {"exec": "str", "classDirs": "strs+", "reportTask": "str", "reportXml": "str"}

_TYPE_WORDS = {
    "str": "a non-empty string", "bool": "true or false", "int>=1": "an integer of 1 or more",
    "strs": "an array of non-empty strings", "strs+": "a non-empty array of non-empty strings",
    "extents": "an object of screen -> {contract key: function name}",
    "jacoco": "an object", "destination": "an object with exactly one of udid, name",
}


def _type_ok(kind: str, value) -> bool:
    if kind == "str":
        return isinstance(value, str) and value != ""
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int>=1":
        return isinstance(value, int) and not isinstance(value, bool) and value >= 1
    if kind in ("strs", "strs+"):
        return (isinstance(value, list) and all(isinstance(v, str) and v for v in value)
                and (kind == "strs" or len(value) > 0))
    if kind == "extents":
        return isinstance(value, dict) and all(
            isinstance(screen, str) and isinstance(m, dict)
            and all(isinstance(k, str) and k and isinstance(v, str) and v for k, v in m.items())
            for screen, m in value.items())
    if kind in ("jacoco", "destination"):
        return isinstance(value, dict)
    return False


def _expect(p: str, key: str, kind: str) -> VerifyConfigError:
    return VerifyConfigError(f"test.verify.{p}.{key}: expected {_TYPE_WORDS[kind]}")


def _platform_root(doc: dict, platform: str) -> str:
    platforms = doc.get("platforms")
    if isinstance(platforms, dict) and isinstance(platforms.get(platform), dict):
        root = platforms[platform].get("root")
        if isinstance(root, str) and root:
            return root
    return "."


def _inside(base: Path, path: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def load(app_dir: Path, platform: str) -> PlatformConfig:
    """Raises VerifyConfigError(message) — the caller turns it into cannot_start.
    VerifyNotConfigured(platform) when test.verify.<platform> is absent."""
    app_dir = Path(app_dir)
    doc = read_app_config(app_dir)
    # Absent is "not configured"; present but not an object (null included) is an error.
    if "test" in doc and not isinstance(doc["test"], dict):
        raise VerifyConfigError("test.verify must be an object")
    test = doc.get("test") or {}
    if "verify" in test and not isinstance(test["verify"], dict):
        raise VerifyConfigError("test.verify must be an object")
    verify = test.get("verify")
    if verify is None:
        raise VerifyNotConfigured(platform)
    for key, value in verify.items():
        if key.startswith("_"):
            continue
        if key == "mutate":
            # Reserved for `verify mutate` (L2), which checks what is inside.
            if not isinstance(value, dict):
                raise VerifyConfigError("test.verify.mutate must be an object")
            continue
        if key not in PLATFORMS:
            raise VerifyConfigError(f"test.verify.{key}: no such platform (web, android, ios)")
    if platform not in verify:
        raise VerifyNotConfigured(platform)
    entry = verify[platform]
    p = platform
    if not isinstance(entry, dict):
        raise VerifyConfigError(f"test.verify.{p} must be an object")

    allowed = {**_COMMON_KEYS, **_PLATFORM_KEYS[p]}
    for key in entry:
        if not key.startswith("_") and key not in allowed:
            raise VerifyConfigError(f"test.verify.{p}.{key}: unknown key")
    for key, kind in allowed.items():
        if key in entry and not _type_ok(kind, entry[key]):
            raise _expect(p, key, kind)
    if p == "android" and "jacoco" in entry:
        for key in entry["jacoco"]:
            if not key.startswith("_") and key not in _JACOCO_KEYS:
                raise VerifyConfigError(f"test.verify.android.jacoco.{key}: unknown key")
        for key, kind in _JACOCO_KEYS.items():
            if key in entry["jacoco"] and not _type_ok(kind, entry["jacoco"][key]):
                raise _expect(p, f"jacoco.{key}", kind)
    for key in _REQUIRED[p]:
        if key not in entry:
            raise VerifyConfigError(f"test.verify.{p}.{key} is required")
    if p == "android" and not _ANDROID_TASK.match(entry["task"]):
        raise VerifyConfigError(
            f"test.verify.android.task: {entry['task']} is not a unit-test task path "
            "(like :app:testDebugUnitTest)")
    if p == "ios":
        if "project" in entry and "workspace" in entry:
            raise VerifyConfigError("test.verify.ios.project: give project or workspace, not both")
        cloned = entry.get("clonedPackagesDir")
        if cloned is not None and not (cloned.startswith("/") or (cloned.startswith("~")
                                                                and os.path.isabs(os.path.expanduser(cloned)))):
            # a relative value would put xcodebuild's package copies inside the project (06 §3.1)
            raise VerifyConfigError("test.verify.ios.clonedPackagesDir: expected an absolute path or a path starting with ~")
        dest = entry["destination"]
        keys = [k for k in dest if not k.startswith("_")]
        if len(keys) != 1 or keys[0] not in ("udid", "name") or not _type_ok("str", dest[keys[0]]):
            raise _expect(p, "destination", "destination")

    # Paths.
    cwd_value = entry.get("cwd", _platform_root(doc, p))
    cwd = (app_dir / cwd_value).resolve()
    if not cwd.is_dir():
        raise VerifyConfigError(f"test.verify.{p}.cwd: {cwd} does not exist")
    gen_default, harness_default = _BRANCH_DIR_DEFAULTS[p]
    generated_dir = entry.get("generatedDir", gen_default)
    harness_dir = entry.get("harnessDir", generated_dir if (p != "web" and "generatedDir" in entry)
                            else harness_default)
    app_real = app_dir.resolve()
    for key, value in (("generatedDir", generated_dir), ("harnessDir", harness_dir)):
        if os.path.isabs(value) or not _inside(app_real, (app_real / value).resolve()):
            raise VerifyConfigError(
                f"test.verify.{p}.{key}: {value} must be relative to the app directory and stay inside it")
    if p == "web" and not _inside(cwd, (app_real / generated_dir).resolve()):
        raise VerifyConfigError(
            f"test.verify.web.generatedDir: {generated_dir} is not under cwd {cwd} "
            "(it is relative to the app directory, like --out-dir)")

    raw = {k: v for k, v in entry.items() if k in _PLATFORM_KEYS[p]}
    if p == "web":
        raw.setdefault("vitestArgs", [])
        raw.setdefault("coverageInclude", ["src/**/*.ts", "src/**/*.tsx"])
        roots_default = ["src"]
    elif p == "android":
        task = android_task(entry["task"])
        raw.setdefault("gradleArgs", [])
        raw.setdefault("resultsDir", f"{task.module}/build/test-results/{task.task_name}")
        jacoco = dict(raw.get("jacoco") or {})
        jacoco.setdefault(
            "exec", f"{task.module}/build/outputs/unit_test_code_coverage/"
                    f"{task.variant}UnitTest/{task.task_name}.exec")
        # Not the chapter's transform…WithAsm/dirs: AGP 8.13 does not produce it (trial A3).
        jacoco.setdefault(
            "classDirs", [f"{task.module}/build/tmp/kotlin-classes/{task.variant}",
                          f"{task.module}/build/intermediates/javac/{task.variant}/"
                          f"compile{task.variant_cap}JavaWithJavac/classes"])
        raw["jacoco"] = jacoco
        roots_default = [f"{task.module}/src/main/java", f"{task.module}/src/main/kotlin"]
    else:
        raw.setdefault("xcodebuildArgs", [])
        roots_default = ["."]

    roots_given = entry.get("sourceRoots", roots_default)
    source_roots = tuple((cwd / r).resolve() for r in roots_given if (cwd / r).is_dir())
    if not source_roots:
        raise VerifyConfigError(
            f"test.verify.{p}.sourceRoots: none of {', '.join(roots_given)} exists")

    return PlatformConfig(
        platform=p, cwd=cwd, generated_dir=generated_dir, harness_dir=harness_dir,
        condition_controls=entry.get("conditionControls", False), source_roots=source_roots,
        timeout_sec=entry.get("timeoutSec", _TIMEOUT_DEFAULTS[p]),
        method_extents={k: dict(v) for k, v in (entry.get("methodExtents") or {}).items()},
        raw=raw, app_dir=app_real, unit_test_dirs=_unit_test_dirs(doc, app_real, p))


def _unit_test_dirs(doc: dict, app_dir: Path, platform: str) -> tuple[Path, ...]:
    """platforms.<p>.root joined with each of platforms.<p>.unitTestsDir."""
    platforms = doc.get("platforms")
    entry = platforms.get(platform) if isinstance(platforms, dict) else None
    if not isinstance(entry, dict):
        return ()
    root = entry.get("root") if isinstance(entry.get("root"), str) else "."
    dirs = entry.get("unitTestsDir")
    if isinstance(dirs, str):
        dirs = [dirs]
    if not isinstance(dirs, list):
        return ()
    return tuple((app_dir / root / d).resolve() for d in dirs if isinstance(d, str) and d)


# --- test.verify.mutate (07 §1.3, L2) ---

_SCREEN_BUDGET_DEFAULTS = {"web": 10, "android": 20, "ios": 30}


@dataclass(frozen=True)
class MutateConfig:
    budget_minutes: float                 # 0 = no limit
    screen_budget_minutes: dict           # platform -> minutes (0 = no limit)
    clone_root: Path                      # the real path of (app directory / cloneRoot)
    clone_exclude: tuple[str, ...]


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _finite_non_negative(value) -> bool:
    """0 or more and finite (NaN, the infinities and an int too big for a float are refused, 07 §13)."""
    try:
        return math.isfinite(float(value)) and value >= 0
    except OverflowError:
        return False


def load_mutate(app_dir: Path, *, repo_root: str | None = None) -> MutateConfig:
    """test.verify.mutate, checked (07 §1.3); every key defaults when absent. Raises VerifyConfigError(message).

    repo_root: the store's repository root when the caller has located it already (so git runs once per command);
    otherwise it is located here."""
    app_dir = Path(app_dir)
    doc = read_app_config(app_dir)
    test = doc.get("test")
    verify = test.get("verify") if isinstance(test, dict) else None
    entry = verify.get("mutate", {}) if isinstance(verify, dict) else {}
    if not isinstance(entry, dict):
        raise VerifyConfigError("test.verify.mutate must be an object")
    known = ("budgetMinutes", "screenBudgetMinutes", "cloneRoot", "cloneExclude")
    for key in entry:
        if not key.startswith("_") and key not in known:
            raise VerifyConfigError(f"test.verify.mutate.{key}: unknown key")
    if "screenBudgetMinutes" in entry and isinstance(entry["screenBudgetMinutes"], dict):
        for key in entry["screenBudgetMinutes"]:
            if not key.startswith("_") and key not in PLATFORMS:
                raise VerifyConfigError(
                    f"test.verify.mutate.screenBudgetMinutes.{key}: no such platform (web, android, ios)")
    words = {"budgetMinutes": "a number", "screenBudgetMinutes": "an object", "cloneRoot": "a string",
             "cloneExclude": "an array of strings"}
    checks = {"budgetMinutes": _number, "screenBudgetMinutes": lambda v: isinstance(v, dict),
              "cloneRoot": lambda v: isinstance(v, str),
              "cloneExclude": lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)}
    for key, ok in checks.items():
        if key in entry and not ok(entry[key]):
            raise VerifyConfigError(f"test.verify.mutate.{key}: expected {words[key]}")
    per = entry.get("screenBudgetMinutes") or {}
    for key, value in per.items():
        if key.startswith("_"):
            continue
        if not _number(value):
            raise VerifyConfigError(f"test.verify.mutate.screenBudgetMinutes.{key}: expected a number")
    budget = entry.get("budgetMinutes", 60)
    if not _finite_non_negative(budget):
        raise VerifyConfigError("test.verify.mutate.budgetMinutes: must be 0 or more")
    for key, value in per.items():
        if not key.startswith("_") and not _finite_non_negative(value):
            raise VerifyConfigError(f"test.verify.mutate.screenBudgetMinutes.{key}: must be 0 or more")
    screen_budget = dict(_SCREEN_BUDGET_DEFAULTS)
    screen_budget.update({k: v for k, v in per.items() if not k.startswith("_")})

    clone_root_value = entry.get("cloneRoot", ".")
    if clone_root_value == "" or os.path.isabs(clone_root_value):
        raise VerifyConfigError(
            f"test.verify.mutate.cloneRoot: {clone_root_value} must be a relative path inside the repository")
    clone_root = Path(os.path.realpath(app_dir / clone_root_value))
    if repo_root is None:
        from .record import VerifyStoreError, locate_store
        try:
            repo_root = locate_store(app_dir).repo_root
        except VerifyStoreError:
            repo_root = None   # the caller reports the store error itself (07 §2.1)
    if repo_root is not None and not _inside(Path(os.path.realpath(repo_root)), clone_root):
        raise VerifyConfigError(
            f"test.verify.mutate.cloneRoot: {clone_root_value} must be a relative path inside the repository")
    if not clone_root.is_dir():
        raise VerifyConfigError(f"test.verify.mutate.cloneRoot: {clone_root} does not exist")
    excludes = entry.get("cloneExclude", [])
    for i, item in enumerate(excludes):
        if item == "" or os.path.isabs(item):
            raise VerifyConfigError(f"test.verify.mutate.cloneExclude[{i}]: expected a relative path or a name")
    return MutateConfig(float(budget), {k: float(v) for k, v in screen_budget.items()}, clone_root,
                        tuple(excludes))
