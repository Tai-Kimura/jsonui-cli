"""07 §7.3 with a fake proc.run_native: argv, environment, cwd and output paths (S4), the -t pattern, RunResult from
vitest's JSON (passed, failed, partial, none, a per-test time-out, a file that does not load), test.projects."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import engine_web as ew
from jsonui_test_cli.verify import proc
from jsonui_test_cli.verify.mutate_types import Job, JobFailed, TestRef
from tests._verify_mutate_safety import token


def _app(tmp_path):
    repo = tmp_path / "repo"
    web = repo / "web"
    (web / "src").mkdir(parents=True)
    (web / "tests").mkdir()
    (web / "src" / "a.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (web / "tests" / "a.test.ts").write_text("// t\n", encoding="utf-8")
    (web / "vitest.config.mjs").write_text("export default {};\n", encoding="utf-8")
    pkg = web / "node_modules" / "vitest"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text(json.dumps({"bin": {"vitest": "vitest.mjs"}, "version": "4.1.11"}))
    (pkg / "vitest.mjs").write_text("", encoding="utf-8")
    return repo, web


class World:
    def __init__(self, tmp_path, monkeypatch, outputs):
        self.repo, self.web = _app(tmp_path)
        self.work = SimpleNamespace(path=tmp_path / "work", token=token())
        Path(self.work.path).mkdir()
        self.calls = []
        self.outputs = list(outputs)

        def fake(argv, *, cwd, env, timeout_sec, stdout_path, stderr_path):
            self.calls.append(SimpleNamespace(argv=argv, cwd=cwd, env=env, timeout=timeout_sec,
                                              out=stdout_path, err=stderr_path))
            doc, timed_out, err_text = self.outputs.pop(0)
            Path(stdout_path).write_text("", encoding="utf-8")
            Path(stderr_path).write_text(err_text, encoding="utf-8")
            if doc is not None:
                target = next(a for a in argv if a.startswith("--outputFile=")).split("=", 1)[1]
                Path(target).write_text(json.dumps(doc), encoding="utf-8")
            return proc.NativeResult(argv, 124 if timed_out else 0, 1500, timed_out, stdout_path, stderr_path)

        monkeypatch.setattr(proc, "run_native", fake)
        monkeypatch.setattr("jsonui_test_cli.verify.native_results.which", lambda name: "/usr/bin/node")
        store = SimpleNamespace(repo_root=str(self.repo), dir=str(tmp_path / "store"))
        cfg = SimpleNamespace(cwd=self.web, raw={"vitestArgs": ["--pool=forks"]})
        files = [{"path": "web/src/a.ts", "role": "implementation",
                  "sha256": __import__("hashlib").sha256(b"export const a = 1;\n").hexdigest()}]
        self.rows = [TestRef(("row", "onX", 1, None), "method:onX", "web/tests/a.test.ts", ("s.onX", "branch 1: a.b"),
                             "s.onX", "branch 1: a.b"),
                     TestRef(("row", "onX", 2, None), "method:onX", "web/tests/a.test.ts", ("s.onX", "branch 2 (x)"),
                             "s.onX", "branch 2 (x)")]
        self.job = Job("s", "web", cfg, {}, {"inputs": {"files": files}}, rows=self.rows)
        self.engine = ew.WebEngine(self.repo / "web", store, self.work, None,
                                   lambda job, dropped: {"web/src/a.ts": "export const a = __jm(1) ? 2 : 1;\n"})
        self.engine.prepare([self.job])


def _doc(results, file):
    return {"testResults": [{"name": str(file), "status": "passed", "message": "", "assertionResults": results}]}


def _a(title, status, msg=None):
    return {"ancestorTitles": ["s.onX"], "title": title, "fullName": f"s.onX {title}", "status": status,
            "duration": 120, "failureMessages": [msg] if msg else []}


def test_argv_env_and_outputs(tmp_path, monkeypatch):
    real_test = os.path.realpath(tmp_path / "repo" / "web" / "tests" / "a.test.ts")
    w = World(tmp_path, monkeypatch, [
        (_doc([_a("branch 1: a.b", "passed"), _a("branch 2 (x)", "failed", "AssertionError: x")], real_test),
         False, ""),
        (_doc([_a("branch 1: a.b", "failed", "Error: Test timed out in 5000ms."),
               _a("branch 2 (x)", "skipped")], real_test), False, ""),
    ])
    work = Path(w.work.path)
    web = work / "web"
    assert json.loads((web / "map.json").read_text()) == {os.path.realpath(w.repo / "web/src/a.ts"): str(web / "src/1.ts")}
    config = (web / "vitest.mutate.config.mjs").read_text()
    assert f'import base from "{os.path.realpath(w.web / "vitest.config.mjs")}";' in config
    assert (web / "node_modules").is_dir() and not any((web / "node_modules").iterdir())
    res = w.engine.run(w.job, w.rows, 0, True, 299.2)
    c = w.calls[0]
    cwd = os.path.realpath(w.web)
    assert c.argv == ["/usr/bin/node", str(Path(cwd) / "node_modules/vitest/vitest.mjs"), "run", "tests/a.test.ts",
                      "--root", cwd, "--config", str(web / "vitest.mutate.config.mjs"), "--reporter=json",
                      f"--outputFile={web / 'out' / '1.json'}", "--coverage.enabled=false", "--pool=forks"]
    assert str(c.cwd) == cwd and c.timeout == 300
    assert c.env["JUI_MUTANT"] == "0" and c.env["JUI_MUTANT_REACH"] == str(work / "reach" / "1.tsv")
    assert c.env["CI"] == "1" and c.env["TMPDIR"] == str(work / "tmp") + "/" and c.env["NO_COLOR"] == "1"
    assert str(c.out).startswith(str(work / "logs")) and str(c.err).startswith(str(work / "logs"))
    assert res.process == "ok" and [res.verdicts[r].status for r in w.rows] == ["passed", "failed"]
    assert res.raw and res.raw[0].titles == ("s.onX", "branch 1: a.b") and res.reach == {r: res.reach[r] for r in w.rows}
    res = w.engine.run(w.job, w.rows, 3, False, 10)
    c = w.calls[1]
    assert c.argv[c.argv.index("-t") + 1] == r"^(?:s\.onX branch 1: a\.b|s\.onX branch 2 \(x\))$"
    assert "JUI_MUTANT_REACH" not in c.env and c.env["JUI_MUTANT"] == "3"
    assert [res.verdicts[r].status for r in w.rows] == ["timeout", "none"]
    # S4: nothing written outside the work directory
    for call in w.calls:
        for a in call.argv:
            if a.startswith("--outputFile=") or a.endswith(".mjs") and "--config" in call.argv:
                assert str(work) in a or a.endswith("vitest.mjs")


def test_no_json_a_time_out_and_a_file_that_does_not_load(tmp_path, monkeypatch):
    real_src = os.path.realpath(tmp_path / "repo" / "web" / "src" / "a.ts")
    real_test = os.path.realpath(tmp_path / "repo" / "web" / "tests" / "a.test.ts")
    broken = {"testResults": [{"name": real_test, "status": "failed", "assertionResults": [],
                               "message": f"Transform failed with 1 error:\n{real_src}:1:17: ERROR: Expected"}]}
    elsewhere = {"testResults": [{"name": real_test, "status": "failed", "assertionResults": [],
                                  "message": "Error: /somewhere/else.ts:3:4 broken"}]}
    w = World(tmp_path, monkeypatch, [(None, False, ""), (None, True, ""), (broken, False, ""), (elsewhere, False, ""),
                                      (None, False, ew.PROJECTS_MARK)])
    assert w.engine.run(w.job, w.rows, 1, False, 5).process == "crash"
    res = w.engine.run(w.job, w.rows, 1, False, 5)
    assert res.process == "timeout" and {v.status for v in res.verdicts.values()} == {"none"}
    res = w.engine.run(w.job, w.rows, 0, True, 5)
    assert res.process == "build_error"
    assert [(e.path, e.line, e.col) for e in res.errors] == [("web/src/a.ts", 1, 17)]
    res = w.engine.run(w.job, w.rows, 0, True, 5)       # a load error that names no switched source
    assert res.process == "build_error" and [(e.path, e.real) for e in res.errors] == [(None, real_test)]
    with pytest.raises(JobFailed) as e:
        w.engine.run(w.job, w.rows, 0, True, 5)
    assert (e.value.code, e.value.text) == ("unsupported-config", ew.PROJECTS_TEXT)


def test_a_dropped_file_is_not_served(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, [])
    w.engine.apply_dropped({"web/src/a.ts"})
    assert json.loads((Path(w.work.path) / "web" / "map.json").read_text()) == {}


def test_the_pattern_and_the_split():
    assert ew.js_regex_escape("a.b*c+d?e(f)g[h]i{j}k|l^m$n\\o") == r"a\.b\*c\+d\?e\(f\)g\[h\]i\{j\}k\|l\^m\$n\\o"
    assert ew.name_pattern([("x", "y"), ("z",)]) == "^(?:x y|z)$"


def test_tool_missing(tmp_path, monkeypatch):
    repo, web = _app(tmp_path)
    monkeypatch.setattr("jsonui_test_cli.verify.native_results.which", lambda name: None)
    work = SimpleNamespace(path=tmp_path / "w", token=token())
    engine = ew.WebEngine(web, SimpleNamespace(repo_root=str(repo)), work, None, lambda j, d: {})
    job = Job("s", "web", SimpleNamespace(cwd=web, raw={}), {}, {"inputs": {"files": []}})
    with pytest.raises(JobFailed) as e:
        engine.prepare([job])
    assert (e.value.screen, e.value.code, e.value.text) == (None, "tool-missing", "node is not on PATH")


def test_m9_one_test_reported_twice_reads_as_the_worse(tmp_path, monkeypatch):
    real_test = os.path.realpath(tmp_path / "repo" / "web" / "tests" / "a.test.ts")
    w = World(tmp_path, monkeypatch, [
        (_doc([_a("branch 1: a.b", "passed"), _a("branch 1: a.b", "failed", "AssertionError: y"),
               _a("branch 2 (x)", "passed"), _a("branch 2 (x)", "failed", "Error: Test timed out in 5000ms.")],
              real_test), False, ""),
    ])
    res = w.engine.run(w.job, w.rows, 2, False, 10)
    assert [res.verdicts[r].status for r in w.rows] == ["failed", "timeout"]


def test_m10_the_config_clears_the_test_name_and_runs_tests_one_by_one(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, [])
    web = Path(w.work.path) / "web"
    config = (web / "vitest.mutate.config.mjs").read_text()
    assert f'setupFiles: [...[baseConfig.test?.setupFiles ?? []].flat(), "{web / "row.setup.mjs"}"],' in config
    assert "sequence: { ...(baseConfig.test?.sequence ?? {}), concurrent: false }," in config
    assert 'resolveId: { order: "pre", handler(id)' in config and 'load: { order: "pre", handler(id) {' in config
    assert (web / "row.setup.mjs").read_text() == ew.ROW_SETUP
    assert w.engine.unmarked_refs(w.rows) == frozenset()
    (w.web / "tests" / "a.test.ts").write_text("describe.concurrent('s', () => {});\n", encoding="utf-8")
    w.engine._concurrency.clear()
    assert w.engine.unmarked_refs(w.rows) == frozenset(w.rows)
    (w.web / "tests" / "a.test.ts").write_text("// describe.concurrent in a comment\n", encoding="utf-8")
    w.engine._concurrency.clear()
    assert w.engine.unmarked_refs(w.rows) == frozenset()


def test_m12_load_errors_are_found_by_the_switched_files_real_paths(tmp_path):
    spaced = str(tmp_path / "My App" / "src" / "a (1).ts")
    doc = {"testResults": [{"name": "/t/x.test.ts", "status": "failed", "assertionResults": [],
                            "message": f"Error: Transform failed\n{spaced}:3:9: ERROR: Unexpected"}]}
    errs = ew.load_errors(doc, {spaced: "web/src/a (1).ts"})
    assert [(e.path, e.line, e.col) for e in errs] == [("web/src/a (1).ts", 3, 9)]
    other = ew.load_errors(doc, {"/elsewhere/b.ts": "web/src/b.ts"})
    assert [(e.path, e.real) for e in other] == [(None, "/t/x.test.ts")]


def test_r9_concurrent_true_counts_as_concurrent(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, [])
    (w.web / "tests" / "a.test.ts").write_text('describe("s", { concurrent: true }, () => {});\n', encoding="utf-8")
    w.engine._concurrency.clear()
    assert w.engine.unmarked_refs(w.rows) == frozenset(w.rows)


def test_s5_the_unknown_reach_of_a_concurrent_file_reaches_the_baseline(tmp_path, monkeypatch):
    real_test = os.path.realpath(tmp_path / "repo" / "web" / "tests" / "a.test.ts")
    w = World(tmp_path, monkeypatch, [(_doc([_a("branch 1: a.b", "passed"), _a("branch 2 (x)", "passed")], real_test),
                                       False, "")])
    (w.web / "tests" / "a.test.ts").write_text("describe.concurrent('s', () => {});\n", encoding="utf-8")
    w.engine._concurrency.clear()
    res = w.engine.run(w.job, w.rows, 0, True, 10)
    assert res.reach == {r: None for r in w.rows}


def test_r10_a_longer_path_ending_like_a_switched_one_is_not_it(tmp_path):
    real = "/p/web/src/a.ts"
    for message, expected in ((f"{real}:1:2 x", "web/src/a.ts"), (f"at ({real}:1:2)", "web/src/a.ts"),
                              (f"'{real}:1:2'", "web/src/a.ts"), (f"file://{real}:1:2", "web/src/a.ts"),
                              (f"/other{real}:1:2", None), (f"x{real}:1:2", None)):
        doc = {"testResults": [{"name": "/t/x.test.ts", "status": "failed", "assertionResults": [],
                                "message": message}]}
        errs = ew.load_errors(doc, {real: "web/src/a.ts"})
        assert [e.path for e in errs] == [expected], message
