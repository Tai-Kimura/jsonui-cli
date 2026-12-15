"""07 §12.4: the partial state — a pair stopped midway keeps what its finished mutant runs found, in the state file
(partial: true), and the next run picks it up; with 17.5's fake Engine (test_verify_mutate_flow's table)."""
from __future__ import annotations

import json
import os
import signal
from pathlib import Path

import pytest

from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import proc, record
from jsonui_test_cli.verify.mutate_types import JobFailed, RunResult, Verdict

from tests import test_verify_mutate_flow as FL

#: the table's mutant runs in order (A then B), as (k, tests): FL.test_the_table's calls without the baselines
RUNS = [(1, ("r1",)), (2, ("r1",)), (3, ("r2", "r2a")), (4, ("r2a",)), (5, ("r3",)), (1, ("r2", "r2a", "r3")),
        (2, ("r2", "r2a", "r3"))]


class StopAt(FL.Engine):
    """Interrupted inside the n-th mutant run (1-based), as a signal arriving while the engine runs."""

    def __init__(self, n, **kw):
        super().__init__(**kw)
        self.n = n

    def run(self, job, tests, mutant, reach, timeout_s):
        if mutant and sum(1 for c in self.calls if c[0]) + 1 == self.n:
            self.calls.append(("stopped", mutant))
            raise proc.Interrupted(signal.SIGINT)
        return super().run(job, tests, mutant, reach, timeout_s)


def _state_raw(w):
    return json.loads(mt.state_path(w.store.dir, "s", "web").read_text(encoding="utf-8"))


def _found(state) -> dict:
    """(mutant id, test key) -> k over tried and settled."""
    out = {}
    for t in state["tests"]:
        for mid, v in {**t["tried"], **t["settled"]}.items():
            out[(mid, tuple(t["key"]))] = v["k"]
    return out


def _again(tmp_path, first, name="again", **kw):
    w2 = FL._world(tmp_path / name, **kw)
    w2.store.dir = first.store.dir
    w2.runner.store = w2.store
    return w2


def _through(tmp_path):
    w = FL._world(tmp_path / "through")
    doc, state = FL._go(w)
    return doc, state


def _same(doc_a, doc_b):
    for k in ("mutants", "rows", "unit", "complete"):
        assert doc_a[k] == doc_b[k], k


@pytest.mark.parametrize("n", range(1, len(RUNS) + 1))
def test_stopped_in_run_n_keeps_runs_before_it_and_resumes_from_it(tmp_path, n):
    w = FL._world(tmp_path / "stopped", engine=StopAt(n))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    assert w.pair.report.record is None
    assert not (Path(w.store.dir) / record.record_name("s", "web", "mutation")).exists()
    spath = mt.state_path(w.store.dir, "s", "web")
    want = set()
    if n == 1:
        assert not spath.exists()                       # nothing went into K: nothing written
    else:
        raw = _state_raw(w)
        assert raw["partial"] is True and raw["version"] == 3 and raw["baselineUnstable"] is False
        found = _found(raw)
        want = {(FL._id(k), ref.key) for k, names in RUNS[:n - 1] for ref in FL.ROWS if FL.NAME[ref] in names}
        assert set(found) == want                       # runs 1 .. n-1, and not run n
        assert raw["baselineWallS"] > 0 and set(raw["units"]) == {"method:onSubmit"}
    if spath.parent.exists():                           # no temporary file left
        assert [p.name for p in spath.parent.iterdir()] == ([spath.name] if n > 1 else [])

    w2 = _again(tmp_path, w)
    doc2, state2 = FL._go(w2)
    mutant_calls = [(c[0], c[1]) for c in w2.engine.calls if c[0]]
    assert mutant_calls == RUNS[n - 1:]                 # runs 1 .. n-1 not tried again; run n first
    assert state2["partial"] is False
    picked = [x for x in w2.lines if "picked up" in x]
    if n == 1:
        assert picked == []
    else:
        got = len(want)
        assert [x.split("] ")[1] for x in picked] == [f"picked up {got} result(s) from a run that was stopped"]
        lines = [x.split("] ")[1].split(" —")[0] for x in w2.lines]
        assert lines.index("baseline ok") < lines.index(f"picked up {got} result(s) from a run that was stopped")
    doc, state = _through(tmp_path)
    _same(doc2, doc)
    assert _found(state2) == _found(state)


