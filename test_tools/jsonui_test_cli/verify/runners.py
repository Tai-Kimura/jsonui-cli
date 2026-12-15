"""Per-platform argv building, native runs and result reading (06 §6.3–§6.5, §7.1).

The shared part is here: `RawResult`, the failure-message and duration
rules of §7.1, and the `Runner` interface `verify run` drives one
(screen, platform) through, and the web platform (`web_argv`,
`read_vitest`, `WebRunner`). The Android and iOS bodies (`AndroidRunner`,
`IosRunner`, their `*_argv` builders and `read_*` readers) are filled in by
the platform work; until then they raise NotImplementedError naming the
section.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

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


#: What a native run writes into <run>/<platform>/<screen>/ (gradle-config.json stays).
RUN_OUTPUTS = ("vitest.json", "coverage", "jacoco.xml", "jacoco-unavailable.txt", "result.xcresult",
               "tests.json", "coverage.json", "stdout.log", "stderr.log")


def clear_common_outputs(out: Path) -> None:
    """Remove a previous attempt's outputs from the pair's folder (06 §4.3 step 6);
    called right before every native run, a retried one included."""
    for name in RUN_OUTPUTS:
        p = Path(out) / name
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                p.unlink()
            except FileNotFoundError:
                pass


# --- argv and readers (06 §6.3–§6.5, §7.1): the platform work ---


def web_argv(cfg, node: str, vitest_entry: Path, files: list[str], out: Path, coverage: bool) -> list[str]:
    """The vitest command of one screen (06 §6.3). files are relative to cfg.cwd."""
    argv = [node, str(vitest_entry), "run", *files,
            "--reporter=json", f"--outputFile={Path(out) / 'vitest.json'}"]
    if coverage:
        argv += ["--coverage.enabled=true", "--coverage.provider=v8", "--coverage.reporter=json",
                 f"--coverage.reportsDirectory={Path(out) / 'coverage'}", "--coverage.reportOnFailure=true"]
        argv += [f"--coverage.include={glob}" for glob in cfg.raw.get("coverageInclude", [])]
        argv += ["--coverage.thresholds.lines=0", "--coverage.thresholds.statements=0",
                 "--coverage.thresholds.branches=0", "--coverage.thresholds.functions=0",
                 "--coverage.thresholds.autoUpdate=false"]
    return argv + list(cfg.raw.get("vitestArgs", []))


#: The init script 06 §6.4 writes once per `verify run` (the text exactly as the chapter has it).
ANDROID_INIT_SCRIPT = """// Written by `jsonui-test verify run` into its per-run directory. Not part of the project.
import groovy.json.JsonSlurper

