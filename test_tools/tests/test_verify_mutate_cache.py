"""07 §12: the unit hash and the state file."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from types import SimpleNamespace

from jsonui_test_cli import __version__
from jsonui_test_cli.verify import mutate as mt
from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutant_switch import Reach
from jsonui_test_cli.verify.mutate_types import Job

from tests import _verify_mutator as F

VM, PS, _ = F.PATHS["web"]


def _world(tmp_path, sources, unit_file="tests/PasswordStrength.test.ts", unit_text="test"):
    repo = tmp_path / "repo"
    files = []
    for path, text in sources.items():
        p = repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        files.append({"path": path, "role": "implementation", "sha256": hashlib.sha256(text.encode()).hexdigest()})
    u = repo / unit_file
    u.parent.mkdir(parents=True, exist_ok=True)
    u.write_text(unit_text, encoding="utf-8")
    files.append({"path": unit_file, "role": "unit-test", "sha256": hashlib.sha256(unit_text.encode()).hexdigest()})
    files.sort(key=lambda f: f["path"].encode())
    sites = [SimpleNamespace(target="PasswordStrength", sites=((str(u), None),))]
    job = Job("register", "web", SimpleNamespace(method_extents={}), F.SPEC, {"inputs": {"files": files}},
              unit_sites=sites)
    plan = M.plan_scopes(job, sources=sources)
    board = M.Board({"register": plan}, {"register": ["onSubmit"]})
    return repo, job, board


def _entries(board, *names):
    return {n for (p, d), n in board.n_of.items() for f in board.files[p].functions
            if f.decl_start == d and f.name in names}


def _hash(tmp_path, sources, reach_names=("constructor", "onSubmit", "isStrong", "updateData"), unknown=False,
          unit="method:onSubmit", **kw):
    repo, job, board = _world(tmp_path, sources, **kw)
    reach = None if unknown else Reach(set(), _entries(board, *reach_names))
    item = mt.Item(("row", "onSubmit", 1, None), "method:onSubmit", [], "onSubmit#1", True, reach)
    return mt.unit_hash(job, unit, [item], board, repo)


def test_a_body_no_test_reaches_does_not_count(tmp_path):
    src = F.fixture_sources("web")
    base = _hash(tmp_path / "a", src)
    changed = dict(src)
    changed[VM] = src[VM].replace('this.updateData({ emailError: "" });', 'this.updateData({ emailError: "x" });')
    assert _hash(tmp_path / "b", changed) == base                         # reset is not reached
    assert _hash(tmp_path / "c", changed, unknown=True) != _hash(tmp_path / "d", src, unknown=True)
    reached = dict(src)
    reached[VM] = src[VM].replace("this.updateData({ isSubmitting: false });", "this.updateData({ isSubmitting: true });")
    assert _hash(tmp_path / "e", reached) != base


def test_a_unit_test_file_counts_for_its_target_only(tmp_path):
    src = F.fixture_sources("web")
    a = _hash(tmp_path / "a", src, unit="helper:PasswordStrength")
    b = _hash(tmp_path / "b", src, unit="helper:PasswordStrength", unit_text="changed")
    assert a != b
    assert _hash(tmp_path / "c", src) == _hash(tmp_path / "d", src, unit_text="changed")


def test_the_operator_set_version_counts(tmp_path, monkeypatch):
    src = F.fixture_sources("web")
    a = _hash(tmp_path / "a", src)
    monkeypatch.setattr(M, "OPERATOR_SET_VERSION", M.OPERATOR_SET_VERSION + 1)
    assert _hash(tmp_path / "b", src) != a


def test_the_state_file(tmp_path):
    path = mt.state_path(tmp_path / "store", "register", "web")
    doc = {"format": mt.STATE_FORMAT, "version": 1, "tool": __version__, "inputsHash": "x"}
    mt._write_state(path, doc)
    assert mt.read_state(path) == doc
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    path.write_text("{broken", encoding="utf-8")
    assert mt.read_state(path) is None
    path.write_text(json.dumps({**doc, "tool": "0.0.0"}), encoding="utf-8")
    assert mt.read_state(path) is None