def test_a_partial_state_reads_as_the_end_state_rules_but_is_never_cached(tmp_path):
    """12.4.5: read like any state (12.1 / 12.2), never `cached` (the cached side is in test_verify_mutate_
    preconditions); a complete mutation.json from an earlier run beside it does not make the pair done."""
    w = FL._world(tmp_path / "first")
    FL._go(w)
    raw = _state_raw(w)
    raw["partial"] = True
    mt._write_state(mt.state_path(w.store.dir, "s", "web"), raw)
    state = mt.read_state(mt.state_path(w.store.dir, "s", "web"))
    assert state is not None and state["partial"] is True
    w2 = _again(tmp_path, w)
    doc2, state2 = FL._go(w2)
    assert [c for c in w2.engine.calls if c[0]] == []   # every result picked up; only the two baselines ran
    assert w2.pair.report.carried_units == ["method:onSubmit"]
    assert state2["partial"] is False


def test_a_closing_baseline_that_fails_leaves_no_partial_result(tmp_path):
    """12.4.7: the end state with tests and mutants empty, baselineUnstable true, partial false."""
    w = FL._world(tmp_path / "stopped", engine=StopAt(4))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    assert _state_raw(w)["partial"] is True
    w2 = _again(tmp_path, w, engine=FL.Engine(closing_fails={FL.R3}))
    FL._go(w2)
    raw = _state_raw(w2)
    assert raw["tests"] == [] and raw["mutants"] == {} and raw["baselineUnstable"] is True and raw["partial"] is False


def test_a_killed_picked_up_from_a_partial_state_runs_in_the_closing_baseline(tmp_path):
    """07 §8 (ii) / §12.4.11: r2's killed (m3, run 3) is written to the partial state and the pair is stopped; the
    next run kills nothing new, yet the closing baseline runs r2 — the stopped run never got to its closing one."""
    w = FL._world(tmp_path / "stopped", engine=StopAt(4))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    assert _found(_state_raw(w))[(FL._id(3), FL.R2.key)] == "killed"
    w2 = _again(tmp_path, w, engine=FL.Engine(no_kill=True))
    FL._go(w2)
    assert w2.engine.calls[-1] == (0, ("r2",), False)
    assert any("closing baseline ok" in x for x in w2.lines)
    # and it is a real check: r2 failing the closing baseline makes the pair unstable
    w3 = FL._world(tmp_path / "stopped3", engine=StopAt(4))
    with pytest.raises(proc.Interrupted):
        FL._go(w3)
    w4 = _again(tmp_path, w3, name="again4", engine=FL.Engine(no_kill=True, closing_fails={FL.R2}))
    FL._go(w4)
    assert any("closing baseline failed — onSubmit#2 did not pass" in x for x in w4.lines)
    assert _state_raw(w4)["baselineUnstable"] is True


def test_a_first_baseline_that_failed_leaves_the_state_file_byte_for_byte(tmp_path):
    """12.4.4: no partial state before the first baseline is done; the earlier state is not touched."""
    w = FL._world(tmp_path / "stopped", engine=StopAt(3))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    before = mt.state_path(w.store.dir, "s", "web").read_bytes()

    class RedBaseline(FL.Engine):
        def run(self, job, tests, mutant, reach, timeout_s):
            self.calls.append((mutant, tests, reach))
            return RunResult("ok", {t: Verdict("failed", 0.1, "x") for t in tests}, 1.0,
                             {t: None for t in tests} if reach else None, "", raw=[])

    w2 = _again(tmp_path, w, engine=RedBaseline())
    with pytest.raises(JobFailed):
        FL._go(w2)
    assert mt.state_path(w.store.dir, "s", "web").read_bytes() == before