def cfgPath = System.getenv("JSONUI_VERIFY_GRADLE_CONFIG")
if (cfgPath != null) {
    def cfg = new JsonSlurper().parse(new File(cfgPath))
    gradle.projectsEvaluated {
        def p = gradle.rootProject.findProject(cfg.projectPath)
        if (p == null) {
            throw new GradleException("jsonui-test verify: no project " + cfg.projectPath)
        }
        if (!p.pluginManager.hasPlugin("jacoco")) {
            new File(cfg.unavailable).text = "the jacoco plugin is not applied to " + cfg.projectPath
            p.tasks.register("jsonuiVerifyJacocoReport")
            return
        }
        p.tasks.register("jsonuiVerifyJacocoReport", JacocoReport) { t ->
            t.executionData.setFrom(p.files(cfg.exec))
            t.classDirectories.setFrom(p.files(cfg.classDirs))
            t.sourceDirectories.setFrom(p.files(cfg.sourceDirs))
            t.reports.xml.required.set(true)
            t.reports.xml.outputLocation.set(new File(cfg.xml))
            t.reports.html.required.set(false)
            t.reports.csv.required.set(false)
            t.onlyIf { new File(cfg.exec).exists() }
            t.mustRunAfter(p.tasks.named(cfg.taskName))
            t.doFirst { println("jsonui-test verify: jacoco class directories: " + t.classDirectories.files.join(", ")) }
        }
    }
}
"""
#: Gradle's stderr when the project's Gradle and AGP do not work together for unit-test coverage (06 §6.4).
GRADLE_AGP_HINT = (" — the project's Gradle and Android Gradle Plugin versions do not work together for unit-test"
                   " coverage (seen with Gradle 8.14 and AGP 8.13); use the Gradle version that AGP pairs with")


def gradle_agp_mismatch(stderr: str) -> bool:
    """A line of Gradle's stderr that says AGP's coverage output was read too early (06 §6.4)."""
    return any("jacocoCoverageOutputFile" in line and "is not supported" in line for line in stderr.splitlines())


def android_report_task(project_path: str) -> str:
    return ":jsonuiVerifyJacocoReport" if project_path == ":" else project_path + ":jsonuiVerifyJacocoReport"


def android_argv(cfg, classes: list[str], run_dir: Path, coverage: bool, rerun: bool = True) -> list[str]:
    """./gradlew <gradleArgs> --continue --no-build-cache [--init-script …] <task> [--rerun] --tests … [report] (06 §6.4)."""
    from .config import android_task
    raw = cfg.raw
    task = android_task(raw["task"])
    argv = ["./gradlew", *list(raw.get("gradleArgs") or []), "--continue", "--no-build-cache"]
    if coverage:
        argv += ["--init-script", str(Path(run_dir) / "android" / "verify.init.gradle")]
    argv.append(raw["task"])
    if rerun:
        argv.append("--rerun")
    for c in classes:
        argv += ["--tests", c]
    if coverage:
        argv.append(android_report_task(task.project_path))
    return argv


def ios_argv(cfg, udid: str, classes: list[str], derived_data: Path, out: Path, coverage: bool,
             cloned_packages: Path | None = None) -> list[str]:
    """xcodebuild test … (06 §6.5). cloned_packages: where the Swift packages are kept between runs (P1)."""
    raw = cfg.raw
    argv = ["xcodebuild", "test"]
    if raw.get("project"):
        argv += ["-project", raw["project"]]
    elif raw.get("workspace"):
        argv += ["-workspace", raw["workspace"]]
    argv += ["-scheme", raw["scheme"], "-destination", f"platform=iOS Simulator,id={udid}",
             "-derivedDataPath", str(derived_data)]
    if cloned_packages is not None:
        argv += ["-clonedSourcePackagesDirPath", str(cloned_packages)]
    argv += ["-resultBundlePath", str(Path(out) / "result.xcresult"),
             "-parallel-testing-enabled", "NO"]
    if coverage:
        argv += ["-enableCodeCoverage", "YES"]
    argv += ["-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", "60",
             "-maximum-test-execution-time-allowance", "120"]
    argv += [f"-only-testing:{c}" for c in classes]
    argv += list(raw.get("xcodebuildArgs") or [])
    return argv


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


def vitest_load_errors(path: Path) -> list[tuple[str, str]]:
    """(real path, first line of the message) of each file vitest failed to load (06 §7.1 web step 5)."""
    doc = _vitest_doc(path)
    if doc is None:
        return []
    out = []
    for tr in doc["testResults"]:
        if isinstance(tr, dict) and tr.get("status") == "failed" and not tr.get("assertionResults") \
                and isinstance(tr.get("name"), str):
            message = tr.get("message") if isinstance(tr.get("message"), str) else ""
            out.append((os.path.realpath(tr["name"]), message.strip().split("\n", 1)[0]))
    return out


def vitest_files(path: Path) -> list[str] | None:
    """The real paths of the files vitest reported (None without a readable report)."""
    doc = _vitest_doc(path)
    if doc is None:
        return None
    return [os.path.realpath(tr["name"]) for tr in doc["testResults"]
            if isinstance(tr, dict) and isinstance(tr.get("name"), str)]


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


_XCODE_LOG_CASE = re.compile(r"^Test Case '-\[(?P<module>[\w.]+?)\.(?P<cls>\w+) (?P<test>\w+)\]' "
                             r"(?P<verdict>passed|failed|skipped) \((?P<sec>[0-9.]+) seconds\)")
_DURATION = re.compile(r"^([0-9.]+)s$")


def xcresult_results(data) -> list[RawResult]:
    """The Test Case nodes of `xcresulttool get test-results tests` (06 §7.1 iOS 2-3)."""
    rows: list[RawResult] = []

    def first_failure(node):
        for c in node.get("children") or []:
            if c.get("nodeType") == "Failure Message":
                return c.get("name") or ""
            got = first_failure(c)
            if got is not None:
                return got
        return None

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
            if result in ("Passed", "Expected Failure"):
                status, failure = "passed", None
            elif result == "Failed":
                status, failure = "failed", failure_message(first_failure(node) or "")
            elif result == "Skipped":
                status, failure = "skipped", None
            else:
                status, failure = "failed", failure_message(f"unrecognised result: {result}")
            rows.append(RawResult(None, suite or "", name, reported, status, ms, failure))
            return
        for c in node.get("children") or []:
            walk(c, suite)

    for n in (data or {}).get("testNodes") or []:
        walk(n, None)
    return rows


def read_xcresult(bundle: Path, log_path: Path, out: Path, notes: list[str] | None = None) -> list[RawResult] | None:
    """The result bundle through xcresulttool, else the xcodebuild log (06 §7.1 iOS); None = no result."""
    code, stdout, _err = _capture(["xcrun", "xcresulttool", "get", "test-results", "tests", "--path", str(bundle),
                                   "--compact"])
    if code == 0:
        try:
            (Path(out) / "tests.json").write_text(stdout, encoding="utf-8")
        except OSError:
            pass
        try:
            rows = xcresult_results(json.loads(stdout))
        except ValueError:
            rows = []
        if rows:
            return rows
    rows = []
    for line in _read_text(log_path).splitlines():
        m = _XCODE_LOG_CASE.match(line)
        if m:
            v = m.group("verdict")
            rows.append(RawResult(None, m.group("cls"), m.group("test"), m.group("test"), v,
                                  duration_ms(float(m.group("sec")), 1000), "" if v == "failed" else None))
    if rows and notes is not None:
        notes.append("results were read from the xcodebuild log")
    return rows or None


# --- what verify run hands a platform, and what it gets back ---


class PairCannotStart(Exception):
    """This (screen, platform) cannot start, e.g. its process could not be started. args[0] is the reason."""


class PlatformCannotStart(Exception):
    """The whole platform cannot start (no simulator, lock busy, no disk...). args[0] is the reason."""


@dataclass
class PairJob:
    """One (screen, platform) as the platform work sees it."""
    app_dir: Path
    repo_root: str
    base: Path                        # the record base (<base>)
    run_dir: Path                     # <base>/_tmp/run-…
    out: Path                         # <run>/<platform>/<screen>
    screen: str
    platform: str
    cfg: object                       # config.PlatformConfig
    package: str | None
    report: object                    # GenerationReport of the check; None without branchContracts
    expected: list                    # list[ExpectedTest], control copies included
    units: list                       # list[ExpectedUnit]
    coverage: bool                    # coverage requested (no --no-coverage)
    timeout_sec: int
    viewmodel_candidates: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # the pair's notes, in order


@dataclass
class Execution:
    """What one native run produced."""
    command: list[str]                # the argv recorded as run.command
    exit: int                         # 124 on time-out, 128 + N on signal N
    at: str                           # UTC start, YYYY-MM-DDTHH:MM:SSZ
    duration_ms: int                  # from `at` until every native command of the record ended
    timed_out: bool
    results: list[RawResult] | None   # None: the runner left no result at all
    #: Cases that could not be handed to the runner, with the reason (06 §6.3 4, §6.4 2, §6.5 3).
    unit_reasons: dict = field(default_factory=dict)
    #: Why coverage could not be taken at all (a tool is missing, 06 §6.3 step 3).
    coverage_unavailable: str | None = None
    #: Why the coverage of this run cannot be trusted (other test files ran, 06 §6.3).
    coverage_reason: str | None = None
    #: Anything the platform keeps for its coverage and arm readers.
    state: object = None


# --- 06 §14.4: the error lines of a native command that left no result (Android, iOS) ---

_IOS_ERROR = re.compile(r"^(?:error:|\S.*?:\d+:\d+: error:)")
NATIVE_TOOL = {"ios": "xcodebuild", "android": "gradlew"}
LINE_MAX = 200
BLOCK_LINE_MAX = 300
BLOCK_ERRORS = 20
BLOCK_TAIL = 40


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def read_logs(out: Path) -> tuple[str, str]:
    """stdout.log and stderr.log of a pair's output directory (06 §6.1); a file that cannot be read is empty."""
    texts = []
    for name in ("stdout.log", "stderr.log"):
        try:
            texts.append((Path(out) / name).read_bytes().decode("utf-8", errors="replace"))
        except OSError:
            texts.append("")
    return texts[0], texts[1]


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


