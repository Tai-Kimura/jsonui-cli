"""Reading the specs and mocks of an app for branch tests: where the specs are, loading and merging them,
binding a screen's branch contracts to its mocks, and the generated tests' names and row order.

Moved out of branch_tests.py unchanged (2.6.20), so that verify's verdict modules (07 §12.2) reach this
module and not branch_tests.py or branch_runtime_prose.py: a change to the generated runtime's text no
longer changes verdict_version(). branch_tests.py imports every name back, so its names are the same.
This module must not import branch_runtime_prose or the runtime texts.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .mock.body_file import declares_body_file, read_body_file_text


class BranchTestGenerationError(Exception):
    """Raised for vocabulary that cannot be bound to real assets."""


class SpecTextsError(BranchTestGenerationError):
    """A spec's `{"md": ...}` prose reference could not be resolved.

    Raised by `_load_spec_result`, so every command that reads a spec here
    refuses it the same way: a scan reports it as a problem of that spec
    (and fails), a single-spec command stops with it. Never "read it anyway":
    the unresolved value is a dict, and the reader that emits prose — a unit
    stub's failure message, the unit page — printed its repr.

    The message is the resolver's own (shared/core/spec_texts.py), which
    names the field — the same sentence `jsonui-doc validate` prints.
    """


def load_project_config(project_root: Path) -> dict:
    for name in ("jui.config.json", "jsonui-test.config.json"):
        p = project_root / name
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError):
                pass
    return {}


PARENT_SPEC_TYPE = "screen_parent_spec"


#: A declaration site that belongs to no single screen. Spelled here because
#: `jsonui-doc`'s validator accepts the same literal: two packages that
#: disagree about this string would make an app spec validate as a document
#: and stay invisible to the gate, which is silence rather than an error.
#: The paired test reads `jsonui_doc_cli`'s constant and compares.
APP_CONTRACTS_SPEC_TYPE = "app_contracts_spec"


def _prefer_sibling_jui_cli() -> None:
    """Put the jui_cli from THIS tree ahead of any separately installed one.

    Same bootstrap `validation/screen_ids.py` uses. jsonui-test ships
    separately from jui but always sits beside it, and without this the
    import resolves to the distributed copy — which is the right answer at
    runtime and the wrong one under test.
    """
    sibling = Path(__file__).resolve().parents[2] / "jui_tools"
    if not (sibling / "jui_cli" / "core" / "parent_spec_merger.py").is_file():
        return
    if str(sibling) not in sys.path:
        sys.path.insert(0, str(sibling))
    cached = sys.modules.get("jui_cli")
    cached_file = str(getattr(cached, "__file__", "") or "")
    if cached is not None and not cached_file.startswith(str(sibling)):
        for name in [n for n in sys.modules
                     if n == "jui_cli" or n.startswith("jui_cli.")]:
            del sys.modules[name]


def _merge_parent_spec_result(parent_path: Path) -> tuple[dict | None, str | None]:
    """``(merged spec, refusal)`` — the two ways a merge can produce nothing.

    They used to be the same value. `merge_from_file` raises on a parent that
    declares a section the merger builds from the sub-specs, and that refusal
    was swallowed into the same `None` a tool tree WITHOUT jui_cli returns.
    `_load_spec` then fell back to the raw parent — handing the caller the
    very block the exception was about, so the declaration counted as read
    while the merger had refused it and the generated code kept the
    sub-specs' view. Measured 2026-09-07: a parent declaring `unitContracts`
    reported `declared 4, missing 0, undeclared 0` and exit 0, on the same
    tree where `jui verify` exits 1 with the message raised right here.

    So the refusal is returned instead of dropped, IN THE MERGER'S OWN WORDS.
    Not re-authored here: a second wording of one rule is a second rule, and
    this one is already stated once, in `shared/core/parent_spec_rules.py`,
    which is what `jui verify` prints.

    `(None, None)` still means "no merger in this tree" — a real state, and
    the only one the old return value was entitled to mean.
    """
    _prefer_sibling_jui_cli()
    try:
        from jui_cli.core.parent_spec_merger import ParentSpecMerger
    except ImportError:
        return None, None
    try:
        result = ParentSpecMerger(spec_dir=parent_path.parent).merge_from_file(
            parent_path)
    except ValueError as e:
        # A declaration the parent may not carry. `jui build` reports this in
        # its own run; a read-only caller needs to know its input was refused,
        # because the fallback below is about to give it that input anyway.
        return None, str(e)
    except (OSError, KeyError, json.JSONDecodeError):
        return None, None
    # The merger resolves each sub-spec's references against that sub-spec's
    # own texts file and leaves what it could not resolve in place; the
    # merged dict no longer says which file a field came from, so this is
    # the only point the failure can still be named. `getattr`: a jui_cli
    # older than texts files has no such list.
    texts_errors = getattr(result, "texts_errors", None) or []
    if texts_errors:
        raise SpecTextsError(_texts_refusal(parent_path, texts_errors))
    return result.spec, None


def _read_spec_texts(spec: Any, spec_file: Path) -> tuple[Any, list[str]]:
    """``(spec with `{"md": ...}` prose resolved, the resolver's errors)``.

    See shared/core/spec_texts.py. An unresolvable reference stays as
    written in the returned spec; the caller decides — and every caller in
    this package refuses (`SpecTextsError`, or a problem of that spec).
    """
    _prefer_sibling_jui_cli()
    try:
        from jui_cli.core import shared_core
    except ImportError:
        return spec, []
    texts = shared_core.load("spec_texts")
    if texts is None or not isinstance(spec, dict):
        return spec, []
    resolution = texts.resolve_spec_texts(spec, spec_file)
    return resolution.data, list(resolution.errors)


def _texts_refusal(spec_file: Path, errors: list[str]) -> str:
    return (f"{Path(spec_file).name}: {len(errors)} text reference(s) could not "
            f"be resolved, so this spec was not read — " + "; ".join(errors))


def _load_spec(spec_file: Path) -> dict:
    """The spec as this generator should read it — merged when it is a parent."""
    return _load_spec_result(spec_file)[0]


def _load_spec_result(spec_file: Path) -> tuple[dict, str | None]:
    """``(spec, refusal)`` — the spec as read, and why it is not the merged one.

    A refusal means the returned dict is the RAW parent, including whatever
    the merger declined. Callers that count declarations must report it:
    counting a refused block reads as "the declaration was checked".

    Raises `SpecTextsError` when a `{"md": ...}` reference — in this file or,
    for a parent, in one of its sub-specs — cannot be resolved.
    """
    with open(spec_file, "r", encoding="utf-8") as f:
        spec, texts_errors = _read_spec_texts(json.load(f), spec_file)
    if texts_errors:
        raise SpecTextsError(_texts_refusal(spec_file, texts_errors))
    if spec.get("type") == PARENT_SPEC_TYPE:
        merged, refusal = _merge_parent_spec_result(spec_file)
        if merged is not None:
            return merged, None
        return spec, refusal
    return spec, None


def _parent_declaring(path: Path, spec_path: Path) -> Path | None:
    """The parent under *spec_path* that declares *path* in its subSpecs.

    A sub-spec is not a screen of its own: it is part of one. Listing it
    separately is what made a whole-project run try to generate half a
    screen and fail on the half it could not see.
    """
    for candidate in _spec_files(spec_path):
        try:
            with open(candidate, "r", encoding="utf-8") as f:
                parent = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if parent.get("type") != PARENT_SPEC_TYPE:
            continue
        for entry in parent.get("subSpecs") or []:
            if not isinstance(entry, dict):
                continue
            ref = entry.get("file")
            if not ref:
                continue
            for base in (candidate.parent, spec_path):
                if (base / ref).resolve() == path.resolve():
                    return candidate
    return None


def _is_sub_spec_of_a_parent(path: Path, spec_path: Path) -> bool:
    return _parent_declaring(path, spec_path) is not None


def _parent_of_sub_spec(spec_file: Path, project_root: Path) -> Path | None:
    """The parent owning *spec_file*, when the project declares one."""
    config = load_project_config(project_root)
    spec_dir = config.get("spec_directory")
    if not spec_dir:
        return None
    spec_path = (project_root / spec_dir).resolve()
    if not spec_path.is_dir():
        return None
    return _parent_declaring(spec_file, spec_path)


def _spec_files(spec_path: Path) -> list[Path]:
    """Every spec under *spec_path*, at any depth.

    Splitting a parent spec puts its screens in `<spec_directory>/<parent>/`,
    which a non-recursive lookup cannot see. `@generated` files may not be
    hand-edited, so a screen the generator cannot resolve is a screen whose
    tests can never be updated again.
    """
    return sorted(spec_path.rglob("*.spec.json"))


def _screen_of(path: Path) -> str:
    return path.name[: -len(".spec.json")]


def resolve_spec_path(screen: str, project_root: Path, explicit: str | None) -> Path:
    if explicit:
        return (project_root / explicit).resolve() if not Path(explicit).is_absolute() else Path(explicit)
    config = load_project_config(project_root)
    spec_dir = config.get("spec_directory")
    if not spec_dir:
        raise BranchTestGenerationError(
            "spec_directory is not declared in jui.config.json and --spec was not given"
        )
    spec_path = (project_root / spec_dir).resolve()
    flat = spec_path / f"{screen}.spec.json"
    if flat.exists():
        return flat
    # Same rule as the canonical `screen_id_for_path`: the basename is the
    # identity and the directories above it are not part of it.
    matches = [p for p in _spec_files(spec_path) if _screen_of(p) == screen]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        # Choosing by sort order is how a route silently collapses onto one
        # file; two screens with one id is the project's to resolve.
        listed = ", ".join(str(p.relative_to(spec_path)) for p in matches)
        raise BranchTestGenerationError(
            f"'{screen}' matches {len(matches)} specs ({listed}) — the "
            "basename is the screen id, so these are the same screen twice; "
            "rename one or pass --spec"
        )
    return flat


def discover_branch_screens(
    project_root: Path, spec_dir: str | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """``(screens declaring branchContracts.methods, every spec scanned, problems)``.

    Both halves are returned because the caller has to name a denominator.
    "0 drifted" over an empty scan and "0 drifted" over nine screens are the
    same sentence and opposite facts, and the unit of regeneration here is
    the project rather than the screen — the runtime is one file the whole
    directory shares, so a release that changes its shape leaves every
    screen that was not regenerated pointing at the old one.
    """
    if spec_dir is None:
        config = load_project_config(project_root)
        spec_dir = config.get("spec_directory")
    if not spec_dir:
        raise BranchTestGenerationError(
            "spec_directory is not declared in jui.config.json — cannot "
            "enumerate screens (name a screen explicitly, or declare it)"
        )
    spec_path = (project_root / spec_dir).resolve()
    if not spec_path.is_dir():
        raise BranchTestGenerationError(
            f"spec directory not found: {spec_path}"
        )
    scanned: list[str] = []
    declaring: list[str] = []
    problems: list[str] = []
    for path in _spec_files(spec_path):
        screen = _screen_of(path)
        scanned.append(screen)
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError):
            # Unreadable is not "declares nothing": leaving it out of the
            # scanned list too would shrink the denominator to match the
            # numerator and report full coverage of what it could parse.
            continue
        if raw.get("type") != PARENT_SPEC_TYPE and _is_sub_spec_of_a_parent(
                path, spec_path):
            # Part of a screen, not a screen. Its parent carries it.
            continue
        try:
            spec, refusal = _load_spec_result(path)
        except SpecTextsError as e:
            # Fatal through the same `problems` a refused parent uses: this
            # screen is scanned and NOT read.
            problems.append(f"{screen}: {e}")
            continue
        if refusal is not None:
            # The merger refused this parent, so `spec` is the RAW file — and
            # a raw parent carries no `branchContracts`: the block lives in the
            # sub-specs and only exists after a merge. The screen therefore
            # dropped out of `declaring` in silence, and the denominator shrank
            # by one while every remaining number stayed internally consistent.
            # Measured 2026-09-07 on a parent that declared `unitContracts`:
            # `declaring` went ['chat'] -> [], which is the reported 15 -> 14.
            #
            # A smaller denominator is the one failure this function exists to
            # prevent — it returns `scanned` precisely so "0 drifted" cannot be
            # read over a scan that reached nothing.
            problems.append(
                f"{screen}: the parent spec was refused by the merger, so its "
                f"branchContracts were NOT read — this screen has dropped out "
                f"of the count below rather than failing. {refusal}"
            )
            continue
        bc = spec.get("branchContracts")
        if isinstance(bc, dict) and bc.get("methods"):
            declaring.append(screen)
    return declaring, scanned, problems


@dataclass
class EndpointOps:
    """Declared endpoints, addressable two ways.

    ``canonical`` is keyed by the name the route will carry: the BARE method
    name while it is unambiguous, and ``<Owner>.<method>`` only for a name two
    owners declare. Keying everything qualified would have renamed the op in
    every generated file on every project that has no collision at all — the
    fix has a population, and specs without a duplicate name are not in it.
    ``aliases`` accepts the other spelling, so a contract may qualify a name
    that did not need it. A bare name two owners declare resolves to nothing
    and lands in ``collisions``.

    The flat ``name -> endpoint`` dict this replaces let the second
    declaration overwrite the first, so a spec declaring `getProfile` on two
    repositories silently bound `api.getProfile` to whichever came last and
    the other endpoint had no route at all — its screen's contract could not
    name it, and the call 599'd at run time with nothing in the spec to say
    why.
    """

    canonical: dict[str, dict]
    aliases: dict[str, str]
    collisions: dict[str, list[str]]

    def resolve(self, ref: str) -> str | None:
        """Canonical key for a reference as written, or None if unknown."""
        if ref in self.canonical:
            return ref
        return self.aliases.get(ref)


def collect_endpoint_ops(spec: dict) -> EndpointOps:
    """Declared endpoints from dataFlow repositories/useCases.

    Owner-qualified keys (`UserRepository.getProfile`) are always present;
    bare keys (`getProfile`) resolve only while they are unambiguous.
    """
    declared: list[tuple[str, str, dict]] = []
    data_flow = spec.get("dataFlow") or {}
    for section in ("repositories", "useCases"):
        for entry in data_flow.get(section, []) or []:
            if not isinstance(entry, dict):
                continue
            owner = entry.get("name")
            owner = owner if isinstance(owner, str) and owner else ""
            for method in entry.get("methods", []) or []:
                if not isinstance(method, dict):
                    continue
                name = method.get("name")
                endpoint = method.get("endpoint")
                if not (isinstance(name, str) and isinstance(endpoint, str)):
                    continue
                m = re.match(r"^([A-Z]+)\s+(\S+)$", endpoint.strip())
                if not m:
                    continue
                declared.append(
                    (owner, name, {"method": m.group(1), "path": m.group(2)})
                )

    owners_of: dict[str, list[str]] = {}
    for owner, name, _endpoint in declared:
        owners_of.setdefault(name, []).append(owner)

    canonical: dict[str, dict] = {}
    aliases: dict[str, str] = {}
    for owner, name, endpoint in declared:
        qualified = f"{owner}.{name}" if owner else name
        key = name if len(owners_of[name]) == 1 else qualified
        canonical[key] = endpoint
        if qualified != key:
            aliases[qualified] = key
    collisions = {
        name: [f"{owner}.{name}" for owner in owners]
        for name, owners in owners_of.items()
        if len(owners) > 1
    }
    return EndpointOps(canonical=canonical, aliases=aliases, collisions=collisions)


def path_to_pattern(path: str) -> str:
    """Swagger-style path -> anchored regex source ({param} -> one segment)."""
    parts = re.split(r"(\{[^}]+\})", path)
    out = ""
    for part in parts:
        if part.startswith("{") and part.endswith("}"):
            out += "[^/]+"
        else:
            out += re.escape(part)
    return f"^{out}$"


@dataclass
class MockFile:
    file: Path
    method: str
    path: str
    active_scenario: str
    scenarios: dict
    #: `source.operationId` of the GENERATED file for this route, or None.
    #: Taken from generated/ only: a hand-written overlay does not change it,
    #: because hand-written files carry operationIds of their own that need
    #: not agree with the swagger's (measured on one face: every one of them
    #: differed). An `apiOutcomeRules` side call names an operationId, and
    #: this is where it is found.
    operation_id: str | None = None
    #: The file each scenario came from (an overlay replaces scenarios one
    #: by one): a `bodyFile` is relative to it (mock/body_file.py).
    scenario_files: dict = field(default_factory=dict)


def index_mock_files(mocks_dir: Path) -> list[MockFile]:
    """One merged MockFile per route — the view `mock serve` serves.

    generated/ is read first and hand-written files overlay it per scenario
    name, the hand-written `activeScenario` winning only when explicit and
    resolvable. Returning one raw MockFile per FILE made the branch tests'
    winner a property of directory sort order once the overlay model
    guaranteed every hand-written route a generated counterpart:
    `find_mock` takes the first match, so a hand-written file sorting after
    `generated/` had its test-driven scenarios silently ignored.
    """
    from .mock.generate import GENERATED_DIR

    if not mocks_dir.is_dir():
        return []

    def _is_generated(f: Path) -> bool:
        return GENERATED_DIR in f.relative_to(mocks_dir).parts

    merged: dict = {}
    for f in sorted(mocks_dir.rglob("*.mock.json"),
                    key=lambda p: (not _is_generated(p), str(p))):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        source = data.get("source") or {}
        method = source.get("method")
        path = source.get("path")
        scenarios = data.get("scenarios")
        if not (isinstance(method, str) and isinstance(path, str)
                and isinstance(scenarios, dict) and scenarios):
            continue
        active = data.get("activeScenario")
        explicit = isinstance(active, str) and active in scenarios
        key = (method.upper(), path)
        entry = merged.get(key)
        if entry is None:
            operation_id = source.get("operationId")
            merged[key] = MockFile(
                file=f, method=method.upper(), path=path,
                active_scenario=(active if explicit
                                 else next(iter(scenarios))),
                scenarios=dict(scenarios),
                scenario_files={name: f for name in scenarios},
                operation_id=(operation_id
                              if _is_generated(f) and isinstance(operation_id, str)
                              else None))
            continue
        if _is_generated(f):
            # Two generated files for one route cannot happen (the tree is
            # rewritten from the swagger); if it somehow does, first wins.
            continue
        entry.scenarios.update(scenarios)
        entry.scenario_files.update({name: f for name in scenarios})
        if explicit:
            entry.active_scenario = active
        entry.file = f
    return list(merged.values())


def served_scenarios(mock: MockFile) -> dict:
    """The mock's scenarios as the runtimes serve them: a `bodyFile` scenario
    carries the file's text as its `body` (mock/body_file.py), the way
    `mock serve` sends the file. A file that cannot be embedded is refused
    by name rather than served empty."""
    out = {}
    for name, scenario in mock.scenarios.items():
        if not declares_body_file(scenario):
            out[name] = scenario
            continue
        source = mock.scenario_files.get(name, mock.file)
        text, problem = read_body_file_text(source, scenario)
        if problem is not None:
            raise BranchTestGenerationError(
                f"scenario '{name}' of {mock.method} {mock.path} ({source}): {problem}")
        out[name] = {**{k: v for k, v in scenario.items() if k != "bodyFile"}, "body": text}
    return out


def find_mock(mocks: list[MockFile], method: str, path: str) -> MockFile | None:
    for m in mocks:
        if m.method == method.upper() and m.path == path:
            return m
    return None


@dataclass
class Route:
    op: str
    method: str
    path: str
    pattern: str
    scenarios: dict
    default_scenario: str
    #: True for a SIDE route: an `apiOutcomeRules.sideCalls` operation the
    #: screen does not declare, served app-wide with its mock's default
    #: scenario (design v4.15, P2e(d)). Never a contracted endpoint of the
    #: screen — `contracts coverage` does not count it.
    side: bool = False


@dataclass
class GenerationReport:
    screen: str
    test_file: Path | None = None
    runtime_file: Path | None = None
    harness_file: Path | None = None
    harness_created: bool = False
    harness_absent: bool = False
    #: The app's one `arrangeCondition` hook file (consumer-owned), when the
    #: app declares `harnessConditions`; None otherwise.
    conditions_hook_file: Path | None = None
    conditions_hook_created: bool = False
    #: check mode: the app declares conditions and the hook file is missing.
    conditions_hook_absent: bool = False
    #: An EXISTING consumer harness predating `invoke` on this platform.
    #: The harness is consumer-owned and never overwritten, so shipping the
    #: fix does not reach the projects that hit the defect — the population
    #: it does not reach has to be named by the tool rather than left to a
    #: release note nobody re-reads. Never a failure: it is their file.
    harness_lacks_invoke: bool = False
    declared_branches: int = 0
    note_branches: int = 0
    platform_skipped: int = 0
    #: Generated tests that are `alsoStatuses` copies (not in declared_branches).
    also_statuses_rows: int = 0
    #: P2e(b): condition controls emitted (only with `--condition-controls`).
    condition_controls: int = 0
    #: True when the platform is outside the screen's effective platforms
    #: (`jui.config.json` platforms ∩ `metadata.platforms`).
    platform_excluded: bool = False
    #: Printed lines naming route pairs one request could match, and the winner.
    route_overlaps: list = field(default_factory=list)
    methods: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)
    #: The side routes among `routes` (P2e(d)); printed only when there are any.
    side_routes: list[str] = field(default_factory=list)
    #: False when the screen declares contracts but none of its branches
    #: apply to this platform. Nothing is emitted and nothing is expected:
    #: a test file holding no assertion is the "column that did not run",
    #: and the convention for those is not to print them.
    platform_applicable: bool = True
    #: Generated files retired because this screen no longer produces them
    #: on this platform (in check mode: that are still on disk).
    stale: list[Path] = field(default_factory=list)
    #: Files where a generated one would be, without this tool's banner.
    unowned: list[Path] = field(default_factory=list)
    #: check mode only — @generated files whose bytes differ / are missing.
    drifted: list[Path] = field(default_factory=list)
    absent: list[Path] = field(default_factory=list)
    matched: list[Path] = field(default_factory=list)

    @property
    def up_to_date(self) -> bool:
        return not self.drifted and not self.absent


def _branch_active(branch: dict, platform: str) -> bool:
    """Platform-scoped branches (branch['platforms']) render only on their
    listed platforms; unscoped branches render everywhere."""
    platforms = branch.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        return True
    return platform in platforms


def _iter_declared_api_refs(contract: dict):
    """Yield (op, scenario_or_None, where, branch_index) for every api.* reference."""
    for i, branch in enumerate(contract.get("branches") or []):
        if not isinstance(branch, dict) or "note" in branch:
            continue
        for key, value in (branch.get("when") or {}).items():
            if key.startswith("api."):
                yield key[len("api."):], value, f"branches[{i}].when.{key}", i
        for key, _value in (branch.get("then") or {}).items():
            if key == "api" or not key.startswith("api."):
                continue
            rest = key[len("api."):]
            op = rest[: -len(".request")] if rest.endswith(".request") else rest
            yield op, None, f"branches[{i}].then.{key}", i


def _side_call_ref_error(op: str, where: str, contract: dict, index: int,
                         mock: MockFile, ops) -> str | None:
    """Why a row cannot name the side call ``op`` the way it does, or None.

    A rule's `sideCalls` operation that this screen does not declare can be
    written in a row only as ``then "api.<op>": "not-called"`` — the one
    thing a screen row can pin about the network layer's call (the opt-out
    flag that must keep it from happening). Not "called": a row's "called"
    permits an op in every row of its method, which would widen the rule's
    statuses, and the call itself is the rule's `verifiedBy` unit case's to
    assert. Not in `when` or as `.request`: a side route is served with its
    mock's default scenario, which no row chooses, and its request is the
    network layer's. And not under the operationId when the screen declares
    the same endpoint under its own name: the side route is not added then,
    so a count under the operationId would always read 0.
    """
    from .mock.generate import route_key

    identity = route_key(mock.method, mock.path)
    for name, endpoint in ops.canonical.items():
        if route_key(endpoint["method"], endpoint["path"]) == identity:
            return (f"{where}: '{op}' is {mock.method} {mock.path}, which this screen "
                    f"declares as '{name}' — write api.{name}")
    reason = None
    if ".when." in where:
        reason = ("a side route is served with its mock's default scenario, which "
                  "no row chooses")
    elif where.endswith(".request"):
        reason = "its request is the network layer's; the rule's verifiedBy unit case asserts it"
    else:
        branch = (contract.get("branches") or [])[index]
        value = (branch.get("then") or {}).get(f"api.{op}")
        if value == "called":
            reason = ("a row's \"called\" permits the op in every row of its method, "
                      "which would widen the rule's statuses; the rule's verifiedBy unit "
                      "case asserts the call")
    if reason is None:
        return None
    return (f"{where}: '{op}' is an apiOutcomeRules sideCalls operation this screen "
            f"does not declare — a row can only say it is \"not-called\" ({reason})")


def _mocks_dir_label(mocks_dir: Path | None) -> str:
    """Absolute path when known — "the mocks directory" told an author the
    file was missing when it existed somewhere the search never looked."""
    if mocks_dir is None:
        return "the mocks directory"
    return str(mocks_dir)


def _openapi_canonical():
    """shared/core/openapi_canonical — the one reader of the API canon,
    shared with `jsonui-doc validate spec` — or None in a tool tree without
    it."""
    from . import shared_core
    return shared_core.load("openapi_canonical")


def canon_index_for(spec_path=None, *, config_path=None, extra_roots=()) -> dict | None:
    """The API canon the spec validator reads for this spec / project
    (`build_spec_canon_context`, the same candidate order), or None."""
    core = _openapi_canonical()
    if core is None:
        return None
    try:
        context = core.build_spec_canon_context(
            spec_path, config_path=config_path, extra_roots=extra_roots)
    except (OSError, ValueError):
        return None
    return context.index or None


def _request_on_bodyless(op: str, route: "Route", canon_index: dict | None) -> str | None:
    """The refusal for `api.<op>.request` on a route that sends no request
    body, or None. `.request` is a partial match on the body the runtimes
    record (`rec.lastBodyFor`); on GET / HEAD, or an operation the canon
    declares without a `requestBody`, that body is always absent, and the
    generated assertion failed every run with "$: expected object, got
    undefined" — written, generated and validated without a word."""
    core = _openapi_canonical()
    if core is None:
        return None
    absence = core.request_body_absence(f"{route.method} {route.path}", canon_index)
    return core.request_match_on_bodyless_message(op, absence) if absence else None


