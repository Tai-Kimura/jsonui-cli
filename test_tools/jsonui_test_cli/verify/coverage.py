"""Reading a platform's coverage output into per-file values (06 §8).

The three readers are the platform work; the types and the rules every
platform shares (which files are kept, the ViewModel check of §8.1 step 4)
are here.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import record


@dataclass
class FileCoverage:
    abs_path: Path
    path: str                 # record path (relative to the repository root)
    executed_lines: int
    raw: object               # web: the file's coverage-final.json value / android: {line: (mi, ci, mb, cb)} / ios: [Region]


@dataclass
class CoverageResult:
    measured: bool
    reason: str | None                    # why not measured (one English sentence)
    files: dict[str, FileCoverage] = field(default_factory=dict)   # real absolute path -> value


@dataclass
class CoverageContext:
    repo_root: str
    source_roots: tuple[Path, ...]
    viewmodel_candidates: list[Path]
    has_branch_tests: bool


def unmeasured(reason: str) -> CoverageResult:
    return CoverageResult(False, reason, {})


def keeps(path: Path, ctx: CoverageContext) -> bool:
    """Only files under the repository root and under a source root are kept."""
    real = Path(record.canonical_path(path)) if Path(path).exists() else Path(path).resolve()
    roots = [Path(record.canonical_path(r)) if Path(r).exists() else Path(r) for r in ctx.source_roots]
    repo = Path(ctx.repo_root)
    if not _under(real, repo):
        return False
    for root in roots:
        if _under(real, root):
            # Third-party code and build output (06 §8, the folders §9.3 skips) are not
            # this project's implementation; §9.4's snapshot skips them too.
            from .unexecuted import SKIP_DIRS
            parts = real.relative_to(root).parts[:-1]
            return not any(d in SKIP_DIRS or d.startswith(".") for d in parts)
    return False


def _under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def check_viewmodel(result: CoverageResult, ctx: CoverageContext) -> CoverageResult:
    """06 §8.1 step 4 (all three platforms): with branch tests and at least one
    ViewModel candidate, some candidate must have an executed line."""
    if not result.measured or not ctx.has_branch_tests or not ctx.viewmodel_candidates:
        return result
    executed = {os.path.realpath(fc.abs_path) for fc in result.files.values() if fc.executed_lines > 0}
    if any(os.path.realpath(c) in executed for c in ctx.viewmodel_candidates):
        return result
    first = ctx.viewmodel_candidates[0]
    try:
        shown = record.record_path(first, ctx.repo_root)
    except ValueError:
        shown = str(first)
    return unmeasured(f"the ViewModel file {shown} has no executed statement in the coverage report")


# --- the per-platform readers (filled in by the platform work) ---


def read_web(out: Path, ctx: CoverageContext) -> CoverageResult:
    """<out>/coverage/coverage-final.json (06 §8.1). The ViewModel check is the caller's."""
    import json
    path = Path(out) / "coverage" / "coverage-final.json"
    if not path.is_file():
        return unmeasured("vitest wrote no coverage-final.json")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return unmeasured("coverage-final.json is not valid JSON")
    if not isinstance(doc, dict):
        return unmeasured("coverage-final.json is not valid JSON")
    files: dict[str, FileCoverage] = {}
    for key, value in doc.items():
        if not isinstance(value, dict) or not os.path.isabs(key) or not os.path.isfile(key):
            continue
        real = Path(os.path.realpath(key))
        if not keeps(real, ctx):
            continue
        try:
            rel = record.record_path(real, ctx.repo_root)
        except ValueError:
            continue
        statements = value.get("statementMap") or {}
        counts = value.get("s") or {}
        lines = {loc["start"]["line"] for sid, loc in statements.items()
                 if isinstance(counts.get(sid), int) and counts[sid] > 0
                 and isinstance(loc, dict) and isinstance(loc.get("start"), dict)
                 and isinstance(loc["start"].get("line"), int)}
        files[str(real)] = FileCoverage(real, rel, len(lines), value)
    return CoverageResult(True, None, files)


def _source_index(ctx: CoverageContext) -> dict[str, list[Path]]:
    """file name -> [paths] of the *.kt / *.java under the source roots (06 §8.2 step 3)."""
    index: dict[str, list[Path]] = {}
    for root in ctx.source_roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ("build", ".gradle", ".kotlin")]
            for name in filenames:
                if name.endswith((".kt", ".java")):
                    index.setdefault(name, []).append(Path(dirpath) / name)
    return index


