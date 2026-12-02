"""07 §15.4: the safety net's opt-out is exactly the end-to-end tests of verify mutate.

Every test module whose file name holds both `mutate` and `e2e` runs the real tools and must carry
`pytestmark = pytest.mark.real_processes` (without it the net replaces the real clean-up with recorders, and a run
leaves its simulator or marked JVMs behind). No other module may carry the mark, at module level or on a test.
"""
from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).parent


def _module_mark(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            if "real_processes" in ast.unparse(node.value):
                return True
    return False


def _any_mark(text: str) -> bool:
    return "real_processes" in text


def test_the_end_to_end_modules_of_mutate_carry_the_mark_and_no_other_module_does():
    e2e, others = [], []
    for p in sorted(TESTS.glob("test_*.py")):
        if p.name == Path(__file__).name:
            continue
        text = p.read_text(encoding="utf-8")
        if "mutate" in p.name and "e2e" in p.name:
            e2e.append(p.name)
            assert _module_mark(ast.parse(text)), f"{p.name}: no module-level pytestmark = pytest.mark.real_processes"
        elif _any_mark(text):
            others.append(p.name)
    assert e2e, "no end-to-end module of verify mutate was found"
    assert others == [], f"only the end-to-end modules of verify mutate may leave the net: {others}"
