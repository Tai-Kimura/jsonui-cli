"""06 §2.6 `jsonui-test verify clean`: removes the kept iOS DerivedData (06 §6.8) of this work tree, or with --all of
every store, and nothing else. The store base (JSONUI_TEST_VERIFY_DIR) and HOME are in tmp_path; every removal
happens there."""
from __future__ import annotations

import fcntl
import json
import sys
from pathlib import Path

import pytest

from jsonui_test_cli import cli
from jsonui_test_cli.verify import clean as vclean
from jsonui_test_cli.verify import proc, record

K1, K2 = "1111111111111111", "2222222222222222"


@pytest.fixture
def world(tmp_path, monkeypatch):
    base = tmp_path / "base"
    home = tmp_path / "home"
    home.mkdir()
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(record.BASE_ENV, str(base))
    monkeypatch.setattr(record, "locate_store",
                        lambda a: record.StoreLocation(K1, base / K1, str(a), str(a), "."))
    monkeypatch.chdir(app)
    mine = base / K1 / "_ios-derived" / proc.tree_id(app)
    other_tree = base / K1 / "_ios-derived" / "aaaaaaaaaaaaaaaa"     # another worktree of the same store
    other_store = base / K2 / "_ios-derived" / "bbbbbbbbbbbbbbbb"
    for d in (mine, other_tree, other_store):
        (d / "Build" / "Products").mkdir(parents=True)
        (d / "Build" / "Products" / "App").write_bytes(b"x" * 2048)
    kept = [base / K1 / "register.ios.run.json", base / K1 / "_ios-packages" / "p", base / "_locks" / "tree-x.lock",
            base / K2 / "_ios-packages" / "q", base / K2 / "_ios-derived" / "not-a-tree" / "f"]
    for f in kept:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("keep")
    return {"base": base, "app": app, "mine": mine, "other_tree": other_tree, "other_store": other_store,
            "kept": kept, "home": home}


def _main(capsys, *argv):
    mp = pytest.MonkeyPatch()
    mp.setattr(sys, "argv", ["jsonui-test", "verify", "clean", *argv])
    try:
        code = cli.main()
    finally:
        mp.undo()
    out = capsys.readouterr()
    return code, out.out.splitlines(), out.err.splitlines()


def test_without_all_only_this_tree(world, capsys):
    code, out, err = _main(capsys)
    assert code == 0 and err == []
    assert out == [f"verify clean: removed {world['mine']} (0.0 MiB)", "verify clean: exit 0"]
    assert not world["mine"].exists() and world["other_tree"].exists() and world["other_store"].exists()
    assert all(f.exists() for f in world["kept"])
    code, out, _err = _main(capsys)
    assert code == 0 and out == ["verify clean: nothing to remove", "verify clean: exit 0"]


def test_all_removes_every_kept_tree_and_keeps_the_rest(world, capsys):
    code, out, _err = _main(capsys, "--all", "--json")
    doc = json.loads("\n".join(out))
    assert code == 0 and doc["format"] == "jsonui-verify-clean" and doc["version"] == 1 and doc["exit"] == 0
    assert sorted(r["path"] for r in doc["removed"]) == sorted(
        str(world[k]) for k in ("mine", "other_tree", "other_store"))
    assert all(r["bytes"] == 2048 for r in doc["removed"])
    assert not any(world[k].exists() for k in ("mine", "other_tree", "other_store"))
    assert all(f.exists() for f in world["kept"])
    assert not (world["home"] / "Library").exists()


def test_a_held_tree_lock_keeps_the_folder_and_ends_2(world, capsys):
    locks = world["base"] / "_locks"
    locks.mkdir(parents=True, exist_ok=True)
    name = f"tree-{world['mine'].name}-ios.lock"
    with open(locks / name, "a+") as f:            # another verify, another open file description
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        f.write(json.dumps({"pid": 4242}) + "\n")
        f.flush()
        code, out, err = _main(capsys)
    assert code == 2 and world["mine"].exists()
    assert err == [f"verify clean: another verify holds {name} (pid 4242)"]
    assert out == ["verify clean: exit 2"]


def test_a_store_that_cannot_be_located_ends_2(world, capsys, monkeypatch):
    def nowhere(a):
        raise record.VerifyStoreError("not inside a git work tree")
    monkeypatch.setattr(record, "locate_store", nowhere)
    code, out, err = _main(capsys)
    assert code == 2 and err == ["verify clean: not inside a git work tree"] and world["mine"].exists()


def test_a_folder_that_cannot_be_removed_ends_2(world, capsys, monkeypatch):
    def refuse(path):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(vclean, "remove_kept_derived", refuse)
    code, _out, err = _main(capsys)
    assert code == 2 and err == [f"verify clean: could not remove {world['mine']}: Permission denied"]
