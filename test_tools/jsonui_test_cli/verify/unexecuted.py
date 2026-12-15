"""Branch arms the tests did not execute, and the extents they belong to (06 §11.5, §12).

The per-platform readers (`web_arms`, `android_arms`, `ios_arms`) turn one
tool's coverage into `Arm`s; `finish` is platform-neutral: it gives every arm
its owner, decides suppression and tags, counts per extent and builds the
record's `extents` and `unexecuted.branches`.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import record
from .source_scan import (
    Block,
    Extent,
    class_bodies,
    find_method,
    mask,
    member_functions,
    to_index,
    to_record,
)
from .source_scan import (
    blocks as scan_blocks,
)

EXTENSIONS = {"ts": (".ts", ".tsx"), "kotlin": (".kt", ".java"), "swift": (".swift",)}
#: Directories the source walks never enter (06 §9.3).
SKIP_DIRS = {"node_modules", "build", ".gradle", ".kotlin", "DerivedData", ".build", "Pods", "dist", ".next"}
EXCERPT_LIMIT = 200


@dataclass
class Arm:
    path: str                  # record path of the file
    start: int                 # index into the source (06 §12.0)
    end: int                   # exclusive
    kind: str                  # the record's kind
    precision: str             # "arm" | "line"
    count: int                 # 0 = not executed
    origin: str                # where it came from; the suppression rules read it
    contain_end: int | None = None   # end used only by the "contains" test of §12.5 step 5
    #: Arms of one branch (one web branchMap entry) share a group: separate paths of
    #: one branch, they never contain each other (§12.5 step 5). None: no group.
    group: str | None = None
    #: An expression arm (ternary-then / ternary-else / logical-rhs) whose end column was
    #: null: it does not contain arms starting on its own line (§12.5 step 5).
    open_end: bool = False


# --- the per-platform readers (filled in by the platform work) ---


def _web_range(source: str, loc) -> tuple[int, int] | None:
    """R(loc) of 06 §12.2: 0-based UTF-16 columns, end exclusive.

    vitest's v8 provider writes an end column as null (Infinity in its own
    data) when the source map has no place after the last character; that is
    read as the end of that line (trial W1 (e))."""
    if not isinstance(loc, dict):
        return None
    start, end = loc.get("start") or {}, loc.get("end") or {}
    if not isinstance(start.get("line"), int):
        return None
    a = to_index(source, start["line"], start.get("column") or 0, "utf16-0")
    if isinstance(end.get("line"), int):
        column = end.get("column")
        b = to_index(source, end["line"], column if isinstance(column, int) else 10 ** 9, "utf16-0")
    else:
        b = to_index(source, start["line"], 10 ** 9, "utf16-0")
    return a, b


def _open_end(loc) -> bool:
    """The end column was not given (null): the range was stretched to the line's end."""
    end = loc.get("end") if isinstance(loc, dict) else None
    return not (isinstance(end, dict) and isinstance(end.get("column"), int))


def _has_line(loc) -> bool:
    return isinstance(loc, dict) and isinstance((loc.get("start") or {}).get("line"), int)


def web_arms(path: str, source: str, value: dict) -> list[Arm]:
    """Arms of one file from its coverage-final.json value (06 §12.2)."""
    code = mask(source, "ts", tsx=path.endswith(".tsx"))
    branch_map = value.get("branchMap") or {}
    counts = value.get("b") or {}
    ids = sorted(branch_map, key=lambda k: (int(k) if str(k).isdigit() else 10 ** 9, str(k)))
    then_ranges = set()
    for bid in ids:
        bm = branch_map[bid]
        if isinstance(bm, dict) and bm.get("type") == "if":
            locs = bm.get("locations") or []
            r = _web_range(source, locs[0]) if locs else None
            if r is not None:
                then_ranges.add(r)
    out: list[Arm] = []

    def count(bid, i) -> int:
        c = counts.get(bid) or []
        return c[i] if i < len(c) and isinstance(c[i], int) else 0

    for bid in ids:
        bm = branch_map[bid]
        if not isinstance(bm, dict):
            continue
        first = len(out)
        _web_branch(bm, bid, path, source, code, count, then_ranges, out)
        for arm in out[first:]:
            arm.group = f"branchMap:{bid}"
    _web_catch_and_closures(path, source, code, value, out)
    return out


