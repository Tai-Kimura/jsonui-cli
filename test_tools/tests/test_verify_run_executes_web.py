"""`verify run` on the shared app's web side, EXECUTED with the pinned vitest (06 §19.4).

The shared app (fixtures/verify-app) is copied into a throwaway git
repository; its web/node_modules is a link to the toolchain's pinned vitest
(fixtures/vitest-pin, `npm ci --prefix test_tools/tests/fixtures/vitest-pin`).
Without that install the test skips, naming why; with CI set it fails.
Records go under tmp_path (JSONUI_TEST_VERIFY_DIR).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli.verify import record, run
from tests._verify_project import git_env, isolate

FIXTURES = Path(__file__).parent / "fixtures"
PIN = FIXTURES / "vitest-pin"
PINNED = "4.1.11"
GIT = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]


def _missing(why: str):
    if os.environ.get("CI"):
        pytest.fail(why)
    pytest.skip(why)


def _pin() -> Path:
    if shutil.which("node") is None:
        _missing("node is not on PATH; verify run (web) is UNMEASURED here")
    for name in ("vitest", "@vitest/coverage-v8"):
        pkg = PIN / "node_modules" / name / "package.json"
        if not pkg.is_file():
            _missing(f"{name} {PINNED} is not installed under {PIN} — run `npm ci --prefix "
                     "test_tools/tests/fixtures/vitest-pin`; verify run (web) is UNMEASURED here")
        version = json.loads(pkg.read_text(encoding="utf-8"))["version"]
        assert version == PINNED, f"{pkg} is {version}, not the pinned {PINNED}: run npm ci"
    return PIN / "node_modules"


def _copy_app(dst: Path) -> Path:
    """The shared app as a one-commit git repository (00 §7.1: no user git config, fixed dates)."""
    shutil.copytree(FIXTURES / "verify-app", dst)
    env = git_env()
    subprocess.run(["git", "init", "-q", str(dst)], check=True, env=env)
    subprocess.run([*GIT, "-C", str(dst), "add", "-A"], check=True, env=env)
    subprocess.run([*GIT, "-C", str(dst), "commit", "-q", "-m", "verify-app"], check=True, env=env)
    return dst


def _status(app: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(app), "status", "--porcelain"], check=True, env=git_env(),
                         capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


@pytest.fixture
def app(tmp_path, monkeypatch):
    node_modules = _pin()
    isolate(monkeypatch, tmp_path / "base")
    root = _copy_app(tmp_path / "app")
    (root / "web" / "node_modules").symlink_to(node_modules, target_is_directory=True)
    return root


def _verify(app, screens):
    return run.run_verify(app, screens=screens, platforms=["web"], coverage=True, timeout=None, lock_wait=60,
                          keep_temp=False, progress=None)


def test_register_and_app(app, tmp_path):
    summary = _verify(app, ["register", "_app"])
    assert summary.exit == 0, run.to_json(summary)
    register, app_pair = summary.platforms[0].screens
    doc = json.loads(Path(register.record).read_text(encoding="utf-8"))
    assert record.validate_record(doc, strict=True) is None
    assert len(doc["tests"]) == 14 and all(t["status"] == "passed" for t in doc["tests"])
    assert len(doc["unit"]) == 4 and all(u["status"] == "passed" for u in doc["unit"])
    assert doc["scope"]["measured"] is True
    real = [r["path"] for r in doc["scope"]["real"]]
    assert "web/src/viewmodels/RegisterViewModel.ts" in real
    for path in real:
        head = (app / path).read_text(encoding="utf-8")[:400]
        assert "@generated" not in head, path
    assert doc["unexecuted"]["measured"] is True
    # The design's numbers (09 §6 E-6): two unspecified branches, both in EmailNormalizer.
    open_ = [b for b in doc["unexecuted"]["branches"] if b["suppressed"] is None]
    assert [(b["owner"]["kind"], b["owner"]["name"]) for b in open_] == [("helper", "EmailNormalizer")] * 2

    app_doc = json.loads(Path(app_pair.record).read_text(encoding="utf-8"))
    assert record.validate_record(app_doc, strict=True) is None
    open_ = [b for b in app_doc["unexecuted"]["branches"] if b["suppressed"] is None]
    # The else side of `if (!response.ok)` in ApiClient.
    assert [(b["path"], b["kind"], b["excerpt"]) for b in open_] == [
        ("web/src/api/ApiClient.ts", "if-implicit-else", "if (!response.ok) {")]

    assert _status(app) == []
    assert list((tmp_path / "base" / "_tmp").iterdir()) == []


def test_a_broken_view_model_fails_and_unexecuted_is_unmeasured(app):
    vm = app / "web/src/viewmodels/RegisterViewModel.ts"
    lines = vm.read_text(encoding="utf-8").split("\n")
    first = next(i for i, line in enumerate(lines) if "navigate(" in line)
    vm.write_text("\n".join(lines[:first] + lines[first + 1:]), encoding="utf-8")
    summary = _verify(app, ["register"])
    pair = summary.platforms[0].screens[0]
    assert summary.exit == 1
    assert pair.unexecuted["measured"] is False
    assert pair.tests["failed"] >= 1