def native_block(platform: str, screen: str, exit_code: int, stdout_text: str, stderr_text: str) -> list[str]:
    """06 §14.4: the standard-error block — the error lines without repeats (at most 20), else the last 40 lines;
    nothing for an empty output."""
    if not (stdout_text.strip() or stderr_text.strip()):
        return []
    errors = list(dict.fromkeys(native_error_lines(platform, stdout_text, stderr_text)))[:BLOCK_ERRORS]
    body = errors or (stdout_text.splitlines() + stderr_text.splitlines())[-BLOCK_TAIL:]
    head = f"verify run: [{platform}] {screen}: {NATIVE_TOOL.get(platform, platform)} exit {exit_code}:"
    return [head] + ["  " + _cut(ln, BLOCK_LINE_MAX) for ln in body]


class Runner:
    """One platform's part of `verify run`. Every method is the platform work."""
    platform = ""
    language = ""

    @contextmanager
    def session(self, base: Path, cfg, run_dir: Path, lock_wait: int) -> Iterator[None]:
        """Held around all screens of the platform, after the tree lock (iOS: §15). Raise
        PlatformCannotStart to make every screen of the platform cannot_start."""
        yield

    def prepare(self, job: PairJob) -> str | None:
        """The pair's preconditions (tools, entry points). A reason makes it cannot_start."""
        raise NotImplementedError(f"{self.platform}: L1 §6")

    def clear_outputs(self, job: PairJob) -> None:
        """Remove the platform's own stale outputs before each native run (06 §4.3 step 6)."""
        raise NotImplementedError(f"{self.platform}: L1 §4.3")

    def execute(self, job: PairJob) -> Execution:
        raise NotImplementedError(f"{self.platform}: L1 §6")

    def read_coverage(self, job: PairJob, execution: Execution, ctx) -> object:
        """coverage.CoverageResult (06 §8); the ViewModel check is applied by the caller."""
        raise NotImplementedError(f"{self.platform}: L1 §8")

    def arms(self, job: PairJob, coverage, file_coverage, path: str, source: str, extents: list) -> list:
        """unexecuted.Arm of one file (06 §12.2–§12.4)."""
        raise NotImplementedError(f"{self.platform}: L1 §12")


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


