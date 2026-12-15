"""The web engine of verify mutate (07 §7.3).

Nothing is written into the project: a vitest config outside it (in the work directory) imports the project's own
config and adds a plugin whose `load` hands vitest the switched sources (map.json: real path -> switched copy) and
the virtual module `virtual:jui-mutant` (07 §6.2). One mutant is on per vitest process (JUI_MUTANT).

Trial W (07 §7.3.4): (a)-(e) passed; for (f) vitest 4.1.11 writes a per-test time-out as "Error: STACK_TRACE_ERROR
…", which 07 §9.2 reads as a time-out along with "Error: Test timed out in" and "Error: Hook timed out in".

Every process goes through proc.run_native.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path

from . import mutant_switch as ms
from .mutate_types import CompileError, Job, JobFailed, RunResult, TestRef, Verdict, worst

LOG_TAIL = 4000
#: A per-test (or hook) time-out in failureMessages[0] (07 §9.2). vitest 4.1.11's makeTimeoutError leaves the
#: placeholder stack (STACK_TRACE_ERROR) on a time-out error only, and the JSON writes the stack.
TIMEOUT_PREFIXES = ("Error: Test timed out in ", "Error: Hook timed out in ", "Error: STACK_TRACE_ERROR")
PATTERN_LIMIT = 100_000
PROJECTS_MARK = "jui-verify-mutate: test.projects"
PROJECTS_TEXT = "the vitest config declares test.projects — verify mutate runs single-project configs only"
#: <work>/web/row.setup.mjs (07 §6.2): the test name cleared after each test, so code that runs outside a test
#: (a later describe's beforeAll) is recorded under the empty mark, not the test that ran before it.
ROW_SETUP = ('import { afterEach, expect } from "vitest";\n'
             'afterEach(() => { try { expect.setState({ currentTestName: "" }); } catch {} });\n')
#: A test file that runs its tests concurrently itself (07 §6.2): `.concurrent` or `concurrent: true` in its code.
_CONCURRENT = re.compile(r"\.concurrent\b|\bconcurrent\s*:\s*true\b")
CONFIG_NAMES = [f"{stem}.config.{ext}" for stem in ("vitest", "vite") for ext in ("ts", "mts", "cts", "js", "mjs",
                                                                                   "cjs")]


def js_regex_escape(text: str) -> str:
    """`\\` before each of \\ ^ $ . * + ? ( ) [ ] { } | (07 §7.3.3; not Python's re.escape)."""
    return re.sub(r"([\\^$.*+?()\[\]{}|])", r"\\\1", text)


def name_pattern(titles: list[tuple[str, ...]]) -> str:
    return "^(?:" + "|".join(js_regex_escape(" ".join(t)) for t in titles) + ")$"


def base_config(cwd: Path) -> Path | None:
    """<BASE>: the first of vitest.config.{ts,mts,cts,js,mjs,cjs}, then vite.config.* in cwd (vitest's own order)."""
    for name in CONFIG_NAMES:
        p = Path(cwd) / name
        if p.is_file():
            return p
    return None


def config_text(base: Path | None, cwd: str, web: Path) -> str:
    """<work>/web/vitest.mutate.config.mjs (07 §7.3.2). One line more than the chapter's text: a config with
    test.projects stops with PROJECTS_MARK (unsupported-config)."""
    q = json.dumps
    head = f"import base from {q(str(base))};\n" if base is not None else ""
    body = "" if base is not None else "const base = {};\n"
    return (f'{head}import {{ readFileSync }} from "node:fs";\n{body}\n'
            f'const MAP = JSON.parse(readFileSync({q(str(web / "map.json"))}, "utf8"));\n'
            'const HELPER = "\\0jui-mutant";\n'
            'const baseConfig = typeof base === "function"\n'
            '  ? await base({ command: "serve", mode: "test", isSsrBuild: false, isPreview: false })\n'
            '  : await base;\n'
            f'if (baseConfig?.test?.projects) throw new Error({q(PROJECTS_MARK)});\n\n'
            'const plugin = {\n'
            '  name: "jui-verify-mutate",\n'
            '  enforce: "pre",\n'
            '  resolveId: { order: "pre", handler(id) { return id === "virtual:jui-mutant" ? HELPER : null; } },\n'
            '  load: { order: "pre", handler(id) {\n'
            f'    if (id === HELPER) return readFileSync({q(str(web / "helper.mjs"))}, "utf8");\n'
            '    const served = MAP[id.split("?")[0]];\n'
            '    return served ? readFileSync(served, "utf8") : null;\n'
            '  } },\n'
            '};\n\n'
            'export default {\n'
            '  ...baseConfig,\n'
            f'  root: {q(cwd)},\n'
            f'  cacheDir: {q(str(web / "vite-cache"))},\n'
            '  plugins: [plugin, ...(baseConfig.plugins ?? [])],\n'
            '  test: {\n'
            '    ...(baseConfig.test ?? {}),\n'
            '    watch: false,\n'
            f'    setupFiles: [...[baseConfig.test?.setupFiles ?? []].flat(), {q(str(web / "row.setup.mjs"))}],\n'
            '    sequence: { ...(baseConfig.test?.sequence ?? {}), concurrent: false },\n'
            '    coverage: { ...(baseConfig.test?.coverage ?? {}), enabled: false },\n'
            '    experimental: { ...(baseConfig.test?.experimental ?? {}), fsModuleCache: false },\n'
            '  },\n'
            '};\n')


def _tail(*paths: Path, limit: int = LOG_TAIL) -> str:
    text = ""
    for p in paths:
        try:
            text += Path(p).read_bytes().decode("utf-8", errors="replace")
        except OSError:
            pass
    return text[-limit:]


def _doc(path: Path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("testResults"), list) else None


def load_errors(doc: dict, switched: dict) -> list[CompileError]:
    """The errors of files vitest failed to load (07 §7.3.3, §7.6). `switched`: real path -> record path of each
    switched source; each is looked for in the message as re.escape(real path) + ":line:col". A failed load that
    names none of them is an error with no path (outside the switched sources)."""
    out = []
    for tr in doc.get("testResults") or []:
        if not (isinstance(tr, dict) and tr.get("status") == "failed" and not tr.get("assertionResults")):
            continue
        message = tr.get("message") if isinstance(tr.get("message"), str) else ""
        first = message.strip().split("\n", 1)[0]
        found = False
        for real, rec in switched.items():
            # the real path starts the message or follows a space, "(", a quote or file:// (07 §7.6, web paths)
            pattern = r"(?:\A|(?<=[\s('\"])|(?<=file://))" + re.escape(real) + r":(\d+):(\d+)"
            for m in re.finditer(pattern, message):
                out.append(CompileError(rec, int(m.group(1)), int(m.group(2)), first, real))
                found = True
        if not found:
            out.append(CompileError(None, 0, 0, first, os.path.realpath(tr["name"]) if isinstance(tr.get("name"), str)
                                    else ""))
    return out


def timeouts(doc: dict) -> set[tuple[str, tuple[str, ...]]]:
    """(real file, titles) of the tests whose failureMessages[0] starts with the per-test time-out (07 §9.2)."""
    out = set()
    for tr in doc.get("testResults") or []:
        if not isinstance(tr, dict) or not isinstance(tr.get("name"), str):
            continue
        for a in tr.get("assertionResults") or []:
            msgs = a.get("failureMessages") or []
            if a.get("status") == "failed" and msgs and isinstance(msgs[0], str) and msgs[0].startswith(TIMEOUT_PREFIXES):
                out.add((os.path.realpath(tr["name"]), (*(a.get("ancestorTitles") or []), a.get("title"))))
    return out


class WebEngine:
    platform = "web"

    def __init__(self, app_dir: Path, store, workdir, mcfg, render, out=None, *, recover=None, workdir_mod=None):
        self.app_dir, self.store, self.work, self.mcfg = Path(app_dir), store, workdir, mcfg
        self.render, self.recover = render, recover
        self.out = out if out is not None else sys.stderr
        if workdir_mod is None:
            from . import workdir as workdir_mod   # noqa: F811
        self.wd = workdir_mod
        self.jobs: list[Job] = []
        self.cwd = ""
        self.node = ""
        self.entry: Path | None = None
        self.vitest_args: list[str] = []
        self.switched: dict[str, str] = {}     # record path -> served file
        self.real_of: dict[str, str] = {}      # real path -> record path (switched sources)
        self.unit_files: dict[str, list[str]] = {}
        self.dropped = None
        self._concurrency: dict[str, bool] = {}
        self.i = 0
        self.closed = False

    def _work(self) -> Path:
        return Path(self.work.path)

    def _web(self) -> Path:
        return self._work() / "web"

    def _next(self) -> int:
        self.i += 1
        return self.i

    def _record(self, real: str) -> str | None:
        return self.real_of.get(real)

    def _original(self, record_path: str) -> str:
        return os.path.realpath(os.path.normpath(os.path.join(self.store.repo_root, record_path)))

    # -- 07 §7.3.1, §7.3.2 --
    def prepare(self, jobs: list[Job]) -> None:
        from .native_results import _find_package, _package_json, which
        self.jobs = list(jobs)
        cfg = self.jobs[0].cfg
        self.cwd = os.path.realpath(cfg.cwd)
        node = which("node")
        if not node:
            raise JobFailed(None, "tool-missing", "node is not on PATH")
        pkg = _find_package(Path(cfg.cwd), "vitest")
        bin_ = _package_json(pkg).get("bin") if pkg is not None else None
        rel = bin_ if isinstance(bin_, str) else (bin_ or {}).get("vitest") if isinstance(bin_, dict) else None
        if pkg is None or not isinstance(rel, str) or not rel:
            raise JobFailed(None, "tool-missing", f"vitest is not installed under {Path(cfg.cwd)} — run npm ci")
        self.node, self.entry = node, (pkg.parent / rel).resolve()
        self.vitest_args = list(cfg.raw.get("vitestArgs", []))
        stale = []
        for job in self.jobs:
            changed = self.wd.check_inputs(job.run, None, Path(self.store.repo_root))
            if changed:
                stale.append((job.screen, changed[0]))
        if stale:      # every pair whose inputs changed, in one failure (several may share a file)
            raise JobFailed(stale[0][0], "inputs-changed", f"{stale[0][1]} changed after the run record",
                            screens=tuple(s for s, _p in stale))
        web = self._web()
        for d in ("node_modules", "src", "vite-cache", "out"):
            (web / d).mkdir(parents=True, exist_ok=True)
        (self._work() / "tmp").mkdir(parents=True, exist_ok=True)
        (self._work() / "reach").mkdir(parents=True, exist_ok=True)
        (self._work() / "logs").mkdir(parents=True, exist_ok=True)
        (web / "helper.mjs").write_text(ms.web_module(), encoding="utf-8")
        (web / "row.setup.mjs").write_text(ROW_SETUP, encoding="utf-8")
        (web / "vitest.mutate.config.mjs").write_text(config_text(base_config(Path(self.cwd)), self.cwd, web),
                                                      encoding="utf-8")
        repo = os.path.realpath(self.store.repo_root)
        for job in self.jobs:
            files = []
            for u in job.unit_sites:
                if not getattr(u, "implemented", True):
                    continue
                for site, _container in u.sites:
                    rel = os.path.relpath(os.path.realpath(site), repo).replace(os.sep, "/")
                    if rel not in files:
                        files.append(rel)
            self.unit_files[job.screen] = files
        self.apply_dropped(None)

    def apply_dropped(self, dropped) -> None:
        """Render the switched sources with `dropped` left out and write map.json (07 §7.6: the web finds its
        errors at the baseline; the caller renders again and reruns it)."""
        self.dropped = dropped
        texts: dict[str, str] = {}
        for job in self.jobs:
            for path, text in (self.render(job, dropped) or {}).items():
                if path in texts and texts[path] != text:
                    raise JobFailed(None, "build-failed", f"{path} was rendered twice with different text")
                texts[path] = text
        web = self._web()
        mapping = {}
        self.switched, self.real_of = {}, {}
        for i, (path, text) in enumerate(sorted(texts.items(), key=lambda kv: kv[0].encode("utf-8")), start=1):
            real = self._original(path)
            self.real_of[real] = path
            if dropped and path in dropped:
                continue                       # put back: vitest reads the original
            served = web / "src" / f"{i}.ts"
            served.write_text(text, encoding="utf-8")
            mapping[real] = str(served)
            self.switched[path] = str(served)
        (web / "map.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding="utf-8")

    # -- 07 §7.3.3 --
    def argv(self, files: list[str], out: Path, pattern: str | None) -> list[str]:
        web = self._web()
        argv = [self.node, str(self.entry), "run", *files, "--root", self.cwd, "--config",
                str(web / "vitest.mutate.config.mjs"), "--reporter=json", f"--outputFile={out}",
                "--coverage.enabled=false"]
        if pattern is not None:
            argv += ["-t", pattern]
        return argv + self.vitest_args

    def env(self, mutant: int, reach_path: Path | None) -> dict[str, str]:
        from . import proc
        extra = {"JUI_MUTANT": str(int(mutant)), "CI": "1", "TMPDIR": str(self._work() / "tmp") + "/"}
        if reach_path is not None:
            extra["JUI_MUTANT_REACH"] = str(reach_path)
        env = proc.child_env(extra)
        if reach_path is None:
            env.pop("JUI_MUTANT_REACH", None)
        return env

    def _files(self, job: Job, tests: list[TestRef], baseline: bool) -> list[str]:
        records = [t.file for t in tests] + (self.unit_files.get(job.screen, []) if baseline else [])
        out = []
        for rec in records:
            rel = Path(os.path.relpath(self._original(rec), self.cwd)).as_posix()
            if rel not in out:
                out.append(rel)
        return out

    def run(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float) -> RunResult:
        baseline = reach
        if baseline:
            return self._run_once(job, tests, mutant, True, timeout_s, None)
        titles = [t.titles for t in tests]
        groups = [tests]
        while any(len(name_pattern([x.titles for x in g])) > PATTERN_LIMIT and len(g) > 1 for g in groups):
            nxt = []
            for g in groups:
                if len(name_pattern([x.titles for x in g])) > PATTERN_LIMIT and len(g) > 1:
                    nxt += [g[:len(g) // 2], g[len(g) // 2:]]
                else:
                    nxt.append(g)
            groups = nxt
        if len(groups) == 1:
            return self._run_once(job, tests, mutant, False, timeout_s, name_pattern(titles))
        results = [self._run_once(job, g, mutant, False, timeout_s, name_pattern([x.titles for x in g]))
                   for g in groups]
        worst = next((r.process for r in results if r.process != "ok"), "ok")
        verdicts = {}
        for r in results:
            verdicts.update(r.verdicts)
        return RunResult(worst, verdicts, sum(r.wall_s for r in results), None, results[-1].log_tail,
                         errors=[e for r in results for e in r.errors])

    def _run_once(self, job: Job, tests: list[TestRef], mutant: int, reach: bool, timeout_s: float,
                  pattern: str | None) -> RunResult:
        from . import proc
        from .native_results import read_vitest
        i = self._next()
        out = self._web() / "out" / f"{i}.json"
        out.unlink(missing_ok=True)
        reach_path = self._work() / "reach" / f"{i}.tsv" if reach else None
        if reach_path is not None:
            reach_path.write_text("", encoding="utf-8")
        so, se = self._work() / "logs" / f"{i}.out", self._work() / "logs" / f"{i}.err"
        files = self._files(job, tests, reach)
        res = proc.run_native(self.argv(files, out, pattern), cwd=Path(self.cwd), env=self.env(mutant, reach_path),
                              timeout_sec=math.ceil(timeout_s), stdout_path=so, stderr_path=se)
        wall = res.duration_ms / 1000
        log = _tail(so, se)
        if PROJECTS_MARK in _tail(so, se, limit=10 ** 7):
            raise JobFailed(job.screen, "unsupported-config", PROJECTS_TEXT)
        doc = _doc(out)
        raw = read_vitest(out) if doc is not None else None
        verdicts: dict = {}
        errors: list[CompileError] = []
        if res.timed_out:
            process = "timeout"
        elif doc is None:
            process = "crash"
        else:
            errors = load_errors(doc, self.real_of)
            process = "build_error" if errors else "ok"
        timed = timeouts(doc) if doc is not None else set()
        by_key: dict = {}
        for r in raw or []:
            by_key.setdefault((r.file, tuple(r.titles)), []).append(r)
        for t in tests:
            hits = by_key.get((self._original(t.file), tuple(t.titles)), [])
            if process in ("timeout", "crash") or not hits:
                verdicts[t] = Verdict("none", 0.0, "")
                continue
            one = []
            for r in hits:                # the same test reported more than once: the worse (07 §7.1)
                if r.status == "passed":
                    status = "passed"
                elif r.status == "failed":
                    status = "timeout" if (r.file, tuple(r.titles)) in timed else "failed"
                else:
                    status = "none"
                one.append(Verdict(status, max((r.duration_ms or 0) / 1000, 0.0), (r.failure or "")[:500]))
            verdicts[t] = worst(one)
        got_reach = ms.read_reach(reach_path, list(tests), "web", self.unmarked_refs(tests)) \
            if reach_path is not None else None
        return RunResult(process, verdicts, wall, got_reach, log, raw=list(raw or []) if reach else None,
                         errors=errors, reach_file=reach_path)

    def unmarked_refs(self, tests: list[TestRef]) -> frozenset:
        """Tests whose reach is unknown: their file runs tests concurrently itself (`.concurrent`, 07 §6.2)."""
        return frozenset(t for t in tests if self._concurrent(t.file))

    def _concurrent(self, record_path: str) -> bool:
        if record_path not in self._concurrency:
            from .source_scan import mask
            try:
                text = Path(self._original(record_path)).read_text(encoding="utf-8")
                self._concurrency[record_path] = bool(_CONCURRENT.search(mask(text, "ts")))
            except (OSError, UnicodeDecodeError):
                self._concurrency[record_path] = False
        return self._concurrency[record_path]

    def close(self) -> None:
        self.closed = True
