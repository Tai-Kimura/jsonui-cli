"""Shared set-up of the mutator tests (07 §17.2): the fixture sources at the record paths the chapter gives, the
pair's scopes, sites and mutants, and one prepare's numbering of the ViewModel file (07 §6.1)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jsonui_test_cli.verify import mutator as M
from jsonui_test_cli.verify.mutate_types import Job

SOURCES = Path(__file__).parent / "fixtures" / "verify-mutate" / "sources"

PATHS = {
    "web": ("src/viewmodels/RegisterViewModel.ts", "src/helpers/PasswordStrength.ts", ".ts"),
    "android": ("app/src/main/java/fixture/viewmodels/RegisterViewModel.kt",
                "app/src/main/java/fixture/helpers/PasswordStrength.kt", ".kt"),
    "ios": ("Sources/Fixture/RegisterViewModel.swift", "Sources/Fixture/PasswordStrength.swift", ".swift"),
}

SPEC = {"metadata": {"name": "Register"}, "branchContracts": {"methods": {"onSubmit": {"branches": []}}},
        "unitContracts": [{"target": "PasswordStrength", "cases": []}]}


def fixture_sources(platform: str) -> dict:
    vm, ps, ext = PATHS[platform]
    return {vm: (SOURCES / f"RegisterViewModel{ext}").read_text(encoding="utf-8"),
            ps: (SOURCES / f"PasswordStrength{ext}").read_text(encoding="utf-8")}


def job(platform: str, spec: dict | None = None, paths=None, method_extents=None) -> Job:
    files = [{"path": p, "role": "implementation"} for p in (paths if paths is not None else PATHS[platform][:2])]
    return Job("register", platform, SimpleNamespace(method_extents=method_extents or {}), spec or SPEC,
               {"inputs": {"files": files}})


def mutate(platform: str, sources: dict | None = None, spec: dict | None = None, paths=None):
    """(plan, sites by path, mutants) of one pair."""
    sources = sources if sources is not None else fixture_sources(platform)
    plan = M.plan_scopes(job(platform, spec, paths), sources=sources)
    sites = {path: M.find_sites(plan.files[path], [(s.body_open, s.body_close) for s in scopes])
             for path, scopes in plan.items()}
    mutants, _capped = M.assign(plan, sites, list((spec or SPEC)["branchContracts"]["methods"]))
    return plan, sites, mutants


def table(mutants, path: str) -> list[tuple[int, str, bool]]:
    return [(m.line, m.operator, m.status == "skipped_equivalent") for m in mutants if m.path == path]


def render_view_model(platform: str, work: Path, swiftc_version: str = "") -> tuple[str, str]:
    """(source, switched text) of the ViewModel file alone in one prepare (07 §6.1)."""
    vm = PATHS[platform][0]
    plan, _sites, mutants = mutate(platform)
    sf = plan.files[vm]
    mine = {vm: [m.site for m in mutants if m.path == vm]}
    ks = M.number_sites(mine, {id(s) for s in mine[vm]})
    ns = M.number_entries({vm: sf}, [vm])
    out = M.render_schema(sf.source, sf.language, [(s, ks[id(s)]) for s in mine[vm] if id(s) in ks],
                          [(f, ns[(vm, f.decl_start)]) for f in M.entry_functions(sf)],
                          M.Switch(vm, work, swiftc_version))
    return sf.source, out


def render_all(platform: str, work: Path, swiftc_version: str = "", sources: dict | None = None,
               spec: dict | None = None) -> dict:
    """{record path: switched text} of both fixture files in one prepare (07 §6.1)."""
    plan, _sites, mutants = mutate(platform, sources, spec)
    kept = {}
    for m in mutants:
        kept.setdefault(m.path, []).append(m.site)
    ks = M.number_sites(kept, {id(s) for v in kept.values() for s in v})
    ns = M.number_entries(plan.files, list(plan.files))
    out = {}
    for path, sf in plan.files.items():
        out[path] = M.render_schema(
            sf.source, sf.language, [(s, ks[id(s)]) for s in kept.get(path, []) if id(s) in ks],
            [(f, ns[(path, f.decl_start)]) for f in M.entry_functions(sf)], M.Switch(path, work, swiftc_version))
    return out


SMALL = {
    "web": ("src/XViewModel.ts", "export class XViewModel {{\n  data = {{ a: 1 }};\n  run(): void {{\n{body}\n  }}\n{members}}}\n"),
    "android": ("app/src/main/java/x/XViewModel.kt",
                "package x\n\nclass XViewModel {{\n    fun run() {{\n{body}\n    }}\n{members}}}\n"),
    "ios": ("Sources/X/XViewModel.swift", "final class XViewModel {{\n    func run() {{\n{body}\n    }}\n{members}}}\n"),
}


def small(platform: str, body: str, members: str = ""):
    """(source, mutants) of a one-method ViewModel `XViewModel.run` with this body."""
    path, shape = SMALL[platform]
    source = shape.format(body=body, members=members)
    spec = {"metadata": {"name": "X"}, "branchContracts": {"methods": {"run": {"branches": []}}}}
    _plan, _sites, mutants = mutate(platform, {path: source}, spec, paths=[path])
    return source, mutants


def described(source: str, mutants) -> list[tuple[str, str, bool]]:
    """(the site's line, stripped; operator; skipped_equivalent) of each mutant."""
    lines = source.split("\n")
    return [(lines[m.line - 1].strip(), m.operator, m.status == "skipped_equivalent") for m in mutants]
