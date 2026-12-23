"""06 §11.6 (the end), 01 §4.1: the input role `launch`.

An iOS file whose declared types all ran only at the app's launch is an input with the role `launch`: the run's
freshness still reads it, but it is not in scope.real, verify mutate puts no mutant there and leaves it out of its
units' hashes (07 §12.2), so an edit to it keeps every unit's carried results. A file where such a type sits next to
one that stays, a file with no declaration, a run with no launch-only coverage and every platform but iOS keep the
role `implementation`. No process is started; the web runner stands in for the run's flow.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jsonui_test_cli.verify import ios_launch, mutate, mutator, record, runners, status, workdir
from jsonui_test_cli.verify.unexecuted import collect_extents
from tests.test_verify_ios_launch import (
    APP,
    HELPER,
    STORE,
    USE_CASE,
    VM,
    Files,
    StandInLaunch,
    cov_of,
    ctx_of,
    launch_of,
    narrowing_of,
)

NESTED = ("let started = Boot.begin()\n\nenum Boot {\n    enum Phase {\n        case first\n    }\n"
          "    struct Step {\n        let n: Int\n    }\n    static func begin() -> Int {\n        if a { return 1 }\n"
          "        return 0\n    }\n}\n")
FUNCS_ONLY = "func helper() -> Int {\n    if q { return 1 }\n    return 0\n}\n"


def _launch_files(f: Files, names, pair_regions, launch_regions=None, *, spec=None, launch=None):
    notes: list[str] = []
    stand_in = launch if launch is not None else StandInLaunch(launch_of(f, launch_regions or pair_regions))
    n = narrowing_of(cov_of(f, pair_regions), stand_in, notes)
    extents, sources = collect_extents(ctx_of(f, names, n, spec=spec), notes)
    return ios_launch.launch_only_files(sources, "swift", n.left_out, {e.path for e in extents})


# --- which files are launch (06 §11.6, the end) ---

def test_a_file_whose_every_type_only_the_launch_ran_is_launch(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Store=STORE, Boot=NESTED)
    same = {"Store": [f.region("Store", "put", 1)], "Boot": [f.region("Boot", "started", 1),
                                                           f.region("Boot", "begin()", 1, nth=1)]}
    got = _launch_files(f, ["RegisterViewModel", "Store", "Boot"], {"RegisterViewModel": [], **same}, same)
    # Boot's nested Phase and Step never ran and count as the launch's; its top-level line does not keep it
    assert got == {"ios/Store.swift", "ios/Boot.swift"}


def test_the_apps_entry_type_is_a_launch_type(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, DemoApp=APP)
    pair = {"DemoApp": [f.region("DemoApp", "open", 5)]}          # run more by the screen, still the entry type
    got = _launch_files(f, ["RegisterViewModel", "DemoApp"], pair, {"DemoApp": [f.region("DemoApp", "open", 1)]})
    assert got == {"ios/DemoApp.swift"}


def test_a_launch_type_next_to_a_type_the_screen_ran_stays_implementation(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Mixed=STORE + HELPER)
    launch = {"Mixed": [f.region("Mixed", "put", 1), f.region("Mixed", "log", 1)]}
    pair = {"Mixed": [f.region("Mixed", "put", 1), f.region("Mixed", "log", 2)]}   # Logger ran more: it stays
    assert _launch_files(f, ["RegisterViewModel", "Mixed"], pair, launch) == set()


def test_a_launch_type_next_to_a_class_the_spec_names_stays_implementation(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, SubmitUseCase=USE_CASE + STORE)
    spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
            "dataFlow": {"viewModel": {"methods": [{"name": "onSubmit", "params": []}]},
                         "useCases": [{"name": "SubmitUseCase"}]}}
    same = {"SubmitUseCase": [f.region("SubmitUseCase", "put", 1)]}
    assert _launch_files(f, ["RegisterViewModel", "SubmitUseCase"], same, spec=spec) == set()


def test_a_class_the_spec_names_in_a_file_of_another_name_keeps_the_file_implementation(tmp_path):
    """The named class gets no extent there (its file is found by name) and is not the launch's: not every
    declaration is a launch type, so the file stays implementation."""
    f = Files(tmp_path, RegisterViewModel=VM, Shared=USE_CASE + STORE)
    spec = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {}}},
            "dataFlow": {"viewModel": {"methods": [{"name": "onSubmit", "params": []}]},
                         "useCases": [{"name": "SubmitUseCase"}]}}
    same = {"Shared": [f.region("Shared", "put", 1)]}
    assert _launch_files(f, ["RegisterViewModel", "Shared"], same, spec=spec) == set()


def test_the_viewmodel_file_is_never_launch(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM + STORE)
    same = {"RegisterViewModel": [f.region("RegisterViewModel", "put", 1)]}
    assert _launch_files(f, ["RegisterViewModel"], same) == set()


def test_a_file_with_no_declaration_stays_implementation(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Helpers=FUNCS_ONLY)
    same = {"Helpers": [f.region("Helpers", "helper", 1)]}
    assert _launch_files(f, ["RegisterViewModel", "Helpers"], same) == set()


def test_without_the_launch_only_run_no_file_is_launch(tmp_path):
    f = Files(tmp_path, RegisterViewModel=VM, Store=STORE)
    same = {"Store": [f.region("Store", "put", 1)]}
    got = _launch_files(f, ["RegisterViewModel", "Store"], same, launch=StandInLaunch(None, "no profile"))
    assert got == set()


def test_the_launch_module_is_still_no_verdict_module():
    assert "verify/ios_launch.py" not in mutate.verdict_modules()
    assert "verify/run.py" not in mutate.verdict_modules()
    assert "verify/record.py" not in mutate.verdict_modules()


# --- what mutate reads (07 §12.2, §5.1) and the run's freshness ---

def _job(files):
    run = {"inputs": {"hash": record.combined_hash(files), "files": files}}
    return SimpleNamespace(run=run, spec={}, platform="ios", screen="register", unit_sites=[])


def _files(launch_sha="a" * 64, impl_sha="b" * 64, launch_role="launch"):
    return [{"path": "ios/App/Boot.swift", "role": launch_role, "sha256": launch_sha},
            {"path": "ios/App/RegisterViewModel.swift", "role": "implementation", "sha256": impl_sha},
            {"path": "ios/Tests/JsonuiBranchRuntime.swift", "role": "runtime", "sha256": "c" * 64}]


@pytest.mark.parametrize("unit", ["helper:Logger", "method:onSubmit"])
def test_an_edit_to_a_launch_file_leaves_every_unit_hash_as_it_was(tmp_path, unit):
    before = mutate.unit_hash(_job(_files()), unit, [], None, tmp_path)
    assert mutate.unit_hash(_job(_files(launch_sha="d" * 64)), unit, [], None, tmp_path) == before
    assert mutate.unit_hash(_job(_files(impl_sha="d" * 64)), unit, [], None, tmp_path) != before
    # as implementation (the role before), the same edit changed the hash: the first mutate after the change
    # carries nothing over once
    old = mutate.unit_hash(_job(_files(launch_role="implementation")), unit, [], None, tmp_path)
    assert mutate.unit_hash(_job(_files(launch_sha="d" * 64, launch_role="implementation")), unit, [], None,
                            tmp_path) != old


def test_mutate_places_no_mutant_in_a_launch_file():
    run = {"inputs": {"files": _files()}}
    assert mutator._implementation_paths(run) == ["ios/App/RegisterViewModel.swift"]


def test_the_runs_freshness_still_reads_a_launch_file(tmp_path):
    root = tmp_path / "repo"
    (root / "ios/App").mkdir(parents=True)
    boot, vm = root / "ios/App/Boot.swift", root / "ios/App/RegisterViewModel.swift"
    boot.write_text("enum Boot {}\n", encoding="utf-8")
    vm.write_text("final class RegisterViewModel {}\n", encoding="utf-8")
    files = [{"path": "ios/App/Boot.swift", "role": "launch", "sha256": record.sha256_file(boot)},
             {"path": "ios/App/RegisterViewModel.swift", "role": "implementation", "sha256": record.sha256_file(vm)}]
    doc = {"inputs": {"hash": record.combined_hash(files), "files": files}}
    assert status._freshness(doc, str(root), status.Sha256Cache()) == []
    assert workdir.check_inputs(doc, None, root) == []
    boot.write_text("enum Boot { case a }\n", encoding="utf-8")
    assert status._freshness(doc, str(root), status.Sha256Cache()) == ["ios/App/Boot.swift"]
    assert workdir.check_inputs(doc, None, root) == ["ios/App/Boot.swift"]


def test_the_record_check_keeps_x10_with_launch_files():
    """01 X10: scope.real is the implementation paths; a launch path there is refused, out of it accepted."""
    doc = json.loads((Path(__file__).parent / "fixtures/verify-record/valid/all_values.android.run.json")
                     .read_text("utf-8"))
    launch = [f["path"] for f in doc["inputs"]["files"] if f["role"] == "launch"]
    assert launch and not any(r["path"] in launch for r in doc["scope"]["real"])
    assert record.validate_record(doc, file_name="all_values.android.run.json", strict=True) is None
    doc["scope"]["real"].append({"path": launch[0], "executedLines": 1})
    doc["scope"]["real"].sort(key=lambda r: r["path"].encode("utf-8"))
    assert record.validate_record(doc, file_name="all_values.android.run.json", strict=True) == "strict:scope.real"


def test_a_path_that_is_mock_and_launch_keeps_mock_and_launch_comes_before_implementation(tmp_path):
    p = tmp_path / "x.swift"
    p.write_text("", encoding="utf-8")
    assert record.ROLES.index("mock") < record.ROLES.index("launch") < record.ROLES.index("implementation")
    got = record.build_inputs([(str(p), "launch"), (str(p), "mock")], str(tmp_path))
    assert [f["role"] for f in got["files"]] == ["mock"]
    got = record.build_inputs([(str(p), "implementation"), (str(p), "launch")], str(tmp_path))
    assert [f["role"] for f in got["files"]] == ["launch"]


# --- the run's flow (run.py), the web runner standing in for iOS ---

STARTUP = "export class Startup {\n  open(): number {\n    return 1;\n  }\n}\n"


class _NoLaunch:
    def __init__(self, run_dir) -> None:
        self.taken_ms = 0


def _narrowing_leaving_out(names):
    class StandIn:
        """ios_launch.Narrowing with its decision fixed: the named classes are the launch's."""

        def __init__(self, pair_cov, launch, runner, job, ctx, notes) -> None:
            self.left_out: list = []
            self.launch_files: set = set()

        @staticmethod
        def is_entry_type(code, head_start, open_at):
            return False

        def keep(self, name, spans):
            if name not in names:
                return True
            self.left_out.extend((name, rel, start, end) for rel, _real, start, end, _entry in spans)
            return False
    return StandIn


