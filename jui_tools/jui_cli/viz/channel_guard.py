"""The one guard for text that goes into a session's channel item (<channel source="jui-viz">…</channel>).

Three paths put text there: review_send (the user's instruction from CodeView), messaging (a peer's message) and
slack_room.reply_block (a Slack reply or a mail someone outside wrote). Whether the CLI escapes the item or not, none of
that text may open or close the wrapper. review_send refuses such text; the other two make it harmless with neutral(),
because refusing would drop a message nobody else sees.
"""
from __future__ import annotations

import re

TAG = re.compile(r"</?channel\b", re.I)
FULL_LT = "\uff1c"
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")   # every control character but tab and LF (C1 too)


def neutral(text: str) -> str:
    """text with every channel tag's '<' made the full-width less-than sign U+FF1C (still read as itself, never as a
    tag) and every control character but tab and LF dropped."""
    text = CONTROL.sub("", text)
    return TAG.sub(lambda m: FULL_LT + m.group(0)[1:], text)
