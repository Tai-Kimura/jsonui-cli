"""The member-registration project of 06 §21.1 / §21.6, built in a temporary git
repository, and a stand-in web runner for `verify run`.

The stand-in replaces the platform's native part (`runners.RUNNERS["web"]`):
it starts no process and hands back the results, coverage and arms a test
gives it, so the platform-neutral flow of `verify run` is tested on its own.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from jsonui_test_cli.verify import proc, runners
from jsonui_test_cli.verify.coverage import CoverageResult, FileCoverage
from jsonui_test_cli.verify.source_scan import to_index
from jsonui_test_cli.verify.unexecuted import Arm

SPEC = {
    "type": "screen_spec",
    "metadata": {"name": "Register", "displayName": "会員登録", "layoutFile": "register"},
    "transitions": [{"destination": "RegisterDone"}, {"destination": "Login"}],
    "dataFlow": {
        "viewModel": {"methods": [{"name": "onSubmit"},
                                  {"name": "onEmailChanged", "params": [{"name": "value", "type": "String"}]}]},
        "useCases": [{"name": "RegisterUseCase", "repositories": ["UserRepository"],
                      "methods": [{"name": "register", "calls": ["UserRepository.createUser"]}]}],
        "repositories": [{"name": "UserRepository",
                          "methods": [{"name": "createUser", "endpoint": "POST /members"}]}],
    },
    "branchContracts": {"methods": {"onSubmit": {
        "branches": [
            {"when": {"data.email": ""}, "then": {"data.emailError": "required", "api": "none"}},
            {"note": "画面の描画は画面テストで確かめる"},
            {"when": {"api.createUser": "default"}, "then": {"transition": "RegisterDone"}},
            {"when": {"api.createUser": "error_409"}, "then": {"transition": "Login"}},
            {"when": {"api.createUser": "error_503"}, "then": {"data.submitting": False},
             "alsoStatuses": {"api.createUser": ["422"]}},
        ],
        "excludedOutcomes": {"api.createUser": {"500": {"by": "unreachable",
                                                        "reason": "サーバーは 500 を返さない"}}},
    }}},
    "unitContracts": [{"target": "PasswordStrength",
                       "cases": [{"name": "empty_is_none"}, {"name": "letters_only_is_weak"}]}],
}

CONFIG = {
    "spec_directory": "docs/screens/json",
    "platforms": {"web": {"root": ".", "unitTestsDir": "tests/unit/contracts"}},
    "mock": {"mockDir": "tests/mocks", "swagger": ["docs/api/openapi.json"]},
    "test": {"verify": {"web": {}}},
}

MOCK = {
    "source": {"method": "POST", "path": "/members", "operationId": "createUser"},
    "activeScenario": "default",
    "scenarios": {"default": {"status": 201, "body": {}}, "error_409": {"status": 409, "body": {}},
                  "error_422": {"status": 422, "body": {}}, "error_500": {"status": 500, "body": {}},
                  "error_503": {"status": 503, "body": {}}},
}

OPENAPI = {
    "openapi": "3.0.0", "info": {"title": "register", "version": "1"},
    "paths": {"/members": {"post": {"operationId": "createUser", "responses": {
        s: {"description": s} for s in ("201", "409", "422", "500", "503")}}}},
}

VIEWMODEL = """import { ApiError } from "@/lib/api";
import { RegisterViewModelBase } from "@/generated/viewmodels/RegisterViewModelBase";
export class RegisterViewModel extends RegisterViewModelBase {
  submitting = false;

  async onSubmit(): Promise<void> {
    if (this.submitting) return;
    if (this.data.email === "") {
      this.updateData({ emailError: "required" });
      return;
    }
    this.submitting = true;
    try {
      await this.useCase.register(this.data.email, this.data.password);
      this.router.push("/register/done");
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error.status === 409) {
        this.router.push("/login");
      } else {
        console.warn("register failed", error.status);
      }
    } finally {
      this.submitting = false;
    }
  }

  onEmailChanged(value: string): void {
    this.updateData({ email: value, emailError: value === "" ? "required" : "" });
  }
}
"""

UNIT_TEST = """import { describe, it, expect } from "vitest";