@dataclass
class _WebPlan:
    node: str
    entry: Path
    files: list[str]                    # relative to cwd, the branch test first
    real_files: set[str]
    coverage_unavailable: str | None
    unit_reasons: dict


class WebRunner(Runner):
    """vitest (06 §6.3, §7.1 web, §8.1, §12.2)."""
    platform, language = "web", "ts"

    def __init__(self) -> None:
        self._plans: dict[str, _WebPlan] = {}

    def prepare(self, job):
        cwd = Path(job.cfg.cwd)
        node = which("node")
        if not node:
            return "node is not on PATH"
        vitest_pkg = _find_package(cwd, "vitest")
        if vitest_pkg is None:
            return f"vitest is not installed under {cwd} — run npm ci"
        vitest = _package_json(vitest_pkg)
        bin_ = vitest.get("bin")
        rel = bin_ if isinstance(bin_, str) else (bin_ or {}).get("vitest") if isinstance(bin_, dict) else None
        if not isinstance(rel, str) or not rel:
            return f"vitest is not installed under {cwd} — run npm ci"
        entry = (vitest_pkg.parent / rel).resolve()
        version = vitest.get("version")
        coverage_unavailable = None
        cov_pkg = _find_package(cwd, "@vitest/coverage-v8")
        if cov_pkg is None:
            coverage_unavailable = f"@vitest/coverage-v8 {version} is not installed under {cwd}"
        else:
            cov_version = _package_json(cov_pkg).get("version")
            if cov_version != version:
                coverage_unavailable = f"@vitest/coverage-v8 is {cov_version} but vitest is {version}"
        files: list[str] = []
        unit_reasons: dict = {}
        report = job.report
        if report is not None and report.test_file is not None and any(not t.control for t in job.expected):
            files.append(Path(os.path.relpath(report.test_file, cwd)).as_posix())
        unit_files: list[str] = []
        for u in job.units:
            if not u.implemented:
                continue
            for site, _container in u.sites:
                rel_site = Path(os.path.relpath(site, cwd)).as_posix()
                if rel_site.startswith("../") or rel_site == "..":
                    unit_reasons[(u.target, u.case)] = "the test file is outside the vitest root"
                    continue
                unit_files.append(rel_site)
        files += sorted(set(unit_files) - set(files))
        self._plans[str(job.out)] = _WebPlan(
            node, entry, files, {os.path.realpath(cwd / f) for f in files}, coverage_unavailable, unit_reasons)
        return None

    def clear_outputs(self, job):
        return None

    def execute(self, job):
        from . import proc
        plan = self._plans[str(job.out)]
        at = proc.utc_now()
        started = time.monotonic()
        if not plan.files:
            # A file filter of nothing would run every test file of the project.
            job.notes.append("no test file could be handed to vitest")
            return Execution(command=[plan.node, str(plan.entry), "run"], exit=0, at=at, duration_ms=0,
                             timed_out=False, results=None, unit_reasons=dict(plan.unit_reasons),
                             coverage_unavailable=plan.coverage_unavailable)
        coverage = job.coverage and plan.coverage_unavailable is None
        argv = web_argv(job.cfg, plan.node, plan.entry, plan.files, job.out, coverage)
        try:
            native = proc.run_native(argv, cwd=Path(job.cfg.cwd), env=proc.child_env(),
                                     timeout_sec=job.timeout_sec, stdout_path=Path(job.out) / "stdout.log",
                                     stderr_path=Path(job.out) / "stderr.log")
        except OSError as e:
            raise PairCannotStart(f"cannot start {argv[0]}: {e.strerror or e}") from None
        report_path = Path(job.out) / "vitest.json"
        results = read_vitest(report_path)
        coverage_reason = None
        if results is not None:
            ran = vitest_files(report_path) or []
            others = [f for f in ran if f not in plan.real_files]
            if others:
                for f in others:
                    job.notes.append(f"the file filter also matched {os.path.relpath(f, job.cfg.cwd)}")
                coverage_reason = "other test files ran in the same process"
                results = [r for r in results if r.file in plan.real_files]
            for f, line in vitest_load_errors(report_path):
                job.notes.append(f"{os.path.relpath(f, job.cfg.cwd)}: {line}")
        return Execution(command=argv, exit=native.exit, at=at,
                         duration_ms=int((time.monotonic() - started) * 1000), timed_out=native.timed_out,
                         results=results, unit_reasons=dict(plan.unit_reasons),
                         coverage_unavailable=plan.coverage_unavailable if job.coverage else None,
                         coverage_reason=coverage_reason)

    def read_coverage(self, job, execution, ctx):
        from .coverage import read_web
        return read_web(Path(job.out), ctx)

    def arms(self, job, coverage, file_coverage, path, source, extents):
        from .unexecuted import web_arms
        return web_arms(path, source, file_coverage.raw)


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


