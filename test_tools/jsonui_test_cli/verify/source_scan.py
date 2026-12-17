"""Source-only scanning: masking, brace blocks, member functions (06 §11, §12.0).

Works without coverage, so `verify mutate` (L2) uses it as well. Languages:
"ts" (web), "kotlin" (Android), "swift" (iOS). Every position is an index
into the Python string (a code point offset); `to_index` / `to_record`
convert from and to the units the measuring tools and the record use.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import lru_cache

LANGUAGES = ("ts", "kotlin", "swift")
LANGUAGE_OF = {"web": "ts", "android": "kotlin", "ios": "swift"}


# --- positions (06 §12.0) ---


@lru_cache(maxsize=16)
def _line_starts(source: str) -> tuple[int, ...]:
    """The index where each line starts (line n at [n - 1]), built once per source.

    A coverage export asks for the position of every region of a file: counting the
    newlines from the top of the file for each one was quadratic in the file's length
    (06 §12.0). Kept for the last few sources: a hit costs the string's cached hash and
    an identity check, as the callers pass the same string for every region of a file."""
    starts = [0]
    find = source.find
    nl = find("\n")
    while nl >= 0:
        starts.append(nl + 1)
        nl = find("\n", nl + 1)
    return tuple(starts)


def _line_bounds(source: str, line: int) -> tuple[int, int] | None:
    """(start, end) of a 1-based line; end is the index of its newline (or len)."""
    starts = _line_starts(source)
    if line < 1 or line > len(starts):
        return None
    start = starts[line - 1]
    return start, (starts[line] - 1 if line < len(starts) else len(source))


def to_index(source: str, line: int, column: int, unit: str) -> int:
    """unit: "utf16-0" (0-based UTF-16 code units), "utf16-1", "utf8-1" (1-based UTF-8 bytes).
    A column past the end of its line lands on that line's newline."""
    if unit not in ("utf16-0", "utf16-1", "utf8-1"):
        raise ValueError(f"not a position unit: {unit!r}")
    bounds = _line_bounds(source, line)
    if bounds is None:
        return len(source)
    start, end = bounds
    target = column if unit == "utf16-0" else column - 1
    acc = 0
    for i in range(start, end):
        if acc >= target:
            return i
        ch = source[i]
        if unit == "utf8-1":
            acc += len(ch.encode("utf-8", errors="surrogatepass"))
        else:
            acc += 2 if ord(ch) > 0xFFFF else 1
    return end


def to_record(source: str, index: int) -> tuple[int, int]:
    """(line, 1-based UTF-16 column) of an index."""
    index = max(0, min(index, len(source)))
    starts = _line_starts(source)
    line = bisect_right(starts, index)
    start = starts[line - 1]
    units = sum(2 if ord(ch) > 0xFFFF else 1 for ch in source[start:index])
    return line, units + 1


# --- masking (06 §11.1) ---

_REGEX_PREV_CHARS = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_PREV_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new"}


def mask(source: str, language: str, *, tsx: bool = False) -> str:
    """The source with every character inside a string literal or a comment
    replaced by a space (newlines kept). Same length as source. tsx: the file is
    .tsx, where a "/" right after "<" closes a JSX tag and starts no regex."""
    if language == "ts":
        return _mask_ts(source, tsx)
    if language not in ("kotlin", "swift"):
        raise ValueError(f"not a language: {language!r}")
    from ..branch_spec import _prefer_sibling_jui_cli
    _prefer_sibling_jui_cli()
    from jui_cli.core import class_scope
    flags = class_scope._mask(source, language)
    return "".join(" " if f and ch != "\n" else ch for ch, f in zip(source, flags))


def _mask_ts(source: str, tsx: bool = False) -> str:
    """The TypeScript mask: the positions `_mask_ts_flags` marks, blanked (newlines kept; 07 §1.2)."""
    flags = _mask_ts_flags(source, tsx)
    return "".join(" " if f and ch != "\n" else ch for ch, f in zip(source, flags))


