"""What verify mutate shares with verify run of the native tools: reading their results (vitest's JSON, Gradle's
TEST-*.xml, the xcresult's tests), the failure-message and duration rules of 06 §7.1, the first error line of a
native command (06 §14.4), the build-failed text, picking a simulator, and the lookups they need.

07 §12.2: this is a verdict module — engine_web / engine_android / engine_ios and plan.py import these from here,
and none of them imports runners.py, so verify run's own code (the argv builders, the Runner classes, the kept
DerivedData, the standard-error block) can change without changing verdict_version. Moved from runners.py without
a line changed; runners.py imports every name back.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

#: Looked up through this name so tests can replace it (06 §6.2).
which = shutil.which


FAILURE_LIMIT = 2000


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


@dataclass
class RawResult:
    file: str | None        # web: the test file's real path; None elsewhere
    container: str          # web: the outermost describe ("" without one) / android: classname / ios: the Test Suite name
    name: str               # the name matched against: web the it title, android the name without a trailing "[n]", ios without "()"
    reported: str           # the record's name: web fullName, android the name attribute, ios the Test Case name
    status: str             # "passed" | "failed" | "skipped"
    duration_ms: int | None
    failure: str | None     # only when status is failed
    #: web: every ancestor describe title, then the it title (07 §1.1, L2); () elsewhere. `verify mutate` matches
    #: tests by it; nothing of it is written into the run record.
    titles: tuple[str, ...] = ()
    #: ios: every Failure Message of the Test Case, in the result's order (`failure` is the first of them); () elsewhere.
    #: `verify mutate` looks for its timeout among them (07 §9.2); nothing of it is written into the run record.
    messages: tuple[str, ...] = ()


def failure_message(text) -> str:
    """The runner's first message: ANSI colours removed, stripped, cut to 2000 code points."""
    if not isinstance(text, str):
        return ""
    return _ANSI.sub("", text).strip()[:FAILURE_LIMIT]


def duration_ms(value, scale: float = 1.0) -> int | None:
    """int(x + 0.5) of value * scale in milliseconds; None when absent or negative."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    x = value * scale
    if x < 0:
        return None
    return int(x + 0.5)


_KOTLIN_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.MULTILINE)


def kotlin_package(path) -> str | None:
    """The package a Kotlin file declares (comments blanked first, 06 §6.4)."""
    from ..unit_contracts import _without_comments
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    m = _KOTLIN_PACKAGE.search(_without_comments(text, nested_blocks=True))
    return m.group(1) if m else None


_VITEST_STATUS = {"passed": "passed", "failed": "failed", "skipped": "skipped", "pending": "skipped",
                  "todo": "skipped"}


def _vitest_doc(path: Path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("testResults"), list):
        return None
    return doc


def read_vitest(path: Path) -> list[RawResult] | None:
    """The results of vitest's JSON reporter (06 §7.1, web). None = no result."""
    doc = _vitest_doc(path)
    if doc is None:
        return None
    out: list[RawResult] = []
    for tr in doc["testResults"]:
        if not isinstance(tr, dict) or not isinstance(tr.get("name"), str):
            continue
        file = os.path.realpath(tr["name"])
        for a in tr.get("assertionResults") or []:
            if not isinstance(a, dict) or not isinstance(a.get("title"), str):
                continue
            ancestors = [t for t in (a.get("ancestorTitles") or []) if isinstance(t, str)]
            reported = a.get("fullName") if isinstance(a.get("fullName"), str) else " ".join(
                [*ancestors, a["title"]])
            raw_status = a.get("status")
            status = _VITEST_STATUS.get(raw_status, "failed")
            failure = None
            if status == "failed":
                if raw_status not in _VITEST_STATUS:
                    failure = failure_message(f"unrecognised result: {raw_status}")
                else:
                    messages = a.get("failureMessages") or [""]
                    failure = failure_message(messages[0] if isinstance(messages[0], str) else "")
            out.append(RawResult(file, (ancestors or [""])[0], a["title"], reported, status,
                                 duration_ms(a.get("duration")), failure, (*ancestors, a["title"])))
    return out


_ROBOLECTRIC_SDK = re.compile(r"\[\d+\]$")


