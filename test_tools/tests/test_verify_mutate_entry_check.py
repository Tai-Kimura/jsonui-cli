"""07 §8 step 6: the baseline's entry check. A switched file none of whose entries any test reached was not loaded
(the pair fails); in a loaded file, a method whose depth-0 entry nobody reached gets a line (its rows run another
function, e.g. a harness that calls a sibling of the method) and the pair goes on."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import mutant_switch as ms
from jsonui_test_cli.verify.mutate import Item, MutateOptions, _Run
from jsonui_test_cli.verify.mutate_types import JobFailed
from jsonui_test_cli.verify.mutator import Scope

PATH = "app/src/main/kotlin/sample/SheetViewModel.kt"
# three functions in one file: onShow (depth 0 of method:onShow), show (its depth-1 callee, a public sibling),
# onRetry (depth 0 of method:onRetry). Entry numbers 1, 2, 3.
FUNCS = [SimpleNamespace(name="onShow", body_open=10, decl_start=5),
         SimpleNamespace(name="show", body_open=40, decl_start=30),
         SimpleNamespace(name="onRetry", body_open=80, decl_start=70)]
PLAN = {PATH: [Scope("method:onShow", "onShow", 10, 20, 0, True),
               Scope("method:onShow", "show", 40, 60, 1, True),
               Scope("method:onRetry", "onRetry", 80, 90, 0, True)]}
BOARD = SimpleNamespace(files={PATH: SimpleNamespace(functions=FUNCS)},
                        n_of={(PATH, 5): 1, (PATH, 30): 2, (PATH, 70): 3})


def _items(reached_by_show: set[int], reached_by_retry: set[int]) -> list[Item]:
    return [Item(("row", "onShow", 1), "method:onShow", [], "onShow branch 1", True,
                 ms.Reach(entries=set(reached_by_show))),
            Item(("row", "onRetry", 1), "method:onRetry", [], "onRetry branch 1", True,
                 ms.Reach(entries=set(reached_by_retry)))]


def _run(lines: list[str]) -> _Run:
    return _Run(Path("."), MutateOptions(), lines.append, lambda s: None)


PAIR = SimpleNamespace(screen="sheet", platform="android")


def test_a_method_whose_rows_skip_its_body_gets_a_line_and_the_pair_goes_on():
    # the onShow rows call show() directly (entry 2), never onShow (entry 1); onRetry is entered (entry 3)
    lines: list[str] = []
    _run(lines)._check_entries(PAIR, _items({2}, {3}), BOARD, PLAN, set())
    assert lines == ["verify mutate: sheet [android] onShow: the rows never entered its body "
                     "(the harness calls another function) — its mutants are reached by no test"]


def test_a_file_with_no_entry_reached_still_fails_as_not_loaded():
    lines: list[str] = []
    with pytest.raises(JobFailed) as e:
        _run(lines)._check_entries(PAIR, _items(set(), set()), BOARD, PLAN, set())
    assert e.value.code == "baseline-diverged"
    assert e.value.text == f"the switched source of {PATH} was not loaded (no entry was reached)"
    assert lines == []


def test_every_depth0_entry_reached_says_nothing():
    lines: list[str] = []
    _run(lines)._check_entries(PAIR, _items({1, 2}, {3}), BOARD, PLAN, set())
    assert lines == []


def test_a_dropped_entry_does_not_count_as_loaded():
    # only the dropped entry (show, -2) was reached: the file counts as not loaded
    with pytest.raises(JobFailed):
        _run([])._check_entries(PAIR, _items({2}, set()), BOARD, PLAN, {-2})