def _regex_may_start(code: list[str], i: int, tsx: bool = False) -> bool:
    """Does a "/" at i start a regular expression literal (06 §11.1 rule 2)?"""
    k = i - 1
    while k >= 0 and code[k] in " \t\r":
        k -= 1
    if k < 0 or code[k] == "\n":
        return True
    if tsx and code[k] == "<":
        return False   # a JSX closing tag, </p>
    if code[k] in _REGEX_PREV_CHARS:
        return True
    if code[k].isalnum() or code[k] in "_$":
        j = k
        while j >= 0 and (code[j].isalnum() or code[j] in "_$"):
            j -= 1
        return "".join(code[j + 1:k + 1]) in _REGEX_PREV_WORDS
    return False


def _regex_end(source: str, i: int) -> int | None:
    """End (exclusive, flags included) of the regex literal starting at i, on the same line."""
    n = len(source)
    j = i + 1
    in_class = False
    while j < n and source[j] != "\n":
        ch = source[j]
        if ch == "\\":
            j += 2
            continue
        if in_class:
            if ch == "]":
                in_class = False
        elif ch == "[":
            in_class = True
        elif ch == "/":
            j += 1
            while j < n and "a" <= source[j] <= "z":
                j += 1
            return j
        j += 1
    return None


# --- blocks (06 §11.2) ---


@dataclass
class Block:
    open: int                # position of "{"
    close: int               # position of the matching "}"
    parent: int | None       # index of the enclosing block
    head_start: int          # first character of the head
    kind: str
    name: str | None         # for func and type


_CONT_PREV = (",", "&&", "||", "(", "[", "=", "+", "-", "*", "/", "?", ":", "->", "?:", "??", ".")
_CONT_REST = (".", "?.", "&&", "||", "?:", "??", "?", ":", ",", ")", "]", "+", "-", "*", "/", "->")

_KOTLIN_FUNC = re.compile(
    r"^(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|protected|internal|override|open|final|suspend|inline"
    r"|operator|infix|tailrec|abstract)\s+)*fun\s+(?:<[^>]+>\s*)?(?:[\w.<>?, ]+\.)?(\w+)\s*\(")
_SWIFT_MODS = r"(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|fileprivate|internal|open|final|override|static" \
              r"|class|mutating|nonisolated)\s+)*"
_SWIFT_FUNC = re.compile("^" + _SWIFT_MODS + r"func\s+(\w+)\s*(?:<[^>]+>)?\s*\(")
_SWIFT_INIT = re.compile("^" + _SWIFT_MODS + r"(init|deinit)\b")
_TS_METHOD = re.compile(
    r"^(?:(?:public|private|protected|static|async|override|abstract)\s+)*(?:(?:get|set)\s+)?(#?\w+)\s*"
    r"(?:<[^>]*>)?\s*\(")
_TS_ARROW = re.compile(
    r"^(?:(?:public|private|protected|static|readonly)\s+)*(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?\([^)]*\)\s*"
    r"(?::[^=]+)?=>$")
_TS_FUNCTION = re.compile(r"\bfunction\s+(\w+)\s*\(")
_TS_NOT_METHOD = {"if", "for", "while", "switch", "catch", "return", "function"}
_TYPE_DECL = {
    "kotlin": re.compile(r"\b(?:class|object|interface)\s+(\w+)"),
    "swift": re.compile(r"\b(?:class|struct|enum|extension|actor|protocol)\s+(\w+)"),
    "ts": re.compile(r"\b(?:class|interface|enum|namespace)\s+(\w+)"),
}
_COMPANION = re.compile(r"\bcompanion\s+object\b")
_IF_HEAD = re.compile(r"(?:^|[=(,]\s*|\breturn\s+|->\s*|\bcase\b[^:]*:\s*|\bdefault\s*:\s*)if\b", re.DOTALL)
_KOTLIN_WHEN = re.compile(r"(?:^|[=(,]\s*|\breturn\s+|->\s*)when\b", re.DOTALL)
_SWITCH_HEAD = re.compile(r"(?:^|\bcase\b[^:]*:\s*|\bdefault\s*:\s*)switch\b", re.DOTALL)