describe('PasswordStrength', () => {
  it('empty_is_none', () => { expect(1).toBe(1); });
  it('letters_only_is_weak', () => { expect(1).toBe(1); });
});
"""

GIT = ["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
       "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]


def git_env() -> dict:
    env = dict(os.environ, GIT_CONFIG_SYSTEM="/dev/null", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_AUTHOR_DATE="2026-12-02T00:00:00Z", GIT_COMMITTER_DATE="2026-12-02T00:00:00Z")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return env


def isolate(monkeypatch, base: Path) -> Path:
    """Records under base, and no git config of the user's (00 §7.1)."""
    monkeypatch.setenv("JSONUI_TEST_VERIFY_DIR", str(base))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.delenv("JSONUI_TEST_VERIFY_IOS_UDID", raising=False)
    return base


def write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, (dict, list)):
        data = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    path.write_text(data, encoding="utf-8")
    return path


def make_project(root: Path, *, config=None, spec=None, generate=True, commit=True) -> Path:
    """§21.1 + §21.6's files under root (the app is the repository root)."""
    root.mkdir(parents=True, exist_ok=True)
    write(root / "jui.config.json", config or CONFIG)
    write(root / "docs/screens/json/register.spec.json", spec or SPEC)
    write(root / "tests/mocks/generated/createUser.mock.json", MOCK)
    write(root / "docs/api/openapi.json", OPENAPI)
    write(root / "tests/unit/contracts/PasswordStrength.contract.test.ts", UNIT_TEST)
    write(root / "src/viewmodels/RegisterViewModel.ts", VIEWMODEL)
    write(root / "src/lib/PasswordStrength.ts",
          "export class PasswordStrength {\n  score(p: string): number {\n    return p.length;\n  }\n}\n")
    write(root / "src/generated/viewmodels/RegisterViewModelBase.ts",
          "// @generated\nexport class RegisterViewModelBase {}\n")
    write(root / "node_modules/vitest/package.json", {"version": "4.1.11", "bin": {"vitest": "./vitest.mjs"}})
    if generate:
        regenerate(root)
    if commit:
        subprocess.run(["git", "init", "-q", str(root)], check=True, env=git_env())
        subprocess.run([*GIT, "-C", str(root), "add", "-A"], check=True, env=git_env())
        subprocess.run([*GIT, "-C", str(root), "commit", "-q", "-m", "fixture"], check=True, env=git_env())
    return root


def regenerate(root: Path, platform: str = "web") -> None:
    from jsonui_test_cli.branch_tests import generate_branch_tests
    generate_branch_tests("register", root, platform=platform, config_platforms=["web"])


# --- the stand-in runner ---

TEST_FILE = "tests/unit/generated/register.branches.test.ts"
UNIT_FILE = "tests/unit/contracts/PasswordStrength.contract.test.ts"

BRANCH_TITLES = [
    'branch 1: data.email=""',
    'branch 3: api.createUser="default"',
    'branch 4: api.createUser="error_409"',
    'branch 5: api.createUser="error_503"',
    'branch 5: api.createUser="error_503" [+422 via error_422]',
]


def raw_results(root: Path, *, statuses=None, failure="AssertionError: expected 'Register' to be 'Login'\n    at …",
                units=("empty_is_none", "letters_only_is_weak"), drop=()) -> list[runners.RawResult]:
    """§21.2's vitest results as RawResults; statuses maps the index (0-4) of BRANCH_TITLES to a
    status (default: branch 4, index 2, failed)."""
    statuses = {2: "failed"} if statuses is None else statuses
    durations = [12.4, 8, 31, 9.6, 7]
    test_file = os.path.realpath(root / TEST_FILE)
    unit_file = os.path.realpath(root / UNIT_FILE)
    out = []
    for i, title in enumerate(BRANCH_TITLES):
        if i in drop:
            continue
        status = statuses.get(i, "passed")
        out.append(runners.RawResult(test_file, "register.onSubmit", title, f"register.onSubmit {title}", status,
                                     runners.duration_ms(durations[i]),
                                     runners.failure_message(failure) if status == "failed" else None))
    for case, d in zip(units, (1.2, 0.8)):
        out.append(runners.RawResult(unit_file, "PasswordStrength", case, f"PasswordStrength {case}", "passed",
                                     runners.duration_ms(d), None))
    return out