def _declared_package(path: Path) -> str | None:
    from .runners import kotlin_package
    return kotlin_package(path)


def read_android(out: Path, ctx: CoverageContext, exec_path: Path | None = None,
                 exec_found: bool | None = None) -> CoverageResult:
    """<out>/jacoco.xml (06 §8.2): {line: (mi, ci, mb, cb)} per source file, resolved through the source roots.
    exec_found: whether the screen's run left exec_path (06 §6.4: known at the run; None = look at exec_path now)."""
    import xml.etree.ElementTree as ET
    out = Path(out)
    xml = out / "jacoco.xml"
    if not xml.exists():
        unavailable = out / "jacoco-unavailable.txt"
        if unavailable.exists():
            return unmeasured(unavailable.read_text(encoding="utf-8", errors="replace").strip())
        if exec_path is not None and not (exec_found if exec_found is not None else Path(exec_path).exists()):
            return unmeasured(f"no JaCoCo execution data at {exec_path} — enable unit-test coverage for the variant "
                              "or correct test.verify.android.jacoco.exec")
        return unmeasured("the JaCoCo report was not written (see the Gradle log)")
    index = _source_index(ctx)
    files: dict[str, FileCoverage] = {}
    unresolved = 0
    package = None
    try:
        for event, el in ET.iterparse(xml, events=("start", "end")):
            if event == "start" and el.tag == "package":
                package = (el.get("name") or "").replace("/", ".")
            elif event == "end" and el.tag == "sourcefile":
                name = el.get("name") or ""
                lines = {}
                for ln in el.iter("line"):
                    try:
                        lines[int(ln.get("nr"))] = (int(ln.get("mi", 0)), int(ln.get("ci", 0)),
                                                    int(ln.get("mb", 0)), int(ln.get("cb", 0)))
                    except (TypeError, ValueError):
                        continue
                cands = index.get(name, [])
                if len(cands) > 1:
                    cands = [c for c in cands if _declared_package(c) == package]
                if len(cands) != 1:
                    unresolved += 1
                elif keeps(cands[0], ctx):
                    real = Path(record.canonical_path(cands[0]))
                    try:
                        rec = record.record_path(real, ctx.repo_root)
                    except ValueError:
                        rec = str(real)
                    files[str(real)] = FileCoverage(real, rec, sum(1 for v in lines.values() if v[1] > 0), lines)
                el.clear()
            elif event == "end" and el.tag == "package":
                el.clear()
    except (ET.ParseError, OSError) as e:
        return unmeasured(f"the JaCoCo report cannot be read: {e}")
    result = CoverageResult(True, None, files)
    if unresolved:
        result.notes = [f"jacoco: {unresolved} source file(s) could not be resolved"]
    if not any(fc.executed_lines > 0 for fc in files.values()):
        return unmeasured("the JaCoCo report is all zero — Robolectric needs isIncludeNoLocationClasses = true, "
                          "or jacoco.classDirs does not match the classes that ran")
    return result


@dataclass
class Region:
    start: int                # index into the source (06 §12.0)
    end: int                  # exclusive
    count: int
    record_name: str
    first_in_record: bool


def ios_binaries(derived_data: Path) -> list[Path]:
    """The built binaries that may carry coverage, in the order of 06 §8.3 step 2 (existing ones only)."""
    import plistlib
    out: list[Path] = []
    products = sorted(Path(derived_data).glob("Build/Products/*-iphonesimulator"))

    def executable(bundle: Path) -> Path:
        try:
            name = plistlib.loads((bundle / "Info.plist").read_bytes()).get("CFBundleExecutable") or bundle.stem
        except (OSError, ValueError, plistlib.InvalidFileException):
            name = bundle.stem
        return bundle / name

    for prod in products:
        for app in sorted(prod.glob("*.app")):
            exe = executable(app)
            out += [exe, exe.with_name(exe.name + ".debug.dylib")]
            out += [executable(x) for x in sorted(app.glob("PlugIns/*.xctest"))]
        out += [executable(x) for x in sorted(prod.glob("*.xctest"))]
    return [p for p in out if p.is_file()]