def _matching_open(code: str, close_pos: int) -> int | None:
    depth = 0
    for k in range(close_pos, -1, -1):
        if code[k] == "}":
            depth += 1
        elif code[k] == "{":
            depth -= 1
            if depth == 0:
                return k
    return None


def _ts_type_braces(code: str, open_pos: int, close_pos: int, classifying: int | None = None) -> bool:
    """Are these braces a TypeScript type literal (06 §11.2 step 2, the ts rule)? The next
    character after "}" is one of > ) , | & [ (or the "{" being classified), and what comes
    before "{" is one of : < , | & ( [ =>, or the word extends or keyof. After "=>" the next
    character must be one of > | & [ (or the "{" being classified): ) and , there would take an
    arrow function's body passed as an argument for a type."""
    j = open_pos - 1
    while j >= 0 and code[j].isspace():
        j -= 1
    arrow = j >= 1 and code[j - 1:j + 1] == "=>"
    before = arrow or (j >= 0 and code[j] in ":<,|&([")
    if not before:
        for word in ("extends", "keyof"):
            n = len(word)
            if j >= n - 1 and code[j - n + 1:j + 1] == word and (
                    j < n or not (code[j - n].isalnum() or code[j - n] == "_")):
                before = True
                break
    if not before:
        return False
    k = close_pos + 1
    while k < len(code) and code[k].isspace():
        k += 1
    after = ">|&[" if arrow else ">),|&["
    if k < len(code) and (code[k] in after or (classifying is not None and k == classifying)):
        return True
    # An arrow property's return type: `parse = (s: string): { ok: boolean } => { … }`.
    return j >= 0 and code[j] == ":" and code[k:k + 2] == "=>"


def _head_start(code: str, open_pos: int, language: str | None = None) -> int:
    """Where the statement before the "{" at open_pos starts (06 §11.2 step 2)."""
    depth = 0
    pos = open_pos - 1
    while pos >= 0:
        ch = code[pos]
        if language == "ts" and depth == 0 and ch == "}":
            match = _matching_open(code, pos)
            if match is not None and _ts_type_braces(code, match, pos, open_pos):
                pos = match - 1
                continue
        if ch in ")]":
            depth += 1
        elif ch in "([":
            if depth >= 1:
                depth -= 1
            else:
                return pos + 1
        elif depth == 0 and ch in "{};":
            return pos + 1
        elif depth == 0 and ch == "\n":
            line_start = code.rfind("\n", 0, pos) + 1
            prev = code[line_start:pos].rstrip()
            rest = code[pos + 1:open_pos].lstrip()
            if not prev:
                return pos + 1
            if prev.endswith(_CONT_PREV) or rest.startswith(_CONT_REST) or re.match(r"where\b", rest):
                pos -= 1
                continue
            return pos + 1
        pos -= 1
    return 0


def _func_name(text: str, language: str, parent_kind: str | None) -> str | None:
    if language == "kotlin":
        m = _KOTLIN_FUNC.search(text)
        if m is None or not _kotlin_block_body(text, m.end() - 1):
            return None
        return m.group(1)
    if language == "swift":
        m = _SWIFT_FUNC.search(text)
        if m:
            return m.group(1)
        m = _SWIFT_INIT.search(text)
        return m.group(1) if m else None
    if parent_kind == "type":
        m = _TS_METHOD.search(text)
        if m and m.group(1) not in _TS_NOT_METHOD:
            return m.group(1)
        m = _TS_ARROW.search(text)
        if m:
            return m.group(1)
    m = _TS_FUNCTION.search(text)
    return m.group(1) if m else None