def _web_branch(bm, bid, path, source, code, count, then_ranges, out) -> None:
    """The arms of one branchMap entry (06 §12.2 step 1)."""
    kind, locs = bm.get("type"), bm.get("locations") or []
    if kind == "if" and locs:
        then = _web_range(source, locs[0])
        if then is None:
            return
        contain_end = None
        has_else = len(locs) > 1 and _has_line(locs[1])
        else_range = _web_range(source, locs[1]) if has_else else None
        if else_range is not None:
            k = else_range[0] - 1
            while k >= 0 and code[k].isspace():
                k -= 1
            if k >= 3 and code[k - 3:k + 1] == "else" and (k < 4 or not (code[k - 4].isalnum()
                                                                          or code[k - 4] == "_")):
                contain_end = k - 3
        out.append(Arm(path, then[0], then[1], "if-then", "arm", count(bid, 0), "if", contain_end))
        if else_range is not None:
            if else_range not in then_ranges:
                out.append(Arm(path, else_range[0], else_range[1], "if-else", "arm", count(bid, 1), "if"))
        else:
            head = _web_range(source, bm.get("loc")) or then
            line_end = to_index(source, source.count("\n", 0, head[0]) + 1, 10 ** 9, "utf16-0")
            out.append(Arm(path, head[0], line_end, "if-implicit-else", "arm", count(bid, 1), "if"))
    elif kind == "cond-expr":
        for i, arm_kind in ((0, "ternary-then"), (1, "ternary-else")):
            r = _web_range(source, locs[i]) if i < len(locs) else None
            if r is not None:
                out.append(Arm(path, r[0], r[1], arm_kind, "arm", count(bid, i), "cond-expr",
                               open_end=_open_end(locs[i])))
    elif kind == "binary-expr":
        for i in range(1, len(locs)):
            r = _web_range(source, locs[i])
            if r is not None:
                out.append(Arm(path, r[0], r[1], "logical-rhs", "arm", count(bid, i), "binary-expr",
                               open_end=_open_end(locs[i])))
    elif kind == "switch":
        for i, loc in enumerate(locs):
            r = _web_range(source, loc)
            if r is not None:
                arm_kind = "switch-default" if re.match(r"default\b", code[r[0]:]) else "switch-case"
                out.append(Arm(path, r[0], r[1], arm_kind, "arm", count(bid, i), "switch"))
    elif kind == "default-arg" and locs:
        r = _web_range(source, locs[0])
        if r is not None:
            out.append(Arm(path, r[0], r[1], "logical-rhs", "arm", count(bid, 0), "default-arg",
                           open_end=_open_end(locs[0])))


def _web_catch_and_closures(path, source, code, value, out) -> None:
    statements = value.get("statementMap") or {}
    s_counts = value.get("s") or {}
    starts = []
    for sid, loc in statements.items():
        r = _web_range(source, loc)
        if r is not None:
            starts.append((r[0], s_counts.get(sid) if isinstance(s_counts.get(sid), int) else 0))
    for b in scan_blocks(code, "ts"):
        if b.kind != "catch":
            continue
        inside = [c for st, c in starts if b.open <= st <= b.close]
        if inside:
            out.append(Arm(path, b.open, b.close + 1, "catch", "arm", max(inside), "catch"))

    fn_counts = value.get("f") or {}
    for fid, fn in (value.get("fnMap") or {}).items():
        if isinstance(fn, dict) and isinstance(fn.get("name"), str) and re.fullmatch(r"\(anonymous_\d+\)",
                                                                                     fn["name"]):
            r = _web_range(source, fn.get("loc"))
            if r is not None:
                c = fn_counts.get(fid)
                out.append(Arm(path, r[0], r[1], "closure", "arm", c if isinstance(c, int) else 0, "fn"))


_BLOCK_ARM_KINDS = ("if-then", "if-else", "switch-case", "switch-default", "catch", "closure")
_WHEN_ENTRY = re.compile(r"^\s*(?:else|[^{}]+?)\s*->\s*\S")


