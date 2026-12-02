"""`jsonui-test verify status` (06 §17): the records against the current tree.

Runs nothing. One item is one test per platform ((method, branch, also)) or
one unit case; its state follows the viewer's rules: broken, ineffective,
unmeasured, verified.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..contracts_coverage import EXIT_CANNOT_START, EXIT_UNMEASURED, compose_exit
from . import config as vconfig
from . import proc, record
from .expected import ExpectedTest, expected_tests, expected_units
from .inputs import Sha256Cache
from .run import ORDER, _CannotStart, _nothing_reason, _plan

EXIT_OF = {"pass": 0, "not_verified": 1, "cannot_start": 2, "unmeasured": 3}
VERDICT_OF = {v: k for k, v in EXIT_OF.items()}
COMMAND = "verify status"


@dataclass
class RecordState:
    present: bool = False
    invalid: str | None = None
    at: str | None = None
    hash: str | None = None
    fresh: bool = False
    complete: bool | None = None
    changed: list = field(default_factory=list)
    exists: bool = False          # a file was there (readable or not)


@dataclass
class PairStatus:
    screen: str
    exit: int
    verdict: str
    run: RecordState = field(default_factory=RecordState)
    mutation: RecordState = field(default_factory=RecordState)
    rows: dict = field(default_factory=dict)
    unit: dict = field(default_factory=dict)
    unspecified: int | None = None
    unspecified_items: list = field(default_factory=list)
    items: list = field(default_factory=list)
    reason: str | None = None     # cannot_start / not_applicable


@dataclass
class PlatformStatus:
    platform: str
    exit: int
    verdict: str
    screens: list = field(default_factory=list)
    note: str | None = None


@dataclass
class VerifyStatus:
    exit: int
    error: str | None
    platforms: list = field(default_factory=list)
    store: str | None = None
    store_key: str | None = None
    orphans: list = field(default_factory=list)


def _err(line: str) -> None:
    print(line, file=sys.stderr)


# --- excluded (06 §17.2) ---


def excluded_count(spec: dict, declarations, platform: str, project_platforms: list[str]) -> tuple[int, int]:
    """(excluded, byUnit) of one screen on one platform, counted as the viewer counts them,
    except that an unreachedOps entry counts once per operation."""
    from ..branch_tests import effective_platforms
    excluded = 0
    by_unit = 0
    effective = set(effective_platforms(project_platforms, getattr(declarations, "platforms", None)))
    methods = ((spec or {}).get("branchContracts") or {}).get("methods") or {}
    for contract in methods.values():
        if not isinstance(contract, dict):
            continue
        for branch in contract.get("branches") or []:
            if not isinstance(branch, dict):
                continue
            if "note" in branch:
                excluded += 1
                continue
            rows_platforms = branch.get("platforms")
            if isinstance(rows_platforms, list) and rows_platforms and not (set(rows_platforms) & effective):
                excluded += 1
    for x in getattr(declarations, "exclusions", []) or []:
        if x.platforms is not None and platform not in x.platforms:
            continue
        if x.by in ("unreachable", "unexpressible"):
            excluded += 1
        elif x.by == "unit":
            by_unit += 1
    for u in getattr(declarations, "unreached_ops", []) or []:
        if u.platforms is None or platform in u.platforms:
            excluded += 1
    # Unit cases only for platforms outside this screen's ones, as the viewer counts them.
    for contract in (spec or {}).get("unitContracts") or []:
        if not isinstance(contract, dict):
            continue
        for case in contract.get("cases") or []:
            case_platforms = case.get("platforms") if isinstance(case, dict) else None
            if isinstance(case_platforms, list) and case_platforms and not (set(case_platforms) & effective):
                excluded += 1
    return excluded, by_unit


# --- the generated file's names (01 §3.4) ---

_WEB_DESCRIBE = re.compile(r'describe\((".*"), \(\) => \{')
_WEB_IT = re.compile(r'[ ]{2}it\((".*"), async \(\) => \{')
_ANDROID = re.compile(r"[ ]{2}@Test fun `(([A-Za-z_][A-Za-z0-9_]*) branch ([1-9][0-9]*)(?: also ([1-5][0-9]{2}))?"
                      r"( control)?)`\(\) \{")
_IOS = re.compile(r"[ ]{2}@MainActor func (test_([A-Za-z_][A-Za-z0-9_]*?)_branch_([1-9][0-9]*)"
                  r"(?:_also_([1-5][0-9]{2}))?(_control)?)\(\) \{")
_PACKAGE_LINE = re.compile(r"package ([\w.]+)")


def generated_names(path: Path, platform: str, screen: str) -> set[tuple[str, str]] | None:
    """(container, name) of every test line in a screen's generated file (01 §3.4); empty without one,
    None when the file is there but cannot be read (06 §17.1 step 4).
    web: (describe, it title); Android: (<file package>.<Pascal>BranchesTest, function name);
    iOS: (<Pascal>BranchesTest, function name)."""
    from ..branch_tests import _pascal
    if not Path(path).exists():
        return set()
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    out: set[tuple[str, str]] = set()
    describe = None
    package = ""
    for raw_line in text.split("\n"):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        if platform == "web":
            m = _WEB_DESCRIBE.fullmatch(line)
            if m:
                try:
                    describe = json.loads(m.group(1))
                except ValueError:
                    describe = None
                continue
            m = _WEB_IT.fullmatch(line)
            if m and isinstance(describe, str):
                try:
                    out.add((describe, json.loads(m.group(1))))
                except ValueError:
                    pass
        elif platform == "android":
            m = _PACKAGE_LINE.fullmatch(line)
            if m and not package:
                package = m.group(1)
                continue
            m = _ANDROID.fullmatch(line)
            if m:
                out.add(("", m.group(1)))
        else:
            m = _IOS.fullmatch(line)
            if m:
                out.add((f"{_pascal(screen)}BranchesTest", m.group(1)))
    if platform == "android":
        return {(f"{package}.{_pascal(screen)}BranchesTest", name) for _c, name in out}
    return out


# --- reading ---


def _abs(repo_root: str, path: str) -> str | None:
    """repo_root joined with a record path; leading ".." drop segments of the root."""
    root = repo_root.rstrip("/")
    rest = path
    while rest.startswith("../"):
        if root in ("", "/"):
            return None
        root = os.path.dirname(root)
        rest = rest[3:]
    return os.path.join(root, rest)


def _freshness(doc: dict, repo_root: str, hashes: Sha256Cache) -> list[str]:
    changed = []
    for f in doc["inputs"]["files"]:
        p = _abs(repo_root, f["path"])
        if p is None or not os.path.isfile(p) or hashes.get(p) != f["sha256"]:
            changed.append(f["path"])
    return changed


def _read(path: Path, repo_root: str, hashes: Sha256Cache) -> tuple[dict | None, RecordState]:
    state = RecordState()
    if not path.exists():
        return None, state
    state.exists = True
    doc, reason = record.read_record(path)
    if reason is not None:
        state.invalid = reason
        return None, state
    state.present = True
    state.at = doc["run"]["at"]
    state.hash = doc["inputs"]["hash"]
    state.changed = _freshness(doc, repo_root, hashes)
    state.fresh = not state.changed
    if doc["kind"] == "mutation":
        state.complete = doc.get("complete")
    return doc, state


def _latest(doc, state: RecordState, entries: list[dict], key_of, key, unit: bool):
    """(value, why) of the latest check."""
    if not state.present:
        if state.invalid:
            return None, f"run record is unreadable ({state.invalid})"
        return None, "no run record"
    if not state.fresh:
        return None, "run record is stale"
    for e in entries:
        if key_of(e) == key:
            if e["status"] == "passed":
                return True, None
            if e["status"] == "failed":
                return False, "failed"
            if e["status"] == "missing":
                return False, "no result"
            return None, "skipped"
    if not unit and key in {(x["method"], x["branch"], x["also"]) for x in doc["expected"]}:
        return False, "no result"
    return None, "not in the run record"


def _detected(state: RecordState, entries: list[dict], key_of, key):
    if not state.present:
        if state.invalid:
            return None, f"mutation record is unreadable ({state.invalid})"
        return None, "no mutation record"
    if not state.fresh:
        return None, "mutation record is stale"
    for e in entries:
        if key_of(e) == key:
            if e["detected"] == "yes":
                return True, None
            if e["detected"] == "no":
                return False, None
            if e["detected"] == "not_applicable":
                return None, "no applicable mutation"
            return None, "mutation not run"
    return None, "mutation not run"


def _state(test, test_why, latest, latest_why, detected, detected_why) -> tuple[str, str | None]:
    if test is None:
        return "unmeasured", test_why
    if not test:
        return "broken", test_why
    if latest is False:
        return "broken", latest_why
    if latest is True and detected is False:
        return "ineffective", None
    if latest is None:
        return "unmeasured", latest_why
    if detected is None:
        return "unmeasured", detected_why
    return "verified", None


def _pair(app_dir: Path, plan, cfg, store, hashes, screen: str, platform: str, app_rules) -> PairStatus:
    from ..branch_tests import (
        BranchTestGenerationError,
        SpecTextsError,
        _load_spec,
        _test_file_path,
        resolve_spec_path,
    )
    from ..contract_declarations import parse_declarations
    from .expected import bind_screen

    package = cfg.raw.get("package") if platform == "android" else None
    module = cfg.raw.get("module") if platform == "ios" else None
    expected: list[ExpectedTest] = []
    spec = None
    declarations = None
    if screen in plan.declaring:
        try:
            bound = bind_screen(screen, app_dir, None, vconfig.mocks_dir(app_dir), platform, package=package,
                                module=module, config_platforms=plan.project_platforms, app_rules=app_rules,
                                condition_controls=cfg.condition_controls)
        except (BranchTestGenerationError, SpecTextsError) as e:
            raise _CannotStart(str(e)) from None
        spec, declarations = bound.spec, bound.declarations
        expected = [e for e in expected_tests(bound, platform, package) if not e.control]
    elif screen != "_app":
        try:
            spec = _load_spec(resolve_spec_path(screen, app_dir, None))
        except (BranchTestGenerationError, SpecTextsError, OSError, ValueError) as e:
            raise _CannotStart(str(e)) from None
        declarations = parse_declarations(spec)
    units = expected_units(plan.report, screen, platform, plan.project_platforms)
    if not expected and not units:
        return PairStatus(screen, 0, "not_applicable", reason=f"no test on {platform}")

    r_doc, r_state = _read(store.dir / record.record_name(screen, platform, "run"), store.repo_root, hashes)
    m_doc, m_state = _read(store.dir / record.record_name(screen, platform, "mutation"), store.repo_root, hashes)
    names = generated_names(_test_file_path(screen, app_dir, cfg.generated_dir, platform, package), platform,
                            screen) if expected else set()

    pair = PairStatus(screen, 0, "pass", run=r_state, mutation=m_state)
    rows = {"verified": 0, "ineffective": 0, "unmeasured": 0, "broken": 0}
    unit_counts = {"verified": 0, "ineffective": 0, "unmeasured": 0, "broken": 0}
    row_key = lambda x: (x["method"], x["branch"], x["also"])  # noqa: E731
    unit_key = lambda x: (x["target"], x["case"])  # noqa: E731
    for e in expected:
        key = (e.method, e.branch, e.also)
        test = None if names is None else (e.container, e.name) in names
        latest, lwhy = _latest(r_doc, r_state, (r_doc or {}).get("tests", []), row_key, key, False)
        detected, dwhy = _detected(m_state, (m_doc or {}).get("rows", []), row_key, key)
        state, why = _state(test, "generated test file is unreadable" if test is None
                            else "no test in the generated file", latest, lwhy, detected, dwhy)
        rows[state] += 1
        pair.items.append({"kind": "row", "method": e.method, "branch": e.branch, "also": e.also, "state": state,
                           "checks": {"spec": True, "test": test, "detected": detected, "latest": latest},
                           "why": why})
    for u in units:
        key = (u.target, u.case)
        latest, lwhy = _latest(r_doc, r_state, (r_doc or {}).get("unit", []), unit_key, key, True)
        detected, dwhy = _detected(m_state, (m_doc or {}).get("unit", []), unit_key, key)
        state, why = _state(u.implemented, u.why_missing, latest, lwhy, detected, dwhy)
        unit_counts[state] += 1
        pair.items.append({"kind": "unit", "target": u.target, "case": u.case, "state": state,
                           "checks": {"spec": True, "test": u.implemented, "detected": detected, "latest": latest},
                           "why": why})
    excluded, by_unit = excluded_count(spec or {}, declarations, platform, plan.project_platforms) \
        if declarations is not None else (0, 0)
    pair.rows = {**rows, "excluded": excluded, "byUnit": by_unit}
    pair.unit = unit_counts
    if r_state.present and r_state.fresh and r_doc["unexecuted"]["measured"]:
        open_ = [b for b in r_doc["unexecuted"]["branches"] if b["suppressed"] is None]
        pair.unspecified = len(open_)
        pair.unspecified_items = open_
    broken = rows["broken"] + unit_counts["broken"] + rows["ineffective"] + unit_counts["ineffective"]
    if broken or (pair.unspecified or 0) > 0:
        pair.verdict = "not_verified"
    elif rows["unmeasured"] + unit_counts["unmeasured"] or pair.unspecified is None:
        pair.verdict = "unmeasured"
    pair.exit = EXIT_OF[pair.verdict]
    return pair


def read_status(app_dir: Path, *, screens, platforms) -> VerifyStatus:
    app_dir = Path(app_dir)
    status = VerifyStatus(exit=0, error=None)

    def fail(reason: str) -> VerifyStatus:
        status.platforms = []
        status.error = reason
        status.exit = EXIT_CANNOT_START
        _err(f"{COMMAND}: cannot start — {reason}")
        return status

    try:
        plan = _plan(app_dir, screens, platforms, COMMAND)
    except vconfig.VerifyConfigError as e:
        return fail(str(e.args[0]))
    except _CannotStart as e:
        return fail(str(e.args[0]))
    if not any(kind != "na" for p in plan.platforms for _s, kind, _r in plan.pairs[p]):
        return fail(_nothing_reason(plan, screens))

    base = record.verify_base()
    run_dir = None
    try:
        try:
            proc.sweep_stale(base, COMMAND)
            held = proc.hold_interrupts()
            try:
                run_dir = proc.new_run_dir(base, "status")
            finally:
                proc.release_interrupts(held)
        except OSError as e:
            return fail(f"cannot write {base}: {e.strerror or e}")
        proc.set_run_dir(run_dir)
        try:
            store = record.locate_store(app_dir)
        except record.VerifyStoreError as e:
            return fail(str(e))
        status.store, status.store_key = str(store.dir), store.key
        app_rules = None
        if plan.declaring:
            from ..branch_tests import BranchTestGenerationError, _app_rules_for_generation
            try:
                app_rules = _app_rules_for_generation(app_dir)
            except BranchTestGenerationError as e:
                return fail(str(e))
        hashes = Sha256Cache()
        named = list(platforms or [])
        for platform in plan.platforms:
            status.platforms.append(_platform(app_dir, plan, store, hashes, platform, named, app_rules))
        composed = [p.exit for p in status.platforms if p.verdict != "not_applicable"]
        if not composed:
            return fail(_nothing_reason(plan, screens))
        status.exit = compose_exit(composed)
        status.orphans = _orphans(app_dir, plan, store)
        return status
    finally:
        if run_dir is not None:
            shutil.rmtree(run_dir, ignore_errors=True)
        proc.clear_run_dir()


def _platform(app_dir, plan, store, hashes, platform, named, app_rules) -> PlatformStatus:
    rows = plan.pairs[platform]
    out = PlatformStatus(platform, 0, "pass")
    cfg = None
    if any(kind == "run" for _s, kind, _r in rows):
        try:
            cfg = vconfig.load(app_dir, platform)
        except vconfig.VerifyNotConfigured:
            if platform in named:
                _err(f"{COMMAND}: [{platform}] cannot start — test.verify.{platform} is not configured")
                return PlatformStatus(platform, EXIT_CANNOT_START, "cannot_start")
            return PlatformStatus(platform, EXIT_UNMEASURED, "unmeasured", note=f"test.verify.{platform} is missing")
        except vconfig.VerifyConfigError as e:
            _err(f"{COMMAND}: [{platform}] cannot start — {e.args[0]}")
            return PlatformStatus(platform, EXIT_CANNOT_START, "cannot_start")
    for screen, kind, reason in rows:
        if kind == "na":
            out.screens.append(PairStatus(screen, 0, "not_applicable", reason=reason))
            continue
        if kind == "cannot":
            pair = PairStatus(screen, EXIT_CANNOT_START, "cannot_start", reason=reason)
        else:
            try:
                pair = _pair(app_dir, plan, cfg, store, hashes, screen, platform, app_rules)
            except _CannotStart as e:
                pair = PairStatus(screen, EXIT_CANNOT_START, "cannot_start", reason=str(e.args[0]))
        if pair.verdict == "cannot_start":
            _err(f"{COMMAND}: [{platform}] {screen}: cannot start — {pair.reason}")
        out.screens.append(pair)
    composed = [s.exit for s in out.screens if s.verdict != "not_applicable"]
    if not composed:
        out.exit, out.verdict = 0, "not_applicable"
        return out
    out.exit = compose_exit(composed)
    out.verdict = VERDICT_OF[out.exit]
    return out


def _orphans(app_dir: Path, plan, store) -> list[str]:
    """Record files whose screen is gone or whose platform the screen no longer has (06 §17.4)."""
    from ..branch_tests import _load_spec, effective_platforms, resolve_spec_path
    from ..contract_declarations import parse_declarations
    try:
        names = sorted(os.listdir(store.dir))
    except OSError:
        return []
    effective: dict[str, tuple] = {}
    out = []
    for name in names:
        parsed = record.parse_record_name(name)
        if parsed is None:
            continue
        screen, platform, _kind = parsed
        if screen not in plan.all_screens:
            out.append(name)
            continue
        if screen not in effective:
            if screen == "_app":
                effective[screen] = tuple(plan.project_platforms)
            else:
                try:
                    decl = parse_declarations(_load_spec(resolve_spec_path(screen, app_dir, None)))
                    effective[screen] = effective_platforms(plan.project_platforms, decl.platforms)
                except Exception:
                    effective[screen] = tuple(ORDER)
        if platform not in effective[screen]:
            out.append(name)
    return out


# --- output (06 §17.3) ---


def _record_part(word: str, state: RecordState, with_hash: bool) -> str:
    if state.invalid:
        return f"{word} unreadable ({state.invalid})"
    if not state.present:
        return f"{word} none"
    head = f"{word} {state.at}" + (f" hash {state.hash[:7]}" if with_hash else "")
    if state.fresh:
        return head + " fresh" + (" incomplete" if state.complete is False else "")
    if not with_hash:
        return head + " stale"
    shown = ", ".join(state.changed[:3]) + (", …" if len(state.changed) > 3 else "")
    return head + f" stale ({len(state.changed)} changed: {shown})"


def _item_line(item: dict) -> str:
    if item["kind"] == "row":
        label = f"{item['method']} branch {item['branch']}" + (f" also {item['also']}" if item["also"] else "")
    else:
        label = f"unit {item['target']} {item['case']}"
    why = f" ({item['why']})" if item["why"] and item["state"] in ("broken", "unmeasured") else ""
    return f"{item['state']} {label}{why}"


def format_text(status: VerifyStatus) -> list[str]:
    if status.error is not None:
        return [f"{COMMAND}: exit 2"]
    lines = [f"{COMMAND}: store {status.store}"]
    for p in status.platforms:
        if p.note is not None:
            lines.append(f"[{p.platform}] not configured — {p.note} (unmeasured)")
        if p.verdict == "not_applicable":
            if all(s.verdict == "not_applicable" for s in p.screens):
                lines.append(f"[{p.platform}] not applicable")
            continue
        for s in p.screens:
            head = f"[{p.platform}] {s.screen}"
            if s.verdict == "not_applicable":
                lines.append(f"{head}: not applicable ({s.reason})")
                continue
            if s.verdict == "cannot_start":
                continue
            lines.append(f"{head}: {_record_part('run', s.run, True)}; {_record_part('mutation', s.mutation, False)}")
            r, u = s.rows, s.unit
            unspecified = "unmeasured" if s.unspecified is None else str(s.unspecified)
            lines.append(f"{head}: rows verified {r['verified']}, ineffective {r['ineffective']}, unmeasured "
                         f"{r['unmeasured']}, broken {r['broken']}, excluded {r['excluded']}; unit verified "
                         f"{u['verified']}, ineffective {u['ineffective']}, unmeasured {u['unmeasured']}, broken "
                         f"{u['broken']}; unspecified {unspecified}")
            lines += [f"{head}:   {_item_line(i)}" for i in s.items if i["state"] != "verified"]
            for b in s.unspecified_items:
                lines.append(f"{head}:   unspecified {b['path']}:{b['start']['line']} {b['kind']} in "
                             f"{b['owner']['name']}")
        lines.append(f"[{p.platform}] exit {p.exit} ({p.verdict})")
    if status.orphans:
        lines.append(f"{COMMAND}: {len(status.orphans)} record file(s) belong to no current screen (not deleted)")
    lines.append(f"{COMMAND}: exit {status.exit}")
    return lines


def _record_json(state: RecordState, mutation: bool) -> dict:
    out = {"present": state.present, "invalid": state.invalid, "at": state.at}
    if not mutation:
        out["hash"] = state.hash
    out["fresh"] = state.present and state.fresh
    if mutation:
        out["complete"] = state.complete
    out["changed"] = list(state.changed)
    return out


def to_json(status: VerifyStatus) -> dict:
    return {
        "format": "jsonui-verify-status", "version": 1,
        "store": status.store, "storeKey": status.store_key, "error": status.error,
        "orphans": list(status.orphans),
        "platforms": [{
            "platform": p.platform, "exit": p.exit, "verdict": p.verdict,
            "screens": [{
                "screen": s.screen, "exit": s.exit, "verdict": s.verdict,
                "run": _record_json(s.run, False), "mutation": _record_json(s.mutation, True),
                "rows": dict(s.rows) or {"verified": 0, "ineffective": 0, "unmeasured": 0, "broken": 0,
                                         "excluded": 0, "byUnit": 0},
                "unit": dict(s.unit) or {"verified": 0, "ineffective": 0, "unmeasured": 0, "broken": 0},
                "unspecified": s.unspecified,
                "items": [dict(i) for i in s.items],
                **({"reason": s.reason} if s.reason is not None else {})} for s in p.screens],
            **({"note": p.note} if p.note is not None else {})} for p in status.platforms],
        "exit": status.exit,
    }