def _kotlin_block_body(text: str, paren: int) -> bool:
    """The "{" after this head is the function's own body: the parameter list closes in the head, and no "=" at
    depth 0 follows it (`fun f(): T =\n  xs.map { … }` is an expression body whose first lambda's "{" ends the head,
    and `fun f(block: () -> Unit = {})`'s "{}" is a default argument's lambda)."""
    depth = 0
    close = None
    for j in range(paren, len(text)):
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            depth -= 1
            if depth == 0:
                close = j
                break
    if close is None:
        return False
    depth = 0
    for j in range(close + 1, len(text)):
        ch = text[j]
        if ch in "(<[":
            depth += 1
        elif ch in ")>]" and depth > 0 and not (ch == ">" and text[j - 1] == "-"):
            depth -= 1
        elif ch == "=" and depth == 0 and text[j + 1:j + 2] != "=" and text[j - 1:j] not in ("!", "<", ">", "="):
            return False
    return True


def _classify(text: str, language: str, parent_kind: str | None) -> tuple[str, str | None]:
    def has(pattern: str) -> bool:
        return re.search(pattern, text, re.DOTALL) is not None

    if has(r"^else\s+if\b"):
        return "if-then", None
    if has(r"^else$"):
        return "if-else", None
    if language == "swift" and has(r"^guard\b.*\belse$"):
        return "guard-else", None
    if has(r"\belse$"):
        return "if-else", None
    if language == "kotlin" and has(r"->$") and parent_kind == "switch-body":
        return ("switch-default" if has(r"^else\s*->$") else "switch-case"), None
    if _IF_HEAD.search(text):
        return "if-then", None
    if (language == "kotlin" and _KOTLIN_WHEN.search(text)) or (language != "kotlin" and _SWITCH_HEAD.search(text)):
        return "switch-body", None
    if has(r"^(?:for|while)\b") or (language == "swift" and has(r"^repeat$")) \
            or (language != "swift" and has(r"^do$")):
        return "loop", None
    if has(r"^try$") or (language == "swift" and has(r"^do$")):
        return "try-body", None
    if has(r"^catch\b"):
        return "catch", None
    if has(r"^finally$"):
        return "finally", None
    name = _func_name(text, language, parent_kind)
    if name is not None:
        return "func", name
    m = _TYPE_DECL[language].search(text)
    if m:
        return "type", m.group(1)
    if language == "kotlin" and _COMPANION.search(text):
        return "type", "Companion"
    if parent_kind == "type":
        return "member", None
    return "closure", None


def blocks(code: str, language: str) -> list[Block]:
    """Every matched "{ … }" of the masked code, in order of "{", kinds decided outside in."""
    if language not in LANGUAGES:
        raise ValueError(f"not a language: {language!r}")
    pairs: list[tuple[int, int]] = []
    stack: list[int] = []
    for i, ch in enumerate(code):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            pairs.append((stack.pop(), i))
    pairs.sort()
    out: list[Block] = []
    open_stack: list[int] = []   # indexes into out of the blocks enclosing the current one
    for open_pos, close_pos in pairs:
        while open_stack and out[open_stack[-1]].close < open_pos:
            open_stack.pop()
        parent = open_stack[-1] if open_stack else None
        start = _head_start(code, open_pos, language)
        while start < open_pos and code[start].isspace():
            start += 1
        text = code[start:open_pos].strip()
        k = close_pos + 1
        while k < len(code) and code[k].isspace():
            k += 1
        if language == "ts" and _ts_type_braces(code, open_pos, close_pos, k if code[k:k + 1] == "{" else None):
            kind, name = "member", None   # a type literal's braces
        else:
            kind, name = _classify(text, language, out[parent].kind if parent is not None else None)
        out.append(Block(open_pos, close_pos, parent, start if text else open_pos, kind, name))
        open_stack.append(len(out) - 1)
    return out


# --- member functions and extents (06 §11.3, §11.4) ---


@dataclass
class Extent:
    name: str            # the owner name: a contract key, a function name, or a helper class name
    kind: str            # "method" | "helper"
    start_line: int      # 1-based
    end_line: int
    start: int           # index (for the "is inside" test)
    end: int             # exclusive
    via: str             # "function" | "expression-body" | "alias" | "callback-one-hop" | "callback-closure" | "class"
    #: Added for the record (not in the chapter's table): the record path of
    #: the file and whether the owner is contracted (06 §11.5).
    path: str = ""
    contracted: bool = False


