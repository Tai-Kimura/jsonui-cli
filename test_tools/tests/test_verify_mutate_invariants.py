"""07 §15.1 S3 and 07 §1.1: verify mutate's files start no process themselves (only proc.run_native / capture) and
never name `--stop` (gradlew --stop)."""
from __future__ import annotations

import ast
import os
import re
import signal
from pathlib import Path

import pytest

VERIFY = Path(__file__).resolve().parents[1] / "jsonui_test_cli" / "verify"
L2 = ["mutate.py", "mutator.py", "mutant_switch.py", "mutate_types.py", "workdir.py", "engine_web.py",
      "engine_android.py", "engine_ios.py"]
LAUNCH_MODULES = {"subprocess", "pty", "multiprocessing"}
LAUNCH_ATTRS = {("os", n) for n in ("system", "popen", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv",
                                     "spawnve", "spawnvp", "spawnvpe", "execl", "execle", "execlp", "execlpe",
                                     "execv", "execve", "execvp", "execvpe", "posix_spawn", "posix_spawnp", "fork")}
LAUNCH_ATTRS |= {("asyncio", "create_subprocess_exec"), ("asyncio", "create_subprocess_shell")}


@pytest.mark.parametrize("name", L2)
def test_no_process_start_outside_proc(name):
    tree = ast.parse((VERIFY / name).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not {a.name.split(".")[0] for a in node.names} & LAUNCH_MODULES, (name, node.lineno)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] not in LAUNCH_MODULES, (name, node.lineno)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in LAUNCH_ATTRS, (name, node.lineno)


@pytest.mark.parametrize("name", sorted(p.name for p in VERIFY.glob("*.py")))
def test_s3_no_gradle_stop(name):
    tree = ast.parse((VERIFY / name).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "--stop" not in node.value, (name, node.lineno)


@pytest.mark.parametrize("signum,code", [(2, 130), (15, 143), (1, 129)])
def test_i8_a_signal_ends_with_128_plus_its_number(monkeypatch, tmp_path, signum, code):
    from jsonui_test_cli.verify import mutate as mt
    from jsonui_test_cli.verify import proc

    def interrupted(self):
        raise proc.Interrupted(signum)

    monkeypatch.setattr(mt._Run, "main", interrupted)
    assert mt.run_mutate(tmp_path, mt.MutateOptions()).exit == code



# --- 07 §15.4: the safety net is on wherever the clean-up can be reached ---

from tests._verify_mutate_safety import REAL, dead_pid, no_real_kills  # noqa: E402,F401 (autouse here too)

TESTS = Path(__file__).resolve().parent
#: Modules of the engines' author: they reach the clean-up through their own stand-ins (FakeWorkdir) or run the
#: real native end to end; listed in the L2 report for them to add the safety net.
OTHERS = {"test_verify_mutate_e2e_android.py", "test_verify_mutate_e2e_ios.py", "test_verify_mutate_engine_android.py",
          "test_verify_mutate_engine_ios.py"}
REACH = re.compile(r"\b(?:acquire|sweep|run_mutate|kill_marked|stop)\(|\.close\(\)")


def test_every_module_that_can_reach_the_clean_up_uses_the_safety_net():
    missing = []
    for path in sorted(TESTS.glob("test_*.py")):
        if path.name in OTHERS:
            continue
        text = path.read_text(encoding="utf-8")
        if "verify" not in path.name and "test_cli.py" != path.name:
            continue
        if ("workdir" in text or "run_mutate" in text) and REACH.search(text) and "no_real_kills" not in text:
            missing.append(path.name)
    assert missing == []


def test_the_safety_net_is_on(no_real_kills):
    from jsonui_test_cli.verify import workdir as wd
    assert wd._send is not REAL["_send"]
    assert wd._delete_simulator is not REAL["_delete_simulator"]
    assert wd._simulator_names is not REAL["_simulator_names"]
    with pytest.raises(AssertionError):
        os.kill(dead_pid(), signal.SIGTERM)
    with pytest.raises(AssertionError):
        os.killpg(dead_pid(), signal.SIGKILL)
    assert len(no_real_kills.refused) == 2
    no_real_kills.refused.clear()


def test_r2_two_signals_during_a_hold_raise_one_interrupted(no_real_kills):
    from jsonui_test_cli.verify import proc
    no_real_kills.allowed.add(os.getpid())
    saved = proc.trap_interrupts()
    caught = []
    try:
        held = proc.hold_interrupts()
        os.kill(os.getpid(), signal.SIGINT)
        os.kill(os.getpid(), signal.SIGHUP)
        try:
            proc.release_interrupts(held)
        except proc.Interrupted as e:
            caught.append(e.args[0])
        # a later signal (during a clean-up) does nothing either
        os.kill(os.getpid(), signal.SIGTERM)
    finally:
        proc.ignore_interrupts(saved)
        proc.restore_interrupts(saved)
    assert len(caught) == 1 and caught[0] in (signal.SIGINT, signal.SIGHUP)