def android_classes(job) -> tuple[list[str], dict]:
    """The --tests values of a pair (06 §6.4 step 2) and the unit cases that cannot be handed over, with why."""
    classes: list[str] = []
    reasons: dict = {}
    if job.expected:
        classes.append(job.expected[0].container)
    for u in job.units:
        if not u.implemented:
            continue
        for file, container in u.sites:
            if container is None:
                reasons[(u.target, u.case)] = "the test is not inside a class"
                continue
            pkg = kotlin_package(file)
            prefix = f"{pkg}." if pkg else ""
            value = f"{prefix}*${container}" if _kotlin_nested(file, container) else f"{prefix}{container}"
            if value not in classes:
                classes.append(value)
    return classes, reasons


class AndroidRunner(Runner):
    platform, language = "android", "kotlin"

    @staticmethod
    def _paths(job):
        from .config import android_task
        raw, cwd = job.cfg.raw, Path(job.cfg.cwd)
        task = android_task(raw["task"])
        jacoco = raw.get("jacoco") or {}
        return task, cwd / raw["resultsDir"], cwd / jacoco["exec"], [str(cwd / d) for d in jacoco.get("classDirs") or []]

    def prepare(self, job):
        gradlew = Path(job.cfg.cwd) / "gradlew"
        if not (gradlew.is_file() and os.access(gradlew, os.X_OK)):
            return f"gradlew not found in {job.cfg.cwd}"
        return None

    def clear_outputs(self, job):
        """06 §6.4 step 3: the classes' stale TEST-*.xml and, with coverage, the exec file. Build outputs only."""
        import glob
        clear_common_outputs(job.out)
        _task, results, exec_path, _dirs = self._paths(job)
        classes, _ = android_classes(job)
        for c in classes:
            for f in glob.glob(str(results / f"TEST-{glob.escape(c).replace('[*]', '*')}.xml")):
                Path(f).unlink(missing_ok=True)
        if job.coverage:
            exec_path.unlink(missing_ok=True)

    def execute(self, job):
        """A command of the pair that cannot be started makes that pair cannot_start (06 §6.2), not the platform."""
        try:
            return self._execute(job)
        except PlatformCannotStart as e:
            raise PairCannotStart(e.args[0]) from None

    def _execute(self, job):
        import json
        import time
        from . import proc
        task, results, exec_path, class_dirs = self._paths(job)
        classes, reasons = android_classes(job)
        out = Path(job.out)
        out.mkdir(parents=True, exist_ok=True)
        extra = {}
        if job.coverage:
            init = Path(job.run_dir) / "android" / "verify.init.gradle"
            if not init.exists():   # once per verify run
                init.parent.mkdir(parents=True, exist_ok=True)
                init.write_text(ANDROID_INIT_SCRIPT, encoding="utf-8")
            cfg_path = out / "gradle-config.json"
            cfg_path.write_text(json.dumps({
                "projectPath": task.project_path, "taskName": task.task_name, "exec": str(exec_path),
                "classDirs": class_dirs, "sourceDirs": [str(r) for r in job.cfg.source_roots],
                "xml": str(out / "jacoco.xml"), "unavailable": str(out / "jacoco-unavailable.txt")}, indent=2),
                encoding="utf-8")
            extra["JSONUI_VERIFY_GRADLE_CONFIG"] = str(cfg_path)
        env = proc.child_env(extra)
        at = proc.utc_now()
        started = time.time()
        argv = android_argv(job.cfg, classes, job.run_dir, job.coverage)
        res = _run_native(argv, cwd=Path(job.cfg.cwd), env=env, timeout_sec=job.timeout_sec,
                          stdout_path=out / "stdout.log", stderr_path=out / "stderr.log")
        total_ms = res.duration_ms
        stderr = _read_text(out / "stderr.log")
        if not res.timed_out and "Unknown command-line option '--rerun'" in stderr:
            # an older Gradle: once more without --rerun (step 3 removed the outputs, so the task is not up to date)
            argv = android_argv(job.cfg, classes, job.run_dir, job.coverage, rerun=False)
            res = _run_native(argv, cwd=Path(job.cfg.cwd), env=env, timeout_sec=job.timeout_sec,
                              stdout_path=out / "stdout.log", stderr_path=out / "stderr.log")
            total_ms += res.duration_ms
            stderr = _read_text(out / "stderr.log")
        if gradle_agp_mismatch(stderr):
            job.notes.append("the test command stopped before any test ran" + GRADLE_AGP_HINT)
        offline = next((line.strip() for line in stderr.splitlines()
                        if "No cached version of" in line and "available for offline mode" in line), None)
        if offline:
            job.notes.append(offline.lstrip("> ").strip())
        read = read_gradle_xml(results, classes, started, notes=job.notes)
        rows = [r for v in read.values() if v for r in v]
        return Execution(command=list(argv), exit=res.exit, at=at, duration_ms=total_ms, timed_out=res.timed_out,
                         results=rows or None, unit_reasons=reasons,
                         state={"exec": exec_path, "xml": out / "jacoco.xml"})

    def read_coverage(self, job, execution, ctx):
        from . import coverage
        result = coverage.read_android(job.out, ctx, exec_path=(execution.state or {}).get("exec"))
        job.notes.extend(getattr(result, "notes", []))   # "jacoco: <n> source file(s) could not be resolved"
        return result

    def arms(self, job, coverage, file_coverage, path, source, extents):
        from . import unexecuted
        return unexecuted.android_arms(path, source, file_coverage.raw, extents)


