"""The verification record: store location, names, hashes, writing and checking (T1-T17).

Reads the shared samples in fixtures/verify-record/ (a byte-identical copy of
the canonical specs/vectors/verify-record/, guarded by
dev-guide/ci/check-canonical-sync.py). Every test writes only under tmp_path:
JSONUI_TEST_VERIFY_DIR points at tmp_path/"state", git runs with no system or
global config, and HOME and XDG_STATE_HOME point at a home of this module's
own. The default record store is looked for under that home only: after every
test, and once more at the end, it must not exist — a write that forgot
JSONUI_TEST_VERIFY_DIR lands there and turns red. The person's real
~/.local/state/jsonui-test/verify is never read: another process on the
machine (an app running `jsonui-test verify`) may write there during the run,
and once turned this module red with nothing wrong in the code (ticket
2026-12-03-verify-record-default-store-check-reads-the-real-home).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from jsonui_test_cli.verify import proc
from jsonui_test_cli.verify import record as vr

SAMPLES = Path(__file__).parent / "fixtures" / "verify-record"
VECTORS = json.loads((SAMPLES / "vectors.json").read_text("utf-8"))
EXPECT = json.loads((SAMPLES / "expect.json").read_text("utf-8"))
#: The default store below a home: what verify_base answers with no JSONUI_TEST_VERIFY_DIR.
STORE_UNDER_HOME = Path(".local") / "state" / "jsonui-test" / "verify"


def _listing(path: Path):
    return sorted(os.listdir(path)) if path.is_dir() else None


def default_store_leak(home: Path):
    """What the default store under *home* holds, or None when there is none."""
    return _listing(home / STORE_UNDER_HOME)

GIT_C = ["-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
GIT_DATE = "2026-12-02T00:00:00Z"


@pytest.fixture(scope="module")
def module_home(tmp_path_factory) -> Path:
    """The home every test of this module runs under (HOME and XDG_STATE_HOME)."""
    return tmp_path_factory.mktemp("home")


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch, module_home):
    monkeypatch.setenv("HOME", str(module_home))
    monkeypatch.setenv("XDG_STATE_HOME", str(module_home / ".local" / "state"))
    monkeypatch.setenv("JSONUI_TEST_VERIFY_DIR", str(tmp_path / "state"))
    # locate_store's own git reads os.environ: keep the person's git config out of it too.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    assert proc.CAPTURE_DIR is None
    before = default_store_leak(module_home)
    yield
    # Named at the test that wrote it (test_zz_default_store_untouched says it once more at the end).
    assert default_store_leak(module_home) == before, "written to the default record store (JSONUI_TEST_VERIFY_DIR not passed?)"


def _git(*args, cwd=None):
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null",
               GIT_AUTHOR_DATE=GIT_DATE, GIT_COMMITTER_DATE=GIT_DATE)
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        env.pop(name, None)
    result = subprocess.run(["git", *GIT_C, *args], cwd=cwd, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def _repo(path: Path) -> Path:
    _git("init", "-q", str(path))
    _git("-C", str(path), "commit", "-q", "--allow-empty", "-m", "init")
    return path


def _case_insensitive(path: Path) -> bool:
    upper = str(path).upper()
    return os.path.exists(upper) and os.path.samefile(upper, path)


# --- T1, T2 ------------------------------------------------------------------

def test_t1_store_key_vectors():
    assert VECTORS["storeKey"]
    for item in VECTORS["storeKey"]:
        assert vr.store_key(item["commonDir"], item["appRel"]) == item["key"], item


def test_t2_verify_base(monkeypatch, module_home):
    default = module_home / ".local/state/jsonui-test/verify"
    assert Path.home() == module_home
    monkeypatch.delenv("JSONUI_TEST_VERIFY_DIR")
    assert vr.verify_base() == default
    monkeypatch.setenv("JSONUI_TEST_VERIFY_DIR", "/x/y")
    assert vr.verify_base() == Path("/x/y")
    monkeypatch.setenv("JSONUI_TEST_VERIFY_DIR", "rel/dir")
    assert vr.verify_base() == default
    monkeypatch.setenv("JSONUI_TEST_VERIFY_DIR", "")
    assert vr.verify_base() == default


# --- T3, T4 ------------------------------------------------------------------

def test_t3_locate_store_worktree_subfolder_link_case(tmp_path):
    r = _repo(tmp_path / "r")
    (r / "mobile").mkdir()
    _git("-C", str(r), "worktree", "add", "-q", "../wt")
    wt = tmp_path / "wt"
    link = tmp_path / "link"
    link.symlink_to(r)

    at_r, at_wt, at_link = vr.locate_store(r), vr.locate_store(wt), vr.locate_store(link)
    assert at_r.key == at_wt.key == at_link.key
    assert at_r.dir == tmp_path / "state" / at_r.key
    common = vr.canonical_dir(r / ".git")
    assert at_r.repo_root == vr.canonical_dir(r)
    assert at_wt.repo_root == vr.canonical_dir(wt)
    assert at_r.common_dir == at_wt.common_dir == at_link.common_dir == common
    assert at_r.app_rel == "."

    mobile = vr.locate_store(r / "mobile")
    assert mobile.app_rel == "mobile"
    assert mobile.key != at_r.key
    assert mobile.common_dir == common

    if not _case_insensitive(r):
        pytest.skip("the volume distinguishes case")
    assert vr.locate_store(str(r).upper()).key == at_r.key


def test_t4_locate_store_outside_git_and_hook_env(tmp_path, monkeypatch):
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(vr.VerifyStoreError) as caught:
        vr.locate_store(plain)
    assert str(caught.value).startswith("not inside a git work tree: ")

    r = _repo(tmp_path / "r")
    (r / "mobile").mkdir()
    without = vr.locate_store(r / "mobile").key
    monkeypatch.setenv("GIT_DIR", ".git")
    assert vr.locate_store(r / "mobile").key == without


# --- T5, T6, T7 --------------------------------------------------------------

def test_t5_combined_hash_vectors():
    assert len(VECTORS["combinedHash"]) == 3
    for item in VECTORS["combinedHash"]:
        assert vr.combined_hash(item["files"]) == item["hash"]
        assert vr.combined_hash(item["files"]) != "89542a1c51c5ac2d39a061a1fc78e1b887e32725d9f40ff937fe277918bbf837"


def test_t6_record_paths(tmp_path):
    for item in VECTORS["paths"]:
        assert vr.is_valid_record_path(item["path"]) is item["valid"], item
        # The schema's repoPath pattern says the same.
        assert vr.pattern_matches("repoPath", item["path"]) is item["valid"], item

    root = tmp_path / "R"
    (root / "web" / "src").mkdir(parents=True)
    (root / "web" / "src" / "a.ts").write_text("x")
    (tmp_path / "outside.json").write_text("{}")
    big_r = vr.canonical_dir(root)
    assert vr.canonical_path(big_r + "/web/src/a.ts") == big_r + "/web/src/a.ts"
    assert vr.record_path(big_r + "/web/src/a.ts", big_r) == "web/src/a.ts"
    assert vr.record_path(str(tmp_path / "outside.json"), big_r) == "../outside.json"
    # Shapes record_path can be given that are not record paths.
    (root / "a\nb").write_text("")
    for bad in (big_r, str(tmp_path), big_r + "/a\nb"):
        with pytest.raises(ValueError):
            vr.record_path(bad, big_r)
    if _case_insensitive(root):
        assert vr.record_path(big_r + "/WEB/SRC/A.TS", big_r) == "web/src/a.ts"


def test_t7_test_names():
    for item in VECTORS["names"]:
        want = item["key"]
        if item["platform"] == "web":
            prefix = item["screen"] + "."
            describe, title = item["describe"], item["title"]
            parsed = vr.parse_web_title(title) if describe.startswith(prefix) and describe != prefix else None
            got = None if parsed is None else {"method": describe[len(prefix):], "branch": parsed[0],
                                                "also": parsed[1]}
            control = parsed[2] if parsed else False
        else:
            parsed = vr.parse_test_name(item["platform"], item["name"])
            got = None if parsed is None else {"method": parsed[0], "branch": parsed[1], "also": parsed[2]}
            control = parsed[3] if parsed else False
        assert got == want, item
        assert control is item["control"], item
        if item["platform"] != "web" and want is not None and not item["control"]:
            name = item["name"][:-2] if item["name"].endswith("()") else item["name"]
            assert vr.test_name(item["platform"], want["method"], want["branch"], want["also"]) == name
    with pytest.raises(ValueError):
        vr.test_name("web", "onSubmit", 1, None)


# --- T8, T9, T13, T16 --------------------------------------------------------

#: 01 §11.7: the reason with its place, for every invalid sample.
PLACES = {
    "not-json": "not-json", "empty": "not-json", "missing-last-brace": "not-json",
    "truncated-array": "not-json", "bad-utf8": "not-json", "bom": "not-json", "deep-nesting": "not-json",
    "duplicate-object-key": "shape:$", "array": "shape:$",
    "format": "format", "format-missing": "format", "version-2": "version", "version-string": "version",
    "kind": "name", "screen": "name", "platform": "name",
    "at-not-a-date": "shape:run.at", "duration-float": "shape:run.durationMs",
    "int-too-large": "shape:run.durationMs",
    "phases-negative": "shape:run.phases.buildMs", "phases-missing-key": "shape:run.phases.afterMs", "sha-uppercase": "shape:inputs.files[0].sha256",
    "files-empty": "shape:inputs.files", "missing-tests": "shape:tests", "tests-object": "shape:tests",
    "status": "shape:tests[0].status", "branch-zero": "shape:tests[0].branch",
    "also-number": "shape:tests[0].also", "extent-path": "shape:extents[0].path",
    "openapi-path": "shape:responses.openapi[0].path",
    "path-absolute": "inputs:files[0]", "path-dotdot": "inputs:files[0]", "path-duplicate": "inputs:files[1]",
    "hash-mismatch": "inputs-hash", "hash-stale-file": "inputs-hash",
    "duplicate-test": "keys:tests[1]", "duplicate-expected": "keys:expected[1]",
    "openapi-duplicate": "keys:responses.openapi[1]",
    "mutation-kind": "name", "mutation-detected": "shape:rows[0].detected",
    "mutation-status": "shape:mutants[0].status", "mutation-duplicate-id": "keys:mutants[1]",
    "mutation-killer-null": "refs:rows[0]", "mutation-killer-dangling": "refs:rows[0]",
    "mutation-killer-extra": "refs:rows[0]",
}


def test_t8_every_sample_reads_as_expected():
    listed = set(EXPECT)
    present = {p.relative_to(SAMPLES).as_posix() for p in SAMPLES.rglob("*.json")} - {"vectors.json", "expect.json"}
    assert present == listed
    assert list(EXPECT) == sorted(EXPECT, key=lambda k: k.encode("utf-8"))
    for rel, want in EXPECT.items():
        path = SAMPLES / rel
        doc, reason = vr.read_record(path)
        if want == "ok":
            assert reason is None, (rel, reason)
            assert vr.validate_record(doc, file_name=path.name) is None
        else:
            assert doc is None, rel
            assert reason == PLACES[rel.split("/")[1]], (rel, reason)
            assert reason.split(":")[0] == want


def test_t9_strict():
    for path in sorted((SAMPLES / "valid").rglob("*.json")):
        doc = json.loads(path.read_text("utf-8"))
        assert vr.validate_record(doc, file_name=path.name, strict=True) is None, path
    tolerated = sorted((SAMPLES / "tolerated").rglob("*.json"))
    assert len(tolerated) == 3
    for path in tolerated:
        doc = json.loads(path.read_text("utf-8"))
        assert (vr.validate_record(doc, file_name=path.name, strict=True) or "").startswith("strict:"), path


def test_t13_size_limit():
    assert vr.read_record(SAMPLES / "valid/min.web.run.json", limit=64) == (None, "too-large")


def test_t16_json_edges(tmp_path):
    text = (SAMPLES / "valid/min.web.run.json").read_text("utf-8")
    assert '"durationMs": 10,' in text and '"name": "min.onTap branch 1: (empty when)"' in text
    cases = {
        "a": text.replace('"durationMs": 10,', '"durationMs": NaN,'),
        "b": text.replace('"durationMs": 10,', '"durationMs": Infinity,'),
        "c": text.replace('"name": "min.onTap branch 1: (empty when)"', '"name": "\\ud800"'),
        "d": "[" * 64 + "]" * 64,
    }
    want = {"a": "not-json", "b": "not-json", "c": "not-json", "d": "shape:$"}
    for case, content in cases.items():
        folder = tmp_path / case
        folder.mkdir()
        path = folder / "x.web.run.json"
        path.write_bytes(content.encode("utf-8"))
        assert vr.read_record(path) == (None, want[case]), case


def test_t16e_unterminated_string_of_escaped_quotes_is_not_json_quickly(tmp_path):
    path = tmp_path / "x.web.run.json"
    path.write_bytes(b'{"x":"' + b'\\"' * 100_000)
    started = time.monotonic()
    assert vr.read_record(path) == (None, "not-json")
    assert time.monotonic() - started < 2


def test_depth_walk_is_linear():
    item = '"ab\\\\c[{\\""'
    small = '{"x":[' + ",".join([item] * 50_000) + "]}"
    big = '{"x":[' + ",".join([item] * 800_000) + "]}"
    assert len(big.encode("utf-8")) > 8 * 1024 * 1024
    started = time.monotonic()
    assert vr._too_deep(small) is False
    small_sec = time.monotonic() - started
    started = time.monotonic()
    assert vr._too_deep(big) is False
    big_sec = time.monotonic() - started
    assert big_sec < 5
    assert big_sec < max(small_sec, 0.001) * 16 * 4  # 16 times the text, well under 16 squared
    # Backslashes and quotes inside strings do not count as brackets, and the walk
    # does not lose its place around an escaped quote or an escaped backslash.
    assert vr._too_deep('"\\\\"' + "[" * 65) is True
    assert vr._too_deep('"\\""' + "[" * 65) is True
    assert vr._too_deep('"' + "[" * 65 + '"') is False


def test_t16f_unpaired_surrogate_in_a_dropped_duplicate_is_not_json(tmp_path):
    for case, content in (("value", '{"a":1,"a":"\\ud800"}'),
                          ("nested", '{"a":1,"a":{"b":["\\udc00"]}}'),
                          ("deeper", '{"o":{"a":1,"a":[{"k":"\\ud800"}]}}')):
        path = tmp_path / case / "x.web.run.json"
        path.parent.mkdir()
        path.write_bytes(content.encode("utf-8"))
        assert vr.read_record(path) == (None, "not-json"), case
    # Without a surrogate the dropped duplicate is still the shape error it was.
    path = tmp_path / "plain" / "x.web.run.json"
    path.parent.mkdir()
    path.write_bytes(b'{"a":1,"a":"x"}')
    assert vr.read_record(path) == (None, "shape:$")


def test_unpaired_surrogate_in_a_built_record_is_refused(tmp_path):
    doc = json.loads((SAMPLES / "valid/min.web.run.json").read_text("utf-8"))
    doc["tests"][0]["name"] = "branch \ud800"
    assert vr.validate_record(doc) == "not-json"
    assert vr.validate_record(doc, file_name="min.web.run.json", strict=True) == "not-json"
    with pytest.raises(vr.VerifyRecordError) as caught:
        vr.write_record(tmp_path / "state" / "s", doc)
    assert caught.value.args[0] == "not-json"
    assert not (tmp_path / "state").exists()
    doc = json.loads((SAMPLES / "valid/min.web.run.json").read_text("utf-8"))
    doc["\udfff"] = 1  # a key
    assert vr.validate_record(doc) == "not-json"


def test_verify_starts_processes_only_in_proc():
    """Every verify/*.py through the launch census's own scan: the starts are run_native's Popen in
    proc.py and, beside it, keep_awake's caffeinate (06 §16.4). Literal-argv starts
    (subprocess.run(["git", ...])) count too here."""
    import importlib.util

    repo = Path(__file__).resolve().parents[2]
    census_path = repo / "jui_tools/tests/test_every_tool_launch_goes_through_tool_command.py"
    spec = importlib.util.spec_from_file_location("_launch_census", census_path)
    census = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(census)

    folder = repo / "test_tools/jsonui_test_cli/verify"
    files = sorted(folder.rglob("*.py"))
    assert folder / "proc.py" in files and folder / "record.py" in files
    sites = []
    for path in files:
        sites += census._launch_sites(path, path.read_text("utf-8"))
    found = [(s["file"], s["function"], s["launch"], s["argv"]) for s in sites]
    assert sorted(found) == [
        ("test_tools/jsonui_test_cli/verify/proc.py", "keep_awake", "subprocess.Popen", "caffeinate_argv()"),
        ("test_tools/jsonui_test_cli/verify/proc.py", "run_native", "subprocess.Popen", "argv")]

    # The scan itself sees a literal-argv start, so a stray one could not hide.
    probe = folder / "record.py"
    stray = census._launch_sites(probe, "import subprocess\ndef f():\n    subprocess.run(['git', 'status'])\n")
    assert [s["launch"] for s in stray] == ["subprocess.run"]


def test_killed_by_element_is_told_apart_by_method_key():
    """A killedBy element with `method` is a rowKey, any other a unitKey; each against its own shape."""
    doc = json.loads((SAMPLES / "valid/min.web.mutation.json").read_text("utf-8"))
    name = "min.web.mutation.json"
    killed_by = doc["mutants"][0]["killedBy"]
    killed_by[0] = {"method": "onTap", "target": "T", "case": "c"}
    assert vr.validate_record(doc, file_name=name) == "shape:mutants[0].killedBy[0].branch"
    killed_by[0] = {"target": "T"}
    assert vr.validate_record(doc, file_name=name) == "shape:mutants[0].killedBy[0].case"
    killed_by[0] = {"target": "T", "case": 3}
    assert vr.validate_record(doc, file_name=name) == "shape:mutants[0].killedBy[0].case"
    killed_by[0] = "onTap"
    assert vr.validate_record(doc, file_name=name) == "shape:mutants[0].killedBy[0]"


def test_killed_by_reader_rule_and_strict_one_of():
    """Reader: unknown keys ignored, then `method` decides. Strict: exactly one shape matches."""
    doc = json.loads((SAMPLES / "valid/min.web.mutation.json").read_text("utf-8"))
    name = "min.web.mutation.json"
    killed_by = doc["mutants"][0]["killedBy"]
    # Both shapes at once: a rowKey to a reader; matches neither exactly, so strict refuses it.
    killed_by[0] = {"method": "onTap", "branch": 1, "also": None, "target": "T", "case": "c"}
    assert vr.validate_record(doc, file_name=name) is None
    assert vr.validate_record(doc, file_name=name, strict=True) == "strict:mutants[0].killedBy[0]"
    # A unitKey with a stray `method`: `method` makes it a rowKey to a reader, without branch.
    killed_by[0] = {"method": "onTap", "target": "T", "case": "c"}
    assert vr.validate_record(doc, file_name=name) == "shape:mutants[0].killedBy[0].branch"
    assert vr.validate_record(doc, file_name=name, strict=True) == "shape:mutants[0].killedBy[0].branch"
    # Each plain shape passes strictly.
    killed_by[0] = {"method": "onTap", "branch": 1, "also": None}
    assert vr.validate_record(doc, file_name=name, strict=True) is None
    killed_by[0] = {"target": "T", "case": "c"}
    assert vr.validate_record(doc, file_name=name) is None


def test_x12_killed_by_both_ways_in_strict():
    doc = json.loads((SAMPLES / "valid/all_values.ios.mutation.json").read_text("utf-8"))
    name = "all_values.ios.mutation.json"
    assert vr.validate_record(doc, file_name=name, strict=True) is None
    survived = next(i for i, m in enumerate(doc["mutants"]) if m["status"] == "survived")
    doc["mutants"][survived]["killedBy"] = [{"method": "onLoad", "branch": 1, "also": None}]
    assert vr.validate_record(doc, file_name=name) is None
    assert vr.validate_record(doc, file_name=name, strict=True) == f"strict:mutants[{survived}].killedBy"

    doc = json.loads((SAMPLES / "valid/min.web.mutation.json").read_text("utf-8"))
    doc["mutants"][0]["killedBy"] = []
    doc["rows"][0].update(detected="no", killer=None)
    assert vr.validate_record(doc, file_name="min.web.mutation.json") is None
    assert vr.validate_record(doc, file_name="min.web.mutation.json", strict=True) == \
        "strict:mutants[0].killedBy"


def test_x11_sums_split_ranges_of_one_owner():
    doc = json.loads((SAMPLES / "valid/register.web.run.json").read_text("utf-8"))
    name = "register.web.run.json"
    first = next(i for i, e in enumerate(doc["extents"]) if e["owner"]["name"] == "EmailNormalizer")
    whole = doc["extents"][first]
    assert whole["armsUnexecuted"] == 2
    doc["extents"][first:first + 1] = [dict(whole, endLine=9, armsTotal=3, armsUnexecuted=1),
                                       dict(whole, startLine=10, armsTotal=3, armsUnexecuted=1)]
    assert vr.validate_record(doc, file_name=name, strict=True) is None
    doc["extents"][first + 1]["armsUnexecuted"] = 0
    assert vr.validate_record(doc, file_name=name, strict=True) == \
        f"strict:extents[{first}].armsUnexecuted"


def test_path_patterns_are_whole_string():
    for loc in ("scopeMocked.path", "responseOp.path"):
        assert vr.PATTERNS[loc] == "^/[^\\n]*$"
        assert vr.pattern_matches(loc, "/members")
        assert vr.pattern_matches(loc, "/")
        assert not vr.pattern_matches(loc, "members")
        # Starts with `/` and holds no LF; other line breaks are allowed.
        assert not vr.pattern_matches(loc, "/a\nb")
        assert not vr.pattern_matches(loc, "/a\n")
        for ok in ("/a\rb", "/a\u0085b", "/a\u2028b", "/a b"):
            assert vr.pattern_matches(loc, ok), repr(ok)


@pytest.mark.parametrize("bad", ["/a\nb", "/a\n"])
def test_endpoint_path_with_a_newline_is_shape(bad):
    """01 PATTERNS: an endpoint path starts with `/` and holds no LF."""
    text = (SAMPLES / "valid/register.web.run.json").read_text("utf-8")
    name = "register.web.run.json"

    doc = json.loads(text)
    doc["scope"]["mocked"][0]["path"] = bad
    assert vr.validate_record(doc, file_name=name) == "shape:scope.mocked[0].path"

    doc = json.loads(text)
    doc["responses"]["ops"][0]["path"] = bad
    assert vr.validate_record(doc, file_name=name) == "shape:responses.ops[0].path"


@pytest.mark.parametrize("good", ["/a\rb", "/a\u0085b", "/a b", "/a\u2028b"])
def test_endpoint_path_with_other_line_breaks_is_valid(good):
    """Only LF is refused: CR, NEL, a space and LINE SEPARATOR pass, in both places."""
    text = (SAMPLES / "valid/register.web.run.json").read_text("utf-8")
    name = "register.web.run.json"
    for where in ("scope.mocked", "responses.ops"):
        doc = json.loads(text)
        outer, inner = where.split(".")
        doc[outer][inner][0]["path"] = good
        assert vr.validate_record(doc, file_name=name) is None, (where, repr(good))


# --- 01 §8.1 steps 2 and 3, §3.3 limits (design 1b12ec9) -----------------------

def _min_run_text() -> str:
    return (SAMPLES / "valid/min.web.run.json").read_text("utf-8")


def _read_text(tmp_path: Path, text: str, name: str = "min.web.run.json"):
    folder = tmp_path / f"case{len(list(tmp_path.iterdir()))}"
    folder.mkdir()
    path = folder / name
    path.write_bytes(text.encode("utf-8"))
    return vr.read_record(path)


def test_number_word_over_64_characters_is_not_json(tmp_path):
    text = _min_run_text()
    assert '"durationMs": 10,' in text
    with_unknown = lambda value: text.replace('"format": "jsonui-verify-record",',  # noqa: E731
                                              f'"format": "jsonui-verify-record", "x": {value},', 1)
    # 64 characters still read (here under an unknown key, so the record stays good).
    for word in ("1" * 64, "-" + "1" * 63, "1." + "0" * 62, "1e" + "0" * 62, "-1.5E+" + "0" * 58):
        assert len(word) == 64
        assert _read_text(tmp_path, with_unknown(word))[1] is None, word
    # 65 characters: not-json, in a known place and under an unknown key alike,
    # integers, fractions and exponent-only words alike.
    for word in ("1" * 65, "-" + "1" * 64, "1." + "0" * 63, "1e" + "0" * 63, "-1.5E+" + "0" * 59, "1" * 5000):
        assert _read_text(tmp_path, with_unknown(word)) == (None, "not-json"), word[:20]
    assert _read_text(tmp_path, text.replace('"durationMs": 10,', f'"durationMs": {"1" * 65},')) == \
        (None, "not-json")


def test_a_fifo_or_a_directory_is_unreadable_and_not_opened(tmp_path):
    fifo = tmp_path / "f" / "min.web.run.json"
    fifo.parent.mkdir()
    os.mkfifo(fifo)
    # Opening a FIFO with no writer would block this test forever: the check comes first.
    assert vr.read_record(fifo) == (None, "unreadable")
    folder = tmp_path / "d" / "min.web.run.json"
    folder.mkdir(parents=True)
    assert vr.read_record(folder) == (None, "unreadable")
    link = tmp_path / "l" / "min.web.run.json"
    link.parent.mkdir()
    link.symlink_to(SAMPLES / "valid/min.web.run.json")
    assert vr.read_record(link)[1] is None  # a link is judged by what it points at


def test_test_name_limits():
    # 4,096 characters at most (web: the title), checked before the pattern.
    name = "onSubmit branch 1 also 500"
    longest = "a" * (4096 - len(name) + len("onSubmit")) + name[len("onSubmit"):]
    assert len(longest) == 4096
    assert vr.parse_test_name("android", longest) is not None
    assert vr.parse_test_name("android", "a" + longest) is None
    ios = "test_" + "a" * (4096 - len("test__branch_1()")) + "_branch_1()"
    assert len(ios) == 4096 and vr.parse_test_name("ios", ios) is not None
    assert vr.parse_test_name("ios", "test_a" + ios[5:]) is None
    title = "branch 1: " + "x" * (4096 - len("branch 1: "))
    assert vr.parse_web_title(title) is not None
    assert vr.parse_web_title(title + "x") is None
    # Many "[control: " in a long title: refused at once by length, not by a slow match.
    slow = "branch 1: " + " [control: x" * 400
    assert len(slow) > 4096
    started = time.monotonic()
    assert vr.parse_web_title(slow) is None
    assert time.monotonic() - started < 0.5
    # Branch numbers above 2**53 - 1 are not branch test names.
    top, over = "9007199254740991", "9007199254740992"
    assert vr.parse_test_name("android", f"onSubmit branch {top}")[1] == 9007199254740991
    assert vr.parse_test_name("android", f"onSubmit branch {over}") is None
    assert vr.parse_test_name("ios", f"test_onSubmit_branch_{over}()") is None
    assert vr.parse_test_name("ios", f"test_onSubmit_branch_{top}")[1] == 9007199254740991
    assert vr.parse_web_title(f"branch {over}: data.x=1") is None
    assert vr.parse_web_title(f"branch {top}: data.x=1")[0] == 9007199254740991
    assert vr.parse_test_name("android", "onSubmit branch " + "9" * 40) is None


# --- confirmations (01 §8.1, design 1b12ec9) ----------------------------------

def test_keys_and_names_compare_by_code_points(tmp_path):
    nfc, nfd = "\u00e9", "e\u0301"
    # Two keys that differ only in normalisation are two keys, not a duplicate.
    text = _min_run_text().replace('"format": "jsonui-verify-record",',
                                   f'"format": "jsonui-verify-record", "{nfc}": 1, "{nfd}": 2,', 1)
    assert _read_text(tmp_path, text)[1] is None
    # The file-name screen and the record's screen: NFC against NFD is a different name.
    doc = json.loads(_min_run_text())
    doc["screen"] = nfd
    assert vr.validate_record(doc, file_name=f"{nfc}.web.run.json") == "name"
    assert vr.validate_record(doc, file_name=f"{nfd}.web.run.json") is None
    # Input paths that differ only in normalisation are not duplicates.
    files = [{"path": nfc, "role": "spec", "sha256": "0" * 64}, {"path": nfd, "role": "spec", "sha256": "0" * 64}]
    doc = json.loads(_min_run_text())
    doc["inputs"] = {"hash": vr.combined_hash(files), "files": files}
    doc["scope"]["real"] = []
    assert vr.validate_record(doc, file_name="min.web.run.json") is None


def test_paths_split_on_slash_by_code_point():
    # A combining mark right after "/" does not hide the segment boundary.
    assert vr.is_valid_record_path("a/\u0301b")
    assert not vr.is_valid_record_path("a/./\u0301b")
    assert not vr.is_valid_record_path("a//\u0301")
    assert not vr.is_valid_record_path("a/\u0301/../b")
    assert vr.is_valid_record_path(".\u0301/a")      # ".\u0301" is a name, not "."
    for path in ("a/\u0301b", "a/./\u0301b", "a//\u0301", ".\u0301/a"):
        assert vr.pattern_matches("repoPath", path) is vr.is_valid_record_path(path), repr(path)


def test_duplicate_key_places(tmp_path):
    assert _read_text(tmp_path, '{"a": 1, "a": 2}') == (None, "shape:$")
    assert _read_text(tmp_path, '[{"a": 1, "a": 2}]') == (None, "shape:[0]")
    assert _read_text(tmp_path, '[{"k": {"a": 1, "a": 2}}]') == (None, "shape:[0].k")
    assert _read_text(tmp_path, '[1, [{"a": 1, "a": 2}]]') == (None, "shape:[1][0]")
    assert _read_text(tmp_path, '{"x": [{"y": {"a": 1, "a": 2}}]}') == (None, "shape:x[0].y")


def test_run_at_leap_rule_for_every_year():
    for year in range(0, 10000):
        leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
        assert vr._valid_utc_second(f"{year:04d}-02-29T00:00:00Z") is leap, year
        assert vr._valid_utc_second(f"{year:04d}-02-28T23:59:59Z")
        assert not vr._valid_utc_second(f"{year:04d}-02-30T00:00:00Z")
    doc = json.loads(_min_run_text())
    for at, ok in (("0000-02-29T00:00:00Z", True), ("1500-02-29T00:00:00Z", False),
                   ("1600-02-29T00:00:00Z", True), ("1900-02-29T00:00:00Z", False),
                   ("2000-02-29T00:00:00Z", True), ("9999-12-31T23:59:59Z", True),
                   ("2026-12-02T24:00:00Z", False), ("2026-12-02T00:60:00Z", False),
                   ("2026-12-02T00:00:60Z", False), ("2026-00-02T00:00:00Z", False),
                   ("2026-04-31T00:00:00Z", False)):
        doc["run"]["at"] = at
        assert (vr.validate_record(doc, file_name="min.web.run.json") is None) is ok, at


def test_locate_store_app_not_under_the_root(tmp_path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    (tmp_path / "other").mkdir()
    common = tmp_path / "other"
    answer = f"{common}\n{tmp_path / 'other'}\n"
    monkeypatch.setattr(vr.proc, "capture", lambda argv, **kw: (0, answer, ""))
    with pytest.raises(vr.VerifyStoreError) as caught:
        vr.locate_store(app)
    a, r = vr.canonical_dir(app), vr.canonical_dir(tmp_path / "other")
    assert str(caught.value) == f"{a} is not under the work tree root {r}"


# --- T10, T11 ----------------------------------------------------------------

def _no_tmp(folder: Path) -> bool:
    return not [n for n in os.listdir(folder) if n.endswith(".tmp")]


def test_t10_write_round_trip(tmp_path):
    store = tmp_path / "state" / "s"
    valid = sorted((SAMPLES / "valid").rglob("*.json"))
    assert len(valid) == 9
    for path in valid:
        written = vr.write_record(store, json.loads(path.read_text("utf-8")))
        assert written.name == path.name
        assert written.read_bytes() == path.read_bytes(), path.name
        assert written.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o700
    assert store.stat().st_mode & 0o777 == 0o700
    assert _no_tmp(store)


def test_t11_write_failures_and_sweep(tmp_path, monkeypatch):
    store = tmp_path / "state" / "s"
    # (a) a record the strict check refuses is not written
    tolerated = json.loads((SAMPLES / "tolerated/future/min.web.run.json").read_text("utf-8"))
    with pytest.raises(vr.VerifyRecordError) as caught:
        vr.write_record(store, tolerated)
    assert caught.value.args[0].startswith("strict:")
    assert not (tmp_path / "state").exists()

    # (b) temporary files older than an hour are swept, newer ones kept
    store.mkdir(parents=True)
    old, new = store / ".x.tmp", store / ".y.tmp"
    old.write_text("")
    new.write_text("")
    two_hours_ago = time.time() - 7200
    os.utime(old, (two_hours_ago, two_hours_ago))
    minimal = json.loads((SAMPLES / "valid/min.web.run.json").read_text("utf-8"))
    vr.write_record(store, minimal)
    assert not old.exists() and new.exists()
    new.unlink()

    # (c) a failing rename leaves no temporary file and the earlier record as it was
    before = (store / "min.web.run.json").read_bytes()

    def refuse(src, dst):
        raise OSError("refused")

    changed = dict(minimal, run=dict(minimal["run"], durationMs=11))
    with monkeypatch.context() as m:
        m.setattr(vr.os, "replace", refuse)
        with pytest.raises(OSError):
            vr.write_record(store, changed)
    assert _no_tmp(store)
    assert (store / "min.web.run.json").read_bytes() == before

    # (d) a screen that is not a file-name part is refused before anything is created
    for screen in ("a/b", "../x", ".x"):
        snapshot = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
        with pytest.raises(vr.VerifyRecordError) as caught:
            vr.write_record(tmp_path / "state" / "d", dict(minimal, screen=screen))
        assert caught.value.args[0] == "shape:screen"
        assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == snapshot


# --- T14, T15 ----------------------------------------------------------------

def test_t14_ids():
    assert vr.branch_id("a.ts", "method", "onTap", "if-then", "if (x) return;", 0) == \
        "17aad8728a41ba1fcde723d7c02f500b0ebed2d3"
    assert vr.mutant_id("a.ts", "method", "onTap", "guard_off", "x", 0) == \
        "97ffff4b9b906624d5b58a113af238a5a961cbc1"
    checked = 0
    for path in sorted((SAMPLES / "valid").rglob("*.json")):
        doc = json.loads(path.read_text("utf-8"))
        groups: dict[tuple, list] = {}
        for b in doc.get("unexecuted", {}).get("branches", []):
            k = ("b", b["path"], b["owner"]["kind"], b["owner"]["name"], b["kind"], b["excerpt"])
            groups.setdefault(k, []).append(((b["start"]["line"], b["start"]["column"] or 0), b["id"]))
        for m in doc.get("mutants", []):
            k = ("m", m["path"], m["owner"]["kind"], m["owner"]["name"], m["operator"], m["before"])
            groups.setdefault(k, []).append(((m["line"], m["column"]), m["id"]))
        for k, items in groups.items():
            make = vr.branch_id if k[0] == "b" else vr.mutant_id
            for occurrence, (_pos, ident) in enumerate(sorted(items)):
                assert make(*k[1:], occurrence) == ident, (path.name, k)
                checked += 1
    assert checked > 0


def test_t15_record_names():
    for item in VECTORS["recordNames"]:
        parts = item["parts"]
        assert vr.parse_record_name(item["name"]) == (tuple(parts) if parts else None), item
        if parts:
            assert vr.record_name(*parts) == item["name"]
    for args in (("a/b", "web", "run"), (".x", "web", "run"), ("x", "tvos", "run"), ("x", "web", "log")):
        with pytest.raises(ValueError):
            vr.record_name(*args)


# --- T17 (01 §15, prototype R-P1) --------------------------------------------

def test_t17_submodule_in_a_linked_worktree_has_its_own_store(tmp_path):
    """Measured (R-P1): inside the superproject's linked worktree `wt`, the
    submodule's common dir is <S>/.git/worktrees/wt/modules/web, not the main
    checkout's <S>/.git/modules/web, so the two get different stores."""
    _repo(tmp_path / "web-src")
    s = _repo(tmp_path / "S")
    _git("-C", str(s), "-c", "protocol.file.allow=always", "submodule", "add", "-q", "../web-src", "web")
    _git("-C", str(s), "commit", "-q", "-m", "add web")
    _git("-C", str(s), "worktree", "add", "-q", "../wt")
    wt = tmp_path / "wt"
    _git("-C", str(wt), "-c", "protocol.file.allow=always", "submodule", "update", "-q", "--init")

    main = vr.locate_store(s / "web")
    linked = vr.locate_store(wt / "web")
    assert main.common_dir == vr.canonical_dir(s / ".git/modules/web")
    assert linked.common_dir == vr.canonical_dir(s / ".git/worktrees/wt/modules/web")
    assert linked.common_dir != main.common_dir
    assert linked.key != main.key
    assert main.app_rel == linked.app_rel == "."


# --- proc ----------------------------------------------------------------------

def test_capture_leaves_no_folder_and_reports_exit(tmp_path):
    before = set(Path(os.environ.get("TMPDIR", "/tmp")).glob("jsonui-verify-capture-*"))
    code, out, err = vr.proc.capture(["sh", "-c", "printf 'a\\n'; printf 'b' >&2; exit 3"], cwd=tmp_path)
    assert (code, out, err) == (3, "a\n", "b")
    assert set(Path(os.environ.get("TMPDIR", "/tmp")).glob("jsonui-verify-capture-*")) == before


def test_run_native_times_out_with_124(tmp_path):
    result = proc.run_native(["sleep", "30"], cwd=tmp_path, env=dict(os.environ), timeout_sec=1,
                             stdout_path=tmp_path / "o", stderr_path=tmp_path / "e")
    assert result.timed_out and result.exit == 124
    assert not proc._LIVE


# --- the default store check tells a leak ---------------------------------------

def test_a_write_without_the_override_lands_in_the_default_store_and_is_seen(tmp_path, monkeypatch, module_home):
    """What the store check is for: code that forgot JSONUI_TEST_VERIFY_DIR writes to the default store under HOME,
    and default_store_leak sees it. This test points HOME at a home of its own, so the module's home (checked after
    every test and at the end) is not written, and an earlier leak there is not cleaned away."""
    own = tmp_path / "home"
    monkeypatch.setenv("HOME", str(own))
    monkeypatch.delenv("JSONUI_TEST_VERIFY_DIR")
    assert default_store_leak(own) is None
    loc = vr.locate_store(_repo(tmp_path / "r"))
    assert loc.dir.is_relative_to(own / STORE_UNDER_HOME)
    vr.write_record(loc.dir, json.loads((SAMPLES / "valid/min.web.run.json").read_text("utf-8")))
    assert default_store_leak(own) == [loc.key]


# --- last: the default store was not touched ---------------------------------

def test_zz_default_store_untouched(module_home):
    assert default_store_leak(module_home) is None
    assert shutil.which("git")