def _line_no(source: str, index: int) -> int:
    return source.count("\n", 0, index) + 1


def class_bodies(blocks, class_name, language) -> list[Block]:
    return [b for b in blocks if b.kind == "type" and b.name == class_name]


def member_functions(source, code, blocks, class_name, language) -> list[Extent]:
    """The member functions of every body of class_name, in source order (overloads kept)."""
    bodies = class_bodies(blocks, class_name, language)
    body_index = {id(b): i for i, b in enumerate(blocks)}
    out: list[Extent] = []
    for body in bodies:
        bi = body_index[id(body)]
        for b in blocks:
            if b.parent == bi and b.kind == "func":
                out.append(Extent(b.name, "method", _line_no(source, b.head_start), _line_no(source, b.close),
                                  b.head_start, b.close + 1, "function"))
    if language == "kotlin" and bodies:
        out.extend(_kotlin_expression_bodies(source, code, bodies, class_name))
    out.sort(key=lambda e: (e.start, e.end))
    return out


_KOTLIN_DECL = re.compile(
    r"(?:@\w+|(?:public|private|protected|internal|override|open|final|abstract|suspend|inline|operator|infix"
    r"|tailrec|const|lateinit|data|sealed|enum|inner|companion|value|annotation)\b|val\b|var\b|fun\b|class\b"
    r"|object\b|interface\b|init\b|constructor\b|typealias\b)")


def _kotlin_expression_bodies(source: str, code: str, bodies: list[Block], class_name: str) -> list[Extent]:
    from ..branch_spec import _prefer_sibling_jui_cli
    _prefer_sibling_jui_cli()
    from jui_cli.core import class_scope
    lines = class_scope.member_lines(source, class_name, "kotlin")
    if not lines:
        return []
    starts = [0] + [m.end() for m in re.finditer(r"\n", source)]
    # class_scope counts a wrapped line of an expression body as a member
    # line too; only lines that start a declaration bound the extents.
    ordered = [i for i in sorted(lines)
               if i < len(starts) and _KOTLIN_DECL.match(code[starts[i]:_line_end(code, starts[i])].lstrip())]
    out: list[Extent] = []
    for k, idx in enumerate(ordered):
        if idx >= len(starts):
            continue
        line_start = starts[idx]
        first = line_start
        while first < len(code) and code[first] in " \t":
            first += 1
        m = _KOTLIN_FUNC.match(code[first:_line_end(code, first)])
        if m is None:
            continue
        close = _matching_paren(code, first + m.end() - 1)
        if close is None:
            continue
        j = close + 1
        while j < len(code) and code[j].isspace():
            j += 1
        if j < len(code) and code[j] == ":":
            # Skip the return type up to the first "=" or "{" at depth 0.
            depth = 0
            j += 1
            while j < len(code):
                ch = code[j]
                if ch in "(<[":
                    depth += 1
                elif ch in ")>]" and depth > 0 and not (ch == ">" and code[j - 1] == "-"):
                    depth -= 1
                elif depth == 0 and ch in "={":
                    break
                j += 1
        if j >= len(code) or code[j] != "=":
            continue
        body = next((b for b in bodies if b.open < first < b.close), None)
        if body is None:
            continue
        nxt = next((n for n in ordered[k + 1:] if starts[n] > first and starts[n] < body.close), None)
        if nxt is not None:
            last = nxt - 1
        else:
            last = _line_no(source, body.close) - 2   # 0-based index of the line before the "}" line
        while last > idx and not source[starts[last]:_line_end(source, starts[last])].strip():
            last -= 1
        last = max(last, idx)
        end = _line_end(source, starts[last])
        out.append(Extent(m.group(1), "method", idx + 1, last + 1, first, end, "expression-body"))
    return out


def _line_end(source: str, start: int) -> int:
    end = source.find("\n", start)
    return len(source) if end < 0 else end


