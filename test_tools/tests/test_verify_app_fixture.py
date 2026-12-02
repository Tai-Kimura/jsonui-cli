"""The shared test app `verify-app` keeps its generated files current.

`tests/fixtures/verify-app/` is a small fictitious member registration app
(three platforms) that the verify view and the verify commands are tested
against. Some of its files are the generator's own output, placed as is:
the mocks (`jsonui-test mock generate`) and, for the `register` screen, the
branch tests and their runtime on web, Android and iOS. When the generator's
output changes, this test turns red first; whoever changed the generator
regenerates those files with the commands below, in the same commit, with
`mock generate` first (the branch tests read the mocks it writes).

`mock generate --check` stops only status and scenario changes; a changed
`detail` text, formatting or `.mock.schema.json` passes it. So the mocks are
also regenerated inside the copy and compared byte for byte.

The commands keep every flag written out (output and harness folders, the
Android package, the iOS module), so they do not depend on what the project
config says or on the generator's defaults. They always name the screen:
`home`, `login` and `settings` carry shape-only test files that are not the
generator's output, and `profile` has no generated tests, so a run over all
screens is expected to report them.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "verify-app"

#: The generation commands in the order they are run, from the fixture's top
#: folder: `mock generate` first. `--check` writes nothing and exits 1 when a
#: file differs from the generator's output.
GENERATE = {
    "mock": ["mock", "generate"],
    "web": ["generate", "branch-tests", "register", "--platform", "web",
            "--out-dir", "web/tests/unit/generated", "--harness-dir", "web/tests/unit/branch-harness"],
    "android": ["generate", "branch-tests", "register", "--platform", "android",
                "--package", "com.example.branchtests",
                "--out-dir", "android/app/src/test/java", "--harness-dir", "android/app/src/test/java"],
    "ios": ["generate", "branch-tests", "register", "--platform", "ios", "--module", "VerifyApp",
            "--out-dir", "ios/Tests/Generated", "--harness-dir", "ios/Tests/Generated"],
}

#: The files those commands write, relative to the fixture's top folder.
GENERATED = [
    "tests/mocks/generated/members/createUser.mock.json",
    "tests/mocks/generated/members/.mock.schema.json",
    "tests/mocks/generated/sessions/postLogout.mock.json",
    "tests/mocks/generated/sessions/.mock.schema.json",
    "web/tests/unit/generated/register.branches.test.ts",
    "web/tests/unit/generated/jsonui-branch-runtime.ts",
    "android/app/src/test/java/com/example/branchtests/RegisterBranchesTest.kt",
    "android/app/src/test/java/com/example/branchtests/JsonuiBranchRuntime.kt",
    "ios/Tests/Generated/RegisterBranchesTest.swift",
    "ios/Tests/Generated/JsonuiBranchRuntime.swift",
]


def _cli(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    # This checkout's CLI, not an installed copy.
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, "-m", "jsonui_test_cli.cli", *args], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=300)


@pytest.fixture(scope="module")
def app(tmp_path_factory) -> Path:
    # A copy, so a command that writes after all cannot touch the fixture.
    dst = tmp_path_factory.mktemp("verify-app") / "app"
    shutil.copytree(FIXTURE, dst)
    return dst


def test_the_generated_files_are_in_the_fixture():
    missing = [rel for rel in GENERATED if not (FIXTURE / rel).is_file()]
    assert not missing, missing


@pytest.mark.parametrize("name", list(GENERATE))
def test_the_generated_files_match_the_generator(app, name):
    run = _cli(app, *GENERATE[name], "--check")
    assert run.returncode == 0, (
        f"verify-app's generated files for '{name}' differ from the generator's output; regenerate "
        f"them from the fixture's top folder with `jsonui-test {' '.join(GENERATE[name])}`\n"
        + run.stdout[-4000:] + run.stderr[-4000:])


def _mock_bytes(app: Path) -> dict[str, bytes]:
    base = app / "tests" / "mocks" / "generated"
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


def test_regenerating_the_mocks_leaves_their_bytes_unchanged(tmp_path):
    # A copy of its own: this one is written to.
    app = tmp_path / "app"
    shutil.copytree(FIXTURE, app)
    before = _mock_bytes(app)
    run = _cli(app, *GENERATE["mock"])
    assert run.returncode == 0, run.stdout[-4000:] + run.stderr[-4000:]
    after = _mock_bytes(app)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    assert not changed, (
        "verify-app's mocks differ from what `jsonui-test mock generate` writes; regenerate them from "
        f"the fixture's top folder: {changed}")
