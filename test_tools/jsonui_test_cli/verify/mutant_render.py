"""Rewriting (07 §5.7): a file with its sites behind the runtime switch and its entry marks, and the plain rewrite
of one site. Apart from mutator.py (the scan of §5.1-§5.3 and the ids of §5.5), as this is part of the verdict:
verdict_version() (07 §12.2) hashes this module and leaves the scan out."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .mutant_switch import file_tag, switch_body

if TYPE_CHECKING:
    from .mutator import Site


def _node_span(s: Site) -> tuple[int, int]:
    if s.shape == "cond":
        return s.cond
    if s.shape == "stmt":
        return (s.start, s.semi_end)
    return (s.start, s.end)


# --- rewriting (§5.7) ---


@dataclass(frozen=True)
class Switch:
    """What render_schema needs to append a file's switch (§5.7 step 6, mutant_switch.switch_body): the file's
    record path (<f>), the work directory (Kotlin / Swift read <work>/switch/control) and, for Swift, the output of
    `xcrun swiftc --version` (the `nonisolated` on the switch type)."""
    record_path: str
    work: Path = Path(".")
    swiftc_version: str = ""


def switch_name(language: str, record_path: str) -> str | None:
    """The type the Kotlin / Swift helpers hang on (None on web)."""
    return None if language == "ts" else f"JuiMutant_{file_tag(record_path)}"


def switch_call(language: str, record_path: str, k: int) -> str:
    """S(k) of §5.3: web `__jm(k)`, Kotlin / Swift `JuiMutant_<f>.on(k)`."""
    if language == "ts":
        return f"__jm({k})"
    return f"{switch_name(language, record_path)}.on({k})"


def render_schema(source: str, language: str, sites, entries, switch: Switch) -> str:
    """The file with every given site behind the runtime switch, the entry marks, and the file's switch appended
    (§5.7). No line break is added inside the source: line n of the output is line n of the source.

    sites: [(Site, k)] (no skipped_equivalent; a site left out is drawn as the source); entries:
    [(FunctionExtent, n)]."""
    name = switch_name(language, switch.record_path)
    uses: set[str] = set()

    def S(k: int) -> str:
        return switch_call(language, switch.record_path, k)

    nodes: dict[tuple[int, int], dict] = {}
    for s, k in sites:
        span = _node_span(s)
        node = nodes.setdefault(span, {"span": span, "kind": s.shape, "items": []})
        node["items"].append((s, k))
    ordered = sorted(nodes.values(), key=lambda n: (n["span"][0], -n["span"][1]))
    marks = {f.body_open + 1: n for f, n in entries}

    def render(a: int, b: int, inner: list) -> str:
        out = []
        pos = a
        i = 0
        while i < len(inner):
            node = inner[i]
            na, nb = node["span"]
            j = i + 1
            while j < len(inner) and inner[j]["span"][0] < nb:
                j += 1
            out.append(plain(pos, na))
            out.append(draw(node, inner[i + 1:j]))
            pos = nb
            i = j
        out.append(plain(pos, b))
        return "".join(out)

    def plain(a: int, b: int) -> str:
        out = []
        for i in range(a, b):
            if i in marks:
                out.append(_entry_text(language, switch.record_path, marks[i]))
            out.append(source[i])
        return "".join(out)

    def draw(node: dict, sub: list) -> str:
        a, b = node["span"]
        kind = node["kind"]
        items = sorted(node["items"], key=lambda it: it[1])
        if kind == "token":
            s, k = items[0]
            before = source[s.start:s.end]
            if language == "ts":
                return f"({S(k)} ? {s.after} : {before})"
            uses.add("pick")
            return f"{name}.pick({k}, {before}, {s.after})"
        if kind == "cond":
            inner = render(a, b, sub)
            alts = [(k, s.alt) for s, k in items]
            if language == "ts":
                return "(" + "".join(f"{S(k)} ? ({alt}) : " for k, alt in alts) + f"({inner}))"
            if language == "kotlin":
                return "(" + "".join(f"if ({S(k)}) ({alt}) else " for k, alt in alts) + f"({inner}))"
            uses.add("alt")
            text = inner
            for k, alt in reversed(alts):
                text = f"{name}.alt({k}, {alt}, {text})"
            return text
        if kind == "stmt":
            s, k = items[0]
            body = render(s.start, s.end, sub)
            semi = ";" if s.semi_end > s.end else ""
            if language == "swift":
                return f"if {S(k)} {{}} else {{ {body}{semi} }}"
            return f"if ({S(k)}) {{}} else {{ {body}{semi} }}"
        if kind == "elem_ts":
            s, k = items[0]
            if s.elem_short:
                return f"...({S(k)} ? {{}} : {{ {s.elem_key} }})"
            vs, ve = s.elem_value
            gap = "\n" * source.count("\n", s.start, vs)          # §5.7: no line is added or lost
            return f"...({S(k)} ? {{}} : {{ {s.elem_key}:{gap} {render(vs, ve, sub)} }})"
        if kind == "elem_kt":
            s, k = items[0]
            vs, ve = s.elem_value
            uses.add("pick")
            gap = "\n" * source.count("\n", s.start, vs)
            return f"{s.elem_key} ={gap} {name}.pick({k}, {render(vs, ve, sub)}, {s.receiver}.{s.elem_key})"
        raise ValueError(f"not a node kind: {kind}")

    body = render(0, len(source), ordered)
    if len(source) in marks:   # never: a body's "{" is followed by its "}"
        body += _entry_text(language, switch.record_path, marks[len(source)])
    if language == "ts" and body and not body.endswith("\n"):
        body += "\n"          # the import goes on a line of its own after the last line
    return body + switch_body(language, switch.record_path, Path(switch.work), uses, source=source,
                              swiftc_version=switch.swiftc_version)


def _entry_text(language: str, record_path: str, n: int) -> str:
    """§5.7 step 5: what goes right after a function body's "{"."""
    call = switch_call(language, record_path, -n)
    return f" _ = {call};" if language == "swift" else f" {call};"


def render_plain(source: str, site: Site) -> str:
    """The source with only this site replaced by its after (§5.7, last paragraph): a dropped element takes the
    comma after it, a dropped statement the ";" right after it; line breaks stay."""
    if site.shape in ("elem_ts", "elem_kt") and site.operator == "field_drop":
        end = max(site.end, site.elem_end)
    elif site.shape == "stmt":
        end = site.semi_end
    else:
        end = site.end
    breaks = source.count("\n", site.start, end) - site.after.count("\n")
    return source[:site.start] + site.after + "\n" * max(0, breaks) + source[end:]
