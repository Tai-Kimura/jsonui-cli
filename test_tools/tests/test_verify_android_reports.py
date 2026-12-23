"""06 §6.4 "報告をまとめる": an Android verify run makes its JaCoCo reports for several screens at once, with a fake
run_native (no Gradle is started; the copy's gradlew only exits 99): the screens' argv carry no init script and no
report task; each run's exec is copied into the pair's output; one jsonuiVerifyJacocoReports Gradle per REPORT_BATCH
screens (and the last ones), its reports-<n>.json naming those screens; a screen with no exec or that timed out is
left out, and with none left no Gradle; a report that fails or times out gives its reason; the report's time is in
sharedMs.coverageReportMs and in no pair's afterMs or durationMs; an interrupt during the report writes no record for
the screens that waited."""
from __future__ import annotations

import json
import os
import re
import signal
import time
from pathlib import Path

import pytest

from jsonui_test_cli.verify import config as vconfig
from jsonui_test_cli.verify import proc, run, runners
from jsonui_test_cli.verify.proc import NativeResult

REAL_RUN_NATIVE = proc.run_native      # git and the other helper commands still run for real

from tests import _verify_native as native
from tests._verify_project import isolate

SCREENS = ["home", "login", "profile", "register", "_app"]      # the fixture's Android pairs, in run order


@pytest.fixture
def app(tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path / "base")
    root = native.copy_app(tmp_path / "app")
    gradlew = root / "android" / "gradlew"
    gradlew.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")     # never run: run_native is replaced
    gradlew.chmod(0o755)
    cfg = vconfig.load(root, "android")
    from jsonui_test_cli.branch_tests import generate_branch_tests
    for screen in ("home", "login", "profile"):          # the fixture's copies of these are not current
        generate_branch_tests(screen, root, out_dir=cfg.generated_dir, harness_dir=cfg.harness_dir,
                              mocks_dir=vconfig.mocks_dir(root), platform="android", package=cfg.raw["package"],
                              config_platforms=["ios", "android", "web"],
                              condition_controls=cfg.condition_controls)
    native.commit_native(root)
    return root


class Gradle:
    """proc.run_native for the two Gradle shapes: a screen's tests (TEST-*.xml with every test of the class passed,
    and the exec) and the batched report (a jacoco.xml per report of reports-<n>.json)."""

    def __init__(self, app: Path, *, no_exec=(), timeout=(), report_exit=0, report_writes=True,
                 report_timeout=False, report_sleep=0.0, report_interrupt=False):
        self.app = app
        self.cfg = vconfig.load(app, "android")
        self.no_exec, self.timeout = set(no_exec), set(timeout)
        self.report_exit, self.report_writes, self.report_timeout = report_exit, report_writes, report_timeout
        self.report_sleep, self.report_interrupt = report_sleep, report_interrupt
        self.tests: list[list[str]] = []
        self.reports: list[dict] = []

    def __call__(self, argv, *, cwd, env, timeout_sec, stdout_path, stderr_path):
        if not argv or argv[0] != "./gradlew":
            return REAL_RUN_NATIVE(argv, cwd=cwd, env=env, timeout_sec=timeout_sec, stdout_path=stdout_path,
                                   stderr_path=stderr_path)
        Path(stdout_path).write_text("", encoding="utf-8")
        Path(stderr_path).write_text("", encoding="utf-8")
        if any(a.endswith(":jsonuiVerifyJacocoReports") for a in argv):
            return self._report(argv, env, stdout_path, stderr_path)
        self.tests.append(list(argv))
        classes = [argv[i + 1] for i, a in enumerate(argv) if a == "--tests"]
        screen = self._screen(classes)
        if screen in self.timeout:
            return NativeResult(list(argv), 124, 10, True, Path(stdout_path), Path(stderr_path))
        results = Path(cwd) / self.cfg.raw["resultsDir"]
        results.mkdir(parents=True, exist_ok=True)
        for fq in classes:
            cases = "".join(f'<testcase classname="{fq}" name="{n}" time="0.01"/>' for n in self._names(fq))
            stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            (results / f"TEST-{fq}.xml").write_text(
                f'<testsuite name="{fq}" timestamp="{stamp}" time="0.1">{cases}</testsuite>', encoding="utf-8")
        exec_path = Path(cwd) / self.cfg.raw["jacoco"]["exec"]
        if screen not in self.no_exec:
            exec_path.parent.mkdir(parents=True, exist_ok=True)
            exec_path.write_bytes(f"exec of {screen}".encode())
        return NativeResult(list(argv), 0, 20, False, Path(stdout_path), Path(stderr_path))

    def _report(self, argv, env, stdout_path, stderr_path):
        doc = json.loads(Path(env["JSONUI_VERIFY_GRADLE_REPORTS"]).read_text(encoding="utf-8"))
        self.reports.append({"argv": list(argv), "doc": doc, "name": Path(env["JSONUI_VERIFY_GRADLE_REPORTS"]).name})
        if self.report_interrupt:
            raise proc.Interrupted(signal.SIGINT)
        time.sleep(self.report_sleep)
        if self.report_writes:
            for r in doc["reports"]:
                Path(r["xml"]).write_text(self._xml(), encoding="utf-8")
        if self.report_exit:
            Path(stderr_path).write_text("FAILURE: Build failed with an exception.\n", encoding="utf-8")
        if self.report_timeout:
            return NativeResult(list(argv), 124, 30000, True, Path(stdout_path), Path(stderr_path))
        return NativeResult(list(argv), self.report_exit, 3000, False, Path(stdout_path), Path(stderr_path))

    def _screen(self, classes) -> str:
        for fq in classes:
            m = re.search(r"\.(\w+)BranchesTest$", fq)
            if m:
                return m.group(1).lower()
        return "_app"

    def _names(self, fq: str) -> list[str]:
        rel = fq.replace(".", "/") + ".kt"
        text = (self.app / "android" / "app" / "src" / "test" / "java" / rel).read_text(encoding="utf-8")
        return re.findall(r"fun\s+`([^`]+)`\s*\(", text) + re.findall(r"@Test\s+fun\s+(\w+)\s*\(", text)

    def _xml(self) -> str:
        files = []
        for p in sorted((self.app / "android" / "app" / "src" / "main" / "java" / "com" / "example" / "verifyapp")
                        .glob("*.kt")):
            n = len(p.read_text(encoding="utf-8").splitlines())
            lines = "".join(f'<line nr="{i}" mi="0" ci="1" mb="0" cb="0"/>' for i in range(1, n + 1))
            files.append(f'<sourcefile name="{p.name}">{lines}</sourcefile>')
        return f'<report name="r"><package name="com/example/verifyapp">{"".join(files)}</package></report>'