@pytest.fixture
def as_ios(monkeypatch):
    """The web runner is taken for the iOS one where run.py asks (the launch-only run and the narrowing)."""
    monkeypatch.setattr(runners, "IosRunner", runners.WebRunner)
    monkeypatch.setattr(ios_launch, "LaunchCoverage", _NoLaunch)

    def install(names):
        monkeypatch.setattr(ios_launch, "Narrowing", _narrowing_leaving_out(set(names)))
    return install


def _startup_coverage(app, cov):
    startup = app / "src/lib/Startup.ts"
    cov[str(startup)] = {"path": str(startup), "statementMap": {"0": {"start": {"line": 3, "column": 4},
                                                                      "end": {"line": 3, "column": 13}}},
                         "fnMap": {}, "branchMap": {}, "s": {"0": 1}, "f": {}, "b": {}}
    return cov


def _run_with_startup(app, web, capsys, statuses=None):
    from tests import test_verify_run_cli as cli
    from tests._verify_project import write
    write(app / "src/lib/Startup.ts", STARTUP)
    cli._coverage_package(app)
    web(vitest=cli._vitest_doc(app, statuses=statuses or {}), coverage=_startup_coverage(app, cli._coverage_doc(app)),
        exit_code=0 if not statuses else 1)
    summary, _out, _err = cli._verify(app, capsys)
    return summary, cli._record(summary)