def android_arms(path: str, source: str, lines: dict, extents: list[Extent]) -> list[Arm]:
    """Arms of one file from its JaCoCo lines and the source blocks (06 §12.3). `lines` is {nr: (mi, ci, mb, cb)}."""
    code = mask(source, "kotlin")
    bl = scan_blocks(code, "kotlin")
    starts = [0] + [i + 1 for i, ch in enumerate(source) if ch == "\n"]

    def line_of(index: int) -> int:
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= index:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def line_range(n: int) -> tuple[int, int]:
        b = starts[n - 1]
        e = source.find("\n", b)
        e = len(source) if e < 0 else e
        first = b
        while first < e and source[first] in " \t":
            first += 1
        return first, e

    def L(n: int):
        return lines.get(n, (0, 0, 0, 0))

    def follows_else(b) -> bool:
        rest = code[b.close + 1:]
        return rest.lstrip().startswith("else")

    def if_of_else(b):
        """The if-then block that closes right before this else block's head (the same if statement)."""
        for q in bl:
            if q.parent == b.parent and q.close < b.head_start and not code[q.close + 1:b.head_start].strip():
                return q
        return None

    arms: list[Arm] = []
    cond_of: dict[int, list[int]] = {}   # id(arm) -> its condition lines
    no_else_if: dict[int, Arm] = {}      # condition line -> the if-then arm without an else
    seen: set = set()

    def add(arm: Arm, conds: list[int]) -> None:
        key = (arm.start, arm.end, arm.kind)
        if key in seen:
            return
        seen.add(key)
        arms.append(arm)
        cond_of[id(arm)] = conds

    for E in extents:
        inside = [b for b in bl if b.open >= E.start and b.close < E.end]
        # 1. multi-line blocks
        for b in inside:
            if b.kind not in _BLOCK_ARM_KINDS:
                continue
            lo, lc = line_of(b.open), line_of(b.close)
            if lc <= lo:
                continue
            body = [n for n in range(lo + 1, lc) if sum(L(n)[:2]) > 0]
            if not body:
                continue
            count = 1 if any(L(n)[1] > 0 for n in body) else 0
            conds: list[int] = []
            if b.kind == "if-then":
                conds = [line_of(b.head_start)]
            elif b.kind == "if-else":
                q = if_of_else(b)
                conds = [line_of(q.head_start)] if q is not None else []
            elif b.kind in ("switch-case", "switch-default"):
                conds = [line_of(b.head_start)] + ([line_of(bl[b.parent].head_start)] if b.parent is not None else [])
            arm = Arm(path, b.open, b.close + 1, b.kind, "arm", count, "block")
            add(arm, conds)
            if b.kind == "if-then" and not follows_else(b):
                no_else_if[line_of(b.head_start)] = arm
        # 2. one-line when entries, right under a switch-body block
        for S in inside:
            if S.kind != "switch-body":
                continue
            children = [c for c in bl if c.parent is not None and bl[c.parent] is S]
            for n in range(line_of(S.open) + 1, line_of(S.close)):
                b0, e0 = line_range(n)
                if any(c.open <= b0 <= c.close for c in children):
                    continue
                text = code[starts[n - 1]:e0]
                if not _WHEN_ENTRY.match(text) or text.rstrip().endswith("{"):
                    continue
                mi, ci = L(n)[:2]
                if mi + ci == 0:
                    continue
                kind = "switch-default" if text.lstrip().startswith("else") else "switch-case"
                add(Arm(path, b0, e0, kind, "arm", 1 if ci > 0 else 0, "entry"), [n, line_of(S.head_start)])
        # 3. and 4. lines
        block_arms = [a for a in arms if a.origin in ("block", "entry")]
        all_conds = {n for a in block_arms for n in cond_of[id(a)]}
        for n in range(line_of(E.start), line_of(max(E.start, E.end - 1)) + 1):
            mi, ci, mb, cb = L(n)
            b0, e0 = line_range(n)
            if mb > 0 and cb > 0:
                k = sum(1 for a in block_arms if a.count == 0 and n in cond_of[id(a)])
                if mb - k <= 0:
                    continue
                text = code[starts[n - 1]:e0]
                plain = not any(op in text for op in ("&&", "||", "?:", "?."))
                then = no_else_if.get(n)
                kind = "if-implicit-else" if plain and then is not None and then.count == 1 else "line-partial"
                add(Arm(path, b0, e0, kind, "line", 0, "line"), [])
            elif mb + cb > 0 and mb == 0 and n not in all_conds:
                add(Arm(path, b0, e0, "line-partial", "line", 1, "line"), [])
    return arms


_CLOSURE_MARK = re.compile(r"(fu|fU|fA)\d*_")
_IOS_BLOCK_ARMS = ("if-then", "if-else", "guard-else", "catch")


def _record_tag(name: str) -> str:
    """The record name's mark (06 §12.4): fu / fU / fA (the last one), vpfi, or body."""
    marks = _CLOSURE_MARK.findall(name or "")
    if marks:
        return marks[-1]
    if (name or "").endswith("vpfi"):
        return "vpfi"
    return "body"