def _matching_paren(code: str, open_pos: int) -> int | None:
    depth = 0
    for j in range(open_pos, len(code)):
        if code[j] == "(":
            depth += 1
        elif code[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    return None


def param_count(code: str, extent: Extent) -> int | None:
    """Arguments of the declaration at the head of extent: top-level commas + 1, 0 when empty."""
    open_pos = code.find("(", extent.start, extent.end)
    if open_pos < 0:
        return None
    close = _matching_paren(code, open_pos)
    if close is None:
        return None
    inner = code[open_pos + 1:close]
    if not inner.strip():
        return 0
    depth = 0
    commas = 0
    for k, ch in enumerate(inner):
        if ch in "([{<":
            depth += 1
        elif ch in ")]}" or (ch == ">" and not (k > 0 and inner[k - 1] == "-")):
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            commas += 1
    return commas + 1


def _pick(candidates: list[Extent], code: str, count: int | None, name: str,
          notes: list | None) -> Extent | None:
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    if count is not None:
        same = [c for c in candidates if param_count(code, c) == count]
        if len(same) == 1:
            return same[0]
    if notes is not None:
        notes.append(f"{name} is overloaded; the first declaration was taken")
    return candidates[0]


def find_method(members, source, code, blocks, class_name, language, name, param_count, alias,
                *, notes: list | None = None) -> Extent | None:
    """The extent of contract key `name`: by `alias` (methodExtents), by name, then
    (Android / iOS) through the callback the key is wired to (06 §11.4).
    `notes`, when given, receives the overload note."""
    if alias:
        found = _pick([m for m in members if m.name == alias], code, param_count, alias, notes)
        return replace(found, name=name, via="alias") if found else None
    found = _pick([m for m in members if m.name == name], code, param_count, name, notes)
    if found is not None:
        return found
    if language == "ts":
        return None
    wired: list[Block] = []
    by_open = {b.open: b for b in blocks}
    pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"\s*=\s*\{")
    for body in class_bodies(blocks, class_name, language):
        for m in pattern.finditer(code, body.open + 1, body.close):
            block = by_open.get(m.end() - 1)
            if block is not None and block not in wired:
                wired.append(block)
    if len(wired) != 1:
        return None
    w = wired[0]
    called: list[str] = []
    for member_name in dict.fromkeys(m.name for m in members):
        call = re.compile(r"(?<![\w.])(?:self\?\.|self\.|this\.)?" + re.escape(member_name) + r"\s*\(")
        if call.search(code, w.open, w.close):
            called.append(member_name)
    if len(called) == 1:
        target = next(m for m in members if m.name == called[0])
        return replace(target, name=name, via="callback-one-hop")
    return Extent(name, "method", _line_no(source, w.head_start), _line_no(source, w.close),
                  w.head_start, w.close + 1, "callback-closure")


# --- additions for `verify mutate` (07 §1.2, L2). The functions above are unchanged. ---


@dataclass(frozen=True)
class FunctionExtent:
    name: str             # Block.name
    decl_start: int       # Block.head_start (the first character of the declaration)
    body_open: int        # Block.open (the body's "{")
    body_close: int       # Block.close (the matching "}")
    start_line: int       # the line of decl_start (1-based)
    end_line: int         # the line of body_close
    modifiers: str        # source[decl_start : the name's first character] (annotations, modifiers, "fun", "func")
    container: str | None  # the name of the nearest enclosing block of kind "type", else None


def masked_flags(source: str, language: str) -> list[bool]:
    """One bool per character of source: True where `mask` blanks it (07 §1.2). Kotlin / Swift: class_scope._mask's
    own answer (the quotes included). TypeScript: `_mask_ts_flags`, the same walk as `_mask_ts` answering the
    positions it blanks (a newline inside a blanked span is True as well; mask keeps the newline itself)."""
    if language == "ts":
        return _mask_ts_flags(source)
    if language not in ("kotlin", "swift"):
        raise ValueError(f"not a language: {language!r}")
    from ..branch_spec import _prefer_sibling_jui_cli
    _prefer_sibling_jui_cli()
    from jui_cli.core import class_scope
    return list(class_scope._mask(source, language))