def resolve_routes(
    spec: dict, methods_contracts: dict, mocks: list[MockFile],
    mocks_dir: Path | None = None, errors: list | None = None,
    side_calls: dict | None = None, side_calls_unread: str | None = None,
    canon_index: dict | None = None,
) -> list[Route]:
    """Bind every referenced api.<op> (plus every declared endpoint with a
    mock, so incidental calls get their default scenario) to a Route.

    ``side_calls`` (operationId -> its one generated mock, from the rules'
    `sideCalls`): a row may say such an operation was NOT called without the
    screen declaring it — its route is the side route `side_routes` adds.
    Only "not-called": see `_side_call_ref_error`. ``side_calls_unread``:
    why the rules could not be read at all (no spec_directory to find the app
    contracts spec in) — said in the "no endpoint declaration" error, which
    otherwise reads as advice to name an op the rules may already name.
    ``canon_index``: the project's API canon (`canon_index_for`), so a
    `.request` on an operation the canon declares without a `requestBody` is
    refused as one on GET / HEAD is (`request_body_absence`).

    Unbindable references raise — a branch whose scenario cannot be found
    must fail generation, not soften into a weaker test. Given an ``errors``
    list, each unbindable reference is appended to it as a `BindingError`
    instead, and binding goes on: `contracts coverage` needs every row that
    CAN be judged, not the first one that cannot.
    """
    from .mock.generate import route_key, route_match_order

    ops = collect_endpoint_ops(spec)
    routes: dict[str, Route] = {}
    # Which op string already owns an endpoint, so the same endpoint cannot
    # end up behind two spellings. `countFor` matches recorded calls by op
    # string, and only the first matching route records — so a second route
    # over the same path would make every assert under the other spelling
    # count zero. A contract that is written but never checked is the failure
    # this whole ticket is about, so mixing spellings is refused outright.
    # Keyed by `route_key`, so two spellings of one path template
    # (`/items/{id}` and `/items/{item_id}`) are the one endpoint they are.
    endpoint_owner: dict[tuple, str] = {}

    def bind(op: str, where: str) -> Route:
        if op in routes:
            return routes[op]
        if op in ops.collisions:
            raise BranchTestGenerationError(
                f"{where}: api operation '{op}' is declared by "
                f"{' and '.join(ops.collisions[op])} — the bare name does not "
                "say which endpoint the contract means. Qualify it, e.g. "
                f"'api.{ops.collisions[op][0]}'"
            )
        canonical = ops.resolve(op)
        if canonical is None:
            raise BranchTestGenerationError(
                f"{where}: api operation '{op}' has no `endpoint` declaration in "
                "dataFlow.repositories/useCases — declare the method with its "
                "endpoint (e.g. \"endpoint\": \"POST /api/...\"), or, for a call the "
                "app's network layer makes, name its operationId in an "
                "apiOutcomeRules sideCalls and say \"not-called\""
                + (f"; apiOutcomeRules could not be read from here ({side_calls_unread}) "
                   "— run from the app's config directory, or declare the operation"
                   if side_calls_unread else "")
            )
        endpoint = ops.canonical[canonical]
        identity = route_key(endpoint["method"], endpoint["path"])
        if identity in endpoint_owner and endpoint_owner[identity] != op:
            raise BranchTestGenerationError(
                f"{where}: api operation '{op}' and "
                f"'{endpoint_owner[identity]}' both name {endpoint['method']} "
                f"{endpoint['path']} — refer to one endpoint by one name, or "
                "only the first spelling will match recorded calls"
            )
        mock = find_mock(mocks, endpoint["method"], endpoint["path"])
        if mock is None:
            raise BranchTestGenerationError(
                f"{where}: no mock file found for {endpoint['method']} "
                f"{endpoint['path']} (op '{op}') — searched "
                f"{_mocks_dir_label(mocks_dir)} and found "
                f"{len(mocks)} mock file(s)"
            )
        endpoint_owner[identity] = op
        route = Route(
            op=op, method=endpoint["method"], path=endpoint["path"],
            pattern=path_to_pattern(endpoint["path"]),
            scenarios=served_scenarios(mock), default_scenario=mock.active_scenario,
        )
        routes[op] = route
        return route

    for method_name, contract in methods_contracts.items():
        if not isinstance(contract, dict):
            continue
        for op, scenario, where, index in _iter_declared_api_refs(contract):
            try:
                if side_calls and op in side_calls and ops.resolve(op) is None \
                        and op not in ops.collisions:
                    problem = _side_call_ref_error(
                        op, where, contract, index, side_calls[op], ops)
                    if problem:
                        raise BranchTestGenerationError(problem)
                    continue        # served by its side route
                route = bind(op, where)
                if where.endswith(".request"):
                    problem = _request_on_bodyless(op, route, canon_index)
                    if problem:
                        raise BranchTestGenerationError(f"{where}: {problem}")
                if scenario is not None and scenario not in route.scenarios:
                    raise BranchTestGenerationError(
                        f"{where}: scenario '{scenario}' not found in "
                        f"{sorted(route.scenarios)} (mock for {route.method} {route.path})"
                    )
            except BranchTestGenerationError as e:
                if errors is None:
                    raise
                errors.append(BindingError(method_name, index, op, None, str(e)))

    # Every other declared endpoint that has a mock file joins with its
    # default scenario, so incidental calls during act don't 599. Keyed by
    # ENDPOINT, not by op string: an endpoint already bound under its bare
    # name would otherwise be added a second time under its canonical one.
    for op, endpoint in ops.canonical.items():
        identity = route_key(endpoint["method"], endpoint["path"])
        if identity in endpoint_owner:
            continue
        mock = find_mock(mocks, endpoint["method"], endpoint["path"])
        if mock is not None:
            endpoint_owner[identity] = op
            routes[op] = Route(
                op=op, method=endpoint["method"], path=endpoint["path"],
                pattern=path_to_pattern(endpoint["path"]),
                scenarios=served_scenarios(mock), default_scenario=mock.active_scenario,
            )
    # The order `mock serve` tries routes in (static paths first), so a call
    # both could match is recorded under the op whose mock answers it.
    return sorted(routes.values(), key=lambda route: route_match_order(route.path))


