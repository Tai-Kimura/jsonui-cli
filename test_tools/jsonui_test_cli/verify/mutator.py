"""The built-in mutator of `jsonui-test verify mutate` (07 §5, L2).

Pure functions over source text, shared by the three platforms. Nothing is
parsed into a syntax tree: the masks, blocks and functions of source_scan.py
(06 §11, 07 §1.2) and bracket matching decide every place. A shape the rules
do not name makes no site: a missed site is allowed, a wrong rewrite is not.

Layers:
  plan_scopes(job)                 the ranges a pair may mutate (§5.1)
  analyse(path, source, language)  one file's masks, blocks, functions, statements
  find_sites(file, areas)          the sites of the operators (§5.2–§5.4), file order
  assign(...)                      units, owners, ids, order, dedup and the cap per pair (§5.5, §5.6)
  number_sites / number_entries    the switch numbers k and the entry numbers n (§6.1)
  render_schema / render_plain     the rewrites (§5.7); the switch text itself is mutant_switch.switch_body
  recover(...)                     which sites a failed build drops (§7.6)
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .mutant_switch import file_tag, switch_body
from .mutant_render import (  # noqa: F401 — the rewriting moved out (07 §12.2); its names stay importable here
    Switch, _entry_text, _node_span, render_plain, render_schema, switch_call, switch_name,
)
from .record import mutant_id
from .source_scan import (
    FunctionExtent,
    blocks as scan_blocks,
    class_extent,
    find_method,
    function_extents,
    mask,
    masked_flags,
    member_functions,
    same_file_callees,
)

#: Raised by one whenever a rule of chapter 07 §5 changes. Written to the state file as operatorSetVersion, for display
#: only: 12.2 carries by the per-mutant content key, not by this.
OPERATOR_SET_VERSION = 6

OPERATORS = ("guard_off", "cond_negate", "rel_swap", "logic_swap", "literal", "field_drop", "call_drop")
OPERATOR_RANK = {op: i for i, op in enumerate(OPERATORS)}
LANGUAGE_BY_EXT = {".ts": "ts", ".kt": "kotlin", ".swift": "swift"}
EXT_BY_PLATFORM = {"web": ".ts", "android": ".kt", "ios": ".swift"}
SITE_CAP = 1500
TEXT_LIMIT = 200


def language_of(path: str) -> str | None:
    return LANGUAGE_BY_EXT.get(os.path.splitext(path)[1])


def cut(text: str, limit: int = TEXT_LIMIT) -> str:
    """The first `limit` code points (no ellipsis; 01 §2.4)."""
    return text[:limit]


# --- scopes (§5.1) ---


@dataclass(frozen=True)
class Scope:
    unit: str          # "method:onSubmit" or "helper:PasswordStrength"
    function: str      # the function's name (the contract key for a callback body)
    body_open: int     # the body's "{"
    body_close: int    # its matching "}"
    depth: int         # 0 = the contracted method itself / a helper class's function; 1+ = call depth
    entry: bool        # whether the function's entry mark (§5.7 item 5) can go in


class ScopePlan(dict):
    """path -> [Scope], plus the units (in order), the per-unit reasons a unit
    has no scope (§5.1 sentences), the analysed files and the screen's ViewModel
    class (§5.5; None for the app contracts)."""

    def __init__(self) -> None:
        super().__init__()
        self.units: list[str] = []
        self.missing: dict[str, str] = {}
        self.files: dict[str, "SourceFile"] = {}
        self.vm_class: str | None = None


def _implementation_paths(run: dict) -> list[str]:
    files = ((run or {}).get("inputs") or {}).get("files") or []
    paths = [f["path"] for f in files if isinstance(f, dict) and f.get("role") == "implementation"
             and isinstance(f.get("path"), str)]
    return sorted(set(paths), key=lambda p: p.encode("utf-8"))


def _by_name(paths: list[str], file_name: str) -> str | None:
    for p in paths:
        if p.rsplit("/", 1)[-1] == file_name:
            return p
    return None


def _declares(name: str, language: str) -> re.Pattern:
    """A declaration of the type `name` in masked code (§5.1): nested and without a body count, a Swift extension
    does not."""
    words = {"kotlin": "class|interface|object", "swift": "class|struct|enum|actor|protocol",
             "ts": "class|interface|enum|namespace"}[language]
    return re.compile(rf"(?<![\w.:])(?:{words})\s+{re.escape(name)}(?![\w$])")


def _job_targets(job) -> list[str]:
    out: list[str] = []
    for u in (job.spec or {}).get("unitContracts") or []:
        if isinstance(u, dict) and isinstance(u.get("target"), str) and u["target"] not in out:
            out.append(u["target"])
    for u in getattr(job, "unit_sites", None) or []:
        if getattr(u, "target", None) and u.target not in out:
            out.append(u.target)
    return out


def _excluded_function(f: FunctionExtent, sf: "SourceFile") -> bool:
    """§5.1, the excluded functions: inline / @inlinable, Swift init / deinit, a body in a generated region."""
    if sf.language == "kotlin" and re.search(r"\binline\b", f.modifiers):
        return True
    if sf.language == "swift":
        if "@inlinable" in f.modifiers:
            return True
        if f.name in ("init", "deinit"):
            return True
    return sf.in_generated(f.body_open)


def _returns_value(f: FunctionExtent, sf: "SourceFile") -> bool:
    """A `->` after the parameter list's closing ")" (one inside a parameter's type does not count)."""
    head = sf.code[f.decl_start:f.body_open]
    name_at = max(0, head.find(f.name))
    paren = head.find("(", name_at)
    if paren < 0:
        return "->" in head[name_at:]
    close = matching(head, paren)
    return close >= 0 and "->" in head[close + 1:]


def _entry_ok(f: FunctionExtent, sf: "SourceFile") -> bool:
    """§5.1: a Swift function with `->` whose body has a single statement at depth 0 takes no entry mark."""
    if sf.language != "swift" or not _returns_value(f, sf):
        return True
    return body_statement_count(sf, f.body_open, f.body_close) != 1


def body_statement_count(sf: "SourceFile", open_: int, close: int) -> int:
    """The statements at depth 0 of the block (open_, close): pieces split by line breaks and ";"
    at depth 0, a piece joined to the previous one when either side has a continuation symbol."""
    code = sf.code
    pieces: list[tuple[int, int]] = []
    depth = 0
    start = open_ + 1
    for i in range(open_ + 1, close + 1):
        ch = code[i] if i < close else "\n"
        if i < close and ch in "([{":
            depth += 1
        elif i < close and ch in ")]}":
            depth -= 1
        elif depth == 0 and ch in "\n;":
            a = _first_solid(sf, start, i)
            if a >= 0:
                b = _last_solid(sf, start, i) + 1
                pieces.append((a, b))
            start = i + 1
    count = 0
    prev = None
    for a, b in pieces:
        joined = prev is not None and (
            (not sf.flags[prev[1] - 1] and code[prev[0]:prev[1]].rstrip().endswith(_TRAIL))
            or (not sf.flags[a] and code[a:b].startswith(_LEAD)))
        if not joined:
            count += 1
        prev = (a, b)
    return count


def plan_scopes(job, *, repo_root=None, methods=None, targets=None, sources=None) -> ScopePlan:
    """The ranges of the pair's units (§5.1), keyed by record path (a dict; `.units`, `.missing` and `.files` ride
    along).

    job: a mutate_types.Job (screen, platform, spec, run's inputs.files, cfg.method_extents). The files are read
    from `repo_root / <record path>` (or taken from `sources`, record path -> text). `methods` / `targets`: the
    --method / --target selection (None = all)."""
    plan = ScopePlan()
    paths = [p for p in _implementation_paths(job.run) if language_of(p)]
    ext = EXT_BY_PLATFORM[job.platform]
    repo_root = Path(repo_root if repo_root is not None else (getattr(job, "repo_root", "") or "."))
    sources = sources or {}

    def read(path: str) -> str | None:
        text = sources.get(path)
        if text is None:
            try:
                text = (repo_root / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None
        return text

    def load(path: str) -> "SourceFile | None":
        if path in plan.files:
            return plan.files[path]
        text = read(path)
        if text is None:
            return None
        sf = analyse(path, text, language_of(path))
        plan.files[path] = sf
        return sf

    masked: dict[str, str] = {}

    def declared(name: str) -> list[str]:
        """The path of every declaration of the type `name`, one entry each."""
        out = []
        for path in paths:
            if path not in masked:
                if path in plan.files:
                    masked[path] = plan.files[path].code
                else:
                    text = read(path)
                    masked[path] = mask(text, language_of(path)) if text is not None else ""
            out += [path] * len(_declares(name, language_of(path)).findall(masked[path]))
        return out

    def add(path: str, scope: Scope) -> None:
        plan.setdefault(path, []).append(scope)

    spec = job.spec or {}
    selected_methods = list(methods or [])
    selected_targets = list(targets or [])
    methods = [] if job.screen == "_app" else list(((spec.get("branchContracts") or {}).get("methods") or {}))
    if selected_methods:
        methods = [m for m in methods if m in selected_methods]
    targets = _job_targets(job)
    if selected_targets:
        targets = [t for t in targets if t in selected_targets]
    plan.units = [f"method:{m}" for m in methods] + [f"helper:{t}" for t in targets]

    vm_class = f'{(spec.get("metadata") or {}).get("name")}ViewModel'
    if job.screen != "_app":
        plan.vm_class = vm_class
    if methods:
        vm_path = _by_name(paths, f"{vm_class}{ext}")
        sf = load(vm_path) if vm_path else None
        if sf is None:
            for m in methods:
                plan.missing[f"method:{m}"] = (f"no ViewModel file {vm_class}{ext} among the run record's "
                                               "implementation files")
        else:
            params = {}
            for item in ((spec.get("dataFlow") or {}).get("viewModel") or {}).get("methods") or []:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    params[item["name"]] = len(item["params"]) if isinstance(item.get("params"), list) else None
            extents = (getattr(job.cfg, "method_extents", None) or {}).get(job.screen, {}) if job.cfg else {}
            members = member_functions(sf.source, sf.code, sf.blocks, vm_class, sf.language)
            for m in methods:
                unit = f"method:{m}"
                ext_ = find_method(members, sf.source, sf.code, sf.blocks, vm_class, sf.language, m,
                                   params.get(m), extents.get(m))
                if ext_ is None:
                    plan.missing[unit] = (f"{m}: no source extent (declare test.verify.{job.platform}"
                                          f".methodExtents.{job.screen}.{m})")
                    continue
                if ext_.via == "expression-body":
                    plan.missing[unit] = f"{m}: the method has no block body — no mutation applies"
                    continue
                if ext_.via == "callback-closure":
                    w = next((b for b in sf.blocks if b.head_start == ext_.start), None)
                    if w is None or sf.in_generated(w.open):
                        plan.missing[unit] = f"{m}: no source extent (declare test.verify.{job.platform}" \
                                             f".methodExtents.{job.screen}.{m})"
                        continue
                    add(sf.path, Scope(unit, m, w.open, w.close, 0, False))
                    continue
                root = next((f for f in sf.functions if f.decl_start == ext_.start), None)
                if root is None:
                    plan.missing[unit] = f"{m}: no source extent (declare test.verify.{job.platform}" \
                                         f".methodExtents.{job.screen}.{m})"
                    continue
                if _excluded_function(root, sf):
                    plan.missing[unit] = f"{m}: the method is inline, an initializer or generated — " \
                                         "no mutation applies"
                    continue
                add(sf.path, Scope(unit, root.name, root.body_open, root.body_close, 0, _entry_ok(root, sf)))
                for g, depth in same_file_callees(sf.source, sf.code, sf.blocks, sf.language, [root]):
                    if _excluded_function(g, sf):
                        continue
                    add(sf.path, Scope(unit, g.name, g.body_open, g.body_close, depth, _entry_ok(g, sf)))

    for t in targets:
        unit = f"helper:{t}"
        path = _by_name(paths, f"{t}{ext}")
        if path is None:
            found = declared(t)
            if len(found) > 1:
                plan.missing[unit] = f"{t}: {len(found)} types named {t} among the run record's implementation files"
                continue
            path = found[0] if found else None
        sf = load(path) if path else None
        if sf is None:
            plan.missing[unit] = f"{t}: no file {t}{ext} among the run record's implementation files"
            continue
        bodies = class_extent(sf.blocks, t, sf.language)
        if not bodies:
            # a declaration with no body (`data class T(val a: Int)`) is the type, with no function in it
            plan.missing[unit] = (f"{t}: no function of {t} can be mutated in {path}"
                                  if _declares(t, sf.language).search(sf.code) else f"{t}: no type {t} in {path}")
            continue
        made = False
        for f in sf.functions:
            if any(o < f.body_open < c for o, c in bodies) and not _excluded_function(f, sf):
                add(path, Scope(unit, f.name, f.body_open, f.body_close, 0, _entry_ok(f, sf)))
                made = True
        if not made:
            plan.missing.setdefault(unit, f"{t}: no function of {t} can be mutated in {path}")
    for path in plan:
        plan[path].sort(key=lambda s: (s.body_open, s.unit))
    return plan


# --- one file (§5.2) ---

_GEN_START = re.compile(r">>> GENERATED_([A-Z_]+)_START")
_GEN_END = re.compile(r">>> GENERATED_([A-Z_]+)_END")
_LEAD = (".", "?.", "&&", "||", "?:", "??", "?", ":", ",", ")", "]", "+", "-", "*", "/", "->")
_TRAIL = (",", "&&", "||", "(", "[", "=", "+", "-", "*", "/", "?", ":", "->", "?:", "??", ".", "=>")


@dataclass
class Statement:
    start: int        # first character
    end: int          # exclusive; no trailing ";" and no trailing comment
    semi_end: int     # end, or past the ";" right after it
    multi: bool = False   # another statement follows on the same line (a depth-0 ";" with code after it, §5.2)


@dataclass
class SourceFile:
    path: str
    source: str
    language: str
    code: str
    flags: list
    comment: list                 # True inside a comment
    blocks: list
    functions: list               # FunctionExtent, by body_open
    line_starts: list
    strings: list                 # (start, end, interpolated) of every string literal (§5.2)
    generated: list = field(default_factory=list)   # (start, end) index ranges of GENERATED regions
    statements: list = field(default_factory=list)

    def line_of(self, index: int) -> int:
        lo, hi = 0, len(self.line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.line_starts[mid] <= index:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def in_generated(self, index: int) -> bool:
        return any(a <= index < b for a, b in self.generated)

    def solid(self, i: int) -> bool:
        return not self.source[i].isspace() and not self.comment[i]

    def statement_starts(self, lo: int, hi: int) -> list[Statement]:
        """The statements directly inside (lo, hi): not nested in a deeper bracket."""
        out = []
        for st in self.statements:
            if lo <= st.start < hi and _depth_between(self.code, lo, st.start) == 0:
                out.append(st)
        return out

    def function_at(self, index: int) -> FunctionExtent | None:
        best = None
        for f in self.functions:
            if f.body_open < index < f.body_close and (best is None or f.body_open > best.body_open):
                best = f
        return best


def _depth_between(code: str, lo: int, hi: int) -> int:
    depth = 0
    for ch in code[lo:hi]:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
    return depth


def matching(code: str, i: int) -> int:
    """The closing bracket of the "(", "[" or "{" at i; -1 when it has none."""
    if i < 0 or i >= len(code) or code[i] not in "([{":
        return -1
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for j in range(i, len(code)):
        ch = code[j]
        if ch in pairs:
            stack.append(pairs[ch])
        elif ch in ")]}":
            if not stack or stack[-1] != ch:
                return -1
            stack.pop()
            if not stack:
                return j
    return -1


def _string_end(source: str, i: int, language: str) -> tuple[int, str, bool] | None:
    """(end, kind, raw) of the string literal whose opening is at i, or None."""
    n = len(source)
    if language == "swift" and source[i] == "#":
        h = i
        while h < n and source[h] == "#":
            h += 1
        hashes = h - i
        if h >= n or source[h] != '"':
            return None
        if source.startswith('"""', h):
            close = '"""' + "#" * hashes
            j = source.find(close, h + 3)
        else:
            close = '"' + "#" * hashes
            j = source.find(close, h + 1)
            nl = source.find("\n", h + 1)
            if nl >= 0 and (j < 0 or nl < j):
                return None
        return (j + len(close), "raw", True) if j >= 0 else None
    q = source[i]
    if q not in "\"'`":
        return None
    if language in ("kotlin", "swift") and source.startswith('"""', i):
        j = i + 3
        while True:
            j = source.find('"""', j)
            if j < 0:
                return None
            if language == "swift" and source[j - 1] == "\\":
                j += 1
                continue
            while source.startswith('""""', j):   # closing quotes run: the last three close
                j += 1
            return j + 3, "triple", language == "kotlin"
    if language != "ts" and q in "'`":
        return None
    j = i + 1
    while j < n:
        ch = source[j]
        if ch == "\\":
            j += 2
            continue
        if ch == q:
            return j + 1, q, False
        if ch == "\n" and q != "`":
            return None
        j += 1
    return None


def _interpolated(text: str, kind: str, language: str, raw: bool) -> bool:
    if language == "ts":
        return kind == "`" and "${" in text
    if language == "kotlin":
        return re.search(r"\$(?:\{|[A-Za-z_])", text) is not None
    if raw and kind == "raw":
        hashes = len(text) - len(text.lstrip("#"))
        return ("\\" + "#" * hashes + "(") in text
    return "\\(" in text


def _scan_literals(source: str, flags: list, language: str) -> tuple[list, list]:
    """(comment flags, [(start, end, interpolated)] string literals) from the mask runs."""
    n = len(source)
    comment = [False] * n
    strings: list[tuple[int, int, bool]] = []
    i = 0
    while i < n:
        if not flags[i] or (i > 0 and flags[i - 1]):
            i += 1
            continue
        j = i
        while j < n and flags[j]:
            if source.startswith("//", j):
                e = source.find("\n", j)
                e = n if e < 0 else e
                for k in range(j, e):
                    comment[k] = True
                j = e
                continue
            if source.startswith("/*", j):
                depth, k = 1, j + 2
                while k < n and depth:
                    if language != "ts" and source.startswith("/*", k):
                        depth += 1
                        k += 2
                    elif source.startswith("*/", k):
                        depth -= 1
                        k += 2
                    else:
                        k += 1
                for m in range(j, k):
                    comment[m] = True
                j = k
                continue
            got = _string_end(source, j, language)
            if got is None:
                # Something the rules do not read (a template's tail, an odd escape): not a string.
                while j < n and flags[j]:
                    j += 1
                break
            end, kind, raw = got
            if all(flags[k] for k in range(j, min(end, n))) and j == i:
                strings.append((j, end, _interpolated(source[j:end], kind, language, raw)))
            j = end
        i = max(j, i + 1)
    return comment, strings


def string_literals(source: str, flags: list, language: str) -> list[tuple[int, int]]:
    """The string literals the operators look at (§5.2): (start, end) with the quotes,
    starting a masked run, closed inside it, without interpolation."""
    _comment, strings = _scan_literals(source, flags, language)
    return [(a, b) for a, b, interp in strings if not interp]


def _generated_regions(source: str, line_starts: list) -> list[tuple[int, int]]:
    out = []
    open_at: dict[str, int] = {}
    lines = source.split("\n")
    for i, line in enumerate(lines):
        m = _GEN_START.search(line)
        if m:
            open_at.setdefault(m.group(1), i)
            continue
        m = _GEN_END.search(line)
        if m and m.group(1) in open_at:
            a = open_at.pop(m.group(1))
            end = line_starts[i] + len(line)
            out.append((line_starts[a], end + 1))
    return out


def analyse(path: str, source: str, language: str) -> SourceFile:
    code = mask(source, language)
    flags = list(masked_flags(source, language))
    comment, strings = _scan_literals(source, flags, language)
    bl = scan_blocks(code, language)
    funcs = function_extents(source, code, bl, language)
    starts = [0] + [m.end() for m in re.finditer(r"\n", source)]
    sf = SourceFile(path, source, language, code, flags, comment, bl, funcs, starts, strings)
    sf.generated = _generated_regions(source, starts)
    sf.statements = _statements(sf)
    return sf


def _first_solid(sf: SourceFile, a: int, b: int) -> int:
    for i in range(a, b):
        if sf.solid(i):
            return i
    return -1


def _last_solid(sf: SourceFile, a: int, b: int) -> int:
    for i in range(b - 1, a - 1, -1):
        if sf.solid(i):
            return i
    return -1


def _line_end(source: str, i: int) -> int:
    e = source.find("\n", i)
    return len(source) if e < 0 else e


def _starts_lead(sf: SourceFile, p: int) -> bool:
    if sf.flags[p]:
        return False
    rest = sf.code[p:_line_end(sf.code, p)]
    if rest.startswith("}"):
        return True
    if re.match(r"where\b", rest):
        return True
    return rest.startswith(_LEAD)


_LAMBDA_HEAD = re.compile(r"^[\w\s,:<>?.()]*->$")


def _in_switch_body(sf: SourceFile, i: int) -> bool:
    """The innermost block holding i is a switch's body or one of its cases (§5.2: a label, not an object key)."""
    inner = None
    for b in sf.blocks:
        if b.open < i < b.close and (inner is None or b.open > inner.open):
            inner = b
    return inner is not None and inner.kind in ("switch-body", "switch-case", "switch-default")


def _logical_line_start(sf: SourceFile, i: int) -> int:
    """The start of the line holding i, counting only newlines outside strings and comments (§5.2)."""
    k = sf.code.rfind("\n", 0, i + 1 if i < len(sf.code) and sf.code[i] != "\n" else i)
    while k >= 0 and sf.flags[k]:
        k = sf.code.rfind("\n", 0, k)
    return k + 1


def _ends_trail(sf: SourceFile, j: int, line_start: int) -> bool:
    """The code line ending at j ends with a continuation symbol (§5.2), unless it is a `case` / `default` label
    or a Kotlin lambda's parameter line (`items.forEach { item ->`): those lines start no continuation."""
    if sf.flags[j]:
        return False
    text = sf.code[line_start:j + 1].rstrip()
    if not text.endswith(_TRAIL):
        # Kotlin: a line ending in a bare `else` goes on with the else branch's expression on the next line
        # (`x = if (c) null else` + a new line): a statement cut there leaves `else` with nothing after it.
        return sf.language == "kotlin" and re.search(r"(?<![\w$.])else$", text) is not None
    stripped = text.strip()
    if sf.language in ("ts", "swift") and stripped.endswith(":") and re.match(r"(?:case|default)\b", stripped) \
            and _in_switch_body(sf, j):
        return False
    if sf.language == "kotlin" and stripped.endswith("->"):
        opens = []
        for i, ch in enumerate(text):
            if ch == "{":
                opens.append(i)
            elif ch == "}" and opens:
                opens.pop()
        if opens and _LAMBDA_HEAD.match(text[opens[-1] + 1:].strip()):
            return False
    return True


def _statements(sf: SourceFile) -> list[Statement]:
    """Every statement placed on a line (§5.2), in order. A line whose first character sits inside an
    open "(" or "[" (an argument list, an array) starts none."""
    out: list[Statement] = []
    code = sf.code
    firsts: dict[int, int] = {}          # first solid index of a line -> its line start
    for ls in sf.line_starts:
        if ls > 0 and sf.flags[ls - 1]:
            continue                      # §5.2: the line goes on inside a multi-line string
        le = _line_end(sf.source, ls)
        p = _first_solid(sf, ls, le)
        if p >= 0:
            firsts[p] = ls
    in_args: set[int] = set()
    stack: list[str] = []
    for i, ch in enumerate(code):
        if i in firsts and stack and stack[-1] in "([":
            in_args.add(i)
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}" and stack:
            stack.pop()
    prev_last = -1        # last solid character of the previous code line
    prev_line_start = 0
    for p, ls in sorted(firsts.items()):
        le = _line_end(sf.source, ls)
        if p not in in_args and not (prev_last >= 0 and _ends_trail(sf, prev_last, prev_line_start)) \
                and not _starts_lead(sf, p):
            end_nl = _statement_end(sf, p)
            if end_nl is not None:
                last = _last_solid(sf, p, end_nl)
                semi_end = last + 1
                if last >= p and not sf.flags[last] and code[last] == ";":
                    stop = _last_solid(sf, p, last)
                    end = stop + 1 if stop >= p else p
                else:
                    end = last + 1
                if end > p:
                    out.append(Statement(p, end, semi_end, _more_on_line(sf, p, end)))
        # the logical line ends at the first newline outside a string: a multi-line string's closing line counts
        le_logical = le
        while le_logical < len(code) and sf.flags[le_logical]:
            le_logical = _line_end(sf.source, le_logical + 1)
        last_ls = sf.code.rfind("\n", 0, le_logical) + 1 if le_logical > le else ls
        prev_last, prev_line_start = _last_solid(sf, last_ls, le_logical), last_ls
    return out