def ios_arms(path: str, source: str, regions: list) -> list[Arm]:
    """Arms of one file from its llvm-cov regions (06 §12.4). `regions` are coverage.Region, indexes into source."""
    code = mask(source, "swift")
    bl = scan_blocks(code, "swift")
    by_open = {b.open: b for b in bl}
    arms: list[Arm] = []
    ternary_then: dict[str, list[Arm]] = {}
    for r in sorted(regions, key=lambda g: (g.start, g.end)):
        tag = _record_tag(r.record_name)
        before = code[:r.start].rstrip()
        kind, origin = None, "region"
        if r.first_in_record and tag in ("vpfi", "fA"):
            kind, origin = "closure", tag
        elif r.first_in_record and tag == "body":
            continue
        elif r.first_in_record and tag == "fU":
            kind, origin = "closure", "fU"
        elif r.first_in_record and tag == "fu":
            # an @autoclosure argument: an arm only as the right side of && / || / ?? (a fatalError, precondition or
            # assert message is not a branch anyone wrote; 06 §12.4, the I2 trial)
            if not before.endswith(("&&", "||", "??")):
                continue
            kind = "logical-rhs"
        elif r.start < len(code) and code[r.start] == "{":
            b = by_open.get(r.start)
            if b is None or b.kind not in _IOS_BLOCK_ARMS:
                continue
            kind = b.kind
        elif re.match(r"case\b", code[r.start:]):
            kind = "switch-case"
        elif re.match(r"default\b", code[r.start:]):
            kind = "switch-default"
        elif before.endswith("?") and not before.endswith("??"):
            kind = "ternary-then"
        elif before.endswith(":") and any(t.end <= len(before) - 1 for t in ternary_then.get(r.record_name, [])):
            kind = "ternary-else"
        else:
            continue
        arm = Arm(path, r.start, r.end, kind, "arm", r.count, origin)
        arms.append(arm)
        if kind == "ternary-then":
            ternary_then.setdefault(r.record_name, []).append(arm)
    # else-less if: the condition region right before the then block (06 §12.4)
    for t in [a for a in arms if a.kind == "if-then"]:
        b = by_open.get(t.start)
        if b is None or code[b.close + 1:].lstrip().startswith("else"):
            continue
        cond = next((c for c in regions if c.end <= t.start and not code[c.end:t.start].strip()
                     and re.search(r"\bif$", code[:c.start].rstrip())), None)
        if cond is None:
            continue
        if_at = len(code[:cond.start].rstrip()) - 2
        arms.append(Arm(path, if_at, t.start, "if-implicit-else", "arm", max(0, cond.count - t.count), "region"))
    return arms


# --- suppression and tags (06 §12.6) ---

_GENERATED_START = re.compile(r">>> GENERATED_([A-Z_]+)_START")
_GENERATED_END = re.compile(r">>> GENERATED_([A-Z_]+)_END")
_MARKER = re.compile(r"jsonui-verify:\s*ignore\s+(\S.*?)\s*(?:\*/)?\s*$")
_MARKER_BARE = re.compile(r"jsonui-verify:\s*ignore\s*(?:\*/)?\s*$")
_LOGGING = {
    "ts": re.compile(r"^(?:console\.(?:log|debug|info|warn|error|trace)\(|logger\.\w+\()"),
    "kotlin": re.compile(r"^(?:Log\.[vdiwe]\(|Timber\.\w+\(|println\(|[Ll]ogger\.\w+\()"),
    "swift": re.compile(r"^(?:print\(|debugPrint\(|NSLog\(|os_log\(|[Ll]ogger\.\w+\(|assert\(|"
                        r"assertionFailure\()"),
}
_UNREACHABLE = {
    "ts": re.compile(r"^(assertNever|unreachable)\("),
    "kotlin": re.compile(r"^(error|TODO)\("),
    "swift": re.compile(r"^(fatalError|preconditionFailure)\("),
}
_STRIP_PREFIX = re.compile(r"^(?:await |return |_ = )+")
_EARLY_EXIT = re.compile(r"^(?:return|break|continue)\b")
_BRANCH_SYNTAX = re.compile(r"\bif\b|\belse\b|\bwhen\b|->|\?:|&&|\|\||\bwhile\b|\bfor\b")
_SAFE_CALL = re.compile(r"\?\.|!!|\bas\?")
_WHEN_ENTRY = re.compile(r"^\s*(?:else|[^{}]+?)\s*->\s*(?=\S)")
_CASE_HEAD = re.compile(r"^\s*(?:case\b[^:]*:|default\s*:|[^{}]*?->)")
_INLINE = re.compile(r"\binline\b")