def route_overlaps(routes: list[Route]) -> list[tuple[Route, Route]]:
    """Pairs of routes one request could match, as (the one that wins, the other).

    Routes are tried in `route_match_order` — the order `mock serve` uses — and
    a call is recorded under the first that matches, so for
    `GET /items/export` beside `GET /items/{item_id}` an export is recorded as
    the export op, served by its mock, exactly as `mock serve` would. Not an
    error: printed, so the pair and the side that wins are never silent.

    Two paths overlap when the method is the same, the segment count is the
    same, and every pair of segments is the same literal or has a `{param}` on
    at least one side. (Two SPELLINGS of one template are refused earlier.)
    """
    from .mock.generate import route_match_order

    def segments(path: str) -> list[str]:
        return [seg for seg in path.strip("/").split("/")]

    def is_param(seg: str) -> bool:
        return seg.startswith("{") and seg.endswith("}")

    ordered = sorted(routes, key=lambda route: route_match_order(route.path))
    pairs = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if a.method != b.method:
                continue
            sa, sb = segments(a.path), segments(b.path)
            if len(sa) != len(sb):
                continue
            if all(x == y or is_param(x) or is_param(y) for x, y in zip(sa, sb)):
                pairs.append((a, b))
    return pairs


def describe_overlap(winner: Route, other: Route) -> str:
    return (f"route overlap: {winner.method} {winner.path} ('{winner.op}') and "
            f"{other.path} ('{other.op}') — a call both match is recorded as "
            f"'{winner.op}' (the order mock serve uses)")