def _more_on_line(sf: SourceFile, a: int, b: int) -> bool:
    """A depth-0 ";" in code[a:b] with more code after it on the same line."""
    code = sf.code
    depth = 0
    for i in range(a, b):
        ch = code[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth == 0:
            e = _line_end(code, i)
            if _first_solid(sf, i + 1, min(e, b)) >= 0:
                return True
    return False


def _statement_end(sf: SourceFile, p: int) -> int | None:
    """The index of the newline (or len) where the statement starting at p ends."""
    code = sf.code
    n = len(code)
    depth = 0
    i = p
    while i < n:
        ch = code[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                return None   # the statement closes an enclosing bracket on its own line: not read
        elif ch == "\n" and depth == 0 and not sf.flags[i]:      # §5.2: not a newline inside a string
            last = _last_solid(sf, sf.line_starts[sf.line_of(i) - 1], i)
            if last >= 0 and _ends_trail(sf, last, sf.line_starts[sf.line_of(i) - 1]):
                i += 1
                continue
            nxt = i + 1
            while nxt < n:
                le = _line_end(sf.source, nxt)
                q = _first_solid(sf, nxt, le)
                if q >= 0:
                    break
                nxt = le + 1
            else:
                q = -1
            if q >= 0 and _starts_lead(sf, q) and not code.startswith("}", q):
                i += 1
                continue
            return i
        i += 1
    return n if depth == 0 else None


# --- sites (§5.3) ---


@dataclass
class Site:
    path: str
    start: int
    end: int
    operator: str
    before: str                  # the range's text (not cut)
    after: str                   # the plain rewrite (§5.3)
    equivalent: bool = False     # a §5.4 rule: skipped_equivalent
    shape: str = "token"         # token | cond | stmt | elem_ts | elem_kt
    cond: tuple | None = None    # cond: the condition / clause / ternary-condition span
    alt: str | None = None       # cond: the alternative condition (§5.7 item 2)
    semi_end: int = 0            # stmt: past the ";" right after the statement
    elem_key: str | None = None  # elem: the key / argument name
    elem_value: tuple | None = None
    elem_short: bool = False     # elem_ts: shorthand `key`
    receiver: str | None = None  # elem_kt: the copy receiver
    elem_end: int = 0            # elem: past the comma (and spaces) that follow, for render_plain
    rule: str | None = None      # E1..E5 when equivalent
    #: unit -> min depth, per pair key (filled by assign).
    units: dict = field(default_factory=dict)

    @property
    def key(self) -> tuple:
        return (self.start, self.end, self.operator, self.after)


_LOG_PREFIXES = ("console.", "print(", "debugPrint(", "NSLog(", "os_log(", "Log.", "Timber.", "logger.", "Logger.",
                 "assert", "precondition")
_LITERAL_WORD = re.compile(r"(?:true|false|null|undefined|nil)\b")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?\b")
_STATUS = re.compile(r"(?i)status|\.code\b|code\(\)")
_CMP_TOKENS = (">>>=", "<<=", ">>=", "<=>", ">>>", "!==", "===", "<<", ">>", "<=", ">=", "==", "!=", "=>", "->",
               "<", ">")
_CMP = {"===": "!==", "!==": "===", "==": "!=", "!=": "==", "<": "<=", "<=": "<", ">": ">=", ">=": ">"}
_EQUALITY = ("==", "!=", "===", "!==")
#: Callees whose lambda's last statement is no result (its value is dropped: the call returns Unit, the receiver or a
#: Job), so a statement there may be dropped. The one list of them (07 §5.2); a callee not in it is read as using
#: its lambda's result (the safe side: no call_drop of the last statement).
_CLOSURE_LAST_OK = {"kotlin": {"launch", "forEach", "forEachIndexed", "onEach", "onEachIndexed", "apply", "also",
                               "repeat", "collect", "collectLatest"},
                    "swift": {"Task", "forEach", "async", "asyncAfter"}}
#: Kotlin callees that return their lambda's result: no result is used when the call itself is a statement whose
#: value goes nowhere (`x?.let { show(it) }` on a line of its own, not the last of a value block or lambda).
_CLOSURE_RESULT_IF_USED = {"kotlin": {"let", "run", "with", "takeIf", "takeUnless"}, "swift": set()}
_CANCEL_CALLS = {"cancel", "checkCancellation", "ensureActive", "abort"}


# --- blocks whose value is an expression's value (07 §5.2, call_drop; §7.6 step 1) ---
#
# Kotlin's try / catch / if / else / when, and Swift's (5.9+) if / switch, are expressions: a branch block's last
# statement is the branch's value when the whole is used as a value (`return try {…}`, `val x = if (…) {…} else
# {…}`, `fun f() = when {…}`). Dropping that statement changes the expression's type, which does not build.
# Swift has no do / catch expression, so a Swift `do` block is never a value.

_VALUE_KEYWORD = {"kotlin": re.compile(r"\b(try|if|when)\b"), "swift": re.compile(r"\b(if|switch)\b")}
_VALUE_PREFIX = re.compile(r"(?:(?<![=!<>])=|\breturn|\(|,|\?:|\?\?)$")
_SWIFT_VALUE_PREFIX = re.compile(r"(?:(?<![=!<>])=|\breturn)$")    # Swift takes if / switch only there
_CHAIN_NEXT = re.compile(r"(?:else|catch|finally)\b")
#: A block the scan reads as a closure whose head ends in one of these is a statement's (a head that ran on from
#: the line before), not a lambda: its last statement is no result.
_NOT_A_LAMBDA = {"if", "else", "when", "switch", "for", "while", "try", "catch", "finally", "guard", "do"}


def _innermost_block(sf: SourceFile, i: int) -> int | None:
    inner = None
    for n, b in enumerate(sf.blocks):
        if b.open < i < b.close and (inner is None or b.open > sf.blocks[inner].open):
            inner = n
    return inner


def _chain_previous(sf: SourceFile, n: int) -> int | None:
    """The block whose "}" comes right before block n's `else` / `catch` / `finally` head."""
    b = sf.blocks[n]
    if b.kind in ("switch-case", "switch-default") or not _CHAIN_NEXT.match(sf.code, b.head_start, b.open):
        return None     # `else -> {` is a when branch, not the else of the block before it
    j = _last_solid(sf, 0, b.head_start)
    if j < 0 or sf.code[j] != "}":
        return None
    return next((m for m, c in enumerate(sf.blocks) if c.close == j), None)


def _chain_head(sf: SourceFile, n: int) -> int:
    seen = set()
    while n not in seen:
        seen.add(n)
        p = _chain_previous(sf, n)
        if p is None:
            return n
        n = p
    return n


def _chain_members(sf: SourceFile, head: int) -> list[int]:
    """The head block and the `else` / `catch` blocks that follow it (a `finally` gives no value)."""
    out = [head]
    n = head
    while True:
        b = sf.blocks[n]
        k = _first_solid(sf, b.close + 1, len(sf.code))
        if k < 0 or not _CHAIN_NEXT.match(sf.code, k):
            return out
        nxt = next((m for m, c in enumerate(sf.blocks) if c.head_start == k and m != n), None)
        if nxt is None or _chain_previous(sf, nxt) != n:
            return out
        if not sf.code.startswith("finally", k):
            out.append(nxt)
        n = nxt


def _expression_head(sf: SourceFile, n: int) -> str | None:
    """The text before the expression keyword in the head of chain head n (`return try` -> "return"), or None when
    the block is not an expression's (a lambda, a function, a loop, a Swift `do`)."""
    b = sf.blocks[n]
    kw = _VALUE_KEYWORD.get(sf.language)
    if kw is None or b.kind in ("func", "type", "member", "loop", "finally", "guard-else"):
        return None
    head = sf.code[b.head_start:b.open]
    m = kw.search(head)
    if m is None:
        return None
    if b.kind == "closure" and not re.fullmatch(r"try\s*", head[m.start():]) and m.group(1) != "switch":
        k = _kotlin_trailing_if_when(sf, b) if sf.language == "kotlin" else None
        if k is None:
            return None   # a lambda whose head merely mentions a keyword
        # `x ?: if (…) {` / `f(x ?: when {`: the scan reads the block as a closure, but the head ends in the
        # expression's own `if (…)` / `when (…)`. The text before it is read in the source (strings kept), so a head
        # that ran on from a statement ending in a string (`?: ""` + a new line) does not end in `?:`.
        j = _last_solid(sf, b.head_start, k)
        return sf.source[b.head_start:j + 1].strip() if j >= 0 else ""
    if b.kind == "try-body" and sf.language != "kotlin":
        return None
    return head[:m.start()].strip()


def _kotlin_trailing_if_when(sf: SourceFile, b) -> int | None:
    """Where the `if (…)` / `when` / `when (…)` that ends block b's head starts, or None."""
    head = sf.code[b.head_start:b.open]
    for m in reversed(list(re.finditer(r"\b(if|when)\b", head))):
        i = m.end()
        while i < len(head) and head[i].isspace():
            i += 1
        if i < len(head) and head[i] == "(":
            depth = 0
            while i < len(head):
                depth += {"(": 1, ")": -1}.get(head[i], 0)
                i += 1
                if depth == 0:
                    break
            if depth:
                continue
        elif m.group(1) == "if":
            continue
        if head[i:].strip() == "":
            return b.head_start + m.start()
    return None


def _value_before(sf: SourceFile, i: int) -> bool:
    """Kotlin: the code right before i ends in `=`, `return`, `(`, `,` or `?:` (an argument, an initializer, the
    right of an elvis), so an expression starting at i is used as a value. A string or comment in between is no
    such end."""
    j = _last_solid(sf, max(0, i - 4096), i)
    return j >= 0 and not sf.code[j].isspace() and _VALUE_PREFIX.search(sf.code[max(0, j - 40):j + 1]) is not None


def _bare_else_after(sf: SourceFile, close: int) -> bool:
    """Kotlin: the block closing at `close` is followed by a final `else` without braces (`} else ""`, `} else null`,
    `} else` + the expression on the next line): the if has its final branch, so it can be a value."""
    k = _first_solid(sf, close + 1, len(sf.code))
    if k < 0 or not re.match(r"else\b", sf.code[k:k + 5] + " "):
        return False
    # `else {` / `else if (…) {` is a block of the chain, not a bare branch. A bare `else if (…) x` may still end
    # without a final else (a statement), but reading it as a value only leaves sites out: the safe side.
    return not any(c.head_start == k for c in sf.blocks)


def _chain_can_be_value(sf: SourceFile, head: int) -> bool:
    """An `if` is a value only with a final `else` (without one it is a statement in Kotlin and in Swift). In Swift
    every branch of an if / switch expression is one expression: a branch of more statements makes it a statement."""
    b = sf.blocks[head]
    m = _VALUE_KEYWORD[sf.language].search(sf.code, b.head_start, b.open)
    if m is None:
        return True
    members = _chain_members(sf, head)
    if m.group(1) == "if":
        last = sf.blocks[members[-1]]
        if re.match(r"else\s*$", sf.code[last.head_start:last.open]) is None \
                and not (sf.language == "kotlin" and _bare_else_after(sf, last.close)):
            return False
    if sf.language != "swift":
        return True
    if m.group(1) == "if":
        return all(body_statement_count(sf, sf.blocks[k].open, sf.blocks[k].close) == 1 for k in members)
    inside = sf.statement_starts(b.open + 1, b.close)
    labels = [st for st in inside if re.match(r"(?:case\b|default\s*:)", sf.code[st.start:st.end])]
    return len(labels) > 0 and len(inside) == 2 * len(labels)


def _closure_callee(sf: SourceFile, n: int) -> str:
    inner = sf.blocks[n]
    head = sf.code[inner.head_start:inner.open].rstrip()
    if head.endswith(")"):
        close = len(head) - 1
        depth = 0
        i = close
        while i >= 0:
            if head[i] == ")":
                depth += 1
            elif head[i] == "(":
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        head = head[:max(0, i)].rstrip()
    m = re.search(r"(\w+)$", head)
    return m.group(1) if m else ""


def _is_tail(sf: SourceFile, start: int, semi_end: int, n: int) -> bool:
    """The statement at start is the last one directly inside block n."""
    b = sf.blocks[n]
    return _innermost_block(sf, start) == n and _first_solid(sf, semi_end, b.close) < 0


def _statement_at(sf: SourceFile, start: int) -> Statement | None:
    return next((st for st in sf.statements if st.start == start), None)


def _block_is_value(sf: SourceFile, n: int, depth: int = 0) -> bool:
    """Is block n's last statement the value of something that is used (07 §5.2)?"""
    if depth > 64:
        return False
    b = sf.blocks[n]
    if b.kind == "finally":
        return False
    if b.kind in ("switch-case", "switch-default"):
        return b.parent is not None and _block_is_value(sf, b.parent, depth + 1)
    if b.kind == "func":
        if sf.language != "swift":
            return False
        f = next((f for f in sf.functions if f.body_open == b.open), None)
        return f is not None and _returns_value(f, sf) and body_statement_count(sf, b.open, b.close) == 1
    head_n = _chain_head(sf, n)
    prefix = _expression_head(sf, head_n)
    if prefix is None:
        if b.kind == "closure" and head_n == n:
            if sf.language == "swift":     # a Swift closure returns its body only when that is one expression
                return body_statement_count(sf, b.open, b.close) == 1
            return _closure_result_counts(sf, n) and _closure_callee(sf, n) not in _NOT_A_LAMBDA
        return False
    if not _chain_can_be_value(sf, head_n):
        return False
    if (_SWIFT_VALUE_PREFIX if sf.language == "swift" else _VALUE_PREFIX).search(prefix):
        return True
    h = sf.blocks[head_n]
    parent = h.parent
    if parent is None:
        return False
    if prefix.endswith("->"):
        if sf.blocks[parent].kind == "switch-body":
            return _block_is_value(sf, parent, depth + 1)
        prefix = ""
    if prefix:
        return False
    if sf.language == "kotlin" and _value_before(sf, h.head_start):
        return True      # `f(\n if (…) {…} else {…})`: the head starts the line, after a `(` / `,` / `?:` / `=`
    # A statement of its own: a value when it is the last statement of a block that is a value.
    last = sf.blocks[_chain_members(sf, head_n)[-1]].close
    st = _statement_at(sf, h.head_start)
    semi = st.semi_end if st is not None and st.semi_end > last else last + 1
    return _is_tail(sf, h.head_start, semi, parent) and _block_is_value(sf, parent, depth + 1)


def _closure_result_counts(sf: SourceFile, n: int, depth: int = 0) -> bool:
    """A lambda / closure whose last statement is its result: not one of _CLOSURE_LAST_OK's callees, nor one of
    _CLOSURE_RESULT_IF_USED's whose call is a statement of its own whose value is not used."""
    callee = _closure_callee(sf, n)
    if callee in _CLOSURE_LAST_OK.get(sf.language, set()):
        return False
    if callee in _CLOSURE_RESULT_IF_USED.get(sf.language, set()) and depth < 16:
        return not _call_statement_unused(sf, n, depth)
    return True


def _call_statement_unused(sf: SourceFile, n: int, depth: int) -> bool:
    """Lambda n is the last thing of a statement standing on its own (`a?.let { … }`, `with(x) { … }`) whose value is
    not used: not the last statement of a value block or of a lambda whose result counts."""
    b = sf.blocks[n]
    st = next((t for t in sf.statements if t.start <= b.head_start and b.close + 1 == t.end), None)
    if st is None:
        return False
    before = sf.code[st.start:b.open]          # the statement up to the lambda's "{" (the block head included)
    if re.match(r"(?:return|val|var|throw)\b", before) or re.search(r"(?<![=!<>+\-*/%&|^?:])=(?![=>])", before) \
            or re.search(r"\?:|[(,]", re.sub(r"\([^()]*\)", "", before)):
        return False     # an initializer, an assignment, a return, the right of an elvis or an argument uses it
    callee = _closure_callee(sf, n)
    if callee in ("run", "with") and not re.fullmatch(r"\s*(?:run|with\s*\([^)]*\))\s*", before):
        return False     # `obj.run { … }` may be the type's own run, whose block has a type of its own
    if value_statement(sf, st):
        return False
    inner = _innermost_block(sf, st.start)
    if inner is not None and sf.blocks[inner].kind == "closure" and _first_solid(sf, st.semi_end, sf.blocks[inner].close) < 0:
        return not _closure_result_counts(sf, inner, depth + 1)
    return True


def _is_switch(sf: SourceFile, n: int) -> bool:
    """A when / switch body (Swift's `let x = switch v {` reads as a closure to the block scan)."""
    b = sf.blocks[n]
    if b.kind == "switch-body":
        return True
    if b.kind != "closure" or _expression_head(sf, n) is None:
        return False
    return re.search(r"\b(?:when|switch)\b", sf.code[b.head_start:b.open]) is not None


def value_statement(sf: SourceFile, st: Statement) -> bool:
    """The statement is the value of a branch used as a value (07 §5.2): the last statement of a Kotlin try / catch
    / if / else / when-branch block, or of a Swift if / else block, whose expression is used; or a statement
    directly in a used when / switch body (a Swift case is one expression)."""
    if sf.language not in _VALUE_KEYWORD:
        return False
    n = _innermost_block(sf, st.start)
    if n is None:
        return False
    b = sf.blocks[n]
    if _is_switch(sf, n):
        return _block_is_value(sf, n)
    if b.kind == "func" or (b.kind == "closure" and _expression_head(sf, n) is None):
        return False     # a function body is not a value; a lambda's last statement is _last_in_closure's
    if _first_solid(sf, st.semi_end, b.close) >= 0:
        return False
    return _block_is_value(sf, n)


def value_tails(sf: SourceFile, line: int) -> list[int]:
    """The starts of the statements that give the value of an expression whose head is on `line` (a try / if /
    when / switch): the last statement of each branch block, every statement directly in a when / switch body,
    and, where such a statement is itself an expression, its branches' (07 §7.6 step 1)."""
    out: set[int] = set()
    seen: set[int] = set()

    def nested(start: int, outer) -> None:
        for c, cb in enumerate(sf.blocks):
            if cb.head_start == start and outer.open < cb.open < outer.close and _expression_head(sf, c) is not None:
                walk(_chain_head(sf, c))

    def tail_of(m: int) -> None:
        b = sf.blocks[m]
        inside = sf.statement_starts(b.open + 1, b.close)
        if inside:
            out.add(inside[-1].start)
            nested(inside[-1].start, b)

    def walk(head: int) -> None:
        if head in seen:
            return
        seen.add(head)
        for m in _chain_members(sf, head):
            b = sf.blocks[m]
            if not _is_switch(sf, m):
                tail_of(m)
                continue
            for st in sf.statement_starts(b.open + 1, b.close):
                out.add(st.start)
                nested(st.start, b)
            for c, cb in enumerate(sf.blocks):
                if cb.parent == m and cb.kind in ("switch-case", "switch-default"):
                    tail_of(c)

    for n, b in enumerate(sf.blocks):
        if sf.line_of(b.head_start) <= line <= sf.line_of(b.open) and _expression_head(sf, n) is not None:
            walk(_chain_head(sf, n))
    return sorted(out)


_KOTLIN_NULL_CHECK = re.compile(r"(?:===?|!==?)\s*null\b|\bnull\s*(?:===?|!==?)|\bisNullOr(?:Empty|Blank)\s*\(")


def _smart_cast_subjects(text: str) -> set[str]:
    """The names a null check, a type check or a safe call in `text` is about (`x?.f`, `x != null`, `null == x`,
    `x.isNullOrEmpty()`, `x is T`)."""
    out = set(re.findall(r"([A-Za-z_]\w*)\s*(?:\?\.|[!=]==?\s*null\b|\.isNullOr(?:Empty|Blank)\s*\(|\s!?is\s|\sas\??\s)",
                         text))
    out |= set(re.findall(r"\bnull\s*[!=]==?\s*([A-Za-z_]\w*)", text))
    return out


def _kotlin_smart_casting(sf: SourceFile, cs: int, ce: int) -> bool:
    """Kotlin: the condition code[cs:ce] may give a smart cast to what follows it, so the switch, which wraps every
    condition in an `if` expression that carries none, would not build (07 §5). Read in the masked code (a string
    or a comment says nothing).
    - The condition's own null check or type check (as before), or a safe call on a name the rest of the function
      uses again (`x?.f() == true` … `g(x)`: K2 casts x after it).
    - A name used as a whole operand of the condition that a `val` earlier in the same function binds to an
      initializer of that kind, about a name the rest of the function uses again (`val ok = !x.isNullOrEmpty()` …
      `if (ok) use(x)`: K2 casts through a stable local val)."""
    c = sf.code[cs:ce]
    if _KOTLIN_NULL_CHECK.search(c) or re.search(r" is |!is |as\?| as ", c):
        return True
    f = sf.function_at(cs)
    lo = f.body_open if f is not None else 0
    hi = f.body_close if f is not None else len(sf.code)
    rest = sf.code[ce:hi]

    def used_after(subjects: set[str]) -> bool:
        # a read of the name (a write `job = launch { … }` needs no cast)
        return any(re.search(r"(?<![\w$.])" + re.escape(n) + r"(?![\w$])(?!\s*=(?!=))", rest) for n in subjects)

    if "?." in c and used_after(_smart_cast_subjects(c)):
        return True
    # a name used as a whole operand of the condition (`ok`, `!ok`, `ok && …`, `(… || ok)`), as K2 casts only then
    operand = r"(?:^|[(!]|&&|\|\|)\s*([A-Za-z_]\w*)\s*(?=$|[)]|&&|\|\|)"
    for name in set(re.findall(operand, c.strip())):
        for m in re.finditer(r"\bval\s+" + re.escape(name) + r"\s*(?::\s*Boolean\??\s*)?=(?!=)", sf.code[lo:cs]):
            st = _statement_at(sf, lo + m.start())
            end = st.end if st is not None else _line_end(sf.code, lo + m.end())
            if used_after(_smart_cast_subjects(sf.code[lo + m.end():end])):
                return True
    return False


class _Finder:
    def __init__(self, sf: SourceFile, areas: list[tuple[int, int]]):
        self.sf = sf
        self.areas = sorted(areas)
        self.excluded: list[tuple[int, int]] = list(sf.generated)
        self.sites: list[Site] = []
        self.literal_skip: set[tuple[int, int]] = set()   # D2: the arms of literal ternaries
        self.literals_done: set[int] = set()
        self._e3()

    # -- areas --

    def in_area(self, i: int) -> bool:
        if not any(o < i < c for o, c in self.areas):
            return False
        return not any(a <= i < b for a, b in self.excluded)

    def _e3(self) -> None:
        sf = self.sf
        for b in sf.blocks:
            if b.kind != "catch":
                continue
            head = sf.code[b.head_start:b.open]
            if sf.language == "kotlin" and re.search(r"catch\s*\(\s*\w+\s*:\s*[\w.]*CancellationException\s*\)", head):
                self.excluded.append((b.open, b.close + 1))
            elif sf.language == "swift" and re.search(
                    r"catch\s+(?:is\s+CancellationError|let\s+\w+\s+as\s+CancellationError)\b", head):
                self.excluded.append((b.open, b.close + 1))

    # -- helpers --

    def text(self, a: int, b: int) -> str:
        return self.sf.source[a:b]

    def add(self, site: Site) -> None:
        self.sites.append(site)

    def flat(self, a: int, b: int) -> str:
        """source[a:b] on one line: comments blanked, line breaks as spaces (for copied alternatives)."""
        sf = self.sf
        out = []
        for i in range(a, b):
            ch = sf.source[i]
            if sf.comment[i] or ch in "\r\n":
                out.append(" ")
            else:
                out.append(ch)
        return "".join(out)

    def string_at(self, i: int) -> tuple[int, int, bool] | None:
        for s in self.sf.strings:
            if s[0] == i:
                return s
        return None

    def trim(self, a: int, b: int) -> tuple[int, int]:
        sf = self.sf
        while a < b and not sf.solid(a):
            a += 1
        while b > a and not sf.solid(b - 1):
            b -= 1
        return a, b

    # -- the run --

    def run(self) -> list[Site]:
        sf = self.sf
        stmts = [st for st in sf.statements if self.in_area(st.start)]
        for st in stmts:
            if self.text(st.start, st.end).startswith(_LOG_PREFIXES):
                self.excluded.append((st.start, st.semi_end))
        stmts = [st for st in stmts if self.in_area(st.start)]
        self.multi_lines = {ln for st in stmts if st.multi
                            for ln in range(sf.line_of(st.start), sf.line_of(max(st.start, st.end - 1)) + 1)}
        self._ternaries()
        self._conditions()
        for st in stmts:
            self._statement(st)
        self._kotlin_copies()
        self._returns()
        self._swift_patterns()
        self._visibility_strings()
        return self.sites

    # -- conditions (§5.2, §5.3.1–§5.3.4) --

    def _conditions(self) -> None:
        sf = self.sf
        code = sf.code
        for m in re.finditer(r"(?<![\w.$#])(if|guard)\b", code):
            kw = m.group(1)
            if not self.in_area(m.start()):
                continue
            if kw == "guard" and sf.language != "swift":
                continue
            if sf.language == "swift":
                self._swift_condition(m.start(), m.end(), kw)
            else:
                j = m.end()
                while j < len(code) and code[j] in " \t":
                    j += 1
                if j >= len(code) or code[j] != "(":
                    continue
                close = matching(code, j)
                if close < 0:
                    continue
                cs, ce = self.trim(j + 1, close)
                if cs >= ce:
                    continue
                early = self._early_return_paren(close + 1)
                self._literal_status(cs, ce)
                if not self._treatable(cs, ce):
                    continue
                self._condition_sites(cs, ce, early, "&& false")

    def _treatable(self, cs: int, ce: int) -> bool:
        sf = self.sf
        c = sf.code[cs:ce]
        if sf.language == "ts":
            return re.search(r"(?<![=!<>])=(?![=>])", c) is None
        if sf.language == "kotlin":
            # 07 §5: a null check or a type check smart-casts what follows; the switch wraps the whole condition in an
            # `if` expression (every condition operator does), and Kotlin carries no smart cast through its value,
            # so the baseline build would fail. isNullOrEmpty / isNullOrBlank smart-cast by their contracts.
            return not _kotlin_smart_casting(sf, cs, ce)
        clause = c.lstrip()
        if re.match(r"(?:let|var|case)\b|#available|#unavailable", clause):
            return False
        if re.search(r"\b(?:await|try)\b", c) or re.search(r"(?<![&\w])&(?![&=])", c):
            return False
        return True

    def _swift_condition(self, kw_start: int, after_kw: int, kw: str) -> None:
        sf = self.sf
        code = sf.code
        n = len(code)
        depth = 0
        j = after_kw
        cond_end = body = -1
        while j < n:
            ch = code[j]
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
                if depth < 0:
                    return
            elif ch == "{" and depth == 0:
                if kw == "if":
                    cond_end, body = j, j
                    break
                depth += 1
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return
            elif kw == "guard" and depth == 0 and code.startswith("else", j) and not \
                    (code[j - 1].isalnum() or code[j - 1] == "_") and not (j + 4 < n and (code[j + 4].isalnum()
                                                                                         or code[j + 4] == "_")):
                k = j + 4
                while k < n and code[k] in " \t\n":
                    k += 1
                if k < n and code[k] == "{":
                    cond_end, body = j, k
                    break
            j += 1
        if body < 0:
            return
        close = matching(code, body)
        if close < 0:
            return
        clauses = []
        depth = 0
        start = after_kw
        for k in range(after_kw, cond_end):
            ch = code[k]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                clauses.append((start, k))
                start = k + 1
        clauses.append((start, cond_end))
        spans = [self.trim(a, b) for a, b in clauses]
        spans = [(a, b) for a, b in spans if a < b]
        early = self._block_returns(body, close)
        if kw == "if":
            early = early and not self._else_follows(close + 1)
        boolean = [(a, b) for a, b in spans if self._treatable(a, b)]
        for a, b in spans:
            if not re.match(r"(?:let|var|case)\b", code[a:b].lstrip()):
                self._literal_status(a, b)
        for a, b in boolean:
            if kw == "guard":
                self._condition_sites(a, b, early, "|| true")
            else:
                self._condition_sites(a, b, early and (a, b) == boolean[-1], "&& false")

    def _block_returns(self, open_: int, close: int) -> bool:
        sf = self.sf
        if sf.line_of(open_) == sf.line_of(close):
            a, b = self.trim(open_ + 1, close)
            return re.match(r"return\b|return@", sf.code[a:b]) is not None
        last = _last_solid(sf, open_ + 1, close)
        if last < 0:
            return False
        line_start = sf.line_starts[sf.line_of(last) - 1]
        p = _first_solid(sf, max(line_start, open_ + 1), last + 1)
        return p >= 0 and re.match(r"return\b|return@", sf.code[p:last + 1]) is not None

    def _else_follows(self, i: int) -> bool:
        sf = self.sf
        p = _first_solid(sf, i, len(sf.source))
        return p >= 0 and re.match(r"else\b", sf.code[p:]) is not None

    def _early_return_paren(self, after_paren: int) -> bool:
        """TypeScript / Kotlin: an `if` without else whose body is a return (§5.2)."""
        sf = self.sf
        code = sf.code
        p = _first_solid(sf, after_paren, len(code))
        if p < 0:
            return False
        if code[p] == "{":
            close = matching(code, p)
            if close < 0:
                return False
            return self._block_returns(p, close) and not self._else_follows(close + 1)
        if re.match(r"return\b|return@", code[p:]) is None:
            return False
        end = p
        while end < len(code) and code[end] not in ";\n}":
            end += 1
        if end < len(code) and code[end] == ";":
            end += 1
        return not self._else_follows(end)

    def _condition_sites(self, cs: int, ce: int, early: bool, guard_tail: str, ternary=None) -> None:
        sf = self.sf
        before = self.text(cs, ce)
        flat = self.flat(cs, ce)
        rule = self._equivalence(cs, ce)
        eq1 = rule is not None
        eq2 = rule == "E2"
        cond = (cs, ce)
        if early and ternary is None:
            self.add(Site(sf.path, cs, ce, "guard_off", before, f"({flat}) {guard_tail}", eq1, "cond", cond,
                          f"({flat}) {guard_tail}", rule=rule))
        if ternary is None:
            self.add(Site(sf.path, cs, ce, "cond_negate", before, f"!({flat})", eq1, "cond", cond, f"!({flat})",
                          rule=rule))
        else:
            t_end, a_span, b_span = ternary
            whole_before = self.text(cs, b_span[1])
            swapped = self.text(cs, a_span[0]) + self.text(*b_span) + self.text(a_span[1], b_span[0]) + \
                self.text(*a_span)
            self.add(Site(sf.path, cs, b_span[1], "cond_negate", whole_before, swapped, eq1, "cond", cond,
                          f"!({flat})", rule=rule))
        ops = self._operators(cs, ce)
        logical = [o for o in ops if o[2] in ("&&", "||")]
        comparisons = [o for o in ops if o[2] in _CMP]
        d1 = not logical and len(comparisons) == 1 and comparisons[0][2] in _EQUALITY
        if sf.language == "ts":
            comparisons_ok = comparisons
        else:
            comparisons_ok = [o for o in comparisons if o[2] not in ("===", "!==")]
        for a, b, tok in comparisons_ok:
            if d1:
                continue
            alt = self.flat(cs, a) + _CMP[tok] + self.flat(b, ce)
            self.add(Site(sf.path, a, b, "rel_swap", tok, _CMP[tok], eq1, "cond", cond, alt, rule=rule))
        for a, b, tok in logical:
            other = "||" if tok == "&&" else "&&"
            alt = self.flat(cs, a) + other + self.flat(b, ce)
            self.add(Site(sf.path, a, b, "logic_swap", tok, other, eq2, "cond", cond, alt,
                          rule=rule if eq2 else None))

    def _operators(self, cs: int, ce: int) -> list[tuple[int, int, str]]:
        """Comparison and logical operators of a condition, outside brace blocks."""
        code = self.sf.code
        out = []
        depth = 0
        i = cs
        while i < ce:
            ch = code[i]
            if ch == "{":
                depth += 1
                i += 1
                continue
            if ch == "}":
                depth -= 1
                i += 1
                continue
            if depth > 0:
                i += 1
                continue
            if code.startswith("&&", i) or code.startswith("||", i):
                out.append((i, i + 2, code[i:i + 2]))
                i += 2
                continue
            tok = next((t for t in _CMP_TOKENS if code.startswith(t, i)), None)
            if tok is None:
                i += 1
                continue
            if tok in ("<", ">"):
                if not (i > 0 and code[i - 1] == " " and i + 1 < len(code) and code[i + 1] == " "):
                    i += 1
                    continue
            if tok in _CMP:
                out.append((i, i + len(tok), tok))
            i += len(tok)
        return out

    def _equivalence(self, cs: int, ce: int) -> str | None:
        """E1 / E2 of §5.4 for a condition, a clause or a ternary's condition."""
        sf = self.sf
        c = sf.code[cs:ce].strip()
        src = sf.source[cs:ce]
        f = sf.function_at(cs)
        if f is not None:
            m = re.fullmatch(r"((?:this|self)\.)?([A-Za-z_]\w*)\s*(?:===|!==|==|!=)\s*((?:this|self)\.)?"
                             r"([A-Za-z_]\w*)", c)
            if m:
                ahead = sf.code[f.body_open:cs]
                pairs = []
                if not m.group(1):
                    pairs.append((m.group(2), m.group(4)))
                if not m.group(3):
                    pairs.append((m.group(4), m.group(2)))
                for local, member in pairs:
                    for d in re.finditer(r"\b(?:const|let|var|val)\s+" + re.escape(local) +
                                         r"\b(?:\s*:\s*[^=\n]+)?\s*=\s*([^\n;]+)", ahead):
                        if re.search(r"\b" + re.escape(member) + r"\b", d.group(1)):
                            return "E1"
        if sf.language == "swift" and "Task.isCancelled" in c:
            return "E2"
        if sf.language == "kotlin" and ("coroutineContext.isActive" in c or c in ("isActive", "!isActive")):
            return "E2"
        if sf.language == "ts":
            if ".aborted" in c:
                return "E2"
            if self._inside_catch(cs) and (re.search(r"\binstanceof\b", c) or
                                           re.search(r"\.name\s*(?:===|!==|==|!=)", c)) \
                    and re.search(r"(?i)abort|cancel", src):
                return "E2"
        return None

    def _inside_catch(self, i: int) -> bool:
        return any(b.kind == "catch" and b.open < i < b.close for b in self.sf.blocks)

    def _literal_status(self, cs: int, ce: int) -> None:
        """literal c (1): a status integer compared with a status-like side (§5.3.6)."""
        sf = self.sf
        code = sf.code
        for a, b, tok in self._operators(cs, ce):
            if tok not in _CMP:
                continue
            left = self._side(cs, a, -1)
            right = self._side(b, ce, +1)
            for num, other in ((right, left), (left, right)):
                s, e = self.trim(*num)
                word = code[s:e]
                if re.fullmatch(r"[1-5]\d\d", word) and 100 <= int(word) <= 599 and \
                        _STATUS.search(code[other[0]:other[1]]):
                    if s in self.literals_done:
                        continue
                    self.literals_done.add(s)
                    n = int(word)
                    after = str(598 if n == 599 else n + 1)
                    self.add(Site(sf.path, s, e, "literal", word, after))

    def _side(self, lo: int, hi: int, direction: int) -> tuple[int, int]:
        """One side of a comparison, up to a depth-0 && / || / clause comma / unmatched bracket."""
        code = self.sf.code
        depth = 0
        if direction > 0:
            i = lo
            while i < hi:
                ch = code[i]
                if ch in "([{":
                    depth += 1
                elif ch in ")]}":
                    if depth == 0:
                        break
                    depth -= 1
                elif depth == 0 and (code.startswith("&&", i) or code.startswith("||", i) or ch == ","):
                    break
                i += 1
            return lo, i
        i = hi
        while i > lo:
            ch = code[i - 1]
            if ch in ")]}":
                depth += 1
            elif ch in "([{":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and (code[i - 2:i] in ("&&", "||") or ch == ","):
                break
            i -= 1
        return i, hi

    # -- ternaries (§5.3.2) --

    def _ternaries(self) -> None:
        sf = self.sf
        if sf.language == "kotlin":
            return
        code = sf.code
        for m in re.finditer(r"(?<= )\?(?= )", code):
            q = m.start()
            if not self.in_area(q):
                continue
            a_span = self._literal_after(q + 1)
            if a_span is None:
                continue
            k = a_span[1]
            while k < len(code) and sf.source[k] in " \t":
                k += 1
            if k >= len(code) or code[k] != ":" or code[k + 1:k + 2] != " ":
                continue
            b_span = self._literal_after(k + 1)
            if b_span is None:
                continue
            p = _first_solid(sf, b_span[1], len(code))
            if p >= 0 and code[p] not in ";),]}" and sf.line_of(p) == sf.line_of(b_span[1]):
                continue
            t_start, at_line_head = self._ternary_head(q)
            ts, te = self.trim(t_start, q)
            if ts >= te:
                continue                  # T empty: "?" is the line's first code
            if at_line_head and self._continues_previous(ts):
                continue                  # §5.3.2: the condition goes on from the line before
            if sf.language == "swift" and re.search(r"\b(?:await|try)\b", code[ts:te]):
                continue
            if re.search(r" \? ", code[ts:te]):
                continue
            self.literal_skip.add(a_span)
            self.literal_skip.add(b_span)
            self._literal_status(ts, te)
            self._condition_sites(ts, te, False, "", ternary=(q, a_span, b_span))

    def _literal_after(self, i: int) -> tuple[int, int] | None:
        sf = self.sf
        code = sf.code
        while i < len(code) and sf.source[i] in " \t":
            i += 1
        if i >= len(code):
            return None
        s = self.string_at(i)
        if s is not None:
            return (s[0], s[1])
        m = _LITERAL_WORD.match(code, i) or _NUMBER.match(code, i)
        if m:
            return (i, m.end())
        if sf.language == "swift":
            m = re.compile(r"\.[A-Za-z_]\w*\b").match(code, i)
            if m and not (m.end() < len(code) and code[m.end()] in "(."):
                return (i, m.end())
        return None

    def _ternary_head(self, q: int) -> tuple[int, bool]:
        """Where T starts (§5.3.2) and whether that is the head of a line."""
        code = self.sf.code
        swift = self.sf.language == "swift"
        depth = 0
        i = q
        while i > 0:
            ch = code[i - 1]
            if ch in ")]}":
                depth += 1
            elif ch in "([{":
                if depth == 0:
                    return i, False
                depth -= 1
            elif depth == 0:
                if ch == "\n" and not self.sf.flags[i - 1]:
                    return i, True
                if ch in ",;:":
                    return i, False
                if ch == "=" and code[i - 2:i] != "==" and code[i:i + 1] != "=" and code[i - 2:i - 1] not in "!<>=":
                    return i, False
                if code[i - 2:i] == "=>":
                    return i, False
                if code[max(0, i - 6):i] == "return" and (i - 6 == 0 or not code[i - 7].isalnum()):
                    return i, False
                if swift and code[max(0, i - 4):i] == " in " and i >= 4:
                    return i, False       # a closure's parameters end at the word `in`
            i -= 1
        return 0, True

    def _continues_previous(self, p: int) -> bool:
        """The condition T, starting at the head of p's line, goes on from the line before (§5.3.2): the line starts
        with a §5.2 leading symbol, or the previous code line ends with a trailing symbol that is not one of T's
        own delimiters (`(` `[` `,` a lone `=` `:` `=>` end a previous line without continuing T)."""
        sf = self.sf
        if _starts_lead(sf, p):
            return True
        head = _logical_line_start(sf, p)
        while head > 0:
            prev = _logical_line_start(sf, head - 1)
            last = _last_solid(sf, prev, head - 1)
            if last >= 0:
                if not _ends_trail(sf, last, prev):
                    return False
                text = sf.code[prev:last + 1].rstrip()
                if text.endswith(("(", "[", ",", ":", "=>")) and not text.endswith(("?:", "::")):
                    return False
                if text.endswith("=") and not re.search(r"[=!<>+\-*/%&|^?]=$", text):
                    return False          # a lone "="
                return True
            head = prev
        return False

    # -- statements (§5.3.5, §5.3.7, §5.3.8) --

    def _statement(self, st: Statement) -> None:
        sf = self.sf
        code = sf.code
        text = code[st.start:st.end]
        if any(a <= st.start < b for a, b in self.excluded):
            return
        if st.multi:
            return              # §5.2: no statement-unit operator on a line holding two statements
        if sf.language == "ts":
            m = re.match(r"this\.updateData\(\s*\{", text)
            if m:
                brace = st.start + m.end() - 1
                close = matching(code, brace)
                if close >= 0 and re.fullmatch(r"\s*\)", code[close + 1:st.end]):
                    self._ts_elements(brace, close)
                return
        if self._write(st):
            return
        self._call(st)

    def _ts_elements(self, brace: int, close: int) -> None:
        sf = self.sf
        for a, b, comma_end in self._split_args(brace + 1, close):
            text = sf.code[a:b]
            m = re.match(r"([A-Za-z_$][\w$]*)\s*:", text)
            if m and not re.match(r"[A-Za-z_$][\w$]*\s*\(", text):
                vs, ve = self.trim(a + m.end(), b)
                if vs >= ve or self._has_function_literal(vs, ve):
                    continue
                self.add(Site(sf.path, a, b, "field_drop", self.text(a, b), "", False, "elem_ts",
                              elem_key=m.group(1), elem_value=(vs, ve), elem_end=comma_end))
                self._bool_literal(vs, ve)
            elif re.fullmatch(r"[A-Za-z_$][\w$]*", text):
                self.add(Site(sf.path, a, b, "field_drop", self.text(a, b), "", False, "elem_ts", elem_key=text,
                              elem_short=True, elem_end=comma_end))

    def _split_args(self, lo: int, hi: int) -> list[tuple[int, int, int]]:
        """The depth-0 comma-separated parts of (lo, hi): (start, end, past the comma and spaces)."""
        code = self.sf.code
        parts = []
        depth = 0
        start = lo
        for k in range(lo, hi + 1):
            ch = code[k] if k < hi else ","
            if k < hi and ch in "([{":
                depth += 1
            elif k < hi and ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                a, b = self.trim(start, k)
                if a < b:
                    past = k + 1 if k < hi else k
                    while past < hi and code[past] in " \t":
                        past += 1
                    parts.append((a, b, past if k < hi else b))
                start = k + 1
        return parts

    def _has_function_literal(self, a: int, b: int) -> bool:
        sf = self.sf
        c = sf.code[a:b]
        if sf.language == "ts":
            return "=>" in c or re.search(r"\bfunction\b", c) is not None
        depth = 0
        for ch in c:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif ch == "{" and depth == 0:
                return True
        return False

    def _bool_literal(self, vs: int, ve: int) -> None:
        sf = self.sf
        word = sf.code[vs:ve]
        if word in ("true", "false") and vs not in self.literals_done:
            self.literals_done.add(vs)
            self.add(Site(sf.path, vs, ve, "literal", word, "false" if word == "true" else "true"))

    def _declared_before(self, name: str, pos: int) -> bool:
        sf = self.sf
        f = sf.function_at(pos)
        if f is None:
            return False
        ahead = sf.code[f.body_open:pos]
        n = re.escape(name)
        if re.search(r"\b(?:val|var|let|const)\s+(?:\(\s*)?" + n + r"\b", ahead):
            return True
        if re.search(r"\bfor\s*\(?\s*(?:(?:val|var|let|const)\s+)?(?:case\s+let\s+)?\(?\s*" + n + r"\b", ahead):
            return True
        head = sf.code[f.decl_start:f.body_open]
        name_at = head.find(f.name)
        paren = head.find("(", max(0, name_at))
        if paren >= 0 and re.search(r"(?:^|[(,])\s*(?:[\w@]+\s+)*" + n + r"\s*[:?=,)]", head[paren:]):
            return True
        if re.search(r"\{\s*(?:\[[^\]]*\]\s*)?\(?\s*(?:\w+\s*(?::\s*[\w.<>?]+\s*)?,\s*)*" + n +
                     r"\b(?:\s*:\s*[\w.<>?]+)?(?:\s*,\s*\w+(?:\s*:\s*[\w.<>?]+)?)*\s*\)?\s*(?:->|\bin\b)", ahead):
            return True
        return False

    def _write(self, st: Statement) -> bool:
        """W-TS-2 / W-KT-2 / W-SW-1: field_drop of the statement, literal a of a true/false value."""
        sf = self.sf
        code = sf.code
        text = code[st.start:st.end]
        lang = sf.language
        m = re.match(r"((?:this|self)\.)?([A-Za-z_]\w*)((?:\.[A-Za-z_]\w*)*)\s*=(?![=>])", text)
        if m is None:
            return False
        lhs_end = st.start + m.end() - 1
        # "=" alone: not "+=", "!=", ">=" ...
        k = lhs_end - 1
        while k >= st.start and code[k] == " ":
            k -= 1
        if code[k] in "+-*/%!<>=&|^?:":
            return False
        prefix, first = m.group(1), m.group(2)
        if lang == "ts":
            if prefix != "this." or not first:
                return False
        elif lang == "kotlin":
            if prefix == "self.":
                return False
            if prefix is None and self._declared_before(first, st.start):
                return False
        else:
            if prefix == "this.":
                return False
            if self._declared_before(first, st.start):
                return False
        rs, re_ = self.trim(st.start + m.end(), st.end)
        if rs >= re_ or self._has_function_literal(rs, re_):
            return True
        self.add(Site(sf.path, st.start, st.end, "field_drop", self.text(st.start, st.end), "", False, "stmt",
                      semi_end=st.semi_end))
        self._bool_literal(rs, re_)
        return True

    def _call(self, st: Statement) -> None:
        sf = self.sf
        code = sf.code
        text = code[st.start:st.end]
        lang = sf.language
        m = re.match(r"(?:await\s+)?(?:try[?!]?\s+)?(?:await\s+)?"
                     r"((?:(?:this|self)\.)?[A-Za-z_$][\w$]*(?:[?!]?\.[A-Za-z_$][\w$]*)*)(\?)?\s*\(", text)
        if m is None:
            return
        callee = m.group(1)
        if callee.startswith("super.") or callee in ("super", "if", "while", "for", "switch", "return", "when",
                                                     "guard", "catch"):
            return
        if lang == "ts" and callee == "this.updateData":
            return
        if m.group(2) and lang != "swift":
            return
        paren = st.start + m.end() - 1
        close = matching(code, paren)
        if close < 0 or close + 1 != st.end:
            return
        if lang == "ts" and self._has_function_literal(paren, close):
            return
        if lang == "kotlin" and re.search(r"(?<![\w.])(?:it|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.copy\(", text):
            return
        if lang in ("kotlin", "swift"):
            if self._last_in_closure(st) or value_statement(sf, st):
                return
            f = sf.function_at(st.start)
            if lang == "swift" and f is not None and _returns_value(f, sf) and \
                    body_statement_count(sf, f.body_open, f.body_close) == 1:
                return
        last = re.split(r"[?!]?\.", callee)[-1]
        eq = last in _CANCEL_CALLS
        self.add(Site(sf.path, st.start, st.end, "call_drop", self.text(st.start, st.end), "", eq, "stmt",
                      semi_end=st.semi_end, rule="E5" if eq else None))

    def _last_in_closure(self, st: Statement) -> bool:
        sf = self.sf
        n = _innermost_block(sf, st.start)
        if n is None or sf.blocks[n].kind != "closure":
            return False
        if _first_solid(sf, st.semi_end, sf.blocks[n].close) >= 0:
            return False
        return _closure_result_counts(sf, n)

    def _kotlin_copies(self) -> None:
        sf = self.sf
        if sf.language != "kotlin":
            return
        code = sf.code
        for m in re.finditer(r"(?<![\w.])(it|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.copy\(", code):
            if not self.in_area(m.start()) or sf.line_of(m.start()) in self.multi_lines:
                continue
            paren = m.end() - 1
            close = matching(code, paren)
            if close < 0:
                continue
            receiver = m.group(1)
            for a, b, comma_end in self._split_args(paren + 1, close):
                am = re.match(r"([A-Za-z_]\w*)\s*=(?!=)", code[a:b])
                if am is None:
                    continue
                vs, ve = self.trim(a + am.end(), b)
                if vs >= ve or self._has_function_literal(vs, ve):
                    continue
                self.add(Site(sf.path, a, b, "field_drop", self.text(a, b), "", False, "elem_kt",
                              elem_key=am.group(1), elem_value=(vs, ve), receiver=receiver, elem_end=comma_end))
                self._bool_literal(vs, ve)

    def _returns(self) -> None:
        sf = self.sf
        for m in re.finditer(r"\breturn\s+(true|false)\b(?=\s*(?:;|\}|\n|$))", sf.code):
            if self.in_area(m.start(1)) and sf.line_of(m.start(1)) not in self.multi_lines:
                self._bool_literal(m.start(1), m.end(1))

    def _swift_patterns(self) -> None:
        """literal c (2): an integer directly inside the brackets of a Swift case / catch pattern."""
        sf = self.sf
        if sf.language != "swift":
            return
        code = sf.code
        for m in re.finditer(r"(?<![\w.])(case|catch)\b", code):
            if not self.in_area(m.start()):
                continue
            i = m.end()
            depth = 0
            while i < len(code):
                ch = code[i]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth < 0:
                        break
                elif depth == 0 and (ch in "{:=\n" or code.startswith("where", i)):
                    break
                elif depth == 1:
                    nm = re.match(r"(?<![\w.])([1-5]\d\d)\b", code[i:]) if not code[i - 1].isalnum() else None
                    if nm and i not in self.literals_done:
                        word = nm.group(1)
                        n = int(word)
                        self.literals_done.add(i)
                        self.add(Site(sf.path, i, i + 3, "literal", word, str(598 if n == 599 else n + 1)))
                        i += 3
                        continue
                i += 1

    def _visibility_strings(self) -> None:
        """literal b: "visible" / "gone" / "invisible" anywhere in range."""
        sf = self.sf
        swap = {"visible": "gone", "gone": "visible", "invisible": "visible"}
        for a, b, interp in sf.strings:
            if interp or not self.in_area(a) or (a, b) in self.literal_skip or a in self.literals_done:
                continue
            text = sf.source[a:b]
            m = re.fullmatch(r'(#*)("""|"|\'|`)(visible|gone|invisible)\2\1', text)
            if m is None:
                continue
            word = m.group(3)
            after = m.group(1) + m.group(2) + swap[word] + m.group(2) + m.group(1)
            self.literals_done.add(a)
            self.add(Site(sf.path, a, b, "literal", text, after))


def find_sites(sf: SourceFile, areas: list[tuple[int, int]]) -> list[Site]:
    """Every site of the file inside the areas (body ranges, exclusive), file order, D3 applied."""
    sites = _Finder(sf, areas).run()
    sites.sort(key=lambda s: (s.start, OPERATOR_RANK[s.operator], s.end))
    out: list[Site] = []
    seen: set[tuple] = set()
    for s in sites:
        k = (s.start, s.end, s.after)
        if k in seen:          # D3: the same range and after twice — the earlier operator stays
            continue
        seen.add(k)
        out.append(s)
    return _drop_overlaps(out)


def _drop_overlaps(sites: list[Site]) -> list[Site]:
    """A rewrite never crosses another (a safety net; the rules do not make such pairs)."""
    kept: list[Site] = []
    spans: list[tuple[int, int]] = []
    for s in sites:
        a, b = _node_span(s)
        if any(x < a < y < b or a < x < b < y for x, y in spans):
            continue
        kept.append(s)
        spans.append((a, b))
    return kept


# --- per pair: units, owners, ids, order, cap (§5.5, §5.6) ---


@dataclass
class Mutant:
    """One site as one pair sees it."""
    site: Site
    id: str
    owner: dict                 # {"kind", "name"}: the one the record shows (§5.5); the id may be made from another
    units: dict                 # unit -> min depth
    line: int
    column: int
    end_line: int
    end_column: int
    number: int = 0             # k (§6.1); 0 for skipped_equivalent and dropped ones
    status: str | None = None   # decided status; None = pending

    @property
    def operator(self) -> str:
        return self.site.operator

    @property
    def path(self) -> str:
        return self.site.path

    @property
    def depth(self) -> int:
        return min(self.units.values())

    def as_record(self) -> dict:
        return {"id": self.id, "path": self.site.path, "line": self.line, "column": self.column,
                "endLine": self.end_line, "endColumn": self.end_column, "owner": dict(self.owner),
                "operator": self.site.operator, "before": cut(self.site.before), "after": cut(self.site.after)}


def site_units(site: Site, scopes: list[Scope]) -> dict:
    out: dict[str, int] = {}
    for sc in scopes:
        if sc.body_open < site.start and site.end <= sc.body_close:
            if sc.unit not in out or sc.depth < out[sc.unit]:
                out[sc.unit] = sc.depth
    return out


def order_key(m: Mutant) -> tuple:
    """§5.6: path bytes, (line, column), operator order, id."""
    return (m.site.path.encode("utf-8"), m.line, m.column, OPERATOR_RANK[m.site.operator], m.id)


def owners(units: dict, vm_class: str | None, rank: dict) -> tuple[dict, dict]:
    """§5.5: (the owner the record shows, the owner the id is made from) of a site in these units. They differ where
    the ViewModel's class is a helper too: its methods' mutants show the method, and keep the helper's id."""
    helpers = sorted(u[len("helper:"):] for u in units if u.startswith("helper:"))
    methods = {u[len("method:"):]: d for u, d in units.items() if u.startswith("method:")}
    method = None
    if methods:
        low = min(methods.values())
        name = min((n for n, d in methods.items() if d == low), key=lambda n: (rank.get(n, len(rank)), n))
        method = {"kind": "method", "name": name}
    other = next((h for h in helpers if h != vm_class), None)
    shown = {"kind": "helper", "name": other} if other is not None else method or {"kind": "helper", "name": vm_class}
    return shown, {"kind": "helper", "name": helpers[0]} if helpers else method


def assign(pair_scopes: ScopePlan, sites_by_path: dict, method_order: list[str]) -> tuple[list[Mutant], bool]:
    """The pair's mutants (every site inside one of its scopes) in §5.6 order, and whether
    the 1,500 cap dropped any. method_order: the methods in run.expected order (owner ties)."""
    from .source_scan import to_record
    made: list[Mutant] = []
    id_owner: dict[int, dict] = {}   # id() of a mutant -> the owner its id is made from
    rank = {m: i for i, m in enumerate(method_order)}
    for path, scopes in pair_scopes.items():
        sf = pair_scopes.files.get(path)
        for s in sites_by_path.get(path, []):
            units = site_units(s, scopes)
            if not units:
                continue
            owner, of_id = owners(units, pair_scopes.vm_class, rank)
            line, col = to_record(sf.source, s.start)
            eline, ecol = to_record(sf.source, s.end)
            made.append(Mutant(s, "", owner, units, line, col, eline, ecol,
                               status="skipped_equivalent" if s.equivalent else None))
            id_owner[id(made[-1])] = of_id
    # occurrence within (path, the id's owner, operator, before) by (line, column)
    groups: dict[tuple, list[Mutant]] = {}
    for m in made:
        o = id_owner[id(m)]
        k = (m.site.path, o["kind"], o["name"], m.site.operator, cut(m.site.before))
        groups.setdefault(k, []).append(m)
    for k, items in groups.items():
        items.sort(key=lambda m: (m.line, m.column, m.end_line, m.end_column))
        for i, m in enumerate(items):
            m.id = mutant_id(k[0], k[1], k[2], k[3], k[4], i)
    capped = False
    live = [m for m in made if m.status != "skipped_equivalent"]
    if len(live) > SITE_CAP:
        live.sort(key=lambda m: (m.depth, m.site.path.encode("utf-8"), m.site.start))
        drop = {id(m) for m in live[SITE_CAP:]}
        made = [m for m in made if id(m) not in drop]
        capped = True
    made.sort(key=order_key)
    return made, capped


# --- numbering (§6.1) ---


def entry_functions(sf: SourceFile) -> list[FunctionExtent]:
    """The functions of a switched file that take an entry mark (§5.7 item 5)."""
    return [f for f in sf.functions if not _excluded_function(f, sf) and _entry_ok(f, sf)]


def number_sites(sites_by_path: dict, used: set) -> dict:
    """k for every non-equivalent site kept by some pair: (path bytes, start, operator order) from 1.
    used: id() of the sites at least one pair kept. Returns id(site) -> k."""
    flat = [s for p, sites in sites_by_path.items() for s in sites if id(s) in used and not s.equivalent]
    flat.sort(key=lambda s: (s.path.encode("utf-8"), s.start, OPERATOR_RANK[s.operator]))
    return {id(s): i for i, s in enumerate(flat, start=1)}


def number_entries(files: dict, switched: list[str]) -> dict:
    """n for the entry-marked functions of the switched files: (path bytes, decl_start) from 1.
    Returns (path, decl_start) -> n."""
    out = {}
    n = 0
    for path in sorted(switched, key=lambda p: p.encode("utf-8")):
        for f in sorted(entry_functions(files[path]), key=lambda f: f.decl_start):
            n += 1
            out[(path, f.decl_start)] = n
    return out


# --- one prepare: the sites of every pair, the numbers, the render and the recovery (§6.1, §7.6) ---

CONDITION_OPERATORS = ("guard_off", "cond_negate", "rel_swap", "logic_swap")

#: What a Kotlin build error says, for step 1 of 07 §7.6 (Board._by_message). Matched on K2's messages; one that
#: matches none of them is left to the steps as before.
_ERROR_KINDS = (
    ("nullable", re.compile(r"actual type is '[^']*\?'[^']*but '[^']*[^?']' was expected|[Ss]mart cast to '[^']*' is "
                            r"impossible|[Oo]nly safe \(\?\.\) or non-null asserted \(!!\.\) calls are allowed")),
    ("value", re.compile(r"actual type is '(?:Any\??|Unit|[^']*<(?:Any\??|Unit)>)'|'if' must have both main and 'else' "
                         r"branches")),
    ("syntax", re.compile(r"^[Ss]yntax error|\bExpecting\b")),
)


def error_kind(msg: str) -> str | None:
    """"nullable", "value", "syntax" or None (Board._by_message)."""
    for kind, rx in _ERROR_KINDS:
        if rx.search(msg or ""):
            return kind
    return None


RECOVER_PASSES = 3   # §7.6: "after 3 passes" (steps 1-3); 4 and 5 are step 4's two fallbacks


@dataclass
class PairMutants:
    """One pair's share of a prepare."""
    plan: ScopePlan
    mutants: list            # [Mutant], §5.6 order
    capped: bool


class Board:
    """Every pair of one engine prepare (one platform): files analysed once, sites detected once per file over the
    union of the pairs' scopes, k / n numbered once (§6.1). `render(paths, dropped)` and `recover(...)` serve the
    engines; `dropped` holds k (a mutant left out), -n (an entry mark left out) and record paths (a file put back
    to its original text)."""

    def __init__(self, plans: dict, method_orders: dict, work: Path = Path("."), swiftc_version=lambda: ""):
        self.work = Path(work)
        self.swiftc_version = swiftc_version          # read when rendering (the iOS engine fills it in prepare)
        self.files: dict[str, SourceFile] = {}
        areas: dict[str, list[tuple[int, int]]] = {}
        for plan in plans.values():
            for path, scopes in plan.items():
                self.files.setdefault(path, plan.files[path])
                areas.setdefault(path, []).extend((s.body_open, s.body_close) for s in scopes)
        self.sites: dict[str, list[Site]] = {p: find_sites(self.files[p], sorted(set(a))) for p, a in areas.items()}
        self.pairs: dict = {}
        used: set[int] = set()
        for key, plan in plans.items():
            mutants, capped = assign(plan, self.sites, method_orders.get(key, []))
            self.pairs[key] = PairMutants(plan, mutants, capped)
            used |= {id(m.site) for m in mutants}
        kept = {p: [s for s in sites if id(s) in used] for p, sites in self.sites.items()}
        self.switched = sorted((p for p, s in kept.items() if s), key=lambda p: p.encode("utf-8"))
        self.k_of = number_sites(kept, used)
        self.by_k = {k: s for p in kept for s in kept[p] for k in [self.k_of.get(id(s))] if k}
        self.n_of = number_entries(self.files, self.switched)
        self.by_n = {n: (p, f) for p in self.switched for f in self.files[p].functions
                     for n in [self.n_of.get((p, f.decl_start))] if n}
        self.rendered: dict[str, str] = {}

    def k(self, site: Site) -> int:
        return self.k_of.get(id(site), 0)

    def numbers_json(self, ids: dict) -> dict:
        """numbers.json (§6.1). ids: k -> {screen: id}."""
        return {"mutants": {str(k): {"path": s.path, "start": s.start, "end": s.end, "operator": s.operator,
                                     "ids": ids.get(k, {})} for k, s in sorted(self.by_k.items())},
                "entries": {str(n): {"path": p, "function": f.name} for n, (p, f) in sorted(self.by_n.items())}}

    def render(self, paths=None, dropped=None) -> dict:
        """{record path: switched text} of the switched files among `paths` (all when None). A path in `dropped`
        is left out (the engine keeps the original)."""
        dropped = dropped or set()
        out = {}
        for path in self.switched:
            if paths is not None and path not in paths:
                continue
            sf = self.files[path]
            if path in dropped:
                out[path] = sf.source
                self.rendered[path] = sf.source
                continue
            sites = [(s, self.k_of[id(s)]) for s in self.sites[path]
                     if id(s) in self.k_of and self.k_of[id(s)] not in dropped]
            entries = [(f, n) for f in entry_functions(sf) for n in [self.n_of[(path, f.decl_start)]]
                       if -n not in dropped]
            version = self.swiftc_version() if callable(self.swiftc_version) else self.swiftc_version
            text = render_schema(sf.source, sf.language, sites, entries, Switch(path, self.work, version or ""))
            out[path] = text
            self.rendered[path] = text
        return out

    # -- §7.6 --

    def _function_at_line(self, sf: SourceFile, line: int) -> FunctionExtent | None:
        best = None
        for f in sf.functions:
            if sf.line_of(f.decl_start) <= line <= sf.line_of(f.body_close):
                if best is None or f.body_open > best.body_open:
                    best = f
        return best

    def _live_sites(self, path: str, dropped: set) -> list[tuple[Site, int]]:
        return [(s, self.k_of[id(s)]) for s in self.sites.get(path, [])
                if id(s) in self.k_of and self.k_of[id(s)] not in dropped]

    def recover(self, errors, attempt: int, dropped=None):
        """The next `dropped` after a build that failed with `errors` (CompileError with record paths), or None to
        give up (§7.6). attempt 1-3: steps 1-3; 4: the files' entry marks too; 5: the files back to their original
        text; 6: None."""
        dropped = set(dropped or ())
        errors = [e for e in errors if e.path in self.files]
        if not errors or attempt > RECOVER_PASSES + 2:
            return None
        paths = sorted({e.path for e in errors}, key=lambda p: p.encode("utf-8"))
        if attempt == 1:
            for e in errors:
                dropped |= self._step1(e, dropped)
        elif attempt == 2:
            for e in errors:
                sf = self.files[e.path]
                f = self._function_at_line(sf, e.line)
                if f is None:
                    continue
                dropped |= {k for s, k in self._live_sites(e.path, dropped) if f.body_open < s.start < f.body_close}
                n = self.n_of.get((e.path, f.decl_start))
                if n:
                    dropped.add(-n)
        elif attempt == 3:
            for p in paths:
                dropped |= {k for _s, k in self._live_sites(p, dropped)}
        elif attempt == 4:
            for p in paths:
                dropped |= {-n for (q, _d), n in self.n_of.items() if q == p}
        else:
            dropped |= set(paths)
        return dropped

    def _by_message(self, e, dropped: set) -> set:
        """Step 1 by what the error says (Kotlin, 07 §7.6): the error's line often holds no site of its own, and the
        word under the column may be in no condition (`val ok = x != null` … `if (ok)` … `use(x)`), so without this the
        build goes to step 2 and takes the whole function.
        - a nullable value where a non-null one is expected (a lost smart cast): every condition site of the function
          before the error's line;
        - a value of type Any / Unit (or a generic of Any), or an if used as a value without its else: the statement
          sites (a dropped call or write) inside the innermost statement that holds the error;
        - a syntax error: every site inside that statement.
        Nothing else is matched here; what is left goes to step 2 as before."""
        sf = self.files[e.path]
        if sf.language != "kotlin":
            return set()
        kind = error_kind(e.msg)
        if kind is None:
            return set()
        line_start = sf.line_starts[e.line - 1] if e.line - 1 < len(sf.line_starts) else len(sf.source)
        live = self._live_sites(e.path, dropped)
        if kind == "nullable":
            f = self._function_at_line(sf, e.line)
            if f is None:
                return set()
            return {k for s, k in live if s.operator in CONDITION_OPERATORS and f.body_open < s.start < line_start}
        at = line_start + max(0, e.col - 1)
        f = sf.function_at(at)
        lo_f = f.body_open if f is not None else -1
        holders = [st for st in sf.statements if lo_f < st.start <= at < max(st.semi_end, st.end)]
        if not holders:
            return set()
        # the innermost statement that holds it: a line inside an argument list starts none, so for an error inside
        # `x.copy(a = if (…) {…})` that is the whole call; an enclosing try / if statement would take its siblings
        st = max(holders, key=lambda t: t.start)
        lo, hi = st.start, max(st.semi_end, st.end)
        return {k for s, k in live if lo <= s.start < hi and (kind == "syntax" or s.shape == "stmt")}

    def _step1(self, e, dropped: set) -> set:
        sf = self.files[e.path]
        out: set = set()
        for s, k in self._live_sites(e.path, dropped):
            a, b = _node_span(s)
            if sf.line_of(a) <= e.line <= sf.line_of(max(a, b - 1)):
                out.add(k)
        for f in entry_functions(sf):
            n = self.n_of.get((e.path, f.decl_start))
            if n and -n not in dropped and sf.line_of(f.body_open) == e.line:
                out.add(-n)
        # An expression (try / if / when / switch) starts on the line: the compiler may point at an expression whose
        # type changed, so the sites that give its value — a dropped last statement of a branch — go too, with the
        # sites on the line or alone (not every site inside it: step 2 is there when this guess is wrong). With
        # other sites on the line (`f(x ?: if (…) {…} else {…})`) they go together, or the value's site would stay
        # and step 2 would take the whole function.
        tails = set(value_tails(sf, e.line))
        if tails:
            out |= {k for s, k in self._live_sites(e.path, dropped) if s.shape == "stmt" and s.start in tails}
        # The identifier at the error, in the conditions before it in the same function (a smart cast lost behind a
        # wrapped condition) — with the sites on the line too: a line that has its own sites (`x.copy(name =
        # item.name)` with a field_drop) can still fail for the condition above it, and leaving that condition
        # would send the build to step 2 and take the whole function.
        text = self.rendered.get(e.path, sf.source).split("\n")
        if not (1 <= e.line <= len(text)):
            return out
        line = text[e.line - 1]
        at = max(0, min(len(line), e.col - 1))
        out |= self._by_message(e, dropped)
        words = list(re.finditer(r"\w+", line))
        # The word under the column; off a word, the one ending right before it (a receiver before ".", as
        # Kotlin points at the dot), else the next one.
        m = next((w for w in words if w.start() <= at < w.end()), None) \
            or next((w for w in words if w.end() == at), None) \
            or next((w for w in words if w.start() > at), None)
        if m is None:
            return out
        word = m.group(0)
        f = self._function_at_line(sf, e.line)
        if f is None:
            return out
        line_start = sf.line_starts[e.line - 1] if e.line - 1 < len(sf.line_starts) else len(sf.source)
        for s, k in self._live_sites(e.path, dropped):
            if s.operator not in CONDITION_OPERATORS or not (f.body_open < s.start < line_start):
                continue
            a, b = s.cond if s.cond else (s.start, s.end)
            if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", sf.source[a:b]):
                out.add(k)
        return out