@dataclass
class _File:
    source: str
    code: str
    blocks: list[Block]
    line_starts: list[int]
    generated: bool
    regions: list[tuple[int, int, str]]   # (first line, last line, NAME) of marker regions

    def line_of(self, index: int) -> int:
        lo, hi = 0, len(self.line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.line_starts[mid] <= index:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    def line_text(self, line: int, code: bool = False) -> str:
        text = self.code if code else self.source
        start = self.line_starts[line - 1]
        end = text.find("\n", start)
        return text[start:len(text) if end < 0 else end]


def _prepare(source: str, language: str, path: str = "") -> _File:
    code = mask(source, language, tsx=path.endswith(".tsx"))
    starts = [0] + [m.end() for m in re.finditer(r"\n", source)]
    regions: list[tuple[int, int, str]] = []
    open_at: dict[str, int] = {}
    for i, line in enumerate(source.split("\n"), start=1):
        m = _GENERATED_START.search(line)
        if m:
            open_at.setdefault(m.group(1), i)
            continue
        m = _GENERATED_END.search(line)
        if m and m.group(1) in open_at:
            regions.append((open_at.pop(m.group(1)), i, m.group(1)))
    return _File(source, code, scan_blocks(code, language), starts, "@generated" in source[:400], regions)


def _matching(code: str, open_pos: int, opener: str, closer: str) -> int | None:
    depth = 0
    for j in range(open_pos, len(code)):
        if code[j] == opener:
            depth += 1
        elif code[j] == closer:
            depth -= 1
            if depth == 0:
                return j
    return None


def _body(arm: Arm, f: _File, language: str) -> str | None:
    """The arm's body text (masked), or None for arms without one."""
    if arm.kind in ("if-implicit-else", "line-partial"):
        return None
    code = f.code
    if arm.start < len(code) and code[arm.start] == "{":
        close = _matching(code, arm.start, "{", "}")
        return code[arm.start + 1:close if close is not None else arm.end]
    if language == "ts" and arm.kind == "if-then":
        m = re.compile(r"\s*if\s*\(").match(code, arm.start)
        if m:
            close = _matching(code, m.end() - 1, "(", ")")
            if close is not None:
                j = close + 1
                while j < len(code) and code[j] in " \t":
                    j += 1
                if j < len(code) and code[j] == "{":
                    end = _matching(code, j, "{", "}")
                    return code[j + 1:end if end is not None else arm.end]
                stop = j
                while stop < len(code) and code[stop] not in ";\n":
                    stop += 1
                return code[j:stop]
    text = code[arm.start:arm.end]
    if arm.kind in ("switch-case", "switch-default"):
        text = _CASE_HEAD.sub("", text, count=1)
        # A case body in braces: the body is what is inside them (§12.6).
        stripped = text.strip()
        if stripped.startswith("{"):
            lead = len(text) - len(text.lstrip())
            open_at = arm.end - len(text) + lead
            close = _matching(code, open_at, "{", "}")
            if close is not None and not code[close + 1:arm.end].strip(" \t\r\n;"):
                return code[open_at + 1:close]
    return text


def _statements(body: str) -> list[str]:
    """Statements split on ";" and on newlines outside brackets (a wrapped call is one, §12.6)."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in body:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        if ch == ";" or (ch == "\n" and depth == 0):
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip() and p.strip() not in ("{", "}")]


def _inside_inline_function(arm: Arm, f: _File) -> bool:
    for b in f.blocks:
        if b.kind == "func" and b.open < arm.start <= b.close and _INLINE.search(f.code[b.head_start:b.open]):
            return True
    return False


def judge(arm: Arm, f: _File, language: str) -> tuple[dict | None, list[str]]:
    """(suppressed, tags) of one arm (06 §12.6)."""
    body = _body(arm, f, language)
    stmts = _statements(body) if body is not None else []
    stripped = [_STRIP_PREFIX.sub("", s) for s in stmts]
    line = f.line_of(arm.start)

    logs = bool(stripped) and all(_LOGGING[language].match(s) for s in stripped)
    unreachable = _UNREACHABLE[language].match(stripped[0]) if stripped else None

    marker_reason = None
    bare_marker = False
    for ln in (line, line - 1):
        if ln < 1:
            continue
        text = f.line_text(ln)
        m = _MARKER.search(text)
        if m:
            marker_reason = m.group(1)
            break
        if _MARKER_BARE.search(text):
            bare_marker = True

    suppressed = None
    if f.generated:
        suppressed = {"rule": "generated", "reason": "the file is @generated"}
    else:
        for first, last, name in f.regions:
            if first <= line <= last:
                suppressed = {"rule": "generated", "reason": f"inside a GENERATED_{name} marker region"}
                break
    if suppressed is None:
        reason = _compiler_reason(arm, f, language)
        if reason:
            suppressed = {"rule": "compiler", "reason": reason}
    if suppressed is None and logs:
        suppressed = {"rule": "logging", "reason": "the arm only logs"}
    if suppressed is None and unreachable:
        suppressed = {"rule": "unreachable",
                      "reason": f"the arm cannot be reached by construction ({unreachable.group(1)})"}
    if suppressed is None and marker_reason:
        suppressed = {"rule": "marker", "reason": marker_reason}

    tags: list[str] = []
    if stmts and all(_EARLY_EXIT.match(s) for s in stmts):
        tags.append("early-exit")
    if stmts and (re.match(r"^throw\b", stmts[0]) or unreachable):
        tags.append("defensive")
    if logs:
        tags.append("logging")
    if bare_marker and not marker_reason:
        tags.append("marker-without-reason")
    return suppressed, tags


def _compiler_reason(arm: Arm, f: _File, language: str) -> str | None:
    if language == "ts":
        return "default argument" if arm.origin == "default-arg" else None
    if language == "swift":
        return {"vpfi": "property initializer", "fA": "default argument"}.get(arm.origin)
    if arm.origin == "line":
        text = f.line_text(f.line_of(arm.start), code=True)
        m = _WHEN_ENTRY.match(text)
        if m:
            text = text[m.end():]
        if not _BRANCH_SYNTAX.search(text):
            return "safe-call or cast nil arm" if _SAFE_CALL.search(text) else "no branch syntax on the line"
    if _inside_inline_function(arm, f):
        return "inline function body"
    return None


# --- owners, counts and the records (06 §12.5, §12.7) ---


def _excerpt(f: _File, line: int) -> str:
    return f.line_text(line).strip()[:EXCERPT_LIMIT]


def _position(arm: Arm, f: _File, which: str) -> dict:
    if arm.precision == "line":
        return {"line": f.line_of(arm.start), "column": None}
    line, column = to_record(f.source, arm.start if which == "start" else arm.end)
    return {"line": line, "column": column}


def finish(arms: list[Arm], extents: list[Extent], sources: dict[str, str],
           language: str, left_out=()) -> tuple[list[dict], list[dict], list[str]]:
    """(extents records, unexecuted.branches records, notes). left_out: (class, path, start, end) of the classes
    the app's launch alone ran (06 §11.6); their arms are counted on their own line, not as outside any extent."""
    files = {path: _prepare(src, language, path) for path, src in sources.items()}
    notes: list[str] = []

    # 1. owners
    owned: list[tuple[Arm, Extent]] = []
    outside = launch_only = 0
    for arm in arms:
        holders = [e for e in extents if e.path == arm.path and e.start <= arm.start < e.end]
        if not holders or arm.path not in files:
            if any(path == arm.path and start <= arm.start < end for _c, path, start, end in left_out):
                launch_only += 1
            else:
                outside += 1
            continue
        owner = min(holders, key=lambda e: (e.end_line - e.start_line, e.end - e.start))
        if arm.kind == "closure" and arm.end == owner.end:
            continue   # the extent's own body (an arrow-property method, a callback)
        owned.append((arm, owner))
    if outside:
        notes.append(f"arms outside any extent: {outside}")
    classes = {c for c, *_x in left_out}
    if classes:
        notes.append(f"ios: {len(classes)} class(es) touched only by the app's launch are left out "
                     f"({launch_only} branch arm(s))")

    # 2. suppression for every arm; 3. an executed closure is not an arm
    judged: list[tuple[Arm, Extent, dict | None, list[str]]] = []
    for arm, owner in owned:
        if arm.kind == "closure" and arm.count > 0:
            continue
        suppressed, tags = judge(arm, files[arm.path], language)
        judged.append((arm, owner, suppressed, tags))

    # 4. totals: identical ranges count once (the first made), except an if's
    # then arm and its implicit else, which are two paths even on one range.
    total: dict[int, int] = {}
    counted: set[int] = set()
    seen_range: set[tuple] = set()
    for arm, owner, suppressed, _tags in judged:
        # Arms of different precision are counted apart too (an Android when entry and its line).
        key = (arm.path, arm.start, arm.end, arm.precision,
               arm.kind if arm.kind in ("if-then", "if-implicit-else") else None)
        if key in seen_range:
            continue
        seen_range.add(key)
        if suppressed is None:
            total[id(owner)] = total.get(id(owner), 0) + 1
            counted.add(id(arm))

    # 5. unexecuted arms inside another unexecuted arm are dropped
    zero = [j for j in judged if j[0].count == 0]
    kept: list[tuple[Arm, Extent, dict | None, list[str]]] = []
    seen_zero: set[tuple[str, int, int]] = set()
    for j in zero:
        arm = j[0]
        key = (arm.path, arm.start, arm.end)
        if key in seen_zero:
            continue
        inside = False
        for other in zero:
            b = other[0]
            if b is arm or b.path != arm.path or (b.start, b.end) == (arm.start, arm.end) \
                    or (b.group is not None and b.group == arm.group):
                continue
            if b.open_end and b.kind in ("ternary-then", "ternary-else", "logical-rhs") \
                    and files[b.path].line_of(b.start) == files[arm.path].line_of(arm.start):
                continue
            if b.start <= arm.start and arm.end <= (b.contain_end if b.contain_end is not None else b.end):
                inside = True
                break
        if inside:
            continue
        seen_zero.add(key)
        kept.append(j)

    # 6. unexecuted counts, among the arms step 4 counted (armsUnexecuted <= armsTotal)
    unexecuted: dict[int, int] = {}
    for arm, owner, suppressed, _tags in kept:
        if suppressed is None and id(arm) in counted:
            unexecuted[id(owner)] = unexecuted.get(id(owner), 0) + 1

    # 7. branch records
    rows = []
    for arm, owner, suppressed, tags in kept:
        f = files[arm.path]
        start = _position(arm, f, "start")
        end = _position(arm, f, "end")
        if arm.precision == "line":
            end = {"line": start["line"], "column": None}
        rows.append({"path": arm.path, "start": start, "end": end, "kind": arm.kind, "precision": arm.precision,
                     "excerpt": _excerpt(f, start["line"]),
                     "owner": {"kind": owner.kind, "name": owner.name},
                     "tags": tags, "suppressed": suppressed})
    rows.sort(key=lambda r: (r["path"].encode("utf-8"), r["start"]["line"], r["start"]["column"] or 0))
    occurrence: dict[tuple, int] = {}
    branches = []
    for r in rows:
        key = (r["path"], r["owner"]["kind"], r["owner"]["name"], r["kind"], r["excerpt"])
        n = occurrence.get(key, 0)
        occurrence[key] = n + 1
        branches.append({"id": record.branch_id(r["path"], r["owner"]["kind"], r["owner"]["name"], r["kind"],
                                                r["excerpt"], n), **r})

    extent_rows = [{"path": e.path, "owner": {"kind": e.kind, "name": e.name}, "startLine": e.start_line,
                    "endLine": e.end_line, "contracted": e.contracted, "armsTotal": total.get(id(e), 0),
                    "armsUnexecuted": unexecuted.get(id(e), 0)} for e in extents]
    extent_rows.sort(key=lambda r: (r["path"].encode("utf-8"), r["startLine"]))
    return extent_rows, branches, notes


# --- which extents a record carries (06 §11.5) ---

_CLASS_DECL = {
    "ts": re.compile(r"\bclass\s+(\w+)"),
    "kotlin": re.compile(r"\b(?:class|object)\s+(\w+)"),
    "swift": re.compile(r"\b(?:class|struct|enum|actor)\s+(\w+)"),
}
_SWIFT_EXTENSION = re.compile(r"\bextension\s+(\w+)")


def walk_sources(roots, language: str):
    """Regular files under the roots with the language's extensions, skipping build folders."""
    exts = EXTENSIONS[language]
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(filenames):
                if name.endswith(exts):
                    p = Path(dirpath) / name
                    if p.is_file():
                        yield p


def _declared_classes(f: _File, language: str) -> list[tuple[str, Block]]:
    out = []
    for b in f.blocks:
        if b.kind != "type":
            continue
        m = _CLASS_DECL[language].search(f.code[b.head_start:b.open])
        if m and m.group(1) == b.name:
            out.append((b.name, b))
    return out


@dataclass
class ExtentInputs:
    """What `collect_extents` reads (all paths absolute)."""
    screen: str
    platform: str
    language: str
    repo_root: str
    spec: dict | None                 # the screen's merged spec (None for _app)
    viewmodel_files: list[Path]       # 06 §9.3 "ViewModel のファイル"
    implementation_files: list[Path]  # the run's implementation inputs
    coverage_files: list[Path]        # files in the coverage report
    source_roots: tuple[Path, ...]
    unit_targets: list[str]           # this record's unitContracts targets (app targets for _app)
    app_targets: list[str]            # targets of the app contracts specs
    method_extents: dict              # test.verify.<p>.methodExtents.<screen>
    narrowing: object | None = None   # iOS: ios_launch.Narrowing, which classes not in the spec stay (06 §11.6)


def collect_extents(ctx: ExtentInputs, notes: list[str]) -> tuple[list[Extent], dict[str, str]]:
    """The extents of one record and the sources they were read from ({record path: text})."""
    sources: dict[str, str] = {}
    files: dict[str, _File] = {}

    def load(p: Path) -> tuple[str, _File] | None:
        try:
            rel = record.record_path(p, ctx.repo_root)
        except ValueError:
            return None
        if rel not in files:
            try:
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                return None
            sources[rel] = text
            files[rel] = _prepare(text, ctx.language, rel)
        return rel, files[rel]

    # Extents only inside this run's implementation files (06 §11.5): a file the
    # run did not execute is not in inputs.files, and the record would be refused.
    implementation: set[str] = set()
    for p in ctx.implementation_files:
        try:
            implementation.add(record.record_path(p, ctx.repo_root))
        except (ValueError, OSError):
            pass

    excluded: set[str] = set()
    if ctx.screen != "_app" and ctx.app_targets:
        for p in [*ctx.viewmodel_files, *ctx.implementation_files]:
            got = load(p)
            if got and any(n in ctx.app_targets for n, _b in _declared_classes(got[1], ctx.language)):
                excluded.add(got[0])

    out: list[Extent] = []
    vm_class = None
    if ctx.screen != "_app" and ctx.spec is not None:
        name = (ctx.spec.get("metadata") or {}).get("name")
        vm_class = f"{name}ViewModel" if isinstance(name, str) and name else None
    if vm_class:
        contracts = list(((ctx.spec.get("branchContracts") or {}).get("methods") or {}).keys())
        vm_methods = [m for m in ((ctx.spec.get("dataFlow") or {}).get("viewModel") or {}).get("methods") or []
                      if isinstance(m, dict) and isinstance(m.get("name"), str)]
        params = {m["name"]: (len(m["params"]) if isinstance(m.get("params"), list) else None)
                  for m in vm_methods}
        for p in ctx.viewmodel_files:
            got = load(p)
            if got is None or got[0] in excluded or got[0] not in implementation:
                continue
            rel, f = got
            if not class_bodies(f.blocks, vm_class, ctx.language):
                notes.append(f"no class {vm_class} in {rel}")
                continue
            members = member_functions(f.source, f.code, f.blocks, vm_class, ctx.language)
            used: set[tuple[int, int]] = set()
            for key in contracts:
                e = find_method(members, f.source, f.code, f.blocks, vm_class, ctx.language, key,
                                params.get(key), ctx.method_extents.get(key), notes=notes)
                if e is None:
                    if ctx.language != "ts":
                        notes.append(f"no source extent for {key} on {ctx.platform} — declare "
                                     f"test.verify.{ctx.platform}.methodExtents.{ctx.screen}.{key}")
                    else:
                        # web reads no methodExtents, so the note names the method only (06 §11.4).
                        notes.append(f"no source extent for {key} on web")
                    continue
                used.add((e.start, e.end))
                out.append(Extent(key, "method", e.start_line, e.end_line, e.start, e.end, e.via, rel, True))
            for m in vm_methods:
                key = m["name"]
                if key in contracts:
                    continue
                e = find_method(members, f.source, f.code, f.blocks, vm_class, ctx.language, key,
                                params.get(key), ctx.method_extents.get(key), notes=notes)
                if e is None or (e.start, e.end) in used:
                    continue
                used.add((e.start, e.end))
                out.append(Extent(key, "method", e.start_line, e.end_line, e.start, e.end, e.via, rel, False))
            for e in members:
                if (e.start, e.end) in used or e.name in ("init", "deinit", "constructor"):
                    continue
                used.add((e.start, e.end))
                out.append(Extent(e.name, "method", e.start_line, e.end_line, e.start, e.end, e.via, rel, False))

    # Classes the spec names.
    named: dict[str, bool] = {}
    for t in ctx.unit_targets:
        named[t] = True
    if ctx.screen != "_app" and ctx.spec is not None:
        flow = ctx.spec.get("dataFlow") or {}
        for group in ("useCases", "repositories"):
            for item in flow.get(group) or []:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    named.setdefault(item["name"], False)
    exts = EXTENSIONS[ctx.language]
    taken: set[tuple[str, int, int]] = set()
    for t, contracted in named.items():
        if t == vm_class:
            continue
        candidates = [p for p in ctx.coverage_files if p.name in tuple(t + e for e in exts)]
        if not candidates:
            candidates = [p for p in walk_sources(ctx.source_roots, ctx.language)
                          if p.name in tuple(t + e for e in exts)]
        for p in candidates:
            got = load(p)
            if got is None or got[0] in excluded or got[0] not in implementation:
                continue
            rel, f = got
            for b in class_bodies(f.blocks, t, ctx.language):
                taken.add((rel, b.head_start, b.close + 1))
                out.append(Extent(t, "helper", f.line_of(b.head_start), f.line_of(b.close), b.head_start,
                                  b.close + 1, "class", rel, contracted))

    # Classes no spec names, declared in the run's implementation files. A swift
    # extension is no declaration: it joins a type declared in those files only.
    loaded = [(p, *got) for p, got in ((p, load(p)) for p in ctx.implementation_files)
              if got and got[0] not in excluded]
    declared_here = {name for _p, _rel, f in loaded for name, _b in _declared_classes(f, ctx.language)}
    unnamed: dict[str, list[tuple[Path, str, _File, Block, bool]]] = {}
    for p, rel, f in loaded:
        found = [(name, b, True) for name, b in _declared_classes(f, ctx.language)]
        if ctx.language == "swift":
            for b in f.blocks:
                m = _SWIFT_EXTENSION.search(f.code[b.head_start:b.open]) if b.kind == "type" else None
                if m and m.group(1) == b.name and b.name in declared_here:
                    found.append((b.name, b, False))
        for name, b, declaration in found:
            if name == vm_class or name in named or (rel, b.head_start, b.close + 1) in taken:
                continue
            taken.add((rel, b.head_start, b.close + 1))
            unnamed.setdefault(name, []).append((p, rel, f, b, declaration))
    for name, parts in unnamed.items():
        # 06 §11.6: a class the app's launch alone ran gets no extent (its arms are counted apart in finish)
        spans = [(rel, record.canonical_path(p), b.head_start, b.close + 1,
                  declaration and ctx.narrowing.is_entry_type(f.code, b.head_start, b.open))
                 for p, rel, f, b, declaration in parts if rel in implementation] if ctx.narrowing else []
        if spans and not ctx.narrowing.keep(name, spans):
            continue
        for _p, rel, f, b, _declaration in parts:
            out.append(Extent(name, "helper", f.line_of(b.head_start), f.line_of(b.close), b.head_start,
                              b.close + 1, "class", rel, False))
    out = [e for e in out if e.path in implementation]
    out.sort(key=lambda e: (e.path.encode("utf-8"), e.start_line, e.start))
    return out, sources
