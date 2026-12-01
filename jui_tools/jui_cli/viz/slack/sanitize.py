"""Text from outside (a mail, a page) made plain before it is written anywhere (design 2026-11-02 §9.14.5).

html_text    tags dropped, the text of <script>, <style>, <head> and <template> dropped with them, entities read; an
             image (a tracking pixel too), a form or a link's target never becomes text (a link keeps its words only)
clean        control characters, the characters that turn the writing direction and the ones with no width are dropped;
             line ends made \\n, runs of blank lines made one
cap          at most n characters, a mark that it was cut

Standard library only. Nothing here reads a URL or a file.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser

#: The direction marks and isolates (U+202A-202E, U+2066-2069, U+200E/F, U+061C) and the zero-width ones
#: (U+200B-200D, U+2060, U+FEFF): a text that reads one way and runs another, or hides a word.
_INVISIBLE = re.compile("[‪-‮⁦-⁩‎‏؜​-‍⁠﻿]")
#: C0 and C1 controls except tab and newline.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")
CUT_MARK = "\n…"


class _Text(HTMLParser):
    SKIP = {"script", "style", "head", "template", "noscript", "title", "svg", "math"}
    BREAK = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "table", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def html_text(markup: str) -> str:
    parser = _Text()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:  # noqa: BLE001 — a broken mail: keep no markup at all rather than any of it
        return clean(re.sub(r"<[^>]*>", " ", html.unescape(markup)))
    return clean("".join(parser.parts))


def clean(text: str) -> str:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", _CONTROL.sub("", text))
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def one_line(text, limit: int) -> str:
    """A subject, a name: one line, cleaned, at most limit characters."""
    return cap(" ".join(clean(str(text or "")).split()), limit, mark="…")


def cap(text: str, limit: int, mark: str = CUT_MARK) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(mark))] + mark
