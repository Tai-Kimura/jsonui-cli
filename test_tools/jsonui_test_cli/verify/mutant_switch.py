"""The runtime switch of `verify mutate` and the test row marks (07 §6).

Pure functions; nothing here starts a process or writes outside the paths it is given.

- `file_tag(record_path)`: `<f>` of a file, the sha1 of its record path (UTF-8), first 6 hex digits (07 §5.7).
- `web_module()`: the text of the virtual module `virtual:jui-mutant` (07 §6.2), and `WEB_IMPORT`, the line
  appended to each switched web file.
- `kotlin_switch(tag, work, uses)` / `swift_switch(tag, work, uses, ...)`: the per-file switch appended at the end of
  a switched Kotlin / Swift file (07 §6.3, §6.4). Only the helpers the file calls are emitted.
- `write_control(work, mutant, reach)`: the control file `<work>/switch/control` (two lines) the Kotlin and Swift
  switches read.
- `mark_generated_tests(text, language)` / `mark_unit_tests(text, language)`: the row mark put at the start of each
  test body inside the throwaway copy (07 §6.5); the user's tree is never changed.
- `read_reach(path, tests)`: the reach record of one run, per test (07 §6.6).
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SWITCH_COMMENT = "jui-verify-mutate: switch"
WEB_MODULE_ID = "virtual:jui-mutant"
WEB_IMPORT = 'import { __jm } from "virtual:jui-mutant";'


def file_tag(record_path: str) -> str:
    """<f>: the sha1 of the file's record path (UTF-8), first 6 hex digits (07 §5.7)."""
    return hashlib.sha1(record_path.encode("utf-8")).hexdigest()[:6]


def switch_name(record_path: str) -> str:
    return f"JuiMutant_{file_tag(record_path)}"


# --- 07 §6.2 web ---

_WEB_MODULE = '''import { expect } from "vitest";
import { appendFileSync } from "node:fs";
const ACTIVE = Number.parseInt(process.env.JUI_MUTANT ?? "0", 10) || 0;
const REACH = process.env.JUI_MUTANT_REACH || "";
const seen = new Set();
export function __jm(k) {
  if (REACH !== "") {
    let row = "";
    try { row = expect.getState().currentTestName ?? ""; } catch { row = ""; }
    const key = row + "\\t" + k;
    if (!seen.has(key)) { seen.add(key); appendFileSync(REACH, key + "\\n"); }
  }
  return k === ACTIVE;
}
'''


def web_module() -> str:
    """The JavaScript of `virtual:jui-mutant` (07 §6.2): JUI_MUTANT is the active k, JUI_MUTANT_REACH the record."""
    return _WEB_MODULE


def append_web_import(source: str) -> str:
    """The switched TypeScript file with the module's import as its last line (an import is hoisted)."""
    return source + ("" if source.endswith("\n") or source == "" else "\n") + WEB_IMPORT + "\n"


# --- 07 §6.3 Kotlin ---