RESPONSE_REF_PREFIX = "@response."


def _resolve_branch_response_refs(branch: dict, by_op: dict, where: str) -> None:
    """`resolve_response_refs` for one branch (in place). Raises on failure."""
    then = branch.get("then")
    if not isinstance(then, dict):
        return
    refs = [
        (k, v) for k, v in then.items()
        if isinstance(v, str) and v.startswith(RESPONSE_REF_PREFIX)
    ]
    if not refs:
        return
    scenarios = {
        k[len("api."):]: v
        for k, v in (branch.get("when") or {}).items()
        if k.startswith("api.") and isinstance(v, str)
    }
    if len(scenarios) != 1:
        raise BranchTestGenerationError(
            f"{where}: '@response.<path>' needs exactly one "
            f"`api.<op>` in `when` to read the response from, found "
            f"{len(scenarios)}"
        )
    op, scenario_name = next(iter(scenarios.items()))
    route = by_op.get(op)
    if route is None:
        raise BranchTestGenerationError(
            f"{where}: no route bound for api operation '{op}'"
        )
    scenario = route.scenarios.get(scenario_name)
    if not isinstance(scenario, dict):
        raise BranchTestGenerationError(
            f"{where}: scenario '{scenario_name}' of '{op}' is not an "
            "object, so it has no response body to read"
        )
    body = scenario.get("body")
    for key, ref in refs:
        path = ref[len(RESPONSE_REF_PREFIX):]
        then[key] = _read_response_path(body, path, where, key, scenario_name)


def _read_response_path(body, path: str, where: str, key: str, scenario: str):
    """The value at `path` in a scenario's response body.

    Lists are indexed by a dotted number: `detail.0.msg`. ONE spelling, not
    two — `detail[0].msg` was offered as an alternative by the lane that
    asked for this and is refused by name instead, because the rest of this
    vocabulary is dotted (`@data.<field>`, the `then` keys) and a second
    spelling is a second thing every reader of a contract has to know.
    A path that uses brackets is told which form to write.

    The shape this exists for is FastAPI's 422: the text a screen shows is
    always inside `detail[]`, so a contract could not say "the screen shows
    what the server sent" about the one response class where that claim is
    most worth making. The reporting lane fell back to a literal
    expectation, which still discriminates but binds the contract to the
    mock body — the thing `@response.` was introduced to avoid.
    """
    if not path:
        raise BranchTestGenerationError(
            f"{where}.then.{key}: '@response.' needs a field path "
            "(e.g. '@response.error.message')"
        )
    parts = path.split(".")
    node = body
    walked: list[str] = []
    for position, part in enumerate(parts):
        at = ".".join(walked) or "(root)"
        if "[" in part or "]" in part:
            # Named before the lookup fails, because the lookup would fail
            # with "no such key", which is true and unhelpful.
            raise BranchTestGenerationError(
                f"{where}.then.{key}: '{path}' indexes with brackets; write "
                f"the position as a dotted number instead — "
                f"'{path.replace('[', '.').replace(']', '')}'"
            )
        if isinstance(node, list):
            if not part.isdigit():
                # The message the reporting lane asked for. Falling through
                # to the object branch printed "the available keys are: (not
                # an object)", which reads as "there are no candidates" when
                # what it means is "you are standing on a list".
                suggestion = ".".join(walked + ["0"] + parts[position:])
                raise BranchTestGenerationError(
                    f"{where}.then.{key}: scenario '{scenario}' has a list of "
                    f"{len(node)} item(s) at {at} in its response body, not an "
                    f"object — index it by position: '{suggestion}'"
                )
            index = int(part)
            if index >= len(node):
                raise BranchTestGenerationError(
                    f"{where}.then.{key}: scenario '{scenario}' has "
                    f"{len(node)} item(s) at {at} in its response body, so "
                    f"index {index} in '{path}' is past the end"
                )
            node = node[index]
        elif isinstance(node, dict):
            if part not in node:
                raise BranchTestGenerationError(
                    f"{where}.then.{key}: scenario '{scenario}' has no "
                    f"'{path}' in its response body — at {at} the available "
                    f"keys are: {', '.join(sorted(node))}"
                )
            node = node[part]
        else:
            raise BranchTestGenerationError(
                f"{where}.then.{key}: scenario '{scenario}' has a "
                f"{type(node).__name__} at {at} in its response body, so "
                f"'{path}' cannot be read past there"
            )
        walked.append(part)
    if isinstance(node, (dict, list)):
        raise BranchTestGenerationError(
            f"{where}.then.{key}: '{path}' in scenario '{scenario}' is a "
            f"{type(node).__name__}, and a displayed value must be a scalar"
        )
    return node