def viewmodel_arms(source: str, path: str) -> list[Arm]:
    """The arms §12.2 makes of §21.3's branchMap for RegisterViewModel.ts (1, 3, 4 ran)."""
    def ix(line, col):
        return to_index(source, line, col, "utf16-0")

    def eol(line):
        return to_index(source, line, 10 ** 6, "utf16-0")

    else_20 = source.index("else", ix(20, 0))
    return [
        Arm(path, ix(7, 4), ix(7, 32), "if-then", "arm", 0, "if"),
        Arm(path, ix(7, 4), eol(7), "if-implicit-else", "arm", 3, "if"),
        Arm(path, ix(8, 4), ix(11, 5), "if-then", "arm", 1, "if"),
        Arm(path, ix(8, 4), eol(8), "if-implicit-else", "arm", 2, "if"),
        Arm(path, ix(17, 6), ix(17, 52), "if-then", "arm", 0, "if"),
        Arm(path, ix(17, 6), eol(17), "if-implicit-else", "arm", 1, "if"),
        Arm(path, ix(18, 6), ix(22, 7), "if-then", "arm", 1, "if", contain_end=else_20),
        Arm(path, ix(20, 13), ix(22, 7), "if-else", "arm", 0, "if"),
        Arm(path, ix(29, 63), ix(29, 73), "ternary-then", "arm", 0, "cond-expr"),
        Arm(path, ix(29, 76), ix(29, 78), "ternary-else", "arm", 0, "cond-expr"),
        Arm(path, source.index("{", ix(16, 0)), source.index("}", ix(23, 0)) + 1, "catch", "arm", 1, "catch"),
    ]


class FakeWebRunner(runners.Runner):
    """Hands back what the test set; records each execute's job."""
    platform, language = "web", "ts"

    def __init__(self, root: Path, *, results=None, exit_code=1, coverage=None, coverage_unavailable=None,
                 on_execute=None, timed_out=False):
        self.root = root
        self.results = results
        self.exit_code = exit_code
        self.coverage = coverage
        self.coverage_unavailable = coverage_unavailable
        self.on_execute = on_execute
        self.timed_out = timed_out
        self.jobs = []

    def prepare(self, job):
        return None

    def clear_outputs(self, job):
        return None

    def execute(self, job):
        self.jobs.append(job)
        if self.on_execute is not None:
            self.on_execute(job)
        results = self.results(job) if callable(self.results) else self.results
        return runners.Execution(
            command=["node", "vitest.mjs", "run", TEST_FILE, UNIT_FILE], exit=self.exit_code, at=proc.utc_now(),
            duration_ms=10, timed_out=self.timed_out, results=results,
            coverage_unavailable=self.coverage_unavailable if job.coverage else None)

    def read_coverage(self, job, execution, ctx):
        if self.coverage is None:
            return CoverageResult(False, "no coverage in this test", {})
        return self.coverage(job, ctx)

    def arms(self, job, coverage, file_coverage, path, source, extents):
        if path.endswith("RegisterViewModel.ts"):
            return viewmodel_arms(source, path)
        return []


def coverage_b(root: Path):
    """Case B's coverage: the ViewModel (11 lines), PasswordStrength and the @generated base (1 each)."""
    from jsonui_test_cli.verify import record

    def make(job, ctx):
        files = {}
        for rel, lines in (("src/viewmodels/RegisterViewModel.ts", 11), ("src/lib/PasswordStrength.ts", 1),
                           ("src/generated/viewmodels/RegisterViewModelBase.ts", 1)):
            p = Path(os.path.realpath(root / rel))
            files[str(p)] = FileCoverage(p, record.record_path(p, ctx.repo_root), lines, {})
        return CoverageResult(True, None, files)
    return make
