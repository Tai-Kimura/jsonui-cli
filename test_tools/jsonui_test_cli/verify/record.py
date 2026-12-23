"""The verification record: where it is stored, how it is named, written and checked.

`jsonui-test verify run` writes <screen>.<platform>.run.json and `verify mutate`
writes <screen>.<platform>.mutation.json under <base>/<store key>/, outside the
project. The viewer only reads them. The shape is the JSON Schema
verify-record.schema.json; nothing reads that file at run time: the checks
below are driven by the constants in this module, and test_schema_drift.py
holds the constants and the schema to each other.

Writers are strict and readers are lenient: `validate_record(strict=True)`
refuses anything the schema does not define, while a reader ignores unknown
keys, keeps unknown values of the OPEN enums and reads a null
armsTotal / armsUnexecuted as not measured.

This module starts no process: git goes through `proc.capture`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from . import proc

BASE_ENV = "JSONUI_TEST_VERIFY_DIR"
MAX_RECORD_BYTES = 8 * 1024 * 1024
MAX_DEPTH = 64
MAX_SAFE_INTEGER = 9007199254740991
MAX_NUMBER_TOKEN = 64      # characters of one JSON number word, sign, fraction and exponent included
MAX_TEST_NAME = 4096       # characters of a runner name (web: the `it` title)
STALE_TMP_SEC = 3600

# --- constants mirrored from the schema (test_schema_drift.py compares them) ---

FORMAT = "jsonui-verify-record"
VERSION = 1
PLATFORMS = ("ios", "android", "web")
KINDS = ("run", "mutation")
ROLES = ("spec", "generated-test", "runtime", "harness", "unit-test", "mock", "launch", "implementation")
TEST_STATUSES = ("passed", "failed", "skipped")
UNIT_STATUSES = ("passed", "failed", "skipped", "missing")
OWNER_KINDS = ("method", "helper")
PRECISIONS = ("arm", "line")
BRANCH_KINDS = ("if-then", "if-else", "if-implicit-else", "switch-case", "switch-default", "guard-else",
                "catch", "ternary-then", "ternary-else", "logical-rhs", "closure", "line-partial")
SUPPRESS_RULES = ("generated", "compiler", "logging", "unreachable", "marker")
TAGS = ("early-exit", "defensive", "logging", "marker-without-reason")
RESPONSE_STATES = ("covered", "excluded", "uncovered", "unmeasured", "not-evaluated")
EXCLUSION_BY = ("unit", "unreachable", "unexpressible", None)
OPERATORS = ("guard_off", "cond_negate", "rel_swap", "logic_swap", "literal", "field_drop", "call_drop")
MUTANT_STATUSES = ("killed", "survived", "no_coverage", "build_error", "timeout", "skipped_equivalent")
ROW_DETECTED = ("yes", "no", "unknown", "not_applicable")
UNIT_DETECTED = ("yes", "no", "unknown", "not_applicable")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")

PATTERNS = {
    "screen": "^[^./\\u0000\\n][^/\\u0000\\n]*$",
    "sha256": "^[0-9a-f]{64}$",
    "sha1": "^[0-9a-f]{40}$",
    "repoPath": "^(\\.\\./)*(?!\\.\\.?(/|$))[^/\\u0000\\n]+(/(?!\\.\\.?(/|$))[^/\\u0000\\n]+)*$",
    "alsoStatus": "^[1-5][0-9]{2}$",
    "run.at": "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$",
    "responseStatus.status": "^[1-5]([0-9]{2}|XX)$",
    "scopeMocked.path": "^/[^\\n]*$",
    "responseOp.path": "^/[^\\n]*$",
}

#: $defs object -> its keys in `required` order.
KEYS = {
    "runRecord": ["format", "version", "kind", "screen", "platform", "tool", "run", "inputs", "tests", "expected",
                  "unit", "scope", "extents", "unexecuted", "responses"],
    "mutationRecord": ["format", "version", "kind", "screen", "platform", "tool", "run", "inputs", "complete",
                       "mutants", "rows", "unit"],
    "rowKey": ["method", "branch", "also"],
    "unitKey": ["target", "case"],
    "tool": ["name", "version"],
    "run": ["at", "durationMs", "command", "exit"],
    "runPhases": ["prepareMs", "buildMs", "launchMs", "testMs", "afterMs"],
    "inputs": ["hash", "files"],
    "inputFile": ["path", "role", "sha256"],
    "failure": ["message"],
    "test": ["method", "branch", "also", "name", "status", "durationMs", "failure"],
    "unitResult": ["target", "case", "name", "status", "durationMs", "failure"],
    "owner": ["kind", "name"],
    "scope": ["measured", "real", "mocked"],
    "scopeReal": ["path", "executedLines"],
    "scopeMocked": ["op", "method", "path", "scenarios"],
    "extent": ["path", "owner", "startLine", "endLine", "contracted", "armsTotal", "armsUnexecuted"],
    "position": ["line", "column"],
    "suppressed": ["rule", "reason"],
    "unexecutedBranch": ["id", "path", "start", "end", "kind", "precision", "excerpt", "owner", "tags",
                         "suppressed"],
    "unexecuted": ["measured", "reason", "branches"],
    "responseStatus": ["status", "state", "by", "reason", "branch"],
    "responseOp": ["op", "method", "path", "viewModelMethod", "statuses"],
    "openapiFile": ["path", "sha256"],
    "responses": ["measured", "openapi", "ops"],
    "mutant": ["id", "path", "line", "column", "endLine", "endColumn", "owner", "operator", "before", "after",
               "status", "killedBy"],
    "mutationRow": ["method", "branch", "also", "detected", "killer", "mutantsTried"],
    "mutationUnit": ["target", "case", "detected", "killer", "mutantsTried"],
}

#: Optional keys added after the first version, in the same form as KEYS.
OPTIONAL_KEYS: dict[str, list[str]] = {"run": ["phases"]}

#: Keys whose schema admits null ("type" holding "null", or a oneOf with a null side).
NULLABLE = frozenset({
    "alsoStatus",
    "runPhases.prepareMs", "runPhases.buildMs", "runPhases.launchMs", "runPhases.testMs", "runPhases.afterMs",
    "test.durationMs", "test.failure",
    "unitResult.name", "unitResult.durationMs", "unitResult.failure",
    "scopeReal.executedLines",
    "position.column",
    "unexecutedBranch.suppressed",
    "unexecuted.reason",
    "responseStatus.reason", "responseStatus.branch",
    "responseOp.viewModelMethod",
    "mutationRow.killer",
    "mutationUnit.killer",
})

#: Every numeric constraint of the schema (outside if / then / else).
LIMITS = {
    "screen": {"minLength": 1},
    "methodName": {"minLength": 1},
    "branchNumber": {"minimum": 1},
    "unitKey.target": {"minLength": 1},
    "unitKey.case": {"minLength": 1},
    "tool.version": {"minLength": 1},
    "run.durationMs": {"minimum": 0},
    "runPhases.prepareMs": {"minimum": 0},
    "runPhases.buildMs": {"minimum": 0},
    "runPhases.launchMs": {"minimum": 0},
    "runPhases.testMs": {"minimum": 0},
    "runPhases.afterMs": {"minimum": 0},
    "run.command": {"minItems": 1},
    "inputs.files": {"minItems": 1},
    "failure.message": {"maxLength": 2000},
    "test.name": {"minLength": 1},
    "test.durationMs": {"minimum": 0},
    "unitResult.target": {"minLength": 1},
    "unitResult.case": {"minLength": 1},
    "unitResult.durationMs": {"minimum": 0},
    "owner.name": {"minLength": 1},
    "scopeReal.executedLines": {"minimum": 0},
    "scopeMocked.op": {"minLength": 1},
    "extent.startLine": {"minimum": 1},
    "extent.endLine": {"minimum": 1},
    "extent.armsTotal": {"minimum": 0},
    "extent.armsUnexecuted": {"minimum": 0},
    "position.line": {"minimum": 1},
    "position.column": {"minimum": 1},
    "suppressed.reason": {"minLength": 1},
    "unexecutedBranch.excerpt": {"maxLength": 200},
    "responseStatus.branch": {"minimum": 1},
    "responseOp.op": {"minLength": 1},
    "mutant.line": {"minimum": 1},
    "mutant.column": {"minimum": 1},
    "mutant.endLine": {"minimum": 1},
    "mutant.endColumn": {"minimum": 1},
    "mutant.before": {"maxLength": 200},
    "mutant.after": {"maxLength": 200},
    "mutationRow.mutantsTried": {"minimum": 0},
    "mutationUnit.target": {"minLength": 1},
    "mutationUnit.case": {"minLength": 1},
    "mutationUnit.mutantsTried": {"minimum": 0},
}

#: The schema's description of the kinds a line-precision arm takes (06 §12.3 3):
#: kept word for word, since the drift guard compares the whole condition.
LINE_KIND_DESCRIPTION = (
    "Line precision: line-partial, or if-implicit-else for the line of an if without else "
    "whose then side ran once and nothing else on the line branches (06 §12.3 3)."
)

#: The schema's if / then / else: ($defs name, if key, if value, then, else).
CONDITIONS = (
    ("test", "status", "failed",
     {"properties": {"failure": {"$ref": "#/$defs/failure"}}},
     {"properties": {"failure": {"type": "null"}}}),
    ("unitResult", "status", "failed",
     {"properties": {"failure": {"$ref": "#/$defs/failure"}}},
     {"properties": {"failure": {"type": "null"}}}),
    ("unitResult", "status", "missing",
     {"properties": {"name": {"type": "null"}, "durationMs": {"type": "null"}}},
     {"properties": {"name": {"type": "string", "minLength": 1}}}),
    ("scope", "measured", False,
     {"properties": {"real": {"items": {"properties": {"executedLines": {"type": "null"}}}}}},
     {"properties": {"real": {"items": {"properties": {"executedLines": {"type": "integer"}}}}}}),
    ("unexecutedBranch", "precision", "line",
     {"properties": {"kind": {"enum": ["line-partial", "if-implicit-else"],
                              "description": LINE_KIND_DESCRIPTION},
                     "start": {"properties": {"column": {"type": "null"}}},
                     "end": {"properties": {"column": {"type": "null"}}}}},
     {"properties": {"start": {"properties": {"column": {"type": "integer"}}},
                     "end": {"properties": {"column": {"type": "integer"}}}}}),
    ("unexecuted", "measured", False,
     {"properties": {"reason": {"type": "string", "minLength": 1}, "branches": {"maxItems": 0}}},
     {"properties": {"reason": {"type": "null"}}}),
    ("responseStatus", "state", "covered",
     {"properties": {"branch": {"type": "integer"}}},
     {"properties": {"branch": {"type": "null"}}}),
    ("responseStatus", "state", "excluded",
     None,
     {"properties": {"by": {"type": "null"}}}),
    ("responses", "measured", False,
     {"properties": {"openapi": {"maxItems": 0}, "ops": {"maxItems": 0}}},
     None),
    ("mutationRow", "detected", "yes",
     {"properties": {"killer": {"$ref": "#/$defs/sha1"}}},
     {"properties": {"killer": {"type": "null"}}}),
    ("mutationUnit", "detected", "yes",
     {"properties": {"killer": {"$ref": "#/$defs/sha1"}}},
     {"properties": {"killer": {"type": "null"}}}),
)

# --- the type of every key (what the schema says besides the tables above) ---
# ("const", v) / ("ref", def) / ("str",) / ("int",) / ("bool",) / ("enum", values, open) /
# ("array", item) / ("nullor", def) for a oneOf [null, $ref].

_REF = lambda name: ("ref", name)  # noqa: E731

TYPES = {
    "screen": ("str",),
    "platform": ("enum", PLATFORMS, False),
    "sha256": ("str",),
    "sha1": ("str",),
    "repoPath": ("str",),
    "methodName": ("str",),
    "branchNumber": ("int",),
    "alsoStatus": ("str",),
    "killedBy": ("killedBy",),
    "runRecord": {
        "format": ("const", FORMAT), "version": ("const", VERSION), "kind": ("const", "run"),
        "screen": _REF("screen"), "platform": _REF("platform"), "tool": _REF("tool"), "run": _REF("run"),
        "inputs": _REF("inputs"), "tests": ("array", _REF("test")), "expected": ("array", _REF("rowKey")),
        "unit": ("array", _REF("unitResult")), "scope": _REF("scope"), "extents": ("array", _REF("extent")),
        "unexecuted": _REF("unexecuted"), "responses": _REF("responses"),
    },
    "mutationRecord": {
        "format": ("const", FORMAT), "version": ("const", VERSION), "kind": ("const", "mutation"),
        "screen": _REF("screen"), "platform": _REF("platform"), "tool": _REF("tool"), "run": _REF("run"),
        "inputs": _REF("inputs"), "complete": ("bool",), "mutants": ("array", _REF("mutant")),
        "rows": ("array", _REF("mutationRow")), "unit": ("array", _REF("mutationUnit")),
    },
    "rowKey": {"method": _REF("methodName"), "branch": _REF("branchNumber"), "also": _REF("alsoStatus")},
    "unitKey": {"target": ("str",), "case": ("str",)},
    "tool": {"name": ("const", "jsonui-test"), "version": ("str",)},
    "run": {"at": ("str",), "durationMs": ("int",), "command": ("array", ("str",)), "exit": ("int",),
            "phases": _REF("runPhases")},
    "runPhases": {"prepareMs": ("int",), "buildMs": ("int",), "launchMs": ("int",), "testMs": ("int",),
                  "afterMs": ("int",)},
    "inputs": {"hash": _REF("sha256"), "files": ("array", _REF("inputFile"))},
    "inputFile": {"path": _REF("repoPath"), "role": ("enum", ROLES, True), "sha256": _REF("sha256")},
    "failure": {"message": ("str",)},
    "test": {"method": _REF("methodName"), "branch": _REF("branchNumber"), "also": _REF("alsoStatus"),
             "name": ("str",), "status": ("enum", TEST_STATUSES, False), "durationMs": ("int",),
             "failure": ("nullor", "failure")},
    "unitResult": {"target": ("str",), "case": ("str",), "name": ("str",),
                   "status": ("enum", UNIT_STATUSES, False), "durationMs": ("int",),
                   "failure": ("nullor", "failure")},
    "owner": {"kind": ("enum", OWNER_KINDS, False), "name": ("str",)},
    "scope": {"measured": ("bool",), "real": ("array", _REF("scopeReal")),
              "mocked": ("array", _REF("scopeMocked"))},
    "scopeReal": {"path": _REF("repoPath"), "executedLines": ("int",)},
    "scopeMocked": {"op": ("str",), "method": ("enum", HTTP_METHODS, True), "path": ("str",),
                    "scenarios": ("array", ("str",))},
    "extent": {"path": _REF("repoPath"), "owner": _REF("owner"), "startLine": ("int",), "endLine": ("int",),
               "contracted": ("bool",), "armsTotal": ("int",), "armsUnexecuted": ("int",)},
    "position": {"line": ("int",), "column": ("int",)},
    "suppressed": {"rule": ("enum", SUPPRESS_RULES, True), "reason": ("str",)},
    "unexecutedBranch": {"id": _REF("sha1"), "path": _REF("repoPath"), "start": _REF("position"),
                         "end": _REF("position"), "kind": ("enum", BRANCH_KINDS, True),
                         "precision": ("enum", PRECISIONS, False), "excerpt": ("str",), "owner": _REF("owner"),
                         "tags": ("array", ("enum", TAGS, True)), "suppressed": ("nullor", "suppressed")},
    "unexecuted": {"measured": ("bool",), "reason": ("str",), "branches": ("array", _REF("unexecutedBranch"))},
    "responseStatus": {"status": ("str",), "state": ("enum", RESPONSE_STATES, False),
                       "by": ("enum", EXCLUSION_BY, False), "reason": ("str",), "branch": ("int",)},
    "responseOp": {"op": ("str",), "method": ("enum", HTTP_METHODS, True), "path": ("str",),
                   "viewModelMethod": ("str",), "statuses": ("array", _REF("responseStatus"))},
    "openapiFile": {"path": _REF("repoPath"), "sha256": _REF("sha256")},
    "responses": {"measured": ("bool",), "openapi": ("array", _REF("openapiFile")),
                  "ops": ("array", _REF("responseOp"))},
    "mutant": {"id": _REF("sha1"), "path": _REF("repoPath"), "line": ("int",), "column": ("int",),
               "endLine": ("int",), "endColumn": ("int",), "owner": _REF("owner"),
               "operator": ("enum", OPERATORS, True), "before": ("str",), "after": ("str",),
               "status": ("enum", MUTANT_STATUSES, False), "killedBy": ("array", _REF("killedBy"))},
    "mutationRow": {"method": _REF("methodName"), "branch": _REF("branchNumber"), "also": _REF("alsoStatus"),
                    "detected": ("enum", ROW_DETECTED, False), "killer": ("nullor", "sha1"),
                    "mutantsTried": ("int",)},
    "mutationUnit": {"target": ("str",), "case": ("str",), "detected": ("enum", UNIT_DETECTED, False),
                     "killer": ("nullor", "sha1"), "mutantsTried": ("int",)},
}

#: null a reader accepts although the schema does not (written by the draft form).
_READER_NULL = frozenset({"extent.armsTotal", "extent.armsUnexecuted"})
#: Checked by the reader in step 10 (reason `inputs`), not in the shape step.
_PATH_IN_STEP_10 = "inputFile.path"
#: A reader checks only that the key is there (X9).
_TAGS = "unexecutedBranch.tags"
#: The if / then / else that are X5 (`refs`), not X8.
_X5_DEFS = ("mutationRow", "mutationUnit")

_COMPILED = {k: re.compile(v) for k, v in PATTERNS.items()}


def pattern_matches(loc: str, value: str) -> bool:
    """A PATTERNS entry against the whole string (re.fullmatch: `$` alone would let
    one trailing newline through)."""
    return _COMPILED[loc].fullmatch(value) is not None


_RECORD_NAME = re.compile("([^./\u0000\n][^/\u0000\n]*)\\.(ios|android|web)\\.(run|mutation)\\.json")

# --- errors and the store location ---


class VerifyStoreError(Exception):
    """The store location cannot be decided. The message is one English line."""


class VerifyRecordError(Exception):
    """A record cannot be written or read. args[0] is a reason code (01 §8.2)."""


@dataclass(frozen=True)
class StoreLocation:
    key: str          # 16 hex digits
    dir: Path         # <base>/<key> (may not exist yet)
    repo_root: str    # R
    common_dir: str   # C
    app_rel: str      # rel


def verify_base() -> Path:
    override = os.environ.get(BASE_ENV, "")
    if os.path.isabs(override):
        return Path(override)
    return Path.home() / ".local" / "state" / "jsonui-test" / "verify"


def canonical_path(path: str | os.PathLike) -> str:
    """The absolute path with links resolved and the case spelled as on disk.

    os.path.realpath alone keeps the case it was given; on darwin the open
    descriptor's F_GETPATH answers the on-disk spelling, as realpath(3) does.
    """
    p = os.path.realpath(path)
    if sys.platform != "darwin":
        return p
    import fcntl

    fd = os.open(p, os.O_RDONLY)
    try:
        raw = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
    finally:
        os.close(fd)
    return os.fsdecode(raw.split(b"\0", 1)[0])


canonical_dir = canonical_path


def store_key(common_dir: str, app_rel: str) -> str:
    data = os.fsencode(common_dir) + b"\n" + os.fsencode(app_rel)
    return hashlib.sha256(data).hexdigest()[:16]


_GIT_ENV_DROP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_NAMESPACE")


def _resolve(path: str | os.PathLike) -> str:
    try:
        return canonical_dir(path)
    except OSError as e:
        raise VerifyStoreError(f"cannot resolve {os.fspath(path)}: {e.strerror}") from None


def locate_store(app_dir: str | os.PathLike) -> StoreLocation:
    """The store of the app at app_dir: <base>/<sha256(C + "\\n" + rel)[:16]>."""
    a = _resolve(app_dir)
    argv = ["env"]
    for name in _GIT_ENV_DROP:
        argv += ["-u", name]
    argv += ["git", "-C", a, "-c", "core.fsmonitor=false", "--no-optional-locks", "rev-parse",
             "--path-format=absolute", "--git-common-dir", "--show-toplevel"]
    code, out, _err = proc.capture(argv)
    if code != 0:
        raise VerifyStoreError(f"not inside a git work tree: {a}")
    lines = out.split("\n")
    if len(lines) != 3 or lines[2] != "":
        raise VerifyStoreError("unexpected git rev-parse output (git 2.31 or newer is required)")
    c = _resolve(lines[0])
    r = _resolve(lines[1])
    ab, rb = os.fsencode(a), os.fsencode(r)
    if ab == rb:
        rel = "."
    elif ab.startswith(rb + b"/") and len(ab) > len(rb) + 1:
        rel = os.fsdecode(ab[len(rb) + 1:])
    else:
        raise VerifyStoreError(f"{a} is not under the work tree root {r}")
    key = store_key(c, rel)
    return StoreLocation(key=key, dir=verify_base() / key, repo_root=r, common_dir=c, app_rel=rel)


# --- names ---


def record_name(screen: str, platform: str, kind: str) -> str:
    if not isinstance(screen, str) or not pattern_matches("screen", screen):
        raise ValueError(f"not a screen id for a record: {screen!r}")
    if platform not in PLATFORMS:
        raise ValueError(f"not a platform: {platform!r}")
    if kind not in KINDS:
        raise ValueError(f"not a record kind: {kind!r}")
    return f"{screen}.{platform}.{kind}.json"


def parse_record_name(name: str) -> tuple[str, str, str] | None:
    m = _RECORD_NAME.fullmatch(name) if isinstance(name, str) else None
    return (m.group(1), m.group(2), m.group(3)) if m else None


_ANDROID_NAME = re.compile("([A-Za-z_][A-Za-z0-9_]*) branch ([1-9][0-9]*)(?: also ([1-5][0-9]{2}))?( control)?")
_IOS_NAME = re.compile(
    "test_([A-Za-z_][A-Za-z0-9_]*?)_branch_([1-9][0-9]*)(?:_also_([1-5][0-9]{2}))?(_control)?(?:\\(\\))?")
_WEB_TITLE = re.compile(
    "branch ([1-9][0-9]*): .*?(?: \\[\\+([1-5][0-9]{2}) via ([^\\]]+)\\])?( \\[control: .*\\])?")
_LINE_BREAKS = ("\n", "\r", "\u0085", " ", " ")


def test_name(platform: str, method: str, branch: int, also: str | None) -> str:
    """The Android / iOS runner name of a branch test (iOS without the trailing "()")."""
    if platform == "android":
        return f"{method} branch {branch}" + (f" also {also}" if also is not None else "")
    if platform == "ios":
        return f"test_{method}_branch_{branch}" + (f"_also_{also}" if also is not None else "")
    if platform == "web":
        raise ValueError("a web test title holds the row's when and scenario; the generator makes it")
    raise ValueError(f"not a platform: {platform!r}")


test_name.__test__ = False  # not a pytest test when imported into a test module


def parse_test_name(platform: str, name: str) -> tuple[str, int, str | None, bool] | None:
    """(method, branch, also, is a condition-control copy) from an Android / iOS name."""
    if platform == "android":
        pattern = _ANDROID_NAME
    elif platform == "ios":
        pattern = _IOS_NAME
    else:
        raise ValueError(f"not an Android or iOS platform: {platform!r} (web: parse_web_title)")
    if len(name) > MAX_TEST_NAME:
        return None
    m = pattern.fullmatch(name)
    if m is None:
        return None
    branch = _branch_number(m.group(2))
    if branch is None:
        return None
    return m.group(1), branch, m.group(3), m.group(4) is not None


def parse_web_title(title: str) -> tuple[int, str | None, bool] | None:
    """(branch, also, is a condition-control copy) from a vitest `it` title."""
    # The length first: the title pattern costs the square of the length on titles
    # with many "[control: " in them.
    if len(title) > MAX_TEST_NAME or any(ch in title for ch in _LINE_BREAKS):
        return None
    m = _WEB_TITLE.fullmatch(title)
    if m is None:
        return None
    branch = _branch_number(m.group(1))
    if branch is None:
        return None
    return branch, m.group(2), m.group(4) is not None


def _branch_number(digits: str) -> int | None:
    """The branch number, or None above 9007199254740991 (not a branch test name)."""
    if len(digits) > len(str(MAX_SAFE_INTEGER)):
        return None
    n = int(digits)
    return n if n <= MAX_SAFE_INTEGER else None


def _sha1_id(*parts: str) -> str:
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()


def branch_id(path: str, owner_kind: str, owner_name: str, kind: str, excerpt: str, occurrence: int) -> str:
    return _sha1_id(path, owner_kind, owner_name, kind, excerpt, str(occurrence))


def mutant_id(path: str, owner_kind: str, owner_name: str, operator: str, before: str, occurrence: int) -> str:
    return _sha1_id(path, owner_kind, owner_name, operator, before, str(occurrence))


# --- paths and hashes ---


def is_valid_record_path(path: str) -> bool:
    if not isinstance(path, str) or not path or "\0" in path or "\n" in path:
        return False
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    segments = path.split("/")
    leading = True
    normal = 0
    for seg in segments:
        if seg in ("", "."):
            return False
        if seg == "..":
            if not leading:
                return False
            continue
        leading = False
        normal += 1
    return normal > 0


def record_path(abs_path: str | os.PathLike, repo_root: str) -> str:
    rel = os.path.relpath(canonical_path(abs_path), repo_root)
    if os.sep != "/":
        rel = rel.replace(os.sep, "/")
    if not is_valid_record_path(rel):
        raise ValueError(f"cannot be written as a record path: {rel!r}")
    return rel


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(64 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def combined_hash(files: Iterable[Mapping[str, str]]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda f: f["path"].encode("utf-8")):
        h.update(f["path"].encode("utf-8") + b"\0" + f["sha256"].encode("ascii") + b"\n")
    return h.hexdigest()


def build_inputs(entries: Iterable[tuple[str, str]], repo_root: str) -> dict:
    """entries = (absolute path, role). Returns {"hash", "files"} with files in path byte order;
    a path given twice keeps the role that comes first in ROLES."""
    by_path: dict[str, tuple[str, str]] = {}
    for abs_path, role in entries:
        path = record_path(abs_path, repo_root)
        kept = by_path.get(path)
        if kept is not None and _role_rank(kept[0]) <= _role_rank(role):
            continue
        by_path[path] = (role, abs_path)
    files = [{"path": p, "role": role, "sha256": sha256_file(abs_path)}
             for p, (role, abs_path) in sorted(by_path.items(), key=lambda kv: kv[0].encode("utf-8"))]
    return {"hash": combined_hash(files), "files": files}


def _role_rank(role: str) -> int:
    return ROLES.index(role) if role in ROLES else len(ROLES)


# --- reading ---


class _JsonObject(dict):
    """A JSON object as read; `duplicate` is set when a key was written twice (the first value is kept),
    `lone_surrogate` when a dropped key or value held an unpaired surrogate."""
    duplicate = False
    lone_surrogate = False


def _pairs(pairs):
    obj = _JsonObject()
    for k, v in pairs:
        if k in obj:
            obj.duplicate = True
            # The dropped key and value are looked at before they go: a lone
            # surrogate in them is not-json, as it is anywhere else (01 §8.1 step 5).
            if _has_lone_surrogate(k) or _has_lone_surrogate(v):
                obj.lone_surrogate = True
            continue
        obj[k] = v
    return obj


def _reject(name):
    raise ValueError(f"not a JSON value: {name}")


def _number_word(token: str) -> str:
    # Before converting: Python refuses ints of more than 4,300 digits, while other
    # readers take any length; a word over 64 characters is not-json everywhere.
    if len(token) > MAX_NUMBER_TOKEN:
        raise ValueError(f"a number of {len(token)} characters")
    return token


def _parse_int(token: str) -> int:
    return int(_number_word(token))


def _parse_float(token: str) -> float:
    return float(_number_word(token))


def _too_deep(text: str) -> bool:
    """Nesting over MAX_DEPTH, counted in one pass, one character at a time.

    Outside a string `[` and `{` open a level and `]` and `}` close one; `"`
    enters a string, where the character after a backslash is skipped and the
    next `"` leaves it. Linear in the length whatever the text (a pattern that
    looks for whole strings is quadratic on an unterminated one).
    """
    depth = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "[" or ch == "{":
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif ch == "]" or ch == "}":
            depth -= 1
    return False


def _has_lone_surrogate(doc) -> bool:
    stack = [doc]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            try:
                v.encode("utf-8")
            except UnicodeEncodeError:
                return True
        elif isinstance(v, dict):
            if getattr(v, "lone_surrogate", False):
                return True
            for k, x in v.items():
                stack.append(k)
                stack.append(x)
        elif isinstance(v, list):
            stack.extend(v)
    return False


def read_record(path: Path, *, limit: int = MAX_RECORD_BYTES) -> tuple[dict | None, str | None]:
    """(doc, None) or (None, reason code)."""
    try:
        info = os.stat(path)
        if info.st_size > limit:
            return None, "too-large"
        # Never open anything but a regular file: opening a FIFO waits for a writer.
        if not stat.S_ISREG(info.st_mode):
            return None, "unreadable"
        with open(path, "rb") as f:
            data = f.read(limit + 1)
    except OSError:
        return None, "unreadable"
    if len(data) > limit:
        return None, "too-large"
    if data[:3] == b"\xef\xbb\xbf":
        return None, "not-json"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "not-json"
    if _too_deep(text):
        return None, "not-json"
    try:
        doc = json.loads(text, object_pairs_hook=_pairs, parse_constant=_reject,
                         parse_int=_parse_int, parse_float=_parse_float)
    except (ValueError, RecursionError):
        return None, "not-json"
    if _has_lone_surrogate(doc):
        return None, "not-json"
    reason = validate_record(doc, file_name=Path(path).name)
    if reason is not None:
        return None, reason
    return doc, None


# --- checking ---


class _Bad(Exception):
    """One reason found while checking; carries the full reason code."""


def _shape(place: str):
    raise _Bad(f"shape:{place or '$'}")


def _strict(place: str):
    raise _Bad(f"strict:{place or '$'}")


def _join(place: str, key: str) -> str:
    return key if not place else f"{place}.{key}"


def _is_int(v) -> bool:
    return type(v) is int and -MAX_SAFE_INTEGER <= v <= MAX_SAFE_INTEGER


def _same(a, b) -> bool:
    return type(a) is type(b) and a == b


def _valid_utc_second(s: str) -> bool:
    year, month, day = int(s[0:4]), int(s[5:7]), int(s[8:10])
    hour, minute, second = int(s[11:13]), int(s[14:16]), int(s[17:19])
    if not 1 <= month <= 12 or hour > 23 or minute > 59 or second > 59:
        return False
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    return 1 <= day <= days


def _check_scalar(loc: str, desc: tuple, value, place: str, strict: bool) -> None:
    """Check one value whose type is `desc`; `loc` names it for the tables (def or def.key)."""
    kind = desc[0]
    if value is None:
        if (loc in NULLABLE or kind == "nullor" or (kind == "ref" and desc[1] in NULLABLE)
                or (kind == "enum" and None in desc[1])):
            return
        if loc in _READER_NULL:
            if strict:
                _strict(place)
            return
        _shape(place)
    if kind == "ref":
        _check_def(desc[1], value, place, strict, loc)
        return
    if kind == "nullor":
        _check_def(desc[1], value, place, strict, loc)
        return
    if kind == "killedBy":
        _check_killed_by(value, place, strict)
        return
    if kind == "const":
        if not _same(value, desc[1]):
            _shape(place)
        return
    if kind == "bool":
        if type(value) is not bool:
            _shape(place)
        return
    limits = LIMITS.get(loc, {})
    if kind == "int":
        if not _is_int(value):
            _shape(place)
        if "minimum" in limits and value < limits["minimum"]:
            _shape(place)
        return
    if kind == "str":
        if not isinstance(value, str):
            _shape(place)
        if "minLength" in limits and len(value) < limits["minLength"]:
            _shape(place)
        if loc in _COMPILED and not pattern_matches(loc, value):
            _shape(place)
        if loc == "run.at" and not _valid_utc_second(value):
            _shape(place)
        if strict and "maxLength" in limits and len(value) > limits["maxLength"]:
            _strict(place)
        return
    if kind == "enum":
        values, is_open = desc[1], desc[2]
        if is_open:
            if not isinstance(value, str):
                _shape(place)
            if strict and value not in values:
                _strict(place)
        elif not any(_same(value, v) for v in values):
            _shape(place)
        return
    if kind == "array":
        if not isinstance(value, list):
            _shape(place)
        if "minItems" in limits and len(value) < limits["minItems"]:
            if loc != "run.command":
                _shape(place)
            elif strict:  # X9: a reader does not check run.command's length
                _strict(place)
        for i, x in enumerate(value):
            _check_scalar(f"{loc}[]", desc[1], x, f"{place}[{i}]", strict)
        return
    raise AssertionError(f"unknown type descriptor {desc!r}")


def _check_def(name: str, value, place: str, strict: bool, loc: str = "") -> None:
    spec = TYPES[name]
    if isinstance(spec, tuple):
        # A $defs entry that is not an object (screen, sha256, alsoStatus, ...).
        _check_scalar(name, spec, value, place, strict)
        return
    if not isinstance(value, dict):
        _shape(place)
    for key in KEYS[name]:
        p = _join(place, key)
        if key not in value:
            _shape(p)
        loc_key = f"{name}.{key}"
        v = value[key]
        if loc_key == _PATH_IN_STEP_10:
            if not isinstance(v, str):
                _shape(p)
            continue
        if loc_key == _TAGS:
            if strict:
                _check_tags(v, p)
            continue
        _check_scalar(loc_key, spec[key], v, p, strict)
    for key in OPTIONAL_KEYS.get(name, ()):
        # an optional key is checked when it is there (01 §6.1 run.phases)
        if key in value:
            _check_scalar(f"{name}.{key}", spec[key], value[key], _join(place, key), strict)
    if strict:
        known = set(KEYS[name]) | set(OPTIONAL_KEYS.get(name, ()))
        for key in value:
            if key not in known:
                _strict(_join(place, key))
        if name not in _X5_DEFS:
            for cond in CONDITIONS:
                if cond[0] == name and not _condition_holds(cond, value):
                    _strict(place)


def _check_tags(tags, place: str) -> None:
    if not isinstance(tags, list):
        _strict(place)
    order = []
    for i, t in enumerate(tags):
        if not isinstance(t, str) or t not in TAGS:
            _strict(f"{place}[{i}]")
        order.append(TAGS.index(t))
    if order != sorted(set(order)):
        _strict(place)


def _check_killed_by(value, place: str, strict: bool) -> None:
    """A reader ignores unknown keys, then takes an element that has the key `method`
    as a rowKey and any other as a unitKey, each checked against its own shape.
    The strict check is the schema's oneOf: the element must match exactly one of
    the two shapes, unknown keys included."""
    if not isinstance(value, dict):
        _shape(place)
    _check_def("rowKey" if "method" in value else "unitKey", value, place, False)
    if strict:
        matched = 0
        for name in ("rowKey", "unitKey"):
            try:
                _check_def(name, value, place, True)
                matched += 1
            except _Bad:
                pass
        if matched != 1:
            _strict(place)


def _condition_holds(cond: tuple, obj: dict) -> bool:
    _name, key, expected, then, otherwise = cond
    branch = then if key in obj and _same(obj[key], expected) else otherwise
    return branch is None or _sub_holds(branch, obj)


def _sub_holds(schema: dict, value) -> bool:
    for k, v in schema.items():
        if k == "properties":
            if isinstance(value, dict):
                for pk, ps in v.items():
                    if pk in value and not _sub_holds(ps, value[pk]):
                        return False
        elif k == "items":
            if isinstance(value, list) and not all(_sub_holds(v, x) for x in value):
                return False
        elif k == "type":
            ok = {"null": value is None, "integer": _is_int(value), "string": isinstance(value, str)}[v]
            if not ok:
                return False
        elif k == "const":
            if not _same(value, v):
                return False
        elif k == "enum":
            if not any(_same(value, x) for x in v):
                return False
        elif k == "description":
            pass
        elif k == "maxItems":
            if isinstance(value, list) and len(value) > v:
                return False
        elif k == "minLength":
            if isinstance(value, str) and len(value) < v:
                return False
        elif k == "$ref":
            try:
                _check_def(v.rsplit("/", 1)[1], value, "", False)
            except _Bad:
                return False
        else:
            raise AssertionError(f"unsupported condition keyword {k!r}")
    return True


def _first_duplicate(doc) -> str | None:
    """The place of the first object (document order) that had a key written twice."""
    stack = [(doc, "")]
    while stack:
        v, place = stack.pop()
        if isinstance(v, dict):
            if getattr(v, "duplicate", False):
                return place or "$"
            stack.extend(reversed([(x, _join(place, k)) for k, x in v.items()]))
        elif isinstance(v, list):
            stack.extend(reversed([(x, f"{place}[{i}]") for i, x in enumerate(v)]))
    return None


def _row_key(d: dict) -> tuple:
    return (d["method"], d["branch"], d["also"])


def _unit_key(d: dict) -> tuple:
    return (d["target"], d["case"])


def _first_repeat(items: list, key) -> int | None:
    seen = set()
    for i, x in enumerate(items):
        k = key(x)
        if k in seen:
            return i
        seen.add(k)
    return None


def validate_record(doc: object, *, file_name: str | None = None, strict: bool = False) -> str | None:
    """None when the record is good; otherwise the reason code ("shape:tests[3].status": the code,
    ":" and the place; too-large, unreadable, not-json, format, version, name and inputs-hash carry
    no place). Steps 1-3 of 01 §8.1 belong to read_record (the unpaired-surrogate check of
    step 5 is repeated here first); without file_name step 8 is skipped."""
    # A string no reader can read back (an unpaired surrogate, keys included) comes
    # first, strict or not: write_record then refuses it instead of failing to encode.
    if _has_lone_surrogate(doc):
        return "not-json"
    try:
        _validate(doc, file_name, strict)
    except _Bad as bad:
        return bad.args[0]
    return None


def _validate(doc, file_name, strict) -> None:
    # 4. a key written twice
    dup = _first_duplicate(doc)
    if dup is not None:
        raise _Bad(f"shape:{dup}")
    # 5. an object at the top
    if not isinstance(doc, dict):
        raise _Bad("shape:$")
    # 6, 7. format and version
    if not _same(doc.get("format"), FORMAT):
        raise _Bad("format")
    if not _same(doc.get("version"), VERSION):
        raise _Bad("version")
    # 8. the file name
    if file_name is not None:
        parts = parse_record_name(file_name)
        if parts is None:
            raise _Bad("name")
        screen, platform, kind = parts
        if not (_same(doc.get("kind"), kind) and _same(doc.get("screen"), screen)
                and _same(doc.get("platform"), platform)):
            raise _Bad("name")
    # 9. the shape
    kind = doc.get("kind")
    if _same(kind, "run"):
        name = "runRecord"
    elif _same(kind, "mutation"):
        name = "mutationRecord"
    else:
        raise _Bad("shape:kind")
    _check_def(name, doc, "", strict)
    # 10. input paths
    files = doc["inputs"]["files"]
    seen = set()
    for i, f in enumerate(files):
        if not is_valid_record_path(f["path"]) or f["path"] in seen:
            raise _Bad(f"inputs:files[{i}]")
        seen.add(f["path"])
    # 11. the combined hash
    if combined_hash(files) != doc["inputs"]["hash"]:
        raise _Bad("inputs-hash")
    # 12. keys written twice
    if name == "runRecord":
        checks = [("tests", doc["tests"], _row_key), ("expected", doc["expected"], _row_key),
                  ("unit", doc["unit"], _unit_key),
                  ("responses.openapi", doc["responses"]["openapi"], lambda o: o["path"])]
    else:
        checks = [("mutants", doc["mutants"], lambda m: m["id"]), ("rows", doc["rows"], _row_key),
                  ("unit", doc["unit"], _unit_key)]
    for place, items, key in checks:
        i = _first_repeat(items, key)
        if i is not None:
            raise _Bad(f"keys:{place}[{i}]")
    # 13. references to mutants
    if name == "mutationRecord":
        ids = {m["id"] for m in doc["mutants"]}
        for place in ("rows", "unit"):
            for i, r in enumerate(doc[place]):
                if r["detected"] == "yes":
                    if r["killer"] not in ids:
                        raise _Bad(f"refs:{place}[{i}]")
                elif r["killer"] is not None:
                    raise _Bad(f"refs:{place}[{i}]")
    if strict:
        _strict_relations(doc, name)


def _bytes_key(s: str) -> bytes:
    return s.encode("utf-8")


def _in_order(items: list, key) -> int | None:
    """The index of the first item that sorts before the one ahead of it."""
    for i in range(1, len(items)):
        if key(items[i]) < key(items[i - 1]):
            return i
    return None


def _strict_relations(doc: dict, name: str) -> None:
    """X10-X12 and X14 (01 §5.3), for writers."""
    files = doc["inputs"]["files"]
    input_paths = {f["path"] for f in files}
    i = _in_order(files, lambda f: _bytes_key(f["path"]))
    if i is not None:
        _strict(f"inputs.files[{i}]")
    if name == "runRecord":
        scope = doc["scope"]
        if scope["measured"]:
            implementation = {f["path"] for f in files if f["role"] == "implementation"}
            if {r["path"] for r in scope["real"]} != implementation:
                _strict("scope.real")
        extents = doc["extents"]
        branches = doc["unexecuted"]["branches"]
        for i, e in enumerate(extents):
            if e["path"] not in input_paths:
                _strict(f"extents[{i}].path")
        for i, b in enumerate(branches):
            if b["path"] not in input_paths:
                _strict(f"unexecuted.branches[{i}].path")
        if not doc["unexecuted"]["measured"] and extents:
            _strict("extents")
        unsuppressed: dict[tuple, int] = {}
        for b in branches:
            if b["suppressed"] is None:
                k = (b["path"], b["owner"]["kind"], b["owner"]["name"])
                unsuppressed[k] = unsuppressed.get(k, 0) + 1
        # X11: the SUM of armsUnexecuted over the extents of one path and owner (an owner
        # can be split into several ranges of one file) equals its unsuppressed arms.
        declared: dict[tuple, int] = {}
        first: dict[tuple, int] = {}
        for i, e in enumerate(extents):
            if e["startLine"] > e["endLine"] or e["armsUnexecuted"] > e["armsTotal"]:
                _strict(f"extents[{i}]")
            k = (e["path"], e["owner"]["kind"], e["owner"]["name"])
            declared[k] = declared.get(k, 0) + e["armsUnexecuted"]
            first.setdefault(k, i)
        for k, n in declared.items():
            if unsuppressed.get(k, 0) != n:
                _strict(f"extents[{first[k]}].armsUnexecuted")
        i = _in_order(extents, lambda e: (_bytes_key(e["path"]), e["startLine"]))
        if i is not None:
            _strict(f"extents[{i}]")
        i = _in_order(branches, lambda b: (_bytes_key(b["path"]), b["start"]["line"], b["start"]["column"] or 0))
        if i is not None:
            _strict(f"unexecuted.branches[{i}]")
        openapi = doc["responses"]["openapi"]
        i = _in_order(openapi, lambda o: _bytes_key(o["path"]))
        if i is not None:
            _strict(f"responses.openapi[{i}]")
        for j, op in enumerate(doc["responses"]["ops"]):
            statuses = op["statuses"]
            for i in range(1, len(statuses)):
                if _bytes_key(statuses[i]["status"]) <= _bytes_key(statuses[i - 1]["status"]):
                    _strict(f"responses.ops[{j}].statuses[{i}]")
    else:
        mutants = doc["mutants"]
        by_id = {m["id"]: m for m in mutants}
        for i, m in enumerate(mutants):
            if m["path"] not in input_paths:
                _strict(f"mutants[{i}].path")
            # X12 both ways: killed has at least one killer, anything else none.
            if (m["status"] == "killed") != bool(m["killedBy"]):
                _strict(f"mutants[{i}].killedBy")
        for place, key in (("rows", lambda r: {"method": r["method"], "branch": r["branch"], "also": r["also"]}),
                           ("unit", lambda r: {"target": r["target"], "case": r["case"]})):
            for i, r in enumerate(doc[place]):
                if r["detected"] != "yes":
                    continue
                killer = by_id[r["killer"]]
                if killer["status"] != "killed" or key(r) not in killer["killedBy"]:
                    _strict(f"{place}[{i}].killer")
        i = _in_order(mutants, lambda m: (_bytes_key(m["path"]), m["line"], m["column"], m["operator"]))
        if i is not None:
            _strict(f"mutants[{i}]")


# --- writing ---


def write_record(store_dir: Path, doc: dict) -> Path:
    """Check doc strictly and write it to store_dir/<screen>.<platform>.<kind>.json atomically."""
    store_dir = Path(store_dir)
    reason = validate_record(doc, strict=True)
    if reason is not None:
        raise VerifyRecordError(reason)
    name = record_name(doc["screen"], doc["platform"], doc["kind"])
    data = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(data) > MAX_RECORD_BYTES:
        raise VerifyRecordError("too-large")
    os.makedirs(store_dir.parent, mode=0o700, exist_ok=True)
    os.makedirs(store_dir, mode=0o700, exist_ok=True)
    _sweep_stale_tmp(store_dir)
    tmp = store_dir / f".{name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, store_dir / name)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return store_dir / name


def _sweep_stale_tmp(store_dir: Path) -> None:
    cutoff = time.time() - STALE_TMP_SEC
    try:
        entries = list(os.scandir(store_dir))
    except OSError:
        return
    for entry in entries:
        if not (entry.name.startswith(".") and entry.name.endswith(".tmp")):
            continue
        try:
            if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                os.unlink(entry.path)
        except OSError:
            pass