def method_params(spec: dict, method_name: str) -> list[str]:
    view_model = (spec.get("dataFlow") or {}).get("viewModel") or {}
    for method in view_model.get("methods", []) or []:
        if isinstance(method, dict) and method.get("name") == method_name:
            params = method.get("params")
            if isinstance(params, list):
                return [p.get("name") for p in params
                        if isinstance(p, dict) and isinstance(p.get("name"), str)]
            return []
    return []


def _method_is_declared(spec: dict, method_name: str) -> bool:
    view_model = (spec.get("dataFlow") or {}).get("viewModel") or {}
    for method in view_model.get("methods", []) or []:
        if isinstance(method, dict) and method.get("name") == method_name:
            return True
        if isinstance(method, str) and method.split("(")[0].strip() == method_name:
            return True
    return False


def check_arg_bindings(spec: dict, methods_contracts: dict,
                       errors: list | None = None) -> None:
    """Every `arg.<name>` has to name a declared parameter.

    The act call is built from `dataFlow.viewModel.methods[].params`, so an
    `arg` that matches nothing there used to be dropped on the floor: the
    method was invoked with no arguments and the branch passed or failed for
    reasons unrelated to what it declared. A harness with a closed switch
    notices (it receives nil); a lenient one substitutes a default and stays
    green while testing a different case than the contract describes.

    eventHandlers are not an alternative declaration site. They are
    View-layer handlers by design and carry no signature, which is why
    adding params there changes nothing — a method whose arguments a
    contract wants to pin belongs in the ViewModel's public API.
    """
    for method_name, contract in methods_contracts.items():
        if not isinstance(contract, dict):
            continue
        params = set(method_params(spec, method_name))
        declared = _method_is_declared(spec, method_name)
        for i, branch in enumerate(contract.get("branches") or []):
            if not isinstance(branch, dict) or "note" in branch:
                continue
            for key in (branch.get("when") or {}):
                if not key.startswith("arg."):
                    continue
                name = key[len("arg."):]
                if name in params:
                    continue
                where = f"methods.{method_name}.branches[{i}].when.{key}"
                if not declared:
                    message = (
                        f"{where}: '{method_name}' is not declared in "
                        "dataFlow.viewModel.methods, so it has no parameter "
                        "list to bind this argument to — declare it there "
                        "with `params` (stateManagement.eventHandlers is "
                        "View-layer only and carries no signature)"
                    )
                else:
                    message = (
                        f"{where}: '{method_name}' declares no parameter "
                        f"'{name}' — its params are "
                        f"{sorted(params) if params else '(none)'}"
                    )
                if errors is None:
                    raise BranchTestGenerationError(message)
                errors.append(BindingError(method_name, i, None, None, message))


#: Every platform the generator emits for, in the order it reports them.
ALL_PLATFORMS = ("web", "android", "ios")


def effective_platforms(config_platforms, metadata_platforms) -> tuple[str, ...]:
    """The platforms a screen is tested on: the project's AND the screen's own.

    ``config_platforms`` is `jui.config.json`'s `platforms` (None when it
    declares none), ``metadata_platforms`` the screen's `metadata.platforms`
    (None when absent). One function for the generator and for `contracts
    coverage`: when the two read `metadata.platforms` differently, one of them
    reports a platform the other never tests.

    Both None means every platform — what the generator has always done.
    """
    def keep(allowed) -> tuple[str, ...]:
        return tuple(p for p in ALL_PLATFORMS if p in allowed)

    if config_platforms is None and metadata_platforms is None:
        return ALL_PLATFORMS
    if config_platforms is None:
        return keep(metadata_platforms)
    if metadata_platforms is None:
        return keep(config_platforms)
    return keep([p for p in config_platforms if p in metadata_platforms])


@dataclass(frozen=True)
class BindingError:
    """One thing that stops a row (or the whole screen) from being generated.

    ``kind`` tells `contracts coverage` what the failure means for the
    status it touches: ``binding`` (the row cannot be generated at all),
    ``no-scenario`` (an `alsoStatuses` status no scenario of the mock
    returns — the mock is what needs a scenario), ``response`` (an
    `@response.*` the `alsoStatuses` status's body cannot answer) and
    ``self`` (an `alsoStatuses` status that is the row's own).
    """
    method: str | None
    branch_index: int | None     # 0-based, into the method's branches
    op: str | None
    status: str | None
    message: str
    kind: str = "binding"


@dataclass
class Row:
    """One generated test: a contract branch as bound, or its `alsoStatuses`
    copy for one more status.

    A copy is NOT inserted into the method's branches. Inserting it renumbers
    every branch after it — every title and every note number in every
    generated file drifts — and sharing the original's number gives Kotlin
    and Swift two functions with one name. So a copy keeps the number of the
    row it came from and carries ``also``.
    """
    method: str
    number: int                  # 1-based position in the method's branches
    branch: dict                 # a bound copy: `@response.*` resolved
    also: tuple | None = None    # (status, scenario) for an alsoStatuses copy
    #: The ops a call may be recorded under during this test (sorted): the
    #: method's reach on this platform, plus the app's admitted side calls
    #: for the statuses this test serves, minus what this row says
    #: `not-called`.
    allowed_ops: list = field(default_factory=list)
    #: `[(name, value)]` for every harness condition the app declares, in
    #: declaration order — the row's `harness.<name>` or the default. Empty
    #: when the app declares none, and then no renderer emits a line of it.
    conditions: list = field(default_factory=list)
    #: P2e(b) (`--condition-controls`): set on a CONTROL copy of a row that
    #: names a harness condition away from its default — the original's
    #: `[(name, value)]` for those conditions, while `conditions` carries the
    #: defaults. The copy runs the same act and assertions without failing and
    #: reports `condition_without_effect` when they all still hold.
    control_of: list = field(default_factory=list)


@dataclass
class Bindings:
    routes: list
    rows: list
    errors: list
    #: (winner, other) route pairs one request could match — info, not an error.
    overlaps: list = field(default_factory=list)


@dataclass
class AppRules:
    """The app contracts spec whose `apiOutcomeRules` apply, as found.

    Found from the project's config (its `spec_directory`), never by walking
    up from a spec file: a face whose specs sit under a directory holding a
    second `jui.config.json` would otherwise pick the wrong app.
    """
    spec_directory: Path | None = None
    spec_file: Path | None = None
    rules: list = field(default_factory=list)
    #: App contracts specs that declare `apiOutcomeRules`. Two is a config
    #: error: which one's rules apply is not something to guess.
    declaring: list = field(default_factory=list)
    #: (file, message) — unreadable app specs and shape errors in the rules.
    problems: list = field(default_factory=list)
    #: `harnessConditions` (design v4.11, P2d), in declaration order; None =
    #: no app contracts spec declares them.
    conditions: list | None = None
    conditions_file: Path | None = None
    #: App contracts specs that declare `harnessConditions`. Two is a config
    #: error for the same reason as two sets of rules.
    conditions_declaring: list = field(default_factory=list)

    def note(self) -> str:
        if self.spec_directory is None:
            return ("apiOutcomeRules: none (no spec_directory in jui.config.json "
                    "to find the app contracts spec in)")
        if self.spec_file is None:
            return "apiOutcomeRules: none (no app contracts spec declares them)"
        return (f"apiOutcomeRules: {len(self.rules)} rule(s) from "
                f"{self.spec_file.name}")

    def conditions_note(self) -> str | None:
        """Said only when the app declares harnessConditions — an app that
        does not gets the run's output as before."""
        if not self.conditions:
            return None
        return (f"harnessConditions: {', '.join(c.name for c in self.conditions)} "
                f"from {self.conditions_file.name} — every branch test calls "
                "arrangeCondition for each")


