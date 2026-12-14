"""A line-precision arm may be if-implicit-else (06 §12.3 3, 01's unexecutedBranch condition).

Android's line arms (JaCoCo counts a line, not a column) name the line of a
plain `if` without `else` whose then side ran once "if-implicit-else"; every
other partly run line is "line-partial". The record's condition for
`precision: "line"` takes both kinds and still wants the columns null. Before
it took both, the writer's own strict check refused the record it had made,
the run ended cannot_start, and no record was left for mutate.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from jsonui_test_cli.verify import record as vr
from jsonui_test_cli.verify.unexecuted import android_arms, finish
from tests.test_verify_unexecuted import method_extents, summary

SAMPLES = Path(__file__).parent / "fixtures" / "verify-record"
SAMPLE = SAMPLES / "valid" / "line_arm.android.run.json"

PATH = "android/app/src/main/java/com/example/app/viewmodels/ListEditViewModel.kt"
SOURCE = """package com.example.app.viewmodels

class ListEditViewModel {
    private val values = mutableListOf<Int>()

    fun removeValue(index: Int) {
        if (index in values.indices) {
            values.removeAt(index)
        }
        save()
    }

    private fun save() {}
}
"""
#: JaCoCo's lines (nr -> mi, ci, mb, cb): the if line ran one of its two sides,
#: the then body ran once.
LINES = {7: (0, 4, 1, 1), 8: (0, 3, 0, 0), 10: (0, 2, 0, 0)}


def _arms_of_the_plain_if():
    extents = method_extents(SOURCE, "kotlin", "ListEditViewModel", PATH, ("removeValue",))
    arms = android_arms(PATH, SOURCE, LINES, extents)
    return finish(arms, extents, {PATH: SOURCE}, "kotlin")


def _run_record(extents: list, branches: list) -> dict:
    """The line_arm sample, carrying these extents and branches of PATH."""
    doc = json.loads(SAMPLE.read_text("utf-8"))
    old = doc["scope"]["real"][0]["path"]
    for f in doc["inputs"]["files"]:
        if f["path"] == old:
            f["path"] = PATH
    doc["inputs"]["files"].sort(key=lambda f: f["path"].encode("utf-8"))
    doc["inputs"]["hash"] = vr.combined_hash(doc["inputs"]["files"])
    doc["scope"]["real"][0]["path"] = PATH
    doc["extents"] = extents
    doc["unexecuted"]["branches"] = branches
    return doc


def _line_branch(doc: dict) -> dict:
    (branch,) = [b for b in doc["unexecuted"]["branches"] if b["precision"] == "line"]
    return branch


def test_the_line_of_a_plain_if_whose_then_ran_once_is_written(tmp_path):
    extents, branches, notes = _arms_of_the_plain_if()
    assert notes == []
    assert summary(branches) == [(7, "if-implicit-else", "line", [], None)]
    assert branches[0]["start"] == {"line": 7, "column": None}

    doc = _run_record(extents, branches)
    assert vr.validate_record(doc, file_name="line_arm.android.run.json", strict=True) is None
    written = vr.write_record(tmp_path, doc)
    back, reason = vr.read_record(written)
    assert reason is None
    assert _line_branch(back)["kind"] == "if-implicit-else"


def test_the_shared_sample_holds_a_line_precision_if_implicit_else():
    doc = json.loads(SAMPLE.read_text("utf-8"))
    branch = _line_branch(doc)
    assert (branch["kind"], branch["start"]["column"], branch["end"]["column"]) == ("if-implicit-else", None, None)
    assert vr.validate_record(doc, file_name=SAMPLE.name, strict=True) is None


def test_a_line_partial_record_written_before_still_reads(tmp_path):
    """Records written before the condition took if-implicit-else hold line-partial: they still read and pass."""
    extents, branches, _notes = _arms_of_the_plain_if()
    branch = dict(branches[0], kind="line-partial")
    branch["id"] = vr.branch_id(PATH, "method", "removeValue", "line-partial", branch["excerpt"], 0)
    doc = _run_record(extents, [branch])
    assert vr.validate_record(doc, file_name="line_arm.android.run.json", strict=True) is None
    path = tmp_path / "line_arm.android.run.json"
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    back, reason = vr.read_record(path)
    assert reason is None
    assert _line_branch(back)["kind"] == "line-partial"


def test_a_line_precision_arm_still_has_no_columns_and_no_other_kind():
    base = json.loads(SAMPLE.read_text("utf-8"))
    for kind in ("line-partial", "if-implicit-else"):
        doc = copy.deepcopy(base)
        _line_branch(doc).update(kind=kind, start={"line": 14, "column": 5})
        assert vr.validate_record(doc, file_name=SAMPLE.name, strict=True) == "strict:unexecuted.branches[0]", kind
    for kind in ("if-then", "if-else", "switch-case"):
        doc = copy.deepcopy(base)
        _line_branch(doc)["kind"] = kind
        assert vr.validate_record(doc, file_name=SAMPLE.name, strict=True) == "strict:unexecuted.branches[0]", kind