@pytest.fixture
def app(tmp_path, monkeypatch):
    from tests._verify_project import isolate, make_project
    isolate(monkeypatch, tmp_path / "base")
    monkeypatch.delenv("JSONUI_TEST_VERIFY_IOS_UDID", raising=False)
    return make_project(tmp_path / "app")


@pytest.fixture
def web(app, monkeypatch):
    from tests import test_verify_run_cli as cli
    from jsonui_test_cli.verify import proc
    monkeypatch.setitem(runners.RUNNERS, "web", runners.WebRunner())
    monkeypatch.setattr(runners, "which", lambda name: cli.sys.executable if name == "node" else None)

    def install(**kw):
        native = cli._Native(proc.run_native, **kw)
        monkeypatch.setattr(proc, "run_native", native)
        return native
    return install


def _roles(doc):
    return {f["path"]: f["role"] for f in doc["inputs"]["files"]}


def test_the_record_gives_a_launch_file_the_role_launch_and_leaves_it_out_of_scope_real(app, web, as_ios, capsys):
    as_ios(["Startup"])
    summary, doc = _run_with_startup(app, web, capsys)
    assert summary.exit == 0
    assert record.validate_record(doc, strict=True) is None
    roles = _roles(doc)
    assert roles["src/lib/Startup.ts"] == "launch"
    assert roles["src/viewmodels/RegisterViewModel.ts"] == "implementation"
    assert roles["src/lib/PasswordStrength.ts"] == "implementation"
    assert "src/lib/Startup.ts" not in {r["path"] for r in doc["scope"]["real"]}
    assert not any(e["path"] == "src/lib/Startup.ts" for e in doc["extents"])
    # an edit to it: the run record is stale, mutate's unit hashes are not
    job = SimpleNamespace(run=doc, spec={}, platform="web", screen="register", unit_sites=[])
    before = {u: mutate.unit_hash(job, u, [], None, app) for u in ("method:onSubmit", "helper:PasswordStrength")}
    (app / "src/lib/Startup.ts").write_text(STARTUP.replace("return 1", "return 2"), encoding="utf-8")
    assert workdir.check_inputs(doc, None, Path(record.locate_store(app).repo_root)) == ["src/lib/Startup.ts"]
    edited = json.loads(json.dumps(doc))
    for f in edited["inputs"]["files"]:
        if f["path"] == "src/lib/Startup.ts":
            f["sha256"] = "0" * 64
    job2 = SimpleNamespace(run=edited, spec={}, platform="web", screen="register", unit_sites=[])
    assert {u: mutate.unit_hash(job2, u, [], None, app) for u in before} == before