def test_a_refused_record_puts_the_state_file_back(tmp_path, monkeypatch):
    """12.3: no state for a record that cannot be written — the partial states this run wrote go, the state file
    is the earlier one byte for byte (with none before, there is none after: FL's m5 test)."""
    w = FL._world(tmp_path / "first")
    FL._go(w)
    before = mt.state_path(w.store.dir, "s", "web").read_bytes()

    def refuse(store_dir, doc):
        raise record.VerifyRecordError("strict:rows[0].killer")

    monkeypatch.setattr(record, "write_record", refuse)
    w2 = _again(tmp_path, w, afters={4: "a4-changed"})          # m4 runs again: a partial state is written
    writes = []
    real = mt._write_state_bytes
    monkeypatch.setattr(mt, "_write_state_bytes", lambda p, d: (writes.append(json.loads(d)["partial"]
                                                                              if d != before else "back"),
                                                                 real(p, d)))
    FL._go(w2)
    assert w2.pair.report.reason == "record-rejected"
    assert True in writes and writes[-1] == "back"
    assert mt.state_path(w.store.dir, "s", "web").read_bytes() == before


def test_a_signal_while_the_partial_state_is_written(tmp_path, monkeypatch):
    """12.4.3: the three signals are held while it is written — the file is the new content, no temporary file,
    and the Interrupted comes after. Only this process's own SIGINT, with mutate's own trap installed."""
    w = FL._world(tmp_path / "w")
    saved = proc.trap_interrupts()
    assert saved is not None, "the trap must be installed before a SIGINT is sent to this process"
    sent = []
    real_fsync = os.fsync

    def fsync_and_signal(fd):
        if not sent:
            sent.append(True)
            os.kill(os.getpid(), signal.SIGINT)        # held: delivered when the write is over
        real_fsync(fd)

    monkeypatch.setattr(mt.os, "fsync", fsync_and_signal)
    try:
        with pytest.raises(proc.Interrupted):
            FL._go(w)
    finally:
        proc.restore_interrupts(saved)
    spath = mt.state_path(w.store.dir, "s", "web")
    raw = _state_raw(w)
    assert raw["partial"] is True and set(_found(raw)) == {(FL._id(1), FL.R1.key)}
    assert [p.name for p in spath.parent.iterdir()] == [spath.name]


def test_an_error_inside_the_write_leaves_the_old_content_and_no_temporary_file(tmp_path, monkeypatch):
    w = FL._world(tmp_path / "w", engine=StopAt(3))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    spath = mt.state_path(w.store.dir, "s", "web")
    before = spath.read_bytes()

    def broken(fd):
        raise proc.Interrupted(signal.SIGTERM)

    monkeypatch.setattr(mt.os, "fsync", broken)
    w2 = _again(tmp_path, w)
    with pytest.raises(proc.Interrupted):
        FL._go(w2)
    assert spath.read_bytes() == before
    assert [p.name for p in spath.parent.iterdir()] == [spath.name]


def test_a_timeout_is_a_result_and_is_written(tmp_path):
    """12.4.2: the 9.1 timeout is a result (noverdict); the partial state after it holds it."""
    class TimeoutThenStop(FL.Engine):
        def run(self, job, tests, mutant, reach, timeout_s):
            done = sum(1 for c in self.calls if c[0])
            if mutant and done == 1:
                self.calls.append(("stopped", mutant))
                raise proc.Interrupted(signal.SIGINT)
            if mutant == 1:
                self.calls.append((mutant, tuple(FL.NAME[t] for t in tests), reach))
                return RunResult("timeout", {t: Verdict("timeout", 9.0, "") for t in tests}, 9.0, None, "")
            return super().run(job, tests, mutant, reach, timeout_s)

    w = FL._world(tmp_path / "w", engine=TimeoutThenStop())
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    raw = _state_raw(w)
    assert raw["partial"] is True and _found(raw) == {(FL._id(1), FL.R1.key): "noverdict"}


