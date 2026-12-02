"""`verify mutate` end to end on the shared app's web side (07 §17.4), EXECUTED with the pinned vitest.

The shared app (fixtures/verify-app) is copied into a throwaway git repository whose web/node_modules links to the
pinned vitest (fixtures/vitest-pin); records and work directories go under tmp_path. Without the pin the test
skips, naming why; with CI set it fails. Slow (a few minutes): every mutant is one vitest process. After the 07
§17.4 expectations (tests/_verify_mutate_e2e.check_register): --dry-run, a tree locked by another verify, and the
_app pair.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, record, run
from jsonui_test_cli.verify import run as vrun
from tests._verify_mutate_e2e import check_register
from tests._verify_native import copy_app
from tests._verify_project import isolate
from tests.test_verify_run_executes_web import _pin

VM = "web/src/viewmodels/RegisterViewModel.ts"

#: 07 §15.4: this end-to-end test runs the real vitest and the real clean-up, so it is left out of conftest.py's
#: no-real-kill net. What it can stop or delete goes through workdir's own checks (recorded children with their
#: start time and group, a 6-hex marker on a `java` argv element, guarded simulators: none on web).
pytestmark = pytest.mark.real_processes


@pytest.fixture
def app(tmp_path, monkeypatch):
    node_modules = _pin()
    isolate(monkeypatch, tmp_path / "base")
    monkeypatch.setenv("JSONUI_TEST_VERIFY_WORK_DIR", str(tmp_path / "work"))
    root = copy_app(tmp_path / "app")
    (root / "web" / "node_modules").symlink_to(node_modules, target_is_directory=True)
    return root


def _left_behind(work: Path):
    """What of the runs is still there: work directories (W/<key>/web-<pid>-<token>) and processes whose command
    line names one (read only: nothing is stopped). `tokens`: check_register's own run tokens (unused here: the
    work directory of this test alone is looked at)."""
    def check(tokens=None):
        dirs = [str(p) for p in work.glob("*/*") if re.match(r"^(web|android|ios)-\d+-[0-9a-f]{6}$", p.name)]
        ps = subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True).stdout.splitlines()
        procs = [line for line in ps if f"{work}{os.sep}" in line]
        return dirs + procs
    return check


def test_register_web(app, tmp_path, monkeypatch):
    work = tmp_path / "work"
    check_register(app, work, monkeypatch, "web", VM, guard="this.data.isSubmitting",
                   anchor="  onPasswordChanged(value: string): void {\n", comment="    // unchanged behaviour\n",
                   left_behind=_left_behind(work))

    # --dry-run: the plan, nothing written, no work directory
    lines: list[str] = []
    dry = mt.run_mutate(app, mt.MutateOptions(screens=["register"], platforms=["web"], force=True, dry_run=True),
                        progress=lines.append)
    assert dry.exit == 0 and dry.pairs[0].state == "planned" and dry.pairs[0].plan
    assert dry.pairs[0].plan == sorted(dry.pairs[0].plan, key=mt.record_order)
    assert lines[0].startswith("verify mutate: register [web] planned — ")
    assert _left_behind(work)() == []

    # a tree another verify holds: failed, locked, exit 2
    with proc.lock(record.verify_base(), vrun._tree_lock_name(app, "web"), 1):
        lines = []
        held = mt.run_mutate(app, mt.MutateOptions(screens=["register"], platforms=["web"], force=True, lock_wait=1),
                             progress=lines.append)
    pair = mt.to_json(held)["pairs"][0]
    assert held.exit == 2 and (pair["state"], pair["reason"]) == ("failed", "locked")
    assert f"verify mutate: register [web] failed — another verify holds {vrun._tree_lock_name(app, 'web')} " \
           f"(pid {os.getpid()})" in lines

    # the _app pair: no rows, the app contracts' unit cases
    s = run.run_verify(app, screens=["_app"], platforms=["web"], coverage=True, timeout=None, lock_wait=60,
                       keep_temp=False, progress=None)
    assert s.exit == 0, run.to_json(s)
    run_doc = json.loads(Path(s.platforms[0].screens[0].record).read_text(encoding="utf-8"))
    lines = []
    report = mt.run_mutate(app, mt.MutateOptions(screens=["_app"], platforms=["web"], budget=0, screen_budget=0),
                           progress=lines.append)
    doc = json.loads(Path(report.pairs[0].record).read_text(encoding="utf-8"))
    assert record.validate_record(doc, strict=True) is None
    assert doc["screen"] == "_app" and doc["rows"] == [] and doc["inputs"] == run_doc["inputs"]
    assert [(u["target"], u["case"]) for u in doc["unit"]] == [(u["target"], u["case"]) for u in run_doc["unit"]]
    assert doc["run"]["command"] == ["jsonui-test", "verify", "mutate", "_app", "--platform", "web"]
    assert _left_behind(work)() == []
