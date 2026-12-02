"""07 §15.1 S3 and 07 §1.1: verify mutate's files start no process themselves (only proc.run_native / capture) and
never name `--stop` (gradlew --stop)."""
from __future__ import annotations

import ast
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