def _mask_ts_flags(source: str, tsx: bool = False) -> list[bool]:
    """One bool per character: True where the TypeScript mask blanks it (06 §11.1); `_mask_ts` blanks these."""
    flags = [False] * len(source)
    out = list(source)   # the masked text so far (the regex rule looks back at it)
    n = len(source)

    def blank(a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            flags[k] = True
            if out[k] != "\n":
                out[k] = " "

    # Frames: ("code", depth) where depth counts braces inside a template
    # expression (None at the top), ("tpl",).
    stack: list[tuple] = [("code", None)]
    i = 0
    while i < n:
        frame = stack[-1]
        c = source[i]
        if frame[0] == "tpl":
            if c == "\\":
                blank(i, i + 2)
                i += 2
            elif source.startswith("${", i):
                blank(i, i + 2)
                stack.append(("code", 1))
                i += 2
            elif c == "`":
                blank(i, i + 1)
                stack.pop()
                i += 1
            else:
                blank(i, i + 1)
                i += 1
            continue
        depth = frame[1]
        if source.startswith("//", i):
            j = source.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if source.startswith("/*", i):
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and source[j] != "\n":
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == c:
                    j += 1
                    break
                j += 1
            blank(i, j)
            i = j
            continue
        if c == "`":
            blank(i, i + 1)
            stack.append(("tpl",))
            i += 1
            continue
        if c == "/" and _regex_may_start(out, i, tsx):
            j = _regex_end(source, i)
            if j is not None:
                blank(i, j)
                i = j
                continue
        if depth is not None:
            if c == "{":
                stack[-1] = ("code", depth + 1)
            elif c == "}":
                if depth == 1:
                    blank(i, i + 1)
                    stack.pop()
                    i += 1
                    continue
                stack[-1] = ("code", depth - 1)
        i += 1
    return flags


def _enclosing_type(blocks: list[Block], b: Block) -> str | None:
    p = b.parent
    while p is not None:
        if blocks[p].kind == "type":
            return blocks[p].name
        p = blocks[p].parent
    return None


def function_extents(source: str, code: str, blocks: list[Block], language: str) -> list[FunctionExtent]:
    """Every block of kind "func" as a FunctionExtent, in the order of "{" (an expression body has no block)."""
    out: list[FunctionExtent] = []
    for b in blocks:
        if b.kind != "func" or not b.name:
            continue
        head = code[b.head_start:b.open]
        bare = b.name.lstrip("#")
        m = re.search(r"(?<![\w$])#?" + re.escape(bare) + r"(?![\w$])", head)
        name_at = b.head_start + (m.start() if m else 0)
        out.append(FunctionExtent(b.name, b.head_start, b.open, b.close, _line_no(source, b.head_start),
                                  _line_no(source, b.close), source[b.head_start:name_at],
                                  _enclosing_type(blocks, b)))
    out.sort(key=lambda f: f.body_open)
    return out


def class_extent(blocks: list[Block], class_name: str, language: str) -> list[tuple[int, int]]:
    """(open, close) of every body of class_name (a Swift extension adds one)."""
    return [(b.open, b.close) for b in class_bodies(blocks, class_name, language)]


_SAME_FILE_CALL = re.compile(r"(?<![\w.$#])(?:(?:self|this)\??\.)?([A-Za-z_]\w*)\s*\(")
#: Kotlin / Swift: a call through a type: `Self.f(`, `Companion.f(`, `T.f(`, `Outer.Inner.f(` (the receivers, then the
#: name). Only a receiver that names a type of the same file (or Self / Companion) makes a callee (07 §1.2).
_TYPE_CALL = re.compile(r"(?<![\w.$#])((?:[A-Za-z_]\w*[?!]?\.)+)([A-Za-z_]\w*)\s*\(")


def _type_of(blocks: list[Block], i: int | None) -> int | None:
    """The index of the nearest block of kind "type" that encloses block i (i itself excluded)."""
    p = blocks[i].parent if i is not None else None
    while p is not None and blocks[p].kind != "type":
        p = blocks[p].parent
    return p


def _is_companion(code: str, blocks: list[Block], i: int) -> bool:
    return blocks[i].kind == "type" and _COMPANION.search(code[blocks[i].head_start:blocks[i].open]) is not None


def _receiver_types(code: str, blocks: list[Block], language: str, caller: int, receivers: list[str]) -> set[int]:
    """The type blocks a call's receivers name, seen from the caller's block: Self is the caller's type (every body of
    that name: a Swift extension adds one), Companion the companion object of a type around the caller, T every type
    of that name in the file (after a receiver, only those directly inside it). A Kotlin T also brings its companion
    (`T.f()` calls the companion's f). Empty when a receiver is not one of these: the call is not into this file."""
    types = [i for i, b in enumerate(blocks) if b.kind == "type"]
    found: set[int] | None = None
    for n, name in enumerate(receivers):
        if name == "Self" and n == 0 and language == "swift":
            t = _type_of(blocks, caller)
            found = {i for i in types if t is not None and blocks[i].name == blocks[t].name}
        elif name == "Companion" and language == "kotlin":
            if n == 0:
                around, t = set(), _type_of(blocks, caller)
                while t is not None:
                    around.add(t)
                    t = _type_of(blocks, t)
            else:
                around = found or set()
            found = {i for i in types if _is_companion(code, blocks, i) and _type_of(blocks, i) in around}
        elif name[:1].isupper():
            found = {i for i in types if blocks[i].name == name and (n == 0 or _type_of(blocks, i) in (found or ()))}
            if language == "kotlin" and n == len(receivers) - 1:
                found |= {i for i in types if _is_companion(code, blocks, i) and _type_of(blocks, i) in found}
        else:
            return set()
        if not found:
            return set()
    return found or set()


def same_file_callees(source: str, code: str, blocks: list[Block], language: str,
                      roots: list[FunctionExtent]) -> list[tuple[FunctionExtent, int]]:
    """The functions of the same file the roots call, breadth first, with their depth (07 §1.2): the roots are depth
    0 and are not returned; a function is visited once (recursion stops); order (depth, body_open).

    A bare call or one through self / this takes every function of that name. In Kotlin and Swift a call through a
    type (`Self.f(`, `Companion.f(`, `T.f(` with T a type of this file) takes only the functions of that name whose
    nearest enclosing type is the one named (_receiver_types); a receiver that names no type of the file takes none."""
    by_name: dict[str, list[FunctionExtent]] = {}
    for f in function_extents(source, code, blocks, language):
        by_name.setdefault(f.name, []).append(f)
    block_at = {b.open: i for i, b in enumerate(blocks)}
    seen = {(f.decl_start, f.body_open) for f in roots}
    queue: list[tuple[FunctionExtent, int]] = [(f, 0) for f in roots]
    found: list[tuple[FunctionExtent, int]] = []
    head = 0

    def take(g: FunctionExtent, depth: int) -> None:
        key = (g.decl_start, g.body_open)
        if key in seen:
            return
        seen.add(key)
        queue.append((g, depth + 1))
        found.append((g, depth + 1))

    while head < len(queue):
        f, depth = queue[head]
        head += 1
        for m in _SAME_FILE_CALL.finditer(code, f.body_open + 1, f.body_close):
            for g in by_name.get(m.group(1), ()):
                take(g, depth)
        if language not in ("kotlin", "swift"):
            continue
        for m in _TYPE_CALL.finditer(code, f.body_open + 1, f.body_close):
            receivers = [r.rstrip("?!") for r in m.group(1).split(".")[:-1]]
            if receivers in (["self"], ["this"]) or m.group(2) not in by_name:
                continue
            targets = _receiver_types(code, blocks, language, block_at.get(f.body_open), receivers)
            for g in by_name[m.group(2)]:
                if _type_of(blocks, block_at.get(g.body_open)) in targets:
                    take(g, depth)
    found.sort(key=lambda item: (item[1], item[0].body_open))
    return found