def _read_text(path: Path) -> str:
    try:
        return Path(path).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


IOS_MIN_FREE = 5 * 1024 ** 3
UDID_ENV = "JSONUI_TEST_VERIFY_IOS_UDID"


def _capture(argv: list[str], **kw) -> tuple[int, str, str]:
    """proc.capture, with a command that cannot be started made the platform's cannot_start (06 §6.5)."""
    from . import proc
    try:
        return proc.capture(argv, **kw)
    except OSError as e:
        raise PlatformCannotStart(f"cannot start {argv[0]}: {e.strerror or e}") from None


def _run_native(argv: list[str], **kw):
    """proc.run_native, with a command that cannot be started made the platform's cannot_start."""
    from . import proc
    try:
        return proc.run_native(argv, **kw)
    except OSError as e:
        raise PlatformCannotStart(f"cannot start {argv[0]}: {e.strerror or e}") from None


def _shutdown_uninterrupted(udid: str) -> None:
    """simctl shutdown with SIGINT, SIGTERM and SIGHUP held (pending, not ignored) while it runs, so neither a second
    Ctrl-C nor a closed terminal leaves the simulator booted, and a signal that came meanwhile still stops the run
    once they are released (06 §16.1); a failed shutdown is ignored (§15.3)."""
    from . import proc
    held = proc.hold_interrupts()
    try:
        _capture(["xcrun", "simctl", "shutdown", udid])
    except Exception:  # noqa: BLE001 — a shutdown that cannot run or fails is ignored; signals are held
        pass
    finally:
        proc.release_interrupts(held)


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


