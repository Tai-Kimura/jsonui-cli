"""The scanning pieces of verify mutate (07 §1.2, §5.2): masked_flags agrees with mask, string_literals."""
from __future__ import annotations

import pytest

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.source_scan import mask, masked_flags

from tests import _verify_mutator as F

TS_EXTRA = 'const a = `x${b}y` + /re"x/g.source; // c "q"\n/* "d" */ const e = \'f\\\'g\';\n'


@pytest.mark.parametrize("platform,language", [("web", "ts"), ("android", "kotlin"), ("ios", "swift")])
def test_masked_flags_blank_to_mask(platform, language):
    texts = list(F.fixture_sources(platform).values()) + ([TS_EXTRA] if language == "ts" else [])
    for text in texts:
        flags = masked_flags(text, language)
        assert len(flags) == len(text)
        assert "".join(" " if f and ch != "\n" else ch for ch, f in zip(text, flags)) == mask(text, language)


def _strings(text: str, language: str) -> list[str]:
    return [text[a:b] for a, b in M.string_literals(text, masked_flags(text, language), language)]


def test_string_literals():
    assert _strings('x = "gone"// c\n', "ts") == ['"gone"']
    assert _strings('x = "a\\"b"\n', "ts") == ['"a\\"b"']
    assert _strings('val x = """visible"""\n', "kotlin") == ['"""visible"""']
    assert _strings('let x = #"gone"#\n', "swift") == ['#"gone"#']
    assert _strings('x = `${a}`; y = "$a"\n', "ts") == ['"$a"']
    assert _strings('val x = "$a"; val y = "${a}"; val z = "b"\n', "kotlin") == ['"b"']
    assert _strings('let x = "\\(a)"; let y = "b"\n', "swift") == ['"b"']