def _verify(app, monkeypatch, gradle, *, batch=2):
    monkeypatch.setattr(proc, "run_native", gradle)
    monkeypatch.setattr(runners, "REPORT_BATCH", batch)
    return run.run_verify(app, screens=None, platforms=["android"], coverage=True, timeout=None, lock_wait=5,
                          keep_temp=True, progress=None)


def _run_dir(base: Path) -> Path:
    return sorted((base / "_tmp").glob("run-*"), key=lambda p: p.stat().st_mtime)[-1]


def _records(base: Path) -> dict:
    return {json.loads(p.read_text(encoding="utf-8"))["screen"]: json.loads(p.read_text(encoding="utf-8"))
            for p in base.rglob("*.android.run.json")}


def _pairs(summary) -> dict:
    return {s.screen: s for p in summary.platforms for s in p.screens}


def test_one_report_per_batch_and_the_last(app, tmp_path, monkeypatch, capsys):
    g = Gradle(app)
    summary = _verify(app, monkeypatch, g)
    rd = _run_dir(tmp_path / "base")
    # the screens' Gradle: no init script, no report task
    assert len(g.tests) == len(SCREENS)
    for argv in g.tests:
        assert "--init-script" not in argv and not any("Jacoco" in a for a in argv)
    # each run's exec in the pair's output
    for screen in SCREENS:
        assert (rd / "android" / screen / "jacoco.exec").read_bytes() == f"exec of {screen}".encode()
    # 2, 2 and the last 1, in screen order; reports-<n>.json names those screens' files
    assert [r["name"] for r in g.reports] == ["reports-1.json", "reports-2.json", "reports-3.json"]
    got = [[Path(x["exec"]).parent.name for x in r["doc"]["reports"]] for r in g.reports]
    assert got == [SCREENS[0:2], SCREENS[2:4], SCREENS[4:5]]
    for r in g.reports:
        assert r["argv"][-1] == ":app:jsonuiVerifyJacocoReports" and "--init-script" in r["argv"]
        assert not any(a.endswith("UnitTest") for a in r["argv"])
        for x in r["doc"]["reports"]:
            assert x["xml"] == str(Path(x["exec"]).parent / "jacoco.xml")
    assert (rd / "android" / "verify.init.gradle").read_text(encoding="utf-8") == runners.ANDROID_INIT_SCRIPT
    # every pair read its report and wrote its record; the screens keep their order
    records = _records(tmp_path / "base")
    assert sorted(records) == sorted(SCREENS)
    assert all(r["scope"]["measured"] for r in records.values())
    assert [s.screen for s in summary.platforms[0].screens] == ["home", "login", "profile", "register", "settings",
                                                                  "_app"]
    assert summary.platforms[0].shared_ms["coverageReportMs"] == 3 * 3000
    err = capsys.readouterr().err
    assert err.count("verify run: [android] coverage report for 2 screen(s): 3.0s") == 2
    assert "verify run: [android] coverage report for 1 screen(s): 3.0s" in err


def test_eight_to_a_batch_by_default():
    assert runners.REPORT_BATCH == 8


def test_no_exec_and_timed_out_screens_are_left_out(app, tmp_path, monkeypatch):
    g = Gradle(app, no_exec={"login"}, timeout={"profile"})
    summary = _verify(app, monkeypatch, g, batch=8)
    assert [[Path(x["exec"]).parent.name for x in r["doc"]["reports"]] for r in g.reports] == [
        ["home", "register", "_app"]]
    pairs = _pairs(summary)
    assert "no JaCoCo execution data at" in pairs["login"].unexecuted["reason"]
    assert pairs["profile"].verdict == "failed"
    assert "timed out" in pairs["profile"].unexecuted["reason"]