def read_gradle_xml(results_dir: Path, fqcns: list[str], started_at: float,
                    notes: list[str] | None = None) -> dict[str, list[RawResult] | None]:
    """{fqcn: results, or None = no result} from <resultsDir>/TEST-<fqcn>.xml, each written by this run
    (its mtime at or after started_at - 2 s). A fqcn may hold "*" (a nested class, 06 §6.4 step 2)."""
    import glob
    import xml.etree.ElementTree as ET
    out: dict[str, list[RawResult] | None] = {}
    for fq in fqcns:
        if "*" in fq:
            found = sorted(glob.glob(str(Path(results_dir) / f"TEST-{glob.escape(fq).replace('[*]', '*')}.xml")))
            path = Path(found[0]) if found else Path(results_dir) / f"TEST-{fq}.xml"
        else:
            path = Path(results_dir) / f"TEST-{fq}.xml"
        try:
            fresh = path.stat().st_mtime >= started_at - 2
        except OSError:
            fresh = False
        if not fresh:
            out[fq] = None
            continue
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError) as e:
            out[fq] = None
            if notes is not None:
                notes.append(f"{path.name}: {e}")
            continue
        rows: list[RawResult] = []
        for case in root.iter("testcase"):
            reported = case.get("name") or ""
            fail = next((c for c in case if c.tag in ("failure", "error")), None)
            if fail is not None:
                status = "failed"
                failure = failure_message(fail.get("message") if fail.get("message") is not None else (fail.text or ""))
            elif case.find("skipped") is not None:
                status, failure = "skipped", None
            else:
                status, failure = "passed", None
            t = case.get("time")
            try:
                ms = duration_ms(float(t), 1000) if t is not None else None
            except ValueError:
                ms = None
            rows.append(RawResult(None, case.get("classname") or "", _ROBOLECTRIC_SDK.sub("", reported), reported,
                                  status, ms, failure))
        out[fq] = rows
    return out


_DURATION = re.compile(r"^([0-9.]+)s$")


def xcresult_results(data) -> list[RawResult]:
    """The Test Case nodes of `xcresulttool get test-results tests` (06 §7.1 iOS 2-3)."""
    rows: list[RawResult] = []

    def failures(node, found):
        """Every Failure Message under node, depth first in the result's order."""
        for c in node.get("children") or []:
            if c.get("nodeType") == "Failure Message":
                found.append(c.get("name") or "")
            else:
                failures(c, found)
        return found

    def walk(node, suite):
        kind = node.get("nodeType")
        if kind == "Test Suite":
            suite = node.get("name") or ""
        if kind == "Test Case":
            reported = node.get("name") or ""
            name = reported[:-2] if reported.endswith("()") else reported
            if isinstance(node.get("durationInSeconds"), (int, float)):
                ms = duration_ms(node["durationInSeconds"], 1000)
            else:
                m = _DURATION.match(str(node.get("duration") or ""))
                ms = duration_ms(float(m.group(1)), 1000) if m else None
            result = node.get("result")
            messages: tuple[str, ...] = ()
            if result in ("Passed", "Expected Failure"):
                status, failure = "passed", None
            elif result == "Failed":
                messages = tuple(failure_message(m) for m in failures(node, []))
                status, failure = "failed", (messages[0] if messages else "")
            elif result == "Skipped":
                status, failure = "skipped", None
            else:
                status, failure = "failed", failure_message(f"unrecognised result: {result}")
            rows.append(RawResult(None, suite or "", name, reported, status, ms, failure, messages=messages))
            return
        for c in node.get("children") or []:
            walk(c, suite)

    for n in (data or {}).get("testNodes") or []:
        walk(n, None)
    return rows


class PlatformCannotStart(Exception):
    """The whole platform cannot start (no simulator, lock busy, no disk...). args[0] is the reason."""


_IOS_ERROR = re.compile(r"^(?:error:|\S.*?:\d+:\d+: error:)")