def _kotlin_string(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$")


def _swift_string(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def kotlin_switch(tag: str, work: Path, uses: set[str]) -> str:
    """The `private object JuiMutant_<f>` appended to a switched Kotlin file. `uses` holds "pick" when the file
    calls pick (on is always there: the entry marks and the statement wraps use it)."""
    control = _kotlin_string(str(Path(work) / "switch" / "control"))
    lines = [
        "",
        f"// {SWITCH_COMMENT}（一時コピーの中だけにある）",
        f"private object JuiMutant_{tag} {{",
        "    private val control: List<String> =",
        f'        try {{ java.io.File("{control}").readLines() }} catch (e: java.io.IOException) {{ emptyList() }}',
        "    private val active: Int = control.getOrNull(0)?.trim()?.toIntOrNull() ?: 0",
        "    private val reach: java.io.File? =",
        "        control.getOrNull(1)?.trim()?.takeIf { it.isNotEmpty() }?.let { java.io.File(it) }",
        "    private val seen: MutableSet<String> = java.util.concurrent.ConcurrentHashMap.newKeySet()",
        "    fun on(k: Int): Boolean {",
        "        val out = reach",
        "        if (out != null) {",
        '            val key = (System.getProperty("jui.mutant.row") ?: "") + "\\t" + k',
        '            if (seen.add(key)) synchronized(seen) { out.appendText(key + "\\n") }',
        "        }",
        "        return k == active",
        "    }",
    ]
    if "pick" in uses:
        lines.append("    fun <T> pick(k: Int, a: T, b: T): T = if (on(k)) b else a")
    lines.append("}")
    return "\n".join(lines) + "\n"


# --- 07 §6.4 Swift ---

_SWIFT_FOUNDATION = re.compile(r"^\s*import\s+Foundation\s*$", re.M)


def swift_imports_foundation(source: str) -> bool:
    return _SWIFT_FOUNDATION.search(source) is not None


def swift_switch(tag: str, work: Path, uses: set[str], *, import_foundation: bool, nonisolated: bool) -> str:
    """The `fileprivate enum JuiMutant_<f>` appended to a switched Swift file. `import_foundation`: the file has no
    `import Foundation` line. `nonisolated`: the compiler is 6.1 or later (`xcrun swiftc --version`)."""
    control = _swift_string(str(Path(work) / "switch" / "control"))
    lines = ["", f"// {SWITCH_COMMENT}（一時コピーの中だけにある）"]
    if import_foundation:
        lines.append("import Foundation")
    lines += [
        f"{'nonisolated ' if nonisolated else ''}fileprivate enum JuiMutant_{tag} {{",
        "    private static let control: [String] =",
        f'        ((try? String(contentsOfFile: "{control}", encoding: .utf8)) ?? "").components(separatedBy: "\\n")',
        "    private static let active: Int = Int(control.first?.trimmingCharacters(in: .whitespaces) ?? \"\") ?? 0",
        "    private static let reach: String? = {",
        "        let p = control.count > 1 ? control[1].trimmingCharacters(in: .whitespaces) : \"\"",
        "        return p.isEmpty ? nil : p",
        "    }()",
        "    private static let lock = NSLock()",
        "    nonisolated(unsafe) private static var seen = Set<String>()",
        "    @discardableResult static func on(_ k: Int) -> Bool {",
        "        if let path = reach {",
        '            let key = (UserDefaults.standard.string(forKey: "JuiMutantRow") ?? "") + "\\t" + String(k)',
        "            lock.lock(); defer { lock.unlock() }",
        "            if seen.insert(key).inserted, let handle = FileHandle(forWritingAtPath: path) {",
        '                handle.seekToEndOfFile(); handle.write(Data((key + "\\n").utf8)); handle.closeFile()',
        "            }",
        "        }",
        "        return k == active",
        "    }",
    ]
    if "alt" in uses:
        lines.append("    static func alt(_ k: Int, _ a: @autoclosure () -> Bool, _ o: @autoclosure () -> Bool) -> Bool "
                     "{ on(k) ? a() : o() }")
    if "pick" in uses:
        lines.append("    static func pick<T>(_ k: Int, _ a: T, _ b: T) -> T { on(k) ? b : a }")
    lines.append("}")
    return "\n".join(lines) + "\n"


_SWIFTC_VERSION = re.compile(r"Swift version (\d+)\.(\d+)")


def swift_nonisolated(swiftc_version_output: str) -> bool:
    """Whether the compiler is Swift 6.1 or later (the `nonisolated` on the switch type, 07 §6.4)."""
    m = _SWIFTC_VERSION.search(swiftc_version_output or "")
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (6, 1)


def switch_body(language: str, record_path: str, work: Path, uses: set[str], *, source: str = "",
                swiftc_version: str = "") -> str:
    """What render_schema appends at the end of one switched file (07 §5.7 step 6): web the module's import line,
    Kotlin / Swift the file's own switch. `uses`: "pick" / "alt" when the file calls them; `source`: the file's text
    (Swift: whether it imports Foundation); `swiftc_version`: `xcrun swiftc --version` (Swift: nonisolated)."""
    if language == "ts":
        return WEB_IMPORT + "\n"
    tag = file_tag(record_path)
    if language == "kotlin":
        return kotlin_switch(tag, work, uses)
    if language == "swift":
        return swift_switch(tag, work, uses, import_foundation=not swift_imports_foundation(source),
                            nonisolated=swift_nonisolated(swiftc_version))
    raise ValueError(f"no switch for {language}")


# --- the control file (07 §6.3) ---

def write_control(work: Path, mutant: int, reach: Path | None) -> Path:
    """<work>/switch/control: line 1 the active k (0 = none), line 2 the reach record's path (empty = none)."""
    path = Path(work) / "switch" / "control"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"control.tmp.{os.getpid()}")
    tmp.write_text(f"{int(mutant)}\n{'' if reach is None else str(reach)}\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


# --- 07 §6.5 row marks (inside the throwaway copy only) ---

_KOTLIN_GENERATED = re.compile(r"^  @Test fun `(?P<name>[^`]+)`\(\) \{", re.M)
_SWIFT_GENERATED = re.compile(r"^  @MainActor func (?P<name>\w+)\(\) \{", re.M)
_KOTLIN_BRANCHES_CLASS = re.compile(r"\bclass\s+(\w+BranchesTest)\b")
_SWIFT_BRANCHES_CLASS = re.compile(r"\bclass\s+(\w+BranchesTest)\b")


def kotlin_row_clear(record_path: str, nested_name: str) -> str:
    """The rule that clears the mark after each test (07 §6.5), named per class: juiMutantRowClear_<8 hex of the sha1 of
    "<record path>#<the class's nested name>"> (a base class and a class extending it may both hold tests, also two
    classes of one name in different packages)."""
    tag = hashlib.sha1(f"{record_path}#{nested_name}".encode("utf-8")).hexdigest()[:8]
    return (f' @get:org.junit.Rule val juiMutantRowClear_{tag} = object : org.junit.rules.ExternalResource()'
            ' { override fun after() { System.clearProperty("jui.mutant.row") } };')


def kotlin_row_watch(record_path: str, nested_name: str) -> str:
    """The rule a unit test class gets (07 §6.5): it sets the mark when each test starts — before @Before — to
    "<simple name of the running class>#<method name>" and clears it when the test has finished (after @After). The
    mark does not depend on the test's body, so a backticked name, an expression body (`= runTest { }`, or with no
    braces at all) is marked as a plain one. The method name is cut at its first "[": a Parameterized runner (and
    Robolectric with several SDKs) reports "name[0]", where the run's results drop the suffix and the mark must match
    them; a JVM name holds no "[", backticked or not. Named per class as kotlin_row_clear (juiMutantRowClear_<8 hex>)."""
    tag = hashlib.sha1(f"{record_path}#{nested_name}".encode("utf-8")).hexdigest()[:8]
    return (f' @get:org.junit.Rule val juiMutantRowClear_{tag} = object : org.junit.rules.TestWatcher() {{'
            ' override fun starting(description: org.junit.runner.Description) { System.setProperty("jui.mutant.row",'
            ' (description.testClass?.simpleName ?: "") + "#" + description.methodName.substringBefore("[")) }'
            ' override fun finished(description: org.junit.runner.Description) {'
            ' System.clearProperty("jui.mutant.row") } };')


_JUNIT4_IMPORT = re.compile(r"^\s*import\s+org\.junit\.(Test|\*)\s*;?\s*$", re.M)
_JUPITER_IMPORT = re.compile(r"^\s*import\s+org\.junit\.jupiter\.api\.(Test|\*)(\s+as\s+\w+)?\s*;?\s*$", re.M)


def kotlin_is_junit4(text: str) -> bool:
    """The file's plain @Test is JUnit 4's (07 §6.5): it imports org.junit.Test or org.junit.*, and not Jupiter's Test.
    A file mixing both, a file with only the qualified @org.junit.Test and a JUnit 5 file get no rule and no mark (a
    JUnit 4 rule does not run under Jupiter), so their tests' reach is unknown."""
    return _JUNIT4_IMPORT.search(text) is not None and _JUPITER_IMPORT.search(text) is None


def _nested_name(bl, i: int) -> str:
    names = []
    while i is not None:
        if bl[i].kind == "type" and bl[i].name:
            names.append(bl[i].name)
        i = bl[i].parent
    return ".".join(reversed(names))


def kotlin_mark(cls: str, name: str) -> str:
    return f' System.setProperty("jui.mutant.row", "{_kotlin_string(cls)}#{_kotlin_string(name)}");'


def swift_mark(cls: str, name: str) -> str:
    """register(defaults:) lives in the process only (set would stay in the simulator for the next process), and
    the defer clears it when the body ends, so tearDown and the next setUp run unmarked (07 §6.5)."""
    row = f"{_swift_string(cls)}/{_swift_string(name)}"
    return (f' UserDefaults.standard.register(defaults: ["JuiMutantRow": "{row}"]);'
            ' defer { UserDefaults.standard.register(defaults: ["JuiMutantRow": ""]) };')


def _insert(text: str, positions: list[tuple[int, str]]) -> str:
    """text with each string inserted right after the given index (a "{"), right to left."""
    for at, s in sorted(positions, key=lambda p: p[0], reverse=True):
        text = text[:at + 1] + s + text[at + 1:]
    return text


def _kotlin_class_open(bl, name: str, before: int | None = None):
    """The index of the body "{" of the Kotlin class `name` (the one holding position `before` when given)."""
    for b in bl:
        if b.kind == "type" and b.name == name and (before is None or b.open < before):
            return b.open
    return None


def mark_generated_tests(text: str, language: str, record_path: str = "") -> tuple[str, set[tuple[str, str]]]:
    """A generated branch test file (branch_tests.py's output) with the row mark at the start of each test body and,
    in Kotlin, the rule that clears it after each test at the class body's "{" (07 §6.5).
    Returns (text, {(class, name)} of the tests that got a mark); a test not in the set has no mark."""
    from .source_scan import blocks, mask
    if language == "kotlin":
        head, cls_re, mark = _KOTLIN_GENERATED, _KOTLIN_BRANCHES_CLASS, kotlin_mark
    elif language == "swift":
        head, cls_re, mark = _SWIFT_GENERATED, _SWIFT_BRANCHES_CLASS, swift_mark
    else:
        raise ValueError(f"no row marks for {language}")
    m = cls_re.search(text)
    heads = list(head.finditer(text))
    if m is None or not heads:
        return text, set()
    cls = m.group(1)
    positions = [(h.end() - 1, mark(cls, h.group("name"))) for h in heads]
    if language == "kotlin":
        if not kotlin_is_junit4(text):
            return text, set()
        bl = blocks(mask(text, "kotlin"), "kotlin")
        opened = _kotlin_class_open(bl, cls, heads[0].start())
        if opened is None:
            return text, set()
        index = next(i for i, b in enumerate(bl) if b.kind == "type" and b.open == opened)
        positions.append((opened, kotlin_row_clear(record_path, _nested_name(bl, index))))
    return _insert(text, positions), {(cls, h.group("name")) for h in heads}


def mark_unit_tests(text: str, language: str, record_path: str = "") -> tuple[str, set[tuple[str, str]]]:
    """A unit test file (an ExpectedUnit site) with its row marks (07 §6.5). Kotlin: the rule of kotlin_row_watch once
    in each class that holds a test (the test's body is not touched); Swift: the mark at the start of each test body.
    Returns (text, {(class, name)} that got a mark)."""
    from ..unit_contracts import _kotlin_test_funs, _swift_tests, _without_comments
    from .source_scan import blocks, class_bodies, mask
    marked: set[tuple[str, str]] = set()
    positions: list[tuple[int, str]] = []
    if language == "kotlin":
        if not kotlin_is_junit4(text):
            return text, marked
        bl = blocks(mask(text, "kotlin"), "kotlin")
        ruled: set[int] = set()
        for m in _kotlin_test_funs(_without_comments(text, nested_blocks=True)):
            name = m.group("name")
            # the class the test is declared in: the innermost block around its head must be a named type body
            around = [i for i, b in enumerate(bl) if b.open < m.start() < b.close]
            owner_i = max(around, key=lambda i: bl[i].open) if around else None
            if owner_i is None or bl[owner_i].kind != "type" or not bl[owner_i].name:
                continue
            owner = bl[owner_i]
            if owner.open not in ruled:
                ruled.add(owner.open)
                positions.append((owner.open, kotlin_row_watch(record_path, _nested_name(bl, owner_i))))
            marked.add((owner.name, name))
    elif language == "swift":
        bl = blocks(mask(text, "swift"), "swift")
        index = {id(b): i for i, b in enumerate(bl)}
        for cls, name in _swift_tests(text):
            if not name.startswith("test"):   # a helper (makeSUT()...): XCTest does not run it as a test
                continue
            body = None
            for c in class_bodies(bl, cls, "swift"):
                ci = index[id(c)]
                body = next((b for b in bl if b.parent == ci and b.kind == "func" and b.name == name), None)
                if body is not None:
                    break
            if body is None or "->" in text[body.head_start:body.open]:   # a value-returning function is no test
                continue
            positions.append((body.open, swift_mark(cls, name)))
            marked.add((cls, name))
    else:
        raise ValueError(f"no row marks for {language}")
    return _insert(text, positions), marked


# --- 07 §6.6 the reach record ---

@dataclass
class Reach:
    mutants: set[int] = field(default_factory=set)
    entries: set[int] = field(default_factory=set)


def row_mark(test, platform: str) -> str:
    """The mark a test writes (07 §6.6): web the titles joined by " > ", Kotlin <simple class>#<name>,
    Swift <class>/<name>."""
    if platform == "web":
        return " > ".join(test.titles)
    if platform == "android":
        simple = re.split(r"[.$]", test.container)[-1]
        return f"{simple}#{test.name}"
    if platform == "ios":
        return f"{test.container}/{test.name}"
    raise ValueError(f"no row mark for {platform}")


def read_reach(path: Path, tests: list, platform: str, unmarked: frozenset = frozenset()) -> dict:
    """{test: Reach, or None when unknown} from one run's reach record (07 §6.6). `unmarked`: the tests that could
    not be given a mark (their reach is unknown)."""
    by_mark: dict[str, list] = {}
    for t in tests:
        by_mark.setdefault(row_mark(t, platform), []).append(t)
    out: dict = {t: (None if t in unmarked else Reach()) for t in tests}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {t: None for t in tests}
    for line in lines:
        mark, sep, number = line.rpartition("\t")
        if not sep:
            continue
        try:
            k = int(number)
        except ValueError:
            continue
        targets = tests if mark == "" else by_mark.get(mark, [])
        for t in targets:
            r = out.get(t)
            if r is None:
                continue
            (r.mutants if k > 0 else r.entries).add(abs(k))
    return out