def test_no_report_gradle_when_no_screen_has_an_exec(app, tmp_path, monkeypatch, capsys):
    g = Gradle(app, no_exec=set(SCREENS))
    summary = _verify(app, monkeypatch, g)
    assert g.reports == []
    assert summary.platforms[0].shared_ms["coverageReportMs"] is None
    assert "coverage report for" not in capsys.readouterr().err
    assert all("no JaCoCo execution data at" in s.unexecuted["reason"] for s in _pairs(summary).values()
               if s.verdict != "not_applicable")


def test_a_failed_report_gives_its_exit_and_line(app, monkeypatch):
    g = Gradle(app, report_exit=1, report_writes=False)
    summary = _verify(app, monkeypatch, g, batch=8)
    reason = _pairs(summary)["register"].unexecuted["reason"]
    assert reason == "the coverage report run failed (exit 1): FAILURE: Build failed with an exception."


def test_a_failed_report_that_wrote_a_screens_xml_is_still_read(app, monkeypatch):
    g = Gradle(app, report_exit=1, report_writes=True)
    summary = _verify(app, monkeypatch, g, batch=8)
    assert _pairs(summary)["register"].scope_measured is True


def test_a_report_that_timed_out(app, monkeypatch):
    g = Gradle(app, report_timeout=True)
    summary = _verify(app, monkeypatch, g, batch=8)
    timeout = vconfig.load(app, "android").timeout_sec
    for s in _pairs(summary).values():
        if s.verdict != "not_applicable":
            assert s.unexecuted["reason"] == f"the coverage report run timed out after {timeout}s"


def test_the_report_is_in_no_pairs_after_or_duration(app, monkeypatch):
    """§6.9: the wait for the batched report and the report are the platform's (sharedMs), not the pair's."""
    g = Gradle(app, report_sleep=1.5)
    summary = _verify(app, monkeypatch, g, batch=8)
    for s in _pairs(summary).values():
        if s.verdict == "not_applicable":
            continue
        assert s.phases["afterMs"] is not None and s.phases["afterMs"] < 1500, (s.screen, s.phases)
        assert s.duration_ms < 1500, (s.screen, s.duration_ms)
    assert summary.platforms[0].shared_ms["coverageReportMs"] == 3000      # the Gradle's own time (the fake's)


def test_an_interrupt_during_the_report_writes_no_record_for_the_screens_that_waited(app, tmp_path, monkeypatch):
    g = Gradle(app, report_interrupt=True)
    summary = _verify(app, monkeypatch, g, batch=8)
    assert summary.exit == 128 + signal.SIGINT
    assert len(g.tests) == len(SCREENS) and len(g.reports) == 1
    assert _records(tmp_path / "base") == {}


def test_an_interrupt_in_the_second_batch_keeps_the_first_batchs_records(app, tmp_path, monkeypatch):
    class SecondInterrupts(Gradle):
        def _report(self, argv, env, stdout_path, stderr_path):
            self.report_interrupt = len(self.reports) == 1
            return super()._report(argv, env, stdout_path, stderr_path)

    g = SecondInterrupts(app)
    _verify(app, monkeypatch, g)
    assert sorted(_records(tmp_path / "base")) == ["home", "login"]


def test_without_coverage_no_report_and_no_wait(app, tmp_path, monkeypatch):
    g = Gradle(app)
    monkeypatch.setattr(proc, "run_native", g)
    summary = run.run_verify(app, screens=None, platforms=["android"], coverage=False, timeout=None, lock_wait=5,
                             keep_temp=False, progress=None)
    assert g.reports == [] and len(g.tests) == len(SCREENS)
    assert summary.platforms[0].shared_ms["coverageReportMs"] is None
    assert sorted(_records(tmp_path / "base")) == sorted(SCREENS)
    assert not any(Path(os.environ["JSONUI_TEST_VERIFY_DIR"]).rglob("jacoco.exec"))


def test_android_records_have_no_launch_role(app, tmp_path, monkeypatch):
    """06 §11.6 (the end): the role launch is iOS's alone; an Android run makes no Narrowing, so every executed
    implementation file keeps the role implementation and scope.real is that set, as before."""
    from jsonui_test_cli.verify import ios_launch

    def refuse(*a, **k):
        raise AssertionError("narrowed on Android")
    monkeypatch.setattr(ios_launch, "Narrowing", refuse)
    monkeypatch.setattr(ios_launch, "launch_only_files", refuse)
    _verify(app, monkeypatch, Gradle(app))
    records = _records(tmp_path / "base")
    assert sorted(records) == sorted(SCREENS)
    for doc in records.values():
        roles = [f["role"] for f in doc["inputs"]["files"]]
        assert "launch" not in roles and "implementation" in roles
        assert {r["path"] for r in doc["scope"]["real"]} == \
            {f["path"] for f in doc["inputs"]["files"] if f["role"] == "implementation"}