LINE_MAX = 200


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def native_error_lines(platform: str, stdout_text: str, stderr_text: str) -> list[str]:
    """06 §14.4: the error lines, stdout's then stderr's, in file order, each stripped."""
    out = []
    for text in (stdout_text, stderr_text):
        lines = text.splitlines()
        for i, ln in enumerate(lines):
            if platform == "ios":
                if _IOS_ERROR.match(ln):
                    out.append(ln.strip())
            elif platform == "android":
                if ln.startswith("e: ") or ln.startswith("FAILURE:"):
                    out.append(ln.strip())
                elif ln.strip() == "* What went wrong:":
                    nxt = next((x for x in lines[i + 1:] if x.strip()), None)
                    if nxt is not None:
                        out.append(nxt.strip())
    return out


def native_line(platform: str, stdout_text: str, stderr_text: str) -> str | None:
    """06 §14.4 <line>: the first error line, else the last non-empty line; None when the output is empty. Cut at
    200 code points with "…"."""
    errors = native_error_lines(platform, stdout_text, stderr_text)
    if errors:
        return _cut(errors[0], LINE_MAX)
    solid = [ln.strip() for ln in (stdout_text.splitlines() + stderr_text.splitlines()) if ln.strip()]
    return _cut(solid[-1], LINE_MAX) if solid else None


def native_line_of(platform: str, stdout_path: Path, stderr_path: Path) -> str | None:
    """native_line of two log files (a file that cannot be read is empty)."""
    texts = []
    for p in (stdout_path, stderr_path):
        try:
            texts.append(Path(p).read_bytes().decode("utf-8", errors="replace"))
        except OSError:
            texts.append("")
    return native_line(platform, texts[0], texts[1])


def build_failed_text(platform: str, exit_code: int, stdout_path: Path, stderr_path: Path) -> str:
    """07 §7.4.1 step 6 / §7.5.1 step 3: `the build of the copy failed (exit <n>): <line>` (06 §14.4's line; no
    `: <line>` for an empty output)."""
    line = native_line_of(platform, stdout_path, stderr_path)
    return f"the build of the copy failed (exit {exit_code})" + (f": {line}" if line else "")


def _find_package(start: Path, name: str) -> Path | None:
    """The first node_modules/<name>/package.json from start up to the root."""
    for folder in [start, *start.parents]:
        pkg = folder / "node_modules" / name / "package.json"
        if pkg.is_file():
            return pkg
    return None


def _package_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _kotlin_nested(path, container: str) -> bool:
    """Whether the class `container` of a Kotlin file is declared inside another class or object (06 §6.4 step 2)."""
    from ..unit_contracts import _without_comments
    from .source_scan import blocks as scan_blocks
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    bl = scan_blocks(_without_comments(text, nested_blocks=True), "kotlin")
    for b in bl:
        if b.kind == "type" and b.name == container:
            parent = b.parent
            while parent is not None:
                if bl[parent].kind == "type":
                    return True
                parent = bl[parent].parent
            return False
    return False


UDID_ENV = "JSONUI_TEST_VERIFY_IOS_UDID"


def _capture(argv: list[str], **kw) -> tuple[int, str, str]:
    """proc.capture, with a command that cannot be started made the platform's cannot_start (06 §6.5)."""
    from . import proc
    try:
        return proc.capture(argv, **kw)
    except OSError as e:
        raise PlatformCannotStart(f"cannot start {argv[0]}: {e.strerror or e}") from None


def pick_simulator(destination: dict, listed: dict) -> tuple[str, bool]:
    """(UDID, was_booted) of the one simulator to run on (06 §15.1); PlatformCannotStart when there is none."""
    devices = [d for group in (listed.get("devices") or {}).values() for d in group if isinstance(d, dict)]
    udid = os.environ.get(UDID_ENV) or (destination or {}).get("udid")
    if udid:
        found = [d for d in devices if d.get("udid") == udid and d.get("isAvailable")]
        if not found:
            raise PlatformCannotStart(f"no available simulator with UDID {udid}")
        return udid, found[0].get("state") == "Booted"
    name = (destination or {}).get("name")
    found = [d for d in devices if d.get("name") == name and d.get("isAvailable")]
    if not found:
        raise PlatformCannotStart(f"no available simulator named '{name}'")
    if len(found) > 1:
        raise PlatformCannotStart(f"{len(found)} simulators are named '{name}' — give the UDID "
                                  "(test.verify.ios.destination.udid or JSONUI_TEST_VERIFY_IOS_UDID)")
    return found[0]["udid"], found[0].get("state") == "Booted"