def test_a_class_that_stays_keeps_the_file_implementation(app, web, as_ios, capsys):
    as_ios([])
    _summary, doc = _run_with_startup(app, web, capsys)
    assert _roles(doc)["src/lib/Startup.ts"] == "implementation"
    assert "src/lib/Startup.ts" in {r["path"] for r in doc["scope"]["real"]}


def test_a_run_with_a_failed_test_is_not_narrowed_and_keeps_implementation(app, web, as_ios, capsys):
    as_ios(["Startup"])
    _summary, doc = _run_with_startup(app, web, capsys, statuses={0: "failed"})
    assert doc["unexecuted"]["measured"] is False
    assert _roles(doc)["src/lib/Startup.ts"] == "implementation"


def test_a_platform_but_ios_is_never_narrowed(app, web, monkeypatch, capsys):
    """Without the iOS runner run.py makes no Narrowing, so no file is launch (Android and web as they were)."""
    def refuse(*a, **k):
        raise AssertionError("narrowed off iOS")
    monkeypatch.setattr(ios_launch, "Narrowing", refuse)
    monkeypatch.setattr(ios_launch, "launch_only_files", refuse)
    _summary, doc = _run_with_startup(app, web, capsys)
    assert "launch" not in _roles(doc).values()
    assert {r["path"] for r in doc["scope"]["real"]} == {p for p, r in _roles(doc).items() if r == "implementation"}