def find_app_contract_spec(project_root: Path) -> AppRules:
    """Read the app contracts spec's `apiOutcomeRules` for this project."""
    from .contract_declarations import parse_declarations

    found = AppRules()
    spec_dir = load_project_config(project_root).get("spec_directory")
    if not isinstance(spec_dir, str) or not spec_dir:
        return found
    spec_path = (project_root / spec_dir).resolve()
    if not spec_path.is_dir():
        return found
    found.spec_directory = spec_path
    for path in _spec_files(spec_path):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            continue
        if APP_CONTRACTS_SPEC_TYPE not in text:
            continue
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            found.problems.append((path, f"not valid JSON ({e.msg}, line {e.lineno})"))
            continue
        if not isinstance(raw, dict) or raw.get("type") != APP_CONTRACTS_SPEC_TYPE:
            continue
        # Through the resolver like every other reader here: a rule's
        # `reason` may be a `{"md": ...}` reference (1.9.3), and read raw it
        # is a dict — "reason is required" for a reason that is written.
        raw, texts_errors = _read_spec_texts(raw, path)
        if texts_errors:
            found.problems.extend((path, message) for message in texts_errors)
            continue
        declares_rules = "apiOutcomeRules" in raw
        declares_conditions = "harnessConditions" in raw
        if not (declares_rules or declares_conditions):
            continue
        declarations = parse_declarations(raw)
        for error in declarations.errors:
            found.problems.append((path, f"{error.path}: {error.message}"))
        if declares_rules:
            found.declaring.append(path)
            found.spec_file = path
            found.rules = list(declarations.rules)
        if declares_conditions:
            found.conditions_declaring.append(path)
            found.conditions_file = path
            found.conditions = list(declarations.harness_conditions or [])
    if len(found.declaring) > 1:
        found.spec_file = None
        found.rules = []
    if len(found.conditions_declaring) > 1:
        found.conditions_file = None
        found.conditions = None
    return found


def _rules_unread(project_root: Path) -> str:
    """Why `find_app_contract_spec` found no spec_directory to read rules in,
    naming the config it read — by the walk `load_project_config` makes: the
    first of the two names that exists AND parses; one that does not parse is
    passed over, and said so here.

    Each cause in its own words. It used to say "no spec_directory in
    <config>" whenever a config existed: for a spec_directory that was
    declared and named a directory that is not there, and for a config that
    was not JSON, that sent the reader to add a key that was already there."""
    passed_over: list[str] = []
    for name in ("jui.config.json", "jsonui-test.config.json"):
        path = project_root / name
        if not path.exists():
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            passed_over.append(f"{path} is not readable JSON ({e.__class__.__name__})")
            continue
        spec_dir = config.get("spec_directory") if isinstance(config, dict) else None
        if not isinstance(spec_dir, str) or not spec_dir:
            why = f"no spec_directory in {path}"
        else:
            resolved = (project_root / spec_dir).resolve()
            why = (f"spec_directory {json.dumps(spec_dir)} in {path} names {resolved}, which "
                   + ("is not a directory" if resolved.exists() else "does not exist"))
        return "; ".join(passed_over + [why])
    return "; ".join(passed_over) if passed_over else f"no jui.config.json in {project_root}"


def _app_rules_for_generation(project_root: Path) -> AppRules:
    """`find_app_contract_spec`, with the cases that must stop generation raised.

    A rule that silently fails to load takes its admitted calls with it, and
    every test that relied on the admission turns red with nothing to say why.
    """
    found = find_app_contract_spec(project_root)
    if len(found.declaring) > 1:
        raise BranchTestGenerationError(
            "apiOutcomeRules are declared by more than one app contracts spec ("
            + ", ".join(str(p) for p in found.declaring)
            + ") — which rules apply is ambiguous; keep them in one")
    if len(found.conditions_declaring) > 1:
        raise BranchTestGenerationError(
            "harnessConditions are declared by more than one app contracts spec ("
            + ", ".join(str(p) for p in found.conditions_declaring)
            + ") — which conditions apply is ambiguous; keep them in one")
    if found.problems:
        raise BranchTestGenerationError(
            "the app contracts spec's apiOutcomeRules could not be read: "
            + "; ".join(f"{path.name}: {message}" for path, message in found.problems))
    return found


def _scenario_status(route: Route, name: str) -> str:
    """A scenario's status as the contract compares it: a string, 200 if unset."""
    scenario = route.scenarios.get(name)
    status = scenario.get("status", 200) if isinstance(scenario, dict) else 200
    return str(status)


def _scenario_for_status(route: Route, status: str) -> str | None:
    """The scenario an `alsoStatuses` status is served with, or None.

    Chosen by the status it RETURNS: `error_<status>` when that name returns
    it, else the first such name in sorted order. A scenario called
    `error_429` that returns 503 is not a 429 scenario.
    """
    candidates = sorted(name for name in route.scenarios
                        if _scenario_status(route, name) == status)
    if not candidates:
        return None
    preferred = f"error_{status}"
    return preferred if preferred in candidates else candidates[0]


def _reached_ops(branch: dict) -> set[str]:
    """The ops a branch asserts were called: its unspoken `when` ops, and
    `then` `api.<op>: "called"` / `api.<op>.request`."""
    when = branch.get("when") or {}
    then = branch.get("then") or {}
    reached = set(_unspoken_when_ops(when, then))
    for key, value in then.items():
        if not key.startswith("api."):
            continue
        if key.endswith(".request"):
            reached.add(key[len("api."):-len(".request")])
        elif value == "called":
            reached.add(key[len("api."):])
    return reached


def _not_called_ops(branch: dict) -> set[str]:
    """The ops a branch asserts were NOT called (the renderers' count == 0)."""
    then = branch.get("then") or {}
    return {
        key[len("api."):] for key, value in then.items()
        if key.startswith("api.") and not key.endswith(".request")
        and value != "called"
    }


def _served_statuses(branch: dict, by_op: dict) -> set[str]:
    """The statuses the branch's `when` names a scenario for (route defaults
    are not counted — they are not what the branch arranged)."""
    served = set()
    for key, value in (branch.get("when") or {}).items():
        if key.startswith("api.") and isinstance(value, str):
            route = by_op.get(key[len("api."):])
            if route is not None and value in route.scenarios:
                served.add(_scenario_status(route, value))
    return served


def side_call_ops(rule, mocks: list[MockFile], routes: list[Route]) -> set[str]:
    """The route ops a rule's `sideCalls` operationIds resolve to on this screen.

    operationId -> the one GENERATED mock carrying it -> its method and path
    -> the route with that exact method and path. Anything that does not
    resolve admits nothing and raises nothing: a call to a route this screen
    does not declare is recorded as unmatched and never reaches the bound,
    and an id that resolves nowhere is `contracts coverage`'s to report.
    """
    ops: set[str] = set()
    for operation_id in rule.side_calls:
        files = [m for m in mocks if m.operation_id == operation_id]
        if len(files) != 1:
            continue
        mock = files[0]
        for route in routes:
            if route.method == mock.method and route.path == mock.path:
                ops.add(route.op)
    return ops


def side_call_mocks(rules, mocks: list[MockFile]) -> dict:
    """operationId -> its one GENERATED mock, for every rule's `sideCalls`
    that resolves (the resolution `side_call_ops` and `side_routes` use)."""
    out: dict = {}
    for rule in rules:
        for operation_id in rule.side_calls:
            files = [m for m in mocks if m.operation_id == operation_id]
            if len(files) == 1:
                out[operation_id] = files[0]
    return out


def side_routes(rules, mocks: list[MockFile], routes: list[Route],
                errors: list | None = None) -> list[Route]:
    """The app's side calls this screen does not declare, as routes of their own.

    A rule's `sideCalls` name operations the app's network layer makes
    around ANY call — ApiClient's logout after a 401, say. Resolved the way
    `side_call_ops` resolves them (operationId -> the one GENERATED mock
    carrying it -> its method and path), an operation with no route on this
    screen is served anyway, with its mock's default scenario, under its
    operationId. Without this the call reaches the runtime as unmatched (a
    599 no server returns), and admitting it would need every screen to
    declare the app's logout (design v4.15, P2e(d)). Admission is unchanged:
    `collect_bindings` still admits the op only in the tests whose served
    statuses the rule names, so a call outside them is the ⊆ bound's red.

    Anything that does not resolve adds nothing and raises nothing — the same
    as `side_call_ops`, and `contracts coverage` reports it. An operationId
    that is already the name of a different endpoint on this screen is a
    binding error: two endpoints under one op would make every count on it
    describe both.
    """
    from .mock.generate import route_key

    declared = {route_key(r.method, r.path) for r in routes}
    names = {r.op: r for r in routes}
    added: dict[str, Route] = {}
    for rule in rules:
        for operation_id in rule.side_calls:
            files = [m for m in mocks if m.operation_id == operation_id]
            if len(files) != 1:
                continue
            mock = files[0]
            identity = route_key(mock.method, mock.path)
            if identity in declared:
                continue            # the screen declares it: its own route serves it
            if operation_id in added:
                continue
            if operation_id in names:
                if errors is not None:
                    errors.append(BindingError(
                        None, None, operation_id, None,
                        f"apiOutcomeRules sideCalls '{operation_id}' ({mock.method} "
                        f"{mock.path}) is also this screen's name for "
                        f"{names[operation_id].method} {names[operation_id].path} — "
                        "rename the screen's repository method so one op names "
                        "one endpoint"))
                continue
            added[operation_id] = Route(
                op=operation_id, method=mock.method, path=mock.path,
                pattern=path_to_pattern(mock.path), scenarios=served_scenarios(mock),
                default_scenario=mock.active_scenario, side=True)
    return list(added.values())


