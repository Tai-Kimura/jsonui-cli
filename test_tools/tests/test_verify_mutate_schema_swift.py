"""The switched Swift sources type-check (07 §17.3): the fixture's RegisterViewModel.swift and PasswordStrength.swift
with every mutant behind the switch, with Types.swift, under Swift 6 and both default isolations; also with a `case`
pattern literal and a one-expression function (07 §17.2 item 9). Needs xcrun swiftc 6.2+ (skipped without it, FAILS
with JSONUI_REQUIRE_DEFAULT_ISOLATION)."""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["ios"]

EXTRA = '''
    static func code(_ error: Error) -> Int {
        if case ApiError.server(401, _) = error { return 1 }
        return 0
    }

    static func isValid(_ x: Int) -> Bool { x == 1 }
}
'''


def _skip(why):
    if os.environ.get("CI") or os.environ.get("JSONUI_REQUIRE_DEFAULT_ISOLATION"):
        pytest.fail(why)
    pytest.skip(why)


def _swiftc() -> str:
    if shutil.which("xcrun") is None:
        _skip("no xcrun")
    r = subprocess.run(["xcrun", "swiftc", "--version"], capture_output=True, text=True)
    version = r.stdout + r.stderr
    probe = subprocess.run(["xcrun", "swiftc", "-default-isolation", "MainActor", "-typecheck", "-"], input="",
                           capture_output=True, text=True)
    if probe.returncode != 0 and "default-isolation" in probe.stderr:
        _skip(f"swiftc has no -default-isolation (6.2+): {version.splitlines()[0] if version else '?'}")
    return version


def _sources(extra: bool) -> dict:
    sources = F.fixture_sources("ios")
    if extra:
        text = sources[PS].rstrip()
        assert text.endswith("}")
        sources[PS] = text[:-1] + EXTRA
    return sources


@pytest.mark.parametrize("extra", [False, True])
@pytest.mark.parametrize("isolation", ["MainActor", "nonisolated"])
def test_the_switched_swift_sources_typecheck(tmp_path, isolation, extra):
    version = _swiftc()
    work = tmp_path / "work"
    rendered = F.render_all("ios", work, version, sources=_sources(extra))
    if extra:
        assert "ApiError.server(JuiMutant_6e3191.pick(" in rendered[PS]
        assert "static func isValid(_ x: Int) -> Bool { x == 1 }" in rendered[PS]       # no entry mark
    files = []
    for path, text in rendered.items():
        p = tmp_path / path.rsplit("/", 1)[-1]
        p.write_text(text, encoding="utf-8")
        files.append(str(p))
    files.append(str(F.SOURCES / "types" / "Types.swift"))
    done = subprocess.run(["xcrun", "swiftc", "-typecheck", "-swift-version", "6", "-default-isolation", isolation,
                           *files], capture_output=True, text=True, timeout=900, cwd=tmp_path)
    assert done.returncode == 0, done.stderr[-4000:]