def read_ios(derived_data: Path, out: Path, ctx: CoverageContext, *, timeout_sec: int = 600) -> CoverageResult:
    """`xcrun llvm-cov export` of <DerivedData>/Build/ProfileData (06 §8.3)."""
    import json
    import platform as _platform
    from . import proc
    from .source_scan import to_index
    profiles = sorted(Path(derived_data).glob("Build/ProfileData/*/Coverage.profdata"), key=lambda p: p.stat().st_mtime)
    if not profiles:
        return unmeasured("xcodebuild wrote no Coverage.profdata")
    prof, arch = str(profiles[-1]), _platform.machine()
    try:
        kept = [b for b in ios_binaries(derived_data)
                if proc.capture(["xcrun", "llvm-cov", "export", "-summary-only", "-format=text", "-instr-profile", prof,
                                 "-arch", arch, str(b)], timeout_sec=timeout_sec)[0] == 0]
    except OSError as e:
        return unmeasured(f"cannot start xcrun: {e.strerror or e}")
    if not kept:
        return unmeasured("no built binary carries coverage data for the profile")
    argv = ["xcrun", "llvm-cov", "export", "-format=text", "-instr-profile", prof, "-arch", arch, str(kept[0])]
    for b in kept[1:]:
        argv += ["-object", str(b), "-arch", arch]
    out = Path(out)
    try:
        res = proc.run_native(argv, cwd=out, env=proc.child_env(), timeout_sec=timeout_sec,
                              stdout_path=out / "coverage.json", stderr_path=out / "coverage.stderr")
    except OSError as e:
        return unmeasured(f"cannot start xcrun: {e.strerror or e}")
    err = (out / "coverage.stderr").read_text(encoding="utf-8", errors="replace") if (out / "coverage.stderr").exists() else ""
    bad = next((line for line in err.splitlines() if "mismatched data" in line), None)
    if res.exit != 0 or bad:
        return unmeasured(bad or (err.strip().splitlines() or [f"llvm-cov export exited {res.exit}"])[0])
    try:
        data = json.loads((out / "coverage.json").read_text(encoding="utf-8"))["data"][0]
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        return unmeasured(f"the llvm-cov export cannot be read: {e}")
    return ios_files(data, ctx, to_index)


def ios_files(data: dict, ctx: CoverageContext, to_index) -> CoverageResult:
    """Steps 5-7 of 06 §8.3 on the export's data[0]."""
    files: dict[str, FileCoverage] = {}
    sources: dict[str, str] = {}
    for f in data.get("files") or []:
        name = f.get("filename")
        if not isinstance(name, str) or not Path(name).exists() or not keeps(Path(name), ctx):
            continue
        real = Path(record.canonical_path(name))
        try:
            rec = record.record_path(real, ctx.repo_root)
        except ValueError:
            continue
        covered = int(((f.get("summary") or {}).get("lines") or {}).get("covered") or 0)
        files[str(real)] = FileCoverage(real, rec, covered, [])
        try:
            sources[str(real)] = real.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            sources[str(real)] = ""
    merged: dict[str, dict[tuple[int, int], Region]] = {k: {} for k in files}
    # A function's regions name the same few files over and over: each name is resolved
    # once (an exists and a realpath per region was most of the read on a large export).
    resolved: dict[str, str] = {}

    def resolve(path: str) -> str:
        real = resolved.get(path)
        if real is None:
            real = resolved[path] = str(Path(record.canonical_path(path))) if Path(path).exists() else path
        return real

    for fn in data.get("functions") or []:
        names = fn.get("filenames") or []
        record_name = fn.get("name") or ""
        for i, r in enumerate(fn.get("regions") or []):
            if len(r) < 8 or r[7] != 0 or not (0 <= r[5] < len(names)):
                continue
            path = names[r[5]]
            real = resolve(path)
            if real not in files:
                continue
            src = sources[real]
            start, end = to_index(src, r[0], r[1], "utf8-1"), to_index(src, r[2], r[3], "utf8-1")
            got = merged[real].get((start, end))
            if got is None:
                merged[real][(start, end)] = Region(start, end, int(r[4]), record_name, i == 0)
            else:
                got.count = max(got.count, int(r[4]))
    for real, fc in files.items():
        fc.raw = sorted(merged[real].values(), key=lambda g: (g.start, g.end))
    return CoverageResult(True, None, files)