def collect_bindings(
    spec: dict, methods_contracts: dict, mocks: list[MockFile],
    mocks_dir: Path | None, platform: str, rules=(), declarations=None,
    rules_unread: str | None = None, canon_index: dict | None = None,
) -> Bindings:
    """Everything one platform's generated tests need, and everything that
    stops them — collected, not raised.

    Order: routes -> `alsoStatuses` expansion -> argument bindings ->
    `@response.*` -> a trial of arranging and rendering each row. The
    generator raises if anything was collected; `contracts coverage` judges
    every row that bound and reports the ones that did not.
    """
    from .contract_declarations import parse_declarations

    if declarations is None:
        declarations = parse_declarations(spec)
    errors: list[BindingError] = []
    routes = resolve_routes(spec, methods_contracts, mocks, mocks_dir, errors=errors,
                            side_calls=side_call_mocks(rules, mocks),
                            side_calls_unread=rules_unread,
                            canon_index=canon_index)
    extra = side_routes(rules, mocks, routes, errors)
    if extra:
        from .mock.generate import route_match_order
        routes = sorted(routes + extra, key=lambda route: route_match_order(route.path))
    by_op = {route.op: route for route in routes}
    also_by_branch: dict[tuple, list] = {}
    for also in declarations.also_statuses:
        also_by_branch.setdefault((also.method, also.branch), []).append(also)

    rows: list[Row] = []
    for method_name, contract in methods_contracts.items():
        if not isinstance(contract, dict):
            continue
        for i, branch in enumerate(contract.get("branches") or []):
            if not isinstance(branch, dict) or "note" in branch:
                continue
            if not _branch_active(branch, platform):
                continue
            rows.append(Row(method_name, i + 1, copy.deepcopy(branch)))
            for also in also_by_branch.get((method_name, i), []):
                route = by_op.get(also.op)
                if route is None:
                    continue    # the op's own binding error is already collected
                where = f"methods.{method_name}.branches[{i}].alsoStatuses.api.{also.op}"
                own_name = (branch.get("when") or {}).get(f"api.{also.op}")
                own = _scenario_status(route, own_name)
                for status in also.statuses:
                    if status == own:
                        errors.append(BindingError(
                            method_name, i, also.op, status,
                            f"{where}: {status} is the status this row already "
                            f"serves ('{own_name}') — alsoStatuses lists the "
                            "OTHER statuses its then holds for", kind="self"))
                        continue
                    scenario = _scenario_for_status(route, status)
                    if scenario is None:
                        errors.append(BindingError(
                            method_name, i, also.op, status,
                            f"{where}: no scenario of {route.method} {route.path} "
                            f"returns {status} (its scenarios return "
                            + ", ".join(sorted({_scenario_status(route, n) for n in route.scenarios}))
                            + ") — add a scenario to the mock", kind="no-scenario"))
                        continue
                    duplicate = copy.deepcopy(branch)
                    duplicate["when"] = dict(duplicate.get("when") or {})
                    duplicate["when"][f"api.{also.op}"] = scenario
                    rows.append(Row(method_name, i + 1, duplicate, (status, scenario)))

    check_arg_bindings(spec, methods_contracts, errors=errors)

    conditions = (spec.get("branchContracts") or {}).get("conditions") or {}
    # A branch that already failed to bind (its route, scenario or argument)
    # is not tried again: a second message about the same branch is noise.
    failed = {(e.method, e.branch_index) for e in errors if e.kind == "binding"}
    bound: list[Row] = []
    for row in rows:
        if (row.method, row.number - 1) in failed:
            continue
        suffix = f" [+{row.also[0]} via {row.also[1]}]" if row.also else ""
        where = f"methods.{row.method}.branches[{row.number - 1}]{suffix}"
        contract = methods_contracts[row.method]
        try:
            _resolve_branch_response_refs(row.branch, by_op, where)
            state, seed = _arrange_state(contract, row.branch, conditions)
            if platform == "android":
                _kt(state), _kt(seed)
            elif platform == "ios":
                _swift(state), _swift(seed)
        except BranchTestGenerationError as e:
            errors.append(BindingError(
                row.method, row.number - 1,
                None if row.also is None else _also_op(row, contract),
                None if row.also is None else row.also[0],
                str(e), kind="response" if row.also else "binding"))
            continue
        bound.append(row)

    reach: dict[str, set] = {}
    for row in bound:
        reach.setdefault(row.method, set()).update(_reached_ops(row.branch))
    admitted = [(rule, side_call_ops(rule, mocks, routes)) for rule in rules]
    for row in bound:
        served = _served_statuses(row.branch, by_op)
        allowed = set(reach.get(row.method, set()))
        for rule, ops in admitted:
            if served & set(rule.statuses):
                allowed |= ops
        allowed -= _not_called_ops(row.branch)
        row.allowed_ops = sorted(allowed)
    return Bindings(routes=routes, rows=bound, errors=errors,
                    overlaps=route_overlaps(routes))


def _also_op(row: Row, contract: dict) -> str | None:
    """The op an `alsoStatuses` copy substituted a scenario for."""
    original = (contract.get("branches") or [])[row.number - 1]
    for key, value in (row.branch.get("when") or {}).items():
        if key.startswith("api.") and (original.get("when") or {}).get(key) != value:
            return key[len("api."):]
    return None


def _raise_binding_errors(errors: list) -> None:
    if not errors:
        return
    if len(errors) == 1:
        raise BranchTestGenerationError(errors[0].message)
    raise BranchTestGenerationError(
        f"{len(errors)} binding error(s):\n" + "\n".join(f"  - {e.message}" for e in errors))


def _unspoken_when_ops(when: dict, then: dict) -> list[str]:
    """The ops a branch ARRANGES in `when` and says nothing about in `then`.

    Declaring `when: {api.<op>: "<scenario>"}` supplies a scenario; until
    this, nothing asserted the route was ever reached. A branch could pass
    with the API never called, as long as some local failure path happened
    to satisfy the `then` data assertions — measured in the wild: an error
    branch was certifying its 409 handling against a local validation error
    (see docs/bugs/test-branch-api-scenario-branch-passes-without-the-api-
    ever-called.md). `api: "none"` could already assert zero calls; the
    positive direction had no vocabulary at all.

    `then` wins wherever it speaks. An explicit `api.<op>: "called"` already
    emits this assertion, `api.<op>: <anything else>` asserts the opposite on
    purpose, `api.<op>.request` implies reach, and the bare `api` key asserts
    no declared call happened at all. An inferred assertion must never
    contradict a written one, so all four suppress it. (No branch in the
    measured corpus declares the contradiction today — 0 of 290 — but the
    vocabulary permits it, and permitting is what decides this, not counting.)
    """
    ops = [k[len("api."):] for k in when if k.startswith("api.")]
    if not ops or "api" in then:
        return []
    spoken = {
        k[len("api."):-len(".request")] if k.endswith(".request") else k[len("api."):]
        for k in then if k.startswith("api.")
    }
    return [op for op in dict.fromkeys(ops) if op not in spoken]


#: Prefix marking ViewModel-internal state declared in
#: `branchContracts.seedableState`. Kept in its own namespace rather than
#: mixed into the data keys because the two are written differently: data
#: keys are applied leniently (a data-only field assigned onto the VM
#: invents a property that then shadows the store), while a declared
#: internal name is asserted to land. The value may be an object or a
#: list; the read-back is then a partial match — the seed's keys only,
#: nested, lists element-wise — on web, android and ios alike.
SEED_PREFIX = "state."


def _arrange_state(
    contract: dict, branch: dict, conditions: dict
) -> tuple[dict, dict]:
    """baseline -> branch baseline -> cond witnesses -> when (later wins).

    Returns (data state, seeded internal state). Both come from the same
    three sources in the same order; only the write path differs.
    """
    state: dict = {}
    seed: dict = {}

    def absorb(source: dict) -> None:
        for key, value in source.items():
            if key.startswith(SEED_PREFIX):
                seed[key[len(SEED_PREFIX):]] = value
            else:
                state[key] = value

    baseline = contract.get("baseline")
    if isinstance(baseline, dict):
        absorb(baseline)
    # The branch's own pre-state, over the method's, KEY BY KEY — the whole
    # value of every key it names, never a merge into one.
    #
    # A deep merge would rebuild the defect this exists to remove. The
    # method's baseline could hold a list and the branch could reach inside
    # it, so a branch would again be able to move part of a state and leave
    # the rest agreeing with the old one — which is how a list with a row in
    # it ended up beside an "the list is empty" flag, arranged and asserted
    # against a state the implementation cannot produce. Owning the key
    # outright is what makes the resulting state readable in one place.
    branch_baseline = branch.get("baseline")
    if isinstance(branch_baseline, dict):
        absorb(branch_baseline)
    when = branch.get("when") or {}
    cond_ref = when.get("cond")
    if isinstance(cond_ref, str) and cond_ref:
        negated = cond_ref.startswith("!")
        name = cond_ref[1:] if negated else cond_ref
        cond = conditions.get(name) or {}
        witness = cond.get("witness_false" if negated else "witness_true")
        if not isinstance(witness, dict):
            raise BranchTestGenerationError(
                f"condition '{name}' has no "
                f"{'witness_false' if negated else 'witness_true'} — test "
                "generation needs a witness to arrange the state"
            )
        absorb(witness)
    for key, value in when.items():
        if key.startswith("data."):
            state[key[len("data."):]] = value
        elif key.startswith(SEED_PREFIX):
            seed[key[len(SEED_PREFIX):]] = value
    return state, seed


