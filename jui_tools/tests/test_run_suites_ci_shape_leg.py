"""run-suites.sh's leg "python suite in CI's shape": the node it gives the suite is CI's, and a red census says why.

Ticket jui-tools-plural-table-cldr-48-skips-on-node-with-cldr-49: the leg was red on a skip that only this machine's
node makes, and the log kept neither the test's name nor the reason."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
RUN_SUITES = REPO / "dev-guide/release/run-suites.sh"
spec = importlib.util.spec_from_file_location("ci_shape_node", REPO / "dev-guide/release/ci_shape_node.py")
ci_node = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_node)


# --- the node ---

def checkout(tmp_path, version="24.24.0", cldr="48.0"):
    for name, text in ((ci_node.VERSION_FILE, version + "\n"), (ci_node.TABLE, json.dumps({"cldr": cldr}))):
        (tmp_path / "repo" / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "repo" / name).write_text(text)
    return tmp_path / "repo"


def node(tmp_path, answer):
    home = tmp_path / "node"
    (home / "bin").mkdir(parents=True)
    (home / "bin/node").write_text(f"#!/bin/sh\necho '{answer}'\n")
    (home / "bin/node").chmod(0o755)
    return {"JSONUI_CI_NODE_DIR": str(home)}


def test_the_node_of_cis_version_and_the_tables_cldr_is_given(tmp_path):
    env = node(tmp_path, "24.24.0 48.0")
    assert ci_node.find(checkout(tmp_path), env) == (tmp_path / "node/bin", "")


@pytest.mark.parametrize("answer, said", [("24.23.0 48.0", "is 24.23.0, CI's is 24.24.0"),
                                          ("24.24.0 49.0", "has CLDR 49.0, the plural table 48.0"), ("", "does not run")])
def test_another_version_or_cldr_is_refused_with_how_to_put_it_right(tmp_path, answer, said):
    found, why = ci_node.find(checkout(tmp_path), node(tmp_path, answer))
    assert found is None and said in why
    assert "https://nodejs.org/dist/v24.24.0/node-v24.24.0-" in why and "\n" not in why


def test_no_node_there_is_refused_in_one_line(tmp_path):
    found, why = ci_node.find(checkout(tmp_path), {"JSONUI_CI_NODE_DIR": str(tmp_path / "none")})
    assert found is None and "no node at" in why and "SHASUMS256.txt" in why and "\n" not in why


def test_ci_reads_the_same_version_file():
    steps = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text())["jobs"]["python-suite"]["steps"]
    nodes = [i for i, st in enumerate(steps) if st.get("uses", "").startswith("actions/setup-node@")]
    assert len(nodes) == 1
    assert steps[nodes[0]]["with"] == {"node-version-file": ci_node.VERSION_FILE}
    assert nodes[0] < next(i for i, st in enumerate(steps) if st.get("name") == "Run unit tests")
    assert re.fullmatch(r"\d+\.\d+\.\d+\n", (REPO / ci_node.VERSION_FILE).read_text()), "a whole version: 24 alone moves"


def test_the_leg_runs_the_suite_on_that_node_and_nothing_else_does():
    text = RUN_SUITES.read_text()
    call = 'python3 "$CISHAPE/repo/dev-guide/release/ci_shape_node.py"'
    assert text.count(call) == 1
    assert text.count('PATH="$CI_NODE:$PATH"') == 1
    assert text.index("== python suite in CI's shape") < text.index(call) < text.index('PATH="$CI_NODE:$PATH"') \
        < text.index('--junitxml="$CISHAPE/report.xml"')


# --- the census ---

def run_report(tmp_path, function, log, rc):
    """run-suites.sh's own functions, on a log."""
    text = RUN_SUITES.read_text()
    body = "".join(re.search(rf"^{name}\(\) .*?(?:^\}}|\}}$)", text, re.M | re.S).group(0) + "\n"
                   for name in ("say", "bad", "keep_out", function))
    (tmp_path / "leg.log").write_text(log)
    script = f'fail=0\n{body}{function} "{tmp_path}/leg.log" {rc}\necho "fail=$fail"\n'
    return subprocess.run([shutil.which("bash"), "-c", script], capture_output=True, text=True,
                          env={"TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin"}).stdout


def run_census(tmp_path, log, rc):
    return run_report(tmp_path, "census_report", log, rc)


DECLARED = "".join(f"[collection] declared skip reason 'reason {i}': 0\n" for i in range(12))
SKIPPED = ("::error::1 test(s) skipped for a reason this repository has not declared.\n"
           "::error::  tests.test_x::test_the_table — node's CLDR is 49.0, the table's 48.0: not compared\n")


def test_a_red_census_prints_every_error_line_and_keeps_the_whole_log(tmp_path):
    log = "[collection] testcases=3 skipped=1\n" + DECLARED + SKIPPED
    out = run_census(tmp_path, log, 1)
    assert "tests.test_x::test_the_table — node's CLDR is 49.0" in out
    assert out.count("::error::") == 2
    assert "fail=1" in out
    kept = re.search(r"full log: (\S+?)\)", out)
    assert kept and Path(kept.group(1)).read_text() == log


def test_a_green_census_prints_its_count_and_keeps_nothing(tmp_path):
    out = run_census(tmp_path, "[collection] testcases=3 skipped=0\n" + DECLARED, 0)
    assert "testcases=3" in out and "fail=0" in out and "full log" not in out
    assert not list(tmp_path.glob("run-suites.*"))


# --- pytest ---

PYTEST_RED = ("..F\n=== FAILURES ===\n>       assert still and took >= 1.2\nE       assert (False)\n\ntests/test_x.py:251: AssertionError\n"
              "FAILED tests/test_x.py::test_waits - assert (False)\n1 failed, 2 passed in 3.10s\n")


def test_a_red_pytest_names_the_test_and_keeps_the_whole_log(tmp_path):
    out = run_report(tmp_path, "ci_pytest_report", PYTEST_RED, 1)
    assert "1 failed, 2 passed in 3.10s  exit=1" in out
    assert "FAILED tests/test_x.py::test_waits" in out and "fail=1" in out
    kept = re.search(r"full log: (\S+?)\)", out)
    assert kept and Path(kept.group(1)).read_text() == PYTEST_RED


def test_a_green_pytest_keeps_nothing(tmp_path):
    out = run_report(tmp_path, "ci_pytest_report", "...\n3 passed in 3.10s\n", 0)
    assert "3 passed in 3.10s  exit=0" in out and "fail=0" in out and "full log" not in out
    assert not list(tmp_path.glob("run-suites.*"))


def test_the_leg_reports_its_pytest_that_way_before_it_removes_the_checkout():
    text = RUN_SUITES.read_text()
    call = 'ci_pytest_report "$CISHAPE/pytest.log" "$rc"'
    assert text.count(call) == 1
    assert text.index('> "$CISHAPE/pytest.log" 2>&1') < text.index(call) < text.index('rm -rf "$CISHAPE"\n')