def ios_classes(job) -> tuple[list[str], dict]:
    """The -only-testing values of a pair (06 §6.5 step 3) and the unit cases that cannot be handed over."""
    target = job.cfg.raw.get("testTarget")
    classes: list[str] = []
    reasons: dict = {}
    if job.expected:
        classes.append(f"{target}/{job.expected[0].container}")
    for u in job.units:
        if not u.implemented:
            continue
        for _file, container in u.sites:
            if container is None:
                reasons[(u.target, u.case)] = "the test is not inside an XCTestCase class"
                continue
            value = f"{target}/{container}"
            if value not in classes:
                classes.append(value)
    return classes, reasons


def ios_packages_dir(job) -> Path:
    """test.verify.ios.clonedPackagesDir (absolute, or from ~; the config check refuses anything else), else
    <base>/<store key>/_ios-packages: kept next to the records, removable, never removed by verify run (06 §3.1, §6.5)."""
    value = job.cfg.raw.get("clonedPackagesDir")
    if value:
        return Path(os.path.expanduser(value))
    from . import record
    return Path(record.locate_store(job.app_dir).dir) / "_ios-packages"


# --- 06 §6.8: the kept DerivedData ---

KEPT_XCODE = ".jsonui-xcode"
KEPT_CLEARED = (("Build", "ProfileData"), ("Logs", "Test"))   # each screen; everything else is kept
_HEX16 = re.compile(r"[0-9a-f]{16}")


def kept_derived_dir(app_dir) -> Path:
    """<base>/<store key>/_ios-derived/<tree id>/ (06 §6.8)."""
    from . import proc, record
    return Path(record.locate_store(app_dir).dir) / "_ios-derived" / proc.tree_id(app_dir)


def is_kept_derived_dir(path: Path) -> bool:
    """The only shape the kept DerivedData's removal accepts: <16 hex>/_ios-derived/<16 hex>, so a wrong path can
    never be handed to rmtree (verify clean and the fresh start below both check it)."""
    p = Path(path)
    return bool(_HEX16.fullmatch(p.name)) and p.parent.name == "_ios-derived" \
        and bool(_HEX16.fullmatch(p.parent.parent.name)) and not p.is_symlink()


def remove_kept_derived(path: Path) -> None:
    if not is_kept_derived_dir(path):
        raise ValueError(f"not a kept DerivedData folder: {path}")
    shutil.rmtree(path)