def _branch_title(index: int, branch: dict) -> str:
    when = branch.get("when") or {}
    parts = []
    for key, value in when.items():
        parts.append(f"{key}={json.dumps(value, ensure_ascii=False)}")
    return f"branch {index}: " + (" & ".join(parts) if parts else "(empty when)")


def _rows_in_order(contract: dict, method_name: str, rows: list, platform: str,
                   report: "GenerationReport"):
    """Yield ("row", row) and ("skipped", number, platforms) in branch order.

    Also counts the report: declared branches (originals only), note
    branches, platform-skipped branches and `alsoStatuses` copies.
    """
    branches = contract.get("branches") or []
    report.note_branches += sum(
        1 for b in branches if isinstance(b, dict) and "note" in b)
    by_number: dict[int, list] = {}
    for row in rows:
        if row.method == method_name:
            by_number.setdefault(row.number, []).append(row)
    for i, branch in enumerate(branches):
        if not isinstance(branch, dict) or "note" in branch:
            continue
        if not _branch_active(branch, platform):
            report.platform_skipped += 1
            yield ("skipped", i + 1, branch.get("platforms"))
            continue
        report.declared_branches += 1
        for row in by_number.get(i + 1, []):
            if row.control_of:
                report.condition_controls += 1
            elif row.also is not None:
                report.also_statuses_rows += 1
            yield ("row", row)


def _row_title(contract: dict, row: "Row") -> str:
    original = (contract.get("branches") or [])[row.number - 1]
    title = _branch_title(row.number, original)
    if row.also is not None:
        title += f" [+{row.also[0]} via {row.also[1]}]"
    if row.control_of:
        title += f" [control: {_control_label(row)}]"
    return title


def _control_label(row: "Row") -> str:
    """`session=absent instead of present` — the defaults a control runs with."""
    defaults = dict(row.conditions)
    return ", ".join(f"{name}={defaults[name]} instead of {value}"
                     for name, value in row.control_of)


def with_condition_controls(rows: list, conditions) -> list:
    """P2e(b): each row naming a condition away from its default, followed by a
    CONTROL copy arranged with every default. Rows naming none are unchanged."""
    defaults = {c.name: c.default for c in (conditions or [])}
    out: list = []
    for row in rows:
        out.append(row)
        changed = [(name, value) for name, value in row.conditions
                   if name in defaults and value != defaults[name]]
        if not changed:
            continue
        control = copy.copy(row)
        control.conditions = [(name, defaults.get(name, value)) for name, value in row.conditions]
        control.control_of = changed
        out.append(control)
    return out


def _pascal(screen: str) -> str:
    return "".join(p.capitalize() for p in screen.split("_"))


def _kt_str(s: str) -> str:
    """Kotlin string literal ($ must not interpolate)."""
    out = json.dumps(s, ensure_ascii=False)
    return out.replace("$", "${'$'}")


def _kt(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return _kt_str(value)
    if isinstance(value, dict):
        entries = ", ".join(f"{_kt_str(str(k))} to {_kt(v)}" for k, v in value.items())
        return f"mapOf<String, Any?>({entries})"
    if isinstance(value, list):
        entries = ", ".join(_kt(v) for v in value)
        return f"listOf<Any?>({entries})"
    raise BranchTestGenerationError(f"cannot render value {value!r} as Kotlin")


def kotlin_test_name(row: "Row") -> str:
    """The Kotlin test function name of a row (without the backticks)."""
    name = f"{row.method} branch {row.number}"
    if row.also is not None:
        name += f" also {row.also[0]}"
    if row.control_of:
        name += " control"
    return name


def _relative_kotlin_paths(package: str) -> str:
    return package.replace(".", "/")


def _swift_str(s: str) -> str:
    """Swift string literal (JSON escapes are Swift-compatible except the
    \\uXXXX form, which Swift writes as \\u{XXXX})."""
    out = json.dumps(s, ensure_ascii=False)
    return re.sub(r"\\u([0-9a-fA-F]{4})", r"\\u{\1}", out)


def _swift(value) -> str:
    if value is None:
        return "NSNull()"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return _swift_str(value)
    if isinstance(value, dict):
        if not value:
            return "[:]"
        entries = ", ".join(f"{_swift_str(str(k))}: {_swift(v)}" for k, v in value.items())
        return f"[{entries}]"
    if isinstance(value, list):
        entries = ", ".join(_swift(v) for v in value)
        return f"[{entries}]"
    raise BranchTestGenerationError(f"cannot render value {value!r} as Swift")


def swift_test_name(row: "Row") -> str:
    """The Swift test function name of a row (without the "()")."""
    name = f"test_{row.method}_branch_{row.number}"
    if row.also is not None:
        name += f"_also_{row.also[0]}"
    if row.control_of:
        name += "_control"
    return name


@dataclass
class BoundScreen:
    """One screen's spec bound for one platform: what generation and
    `jsonui-test verify` both start from (`bind_screen`)."""
    screen: str
    spec_file: Path
    spec: dict                       # parent and subSpecs merged
    declarations: object             # contract_declarations.Declarations
    applicable: bool                 # False: platform is not in effective_platforms
    app_rules: "AppRules | None" = None
    routes: list = field(default_factory=list)     # list[Route] (side routes included)
    rows: list = field(default_factory=list)       # list[Row], conditions arranged, control copies added
    overlaps: list = field(default_factory=list)   # list[str]


def bind_screen(
    screen: str, project_root: Path, spec_path: str | None = None,
    mocks_dir: str = "tests/mocks", platform: str = "web",
    package: str | None = None, module: str | None = None,
    config_platforms: list | None = None, app_rules: "AppRules | None" = None,
    condition_controls: bool = False,
) -> BoundScreen:
    """Raises BranchTestGenerationError exactly where generate_branch_tests did."""
    from .contract_declarations import (
        arranged_conditions, check_condition_uses, parse_declarations)

    spec_file = resolve_spec_path(screen, project_root, spec_path)
    if not spec_file.exists():
        raise BranchTestGenerationError(f"spec not found: {spec_file}")
    parent = _parent_of_sub_spec(spec_file, project_root)
    if parent is not None:
        # Naming a sub-spec used to fail on whatever its half of the screen
        # could not see — an endpoint declared in a sibling, most often —
        # which sends the reader to add a declaration that already exists.
        raise BranchTestGenerationError(
            f"'{screen}' is a sub-spec of '{_screen_of(parent)}', not a "
            f"screen of its own — the parent and its subSpecs are one "
            f"screen. Generate '{_screen_of(parent)}' instead."
        )
    spec = _load_spec(spec_file)

    bc = spec.get("branchContracts")
    if not isinstance(bc, dict) or not bc.get("methods"):
        raise BranchTestGenerationError(
            f"{spec_file.name} declares no branchContracts.methods — nothing to generate"
        )

    if platform not in ALL_PLATFORMS:
        raise BranchTestGenerationError(
            f"unknown platform '{platform}' — supported: web, android, ios"
        )
    if platform == "android" and not package:
        raise BranchTestGenerationError(
            "--package is required for --platform android (Kotlin package "
            "of the generated test sources)"
        )
    if platform == "ios" and not module:
        raise BranchTestGenerationError(
            "--module is required for --platform ios (the app module name "
            "for @testable import)"
        )

    # The declarations first: a malformed `alsoStatuses` or `metadata.platforms`
    # would otherwise be half-read by the steps below.
    declarations = parse_declarations(spec)
    if declarations.errors:
        raise BranchTestGenerationError(
            f"{spec_file.name}: " + "; ".join(
                f"{e.path}: {e.message}" for e in declarations.errors)
            + " (jsonui-doc validate spec reports the same)")

    # Decided BEFORE binding: a platform the screen does not exist on must not
    # fail generation over a binding error it would never have used.
    if platform not in effective_platforms(config_platforms, declarations.platforms):
        return BoundScreen(screen, spec_file, spec, declarations, applicable=False)

    if app_rules is None:
        app_rules = _app_rules_for_generation(project_root)
    # A row naming a harness condition the app does not declare (or with a
    # value outside it) is a declaration error, not a test with a guessed
    # arrangement — red-check xxviii.
    condition_errors = check_condition_uses(
        declarations.condition_uses, app_rules.conditions,
        app_rules.conditions_file.name if app_rules.conditions_file else None)
    if condition_errors:
        raise BranchTestGenerationError(
            f"{spec_file.name}: " + "; ".join(
                f"{e.path}: {e.message}" for e in condition_errors))
    mocks_path = (project_root / mocks_dir).resolve()
    mocks = index_mock_files(mocks_path)
    bindings = collect_bindings(
        spec, bc["methods"], mocks, mocks_path, platform,
        rules=app_rules.rules, declarations=declarations,
        rules_unread=None if app_rules.spec_directory else _rules_unread(project_root),
        canon_index=canon_index_for(spec_file, extra_roots=(project_root,)))
    _raise_binding_errors(bindings.errors)
    routes, rows = bindings.routes, bindings.rows
    for row in rows:
        row.conditions = arranged_conditions(app_rules.conditions, row.branch.get("when"))
    if condition_controls:
        rows = with_condition_controls(rows, app_rules.conditions)
    overlaps = [describe_overlap(a, b) for a, b in bindings.overlaps]
    return BoundScreen(screen, spec_file, spec, declarations, applicable=True,
                       app_rules=app_rules, routes=routes, rows=rows, overlaps=overlaps)