def test_a_version_2_state_reads_as_partial_false_and_carries(tmp_path):
    w = FL._world(tmp_path / "first")
    FL._go(w)
    raw = _state_raw(w)
    raw["version"] = 2
    del raw["partial"]
    mt._write_state(mt.state_path(w.store.dir, "s", "web"), raw)
    assert mt.read_state(mt.state_path(w.store.dir, "s", "web"))["partial"] is False
    assert mt.baseline_estimate(mt.state_path(w.store.dir, "s", "web")) == raw["baselineWallS"]
    w2 = _again(tmp_path, w)
    FL._go(w2)
    assert [c for c in w2.engine.calls if c[0]] == [] and w2.pair.report.carried_units == ["method:onSubmit"]
    assert not any("picked up" in x for x in w2.lines)  # an end state: nothing "picked up"


def test_the_estimate_before_a_pair_reads_a_partial_states_baseline(tmp_path):
    """12.4.9: 13's estimate uses a partial state's baselineWallS (the same first baseline)."""
    w = FL._world(tmp_path / "w", engine=StopAt(2))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    raw = _state_raw(w)
    assert raw["partial"] is True
    assert mt.baseline_estimate(mt.state_path(w.store.dir, "s", "web")) == raw["baselineWallS"]


def test_an_older_cli_reads_a_version_3_state_as_no_state(tmp_path, monkeypatch):
    """12.3: version 3 so that a cli reading only 2 never takes a partial state for an end state."""
    w = FL._world(tmp_path / "w", engine=StopAt(3))
    with pytest.raises(proc.Interrupted):
        FL._go(w)
    monkeypatch.setattr(mt, "STATE_VERSIONS_READ", (2,))
    assert mt.read_state(mt.state_path(w.store.dir, "s", "web")) is None


# --- 07 §12.4.12 / §15.5: mutate._restore_state (record-rejected only) ---

def test_restore_touches_only_the_pairs_own_state_file(tmp_path):
    store = tmp_path / "store"
    mine = mt.state_path(store, "s", "web")
    other = mt.state_path(store, "t", "web")
    other_android = mt.state_path(store, "s", "android")
    for p, text in ((mine, b"partial"), (other, b"other"), (other_android, b"android")):
        mt._write_state_bytes(p, text)
    assert mt._restore_state(store, "s", "web", b"before") is None
    assert mine.read_bytes() == b"before"
    assert other.read_bytes() == b"other" and other_android.read_bytes() == b"android"
    assert mt._restore_state(store, "s", "web", None) is None          # none when the pair started: removed
    assert not mine.exists()
    assert other.read_bytes() == b"other" and other_android.read_bytes() == b"android"
    assert sorted(p.name for p in mine.parent.iterdir()) == [other_android.name, other.name]
    assert mt._restore_state(store, "s", "web", None) is None          # already gone: nothing to do


def test_restore_leaves_a_link_alone(tmp_path):
    store = tmp_path / "store"
    target = tmp_path / "elsewhere.json"
    target.write_bytes(b"not the store's")
    link = mt.state_path(store, "s", "web")
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    for before in (None, b"before"):
        said = mt._restore_state(store, "s", "web", before)
        assert said and "is a link" in said
        assert link.is_symlink() and target.read_bytes() == b"not the store's"


def test_restore_refuses_a_mutate_folder_that_is_a_link_elsewhere(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    away = tmp_path / "away"
    away.mkdir()
    (away / "s.web.state.json").write_bytes(b"away")
    (store / ".mutate").symlink_to(away)
    said = mt._restore_state(store, "s", "web", None)
    assert said and "not the store's own .mutate folder" in said
    assert (away / "s.web.state.json").read_bytes() == b"away"


@pytest.mark.parametrize("screen,platform", [("../x", "web"), ("a/b", "web"), ("", "web"), (".hidden", "web"),
                                             ("s", "desktop"), ("s", "../web")])
def test_restore_refuses_an_odd_name(tmp_path, screen, platform):
    store = tmp_path / "store"
    mt._write_state_bytes(mt.state_path(store, "s", "web"), b"keep")
    said = mt._restore_state(store, screen, platform, None)
    assert said and "an odd name" in said
    assert mt.state_path(store, "s", "web").read_bytes() == b"keep"
    assert [p.name for p in (store / ".mutate").iterdir()] == ["s.web.state.json"]