class IosRunner(Runner):
    platform, language = "ios", "swift"

    def __init__(self) -> None:
        self.udid: str | None = None
        self.derived_data: Path | None = None
        self.xcode: str | None = None      # `xcodebuild -version` of this run, None when it failed
        self.freshened = False             # 06 §6.8 rule 2: once per verify run

    def _kept(self, job) -> Path:
        """06 §6.8: the kept DerivedData of this app, made (0o700) and checked against the Xcode once per run.
        Used only inside the iOS tree lock, which run.py holds around the session."""
        if self.derived_data is not None:
            return self.derived_data
        from . import proc, record
        d = kept_derived_dir(job.app_dir)
        proc.make_dirs(Path(record.locate_store(job.app_dir).dir), d.parent, d)
        code, out, _err = _capture(["xcodebuild", "-version"])
        self.xcode = out.strip() if code == 0 else None
        if self.xcode is not None:
            try:
                built = (d / KEPT_XCODE).read_text(encoding="utf-8")
            except OSError:
                built = None
            if built != self.xcode:
                others = any(p.name != KEPT_XCODE for p in d.iterdir())
                self._fresh(d)
                if others:
                    print("verify run: [ios] the kept DerivedData was built by another Xcode — starting it fresh",
                          file=sys.stderr)
        self.derived_data = d
        return d

    def _fresh(self, d: Path) -> None:
        """Remove the kept DerivedData and make it again, with this Xcode written in it (06 §6.8)."""
        from . import proc
        if d.exists():
            remove_kept_derived(d)
        proc.make_dirs(d)
        if self.xcode is not None:
            mark = d / KEPT_XCODE
            fd = os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.xcode)

    @contextmanager
    def session(self, base, cfg, run_dir, lock_wait):
        """06 §15: one simulator, its lock after the tree lock, booted for the run and shut down only if it was not."""
        from . import proc
        # 06 §6.5 step 1, before any xcrun is started
        if which("xcodebuild") is None or which("xcrun") is None:
            raise PlatformCannotStart("xcodebuild is not on PATH")
        try:
            free = shutil.disk_usage(base).free
        except OSError:
            free = IOS_MIN_FREE
        if free < IOS_MIN_FREE:
            raise PlatformCannotStart(f"less than 5 GiB free at {base} (the iOS build goes there)")
        code, out, err = _capture(["xcrun", "simctl", "list", "devices", "-j"])
        try:
            listed = json.loads(out) if code == 0 else {}
        except ValueError:
            listed = {}
        udid, was_booted = pick_simulator(cfg.raw.get("destination") or {}, listed)
        with proc.lock(base, f"sim-{udid}.lock", lock_wait):
            # the try opens before booting: a boot that fails or is interrupted is still shut down (06 §15.3)
            try:
                code, _out, err = _capture(["xcrun", "simctl", "bootstatus", udid, "-b"], timeout_sec=300)
                if code != 0:
                    raise PlatformCannotStart(f"the simulator {udid} did not boot: {(err.strip().splitlines() or [''])[0]}")
                # the kept DerivedData is found from the first pair (06 §6.8); the Xcode is checked then
                self.udid, self.derived_data, self.xcode, self.freshened = udid, None, None, False
                yield
            finally:
                self.udid, self.derived_data = None, None
                if not was_booted:
                    _shutdown_uninterrupted(udid)

    def prepare(self, job):
        if which("xcodebuild") is None or which("xcrun") is None:
            return "xcodebuild is not on PATH"
        return None

    def clear_outputs(self, job):
        """06 §6.5 step 4, §6.8: the kept DerivedData's Build/ProfileData (the previous screen's or run's coverage)
        and Logs/Test; the build products stay."""
        clear_common_outputs(job.out)
        d = self._kept(job)
        for parts in KEPT_CLEARED:
            shutil.rmtree(d.joinpath(*parts), ignore_errors=True)

    def execute(self, job):
        """A command of the pair that cannot be started makes that pair cannot_start (06 §6.2), not the platform."""
        try:
            return self._execute(job)
        except PlatformCannotStart as e:
            raise PairCannotStart(e.args[0]) from None

    def _execute(self, job):
        from . import proc
        out = Path(job.out)
        out.mkdir(parents=True, exist_ok=True)
        classes, reasons = ios_classes(job)
        packages = ios_packages_dir(job)
        if not packages.is_dir() or not any(packages.iterdir()):
            # the first run: xcodebuild fetches the packages once (06 §6.5, the P1 trial)
            print(f"verify run: [ios] Swift packages are not in {packages} yet — xcodebuild will fetch them once",
                  file=sys.stderr)
        packages.mkdir(parents=True, exist_ok=True)
        derived = self._kept(job)
        argv = ios_argv(job.cfg, self.udid, classes, derived, out, job.coverage, cloned_packages=packages)
        at = proc.utc_now()
        total_ms = 0
        while True:
            res = _run_native(argv, cwd=Path(job.cfg.cwd), env=proc.child_env(), timeout_sec=job.timeout_sec,
                              stdout_path=out / "stdout.log", stderr_path=out / "stderr.log")
            t0 = time.monotonic()
            rows = read_xcresult(out / "result.xcresult", out / "stdout.log", out, notes=job.notes)
            # run.durationMs runs until every native command of the record ended: xcresulttool here, llvm-cov in
            # read_coverage (06 §14.2)
            total_ms += res.duration_ms + int((time.monotonic() - t0) * 1000)
            if rows or self.freshened:
                break
            # 06 §6.8 rule 2: no result — perhaps a broken intermediate; once per run, from a fresh build
            self.freshened = True
            print(f"verify run: [ios] {job.screen}: no result from the kept DerivedData — retrying once from a "
                  f"fresh build", file=sys.stderr)
            self._fresh(derived)
            clear_common_outputs(out)
        return Execution(command=list(argv), exit=res.exit, at=at, duration_ms=total_ms, timed_out=res.timed_out,
                         results=rows, unit_reasons=reasons, state={"derivedData": derived})

    def read_coverage(self, job, execution, ctx):
        from . import coverage
        t0 = time.monotonic()
        try:
            return coverage.read_ios((execution.state or {}).get("derivedData") or self.derived_data, job.out, ctx)
        finally:
            execution.duration_ms += int((time.monotonic() - t0) * 1000)   # the llvm-cov export (06 §14.2)

    def arms(self, job, coverage, file_coverage, path, source, extents):
        from . import unexecuted
        return unexecuted.ios_arms(path, source, file_coverage.raw)


#: The runner of each platform; tests replace entries.
RUNNERS: dict[str, Runner] = {"web": WebRunner(), "android": AndroidRunner(), "ios": IosRunner()}
