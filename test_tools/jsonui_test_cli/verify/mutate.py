"""`jsonui-test verify mutate` (07): mutation testing of the generated branch tests and unit-contract tests.

The flow (07 §3): the pairs and their preconditions (§2.2, §4), per platform a work directory and the tree lock
(workdir.py), the scopes / sites / numbers of every ready pair (mutator.Board), one engine prepare, then per pair
the first baseline (§8), the carried results (§12), the strategy A and B (§10), the closing baseline, the second
input check, mutation.json (§14) and then the state file (§12.3, only when the record was written). Nothing is written into the user's tree; every process starts
through proc.run_native. `run_mutate` never raises: what cannot start is `report.error` and exit 2.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..contracts_coverage import EXIT_CANNOT_START, EXIT_PASS, EXIT_UNCOVERED, EXIT_UNMEASURED, compose_exit
from . import config as vconfig
from . import mutator as mx
from . import proc, record
from .mutate_types import Job, JobFailed, RunResult, TestRef, Verdict, worst

ORDER = ("web", "android", "ios")
MAX_TOGETHER = 8
B_CHUNK = 8
STATE_FORMAT = "jsonui-verify-mutate-state"
STATE_VERSION = 3
#: 07 §12.3: the versions read — 2 has no `partial` and is read as partial: false (3 added it so that an older cli
#: reads a partial state as no state, not as the end of a pair)
STATE_VERSIONS_READ = (2, 3)
#: 07 §12.2: raised by hand when the meaning of a verdict changes in a way the verdict modules' bytes do not show
#: (a default argument an external tool reads differently, say). Initial 1.
VERDICT_VERSION = 1
#: 07 §12.2: where the verdict modules are gathered from (paths inside jsonui_test_cli): the engines, and this module,
#: which decides K, the baselines and the rows' and unit cases' conclusions.
VERDICT_ROOTS = ("verify/engine_web.py", "verify/engine_android.py", "verify/engine_ios.py", "verify/mutate.py")
#: 07 §12.2: the modules gathered from the roots that are no verdict module, each with its reason. A module the import
#: walk reaches and this does not name is a verdict module (when unsure, it goes in).
VERDICT_EXCLUDED = {
    "__init__.py": "the tool's version (__version__), which 12.2 keeps out of the key",
    "verify/mutator.py": "the scan of 5.1-5.3 and the ids of 5.5 (a change there shows in the mutant list and keys)",
    "verify/source_scan.py": "the scan of 5.1-5.2 (functions, blocks, statements)",
    "verify/record.py": "reading and writing the records (01), and mutant_id (5.5)",
}
#: 07 §10.2 order(t): the operator rank of the strategy (not §5.6's).
STRATEGY_RANK = {"guard_off": 0, "field_drop": 1, "call_drop": 2, "cond_negate": 3, "literal": 4, "rel_swap": 5,
                 "logic_swap": 6}


def _say_err(line: str) -> None:
    print(line, file=sys.stderr)


# --- options and the report ---


@dataclass
class MutateOptions:
    screens: list = field(default_factory=list)
    platforms: list | None = None
    methods: list = field(default_factory=list)
    targets: list = field(default_factory=list)
    budget: float | None = None
    screen_budget: float | None = None
    lock_wait: int = 600
    rows_only: bool = False
    force: bool = False
    dry_run: bool = False
    keep_work: bool = False
    as_json: bool = False

    @classmethod
    def from_args(cls, args) -> "MutateOptions":
        return cls(screens=list(args.screens or []), platforms=list(args.platform) if args.platform else None,
                   methods=list(args.method or []), targets=list(args.target or []), budget=args.budget,
                   screen_budget=args.screen_budget, lock_wait=args.lock_wait, rows_only=args.rows_only,
                   force=args.force, dry_run=args.dry_run, keep_work=args.keep_work, as_json=args.as_json)


@dataclass
class PairReport:
    screen: str
    platform: str
    state: str = "planned"            # written | cached | skipped | failed | not_applicable | planned
    reason: str | None = None
    text: str = ""
    incomplete: list = field(default_factory=list)
    record: str | None = None
    inputs_hash: str | None = None
    complete: bool | None = None
    baseline_unstable: bool = False
    rows: dict | None = None
    unit: dict | None = None
    mutants: dict | None = None
    carried_units: list = field(default_factory=list)
    runs: int = 0
    duration_ms: int = 0
    exit: int = 0
    plan: list | None = None


@dataclass
class MutateReport:
    exit: int = 0
    error: str | None = None
    dry_run: bool = False
    pairs: list = field(default_factory=list)


def to_json(report: MutateReport) -> dict:
    pairs = []
    for p in report.pairs:
        d = {"screen": p.screen, "platform": p.platform, "state": p.state, "reason": p.reason,
             "incomplete": list(p.incomplete), "record": p.record, "inputsHash": p.inputs_hash,
             "complete": p.complete if p.state in ("written", "cached") else None,
             "baselineUnstable": p.baseline_unstable, "rows": p.rows, "unit": p.unit, "mutants": p.mutants,
             "carriedUnits": list(p.carried_units), "runs": p.runs, "durationMs": p.duration_ms, "exit": p.exit}
        if p.plan is not None:
            d["plan"] = p.plan
        pairs.append(d)
    return {"command": "verify mutate", "tool": __version__, "exit": report.exit, "dryRun": report.dry_run,
            "error": report.error, "pairs": pairs}


class _CannotStart(Exception):
    pass


# --- labels and counts ---


def row_label(method: str, branch: int, also: str | None) -> str:
    return f"{method}#{branch}" + (f"+{also}" if also else "")


def unit_label(target: str, case: str) -> str:
    return f"{target}.{case}"


def key_label(key: tuple) -> str:
    return row_label(*key[1:]) if key[0] == "row" else unit_label(*key[1:])


def _counts(entries: list[dict]) -> dict:
    c = {"total": len(entries), "yes": 0, "no": 0, "unknown": 0, "notApplicable": 0}
    for e in entries:
        c["notApplicable" if e["detected"] == "not_applicable" else e["detected"]] += 1
    return c


def _mutant_counts(mutants: list[dict], pending: int = 0) -> dict:
    c = {s: 0 for s in ("killed", "survived", "no_coverage", "timeout", "build_error", "skipped_equivalent")}
    for m in mutants:
        c[m["status"]] += 1
    c["pending"] = pending
    return {"total": sum(c.values()), **c}


def pair_exit_of(rows: list[dict], unit: list[dict], baseline_unstable: bool) -> int:
    """07 §2.4 for a written or cached pair."""
    if baseline_unstable:
        return EXIT_UNMEASURED
    detected = [e["detected"] for e in rows + unit]
    if "no" in detected:
        return EXIT_UNCOVERED
    if "unknown" in detected:
        return EXIT_UNMEASURED
    return EXIT_PASS


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- 07 §9 time limits and the classification ---


def run_timeout(S: float, b: dict, tests) -> float:
    """3 × S + Σ (3 × b[t] + 70) + 30 (07 §9.1)."""
    return 3 * S + sum(3 * b.get(t, 0.05) + 70 for t in tests) + 30


def classify(verdict: Verdict | None) -> str | None:
    """K[m][t] from one verdict (07 §9.2): killed / noverdict / alive, None = no result (rerun alone)."""
    if verdict is None or verdict.status == "none":
        return None
    if verdict.status == "passed":
        return "alive"
    if verdict.status == "timeout":
        return "noverdict"
    return "killed"


# --- 07 §10 the strategy ---


@dataclass
class Item:
    """A row or a unit case (one key; a unit case may run as several tests)."""
    key: tuple
    unit: str
    refs: list
    label: str
    eligible: bool = True
    reach: object = None              # mutant_switch.Reach or None (unknown)


@dataclass
class Cand:
    """A mutant as the strategy sees it."""
    id: str
    k: int
    units: dict                       # unit -> depth
    operator: str
    path: str
    start: int
    status: str | None = None         # skipped_equivalent / build_error / no_coverage / killed / survived / timeout
    order: int = 0                    # position in §5.6 order


#: 07 §13 R(T): what the next mutant run is kept for — the largest of the pair's last BUDGET_RUN_RECENT runs (each
#: scaled up to the new test set), × BUDGET_RUN_FACTOR + BUDGET_RUN_PAD_S seconds; before the first run, from the first
#: baseline's S and b. The run timeout (9.1) is no estimate: it only stops a run that hangs.
BUDGET_RUN_FACTOR = 1.5
BUDGET_RUN_PAD_S = 5
BUDGET_RUN_RECENT = 5


class Budget:
    """07 §13. Minutes, 0 = no limit. `clock` is time.monotonic in use."""

    def __init__(self, total_min: float, pair_min: float, started: float, clock=time.monotonic):
        self.total_s = total_min * 60
        self.pair_s = pair_min * 60
        self.started = started
        self.pair_started = None
        self.clock = clock

    def total_left(self) -> bool:
        return self.total_s <= 0 or self.clock() - self.started < self.total_s

    def allows(self, need_s: float, closing_s: float) -> bool:
        """The next run may start: elapsed + its estimate R(T) + the closing baseline's W fit in both budgets."""
        now = self.clock()
        extra = need_s + closing_s
        if self.total_s > 0 and now - self.started + extra > self.total_s:
            return False
        if self.pair_s > 0 and self.pair_started is not None and now - self.pair_started + extra > self.pair_s:
            return False
        return True


SLEEP_GAP_S = 30   # 07 §9.3: a run whose wall time and monotonic time differ by more than this spanned a sleep


def _wall_clock() -> float:
    """time.time(), looked up at each call (07 §9.3's tests move it apart from the monotonic clock)."""
    return time.time()


class SleepCut(Exception):
    """07 §9.3 step 4: a run dropped for a sleep, and the budget has no room to do it again."""


class SleepGuard:
    """07 §9.3. Each engine run goes through `run`: the wall clock and the monotonic clock are read before and after,
    and a run whose two differ by more than SLEEP_GAP_S (the machine slept, or the wall clock was moved) is dropped —
    its result is never returned — and done again at once. `dropped` keeps {at, gapS} of each, in order, for the state
    file (6a); nothing of it goes into the record."""

    def __init__(self, say=None, wall=None, mono=None):
        self.say = say
        self.wall = wall if wall is not None else (lambda: _wall_clock())
        self.mono = mono if mono is not None else (lambda: time.monotonic())
        self.dropped: list[dict] = []

    def run(self, call, may_again=None, undo=None):
        """call() once, again for as long as its run spans a sleep. may_again(): there is room for one more (False
        raises SleepCut). undo(): puts back what a dropped run changed in the engine."""
        while True:
            w0, m0 = self.wall(), self.mono()
            res = call()
            gap = (self.wall() - w0) - (self.mono() - m0)
            if abs(gap) <= SLEEP_GAP_S:
                return res
            n = int(round(gap))
            self.dropped.append({"at": _utc_now(), "gapS": n})
            if self.say is not None:
                self.say(f"the machine slept for about {n}s during a run — its results are dropped and the run "
                         "is done again")
            if undo is not None:
                undo()
            if may_again is not None and not may_again():
                raise SleepCut()


class Strategy:
    """07 §10 over one pair. `engine.run(job, tests, k, reach=False, timeout_s)` is the only side effect."""

    def __init__(self, engine, job, items: list[Item], cands: list[Cand], b: dict, S: float, budget: Budget,
                 closing_s: float, selected: set | None = None, out=None, guard: SleepGuard | None = None):
        self.engine, self.job = engine, job
        self.guard = guard if guard is not None else SleepGuard()   # 07 §9.3
        self.items = items
        self.cands = cands
        self.b, self.S = b, S
        self.budget, self.closing_s = budget, closing_s
        self.selected = selected          # units the run may work on (None = all)
        self.K: dict[tuple, dict] = {}    # (cand id, item key) -> "alive" | "killed" | "noverdict"
        self.tried: dict[tuple, set] = {it.key: set() for it in items}
        self.killer: dict[tuple, str] = {}
        self.runs = 0
        self.cut = False                  # stopped by the budget
        self.by_id = {c.id: c for c in cands}
        self.done_runs: list[tuple[float, float]] = []   # (wall, size(T)) of each mutant run, this pair only (§13)
        self.on_result = None             # called after each run's K is kept (07 §12.4: the partial state)
        # 07 §8: the tests whose killed no closing baseline has passed yet — killed by a run of this execution, or
        # picked up from a partial state (12.4: its runs never reached a closing baseline)
        self.killed_here: set[tuple] = set()

    # -- §10.2 --
    def reaches(self, c: Cand) -> list[Item]:
        out = []
        for it in self.items:
            if not it.eligible or it.unit not in c.units:
                continue
            if it.reach is None or c.k in it.reach.mutants:
                out.append(it)
        return out

    def cand(self, it: Item) -> list[Cand]:
        return [c for c in self.cands if c.status not in ("skipped_equivalent", "build_error", "no_coverage")
                and it in self.reaches(c)]

    def applicable(self, it: Item) -> list[Cand]:
        return [c for c in self.cands if it.unit in c.units]

    def families(self, c: Cand) -> int:
        kinds = set()
        for it in self.reaches(c):
            kinds.add((it.unit, it.key[2]))   # rows: the branch (also copies fold in); units: the case
        return len(kinds)

    def order(self, it: Item) -> list[Cand]:
        return sorted(self.cand(it), key=lambda c: (c.units[it.unit], self.families(c), STRATEGY_RANK[c.operator],
                                                    c.path.encode("utf-8"), c.start))

    def _first_untried(self, it: Item) -> Cand | None:
        return next((c for c in self.order(it) if c.id not in self.tried[it.key]), None)

    # -- §13 the estimate of the next run --
    def size(self, refs) -> float:
        """size(T) = S + Σ b[t] (8.4 step 5)."""
        return self.S + sum(self.b.get(t, 0.05) for t in refs)

    def need(self, refs) -> float:
        """R(T) (07 §13)."""
        size = self.size(refs)
        recent = self.done_runs[-BUDGET_RUN_RECENT:]
        if not recent:
            return BUDGET_RUN_FACTOR * size + BUDGET_RUN_PAD_S
        return BUDGET_RUN_FACTOR * max(w * max(1.0, size / s if s > 0 else 1.0) for w, s in recent) + BUDGET_RUN_PAD_S

    def _engine_run(self, refs, k: int) -> RunResult:
        """One mutant run, its wall time kept for R(T) unless the 9.1 timeout stopped it. A run that spans a sleep is
        done again first (07 §9.3, before the timeout is looked at), while the budget allows; else SleepCut."""
        clock = getattr(self.budget, "clock", time.monotonic)

        def once():
            t0 = clock()
            got = self.engine.run(self.job, refs, k, False, run_timeout(self.S, self.b, refs))
            return got, clock() - t0
        res, wall = self.guard.run(once, lambda: self.budget.allows(self.need(refs), self.closing_s))
        if res.process != "timeout":
            self.done_runs.append((wall, self.size(refs)))
        return res

    # -- running --
    def _run(self, c: Cand, items: list[Item], in_a: bool = True) -> dict:
        """K for each item: one run, then each item without a result alone once (07 §9.2). A run of B sets K but
        not `tried` (a row's mutantsTried counts its own tries, 07 §17.5's table)."""
        refs = [r for it in items for r in it.refs]
        res: RunResult = self._engine_run(refs, c.k)
        self.runs += 1
        got = {}
        for it in items:
            got[it.key] = self._item_k(it, res)
        for it in items:
            if got[it.key] is None:
                again = self._engine_run(list(it.refs), c.k)
                self.runs += 1
                got[it.key] = self._item_k(it, again) or "noverdict"
        for it in items:
            self.K[(c.id, it.key)] = got[it.key]
            if in_a:
                self.tried[it.key].add(c.id)
            if got[it.key] == "killed":
                self.killed_here.add(it.key)
        return got

    def _kept(self) -> None:
        if self.on_result is not None:
            self.on_result()

    @staticmethod
    def _item_k(it: Item, res: RunResult) -> str | None:
        ks = [classify(res.verdicts.get(r)) for r in it.refs]
        # the worst of the item's tests (failed > timeout > none > passed, 07 §7.1); only a worst of "none" reruns
        if "killed" in ks:
            return "killed"
        if "noverdict" in ks:
            return "noverdict"
        if None in ks:
            return None
        return "alive"

    # -- §10.3 A --
    def run_a(self) -> None:
        U = [it for it in self.items if it.eligible and (self.selected is None or it.unit in self.selected)]
        while True:
            U = [it for it in U if not self.done(it)]
            if not U:
                return
            r = U[0]
            m = self._first_untried(r)
            together = [it for it in U[1:] if self._first_untried(it) is m][:MAX_TOGETHER - 1]
            T = [r] + together
            refs = [x for it in T for x in it.refs]
            if not self.budget.allows(self.need(refs), self.closing_s):
                self.cut = True
                return
            try:
                got = self._run(m, T)
            except SleepCut:                # 07 §9.3 step 4: nothing of the dropped run is kept
                self.cut = True
                return
            for it in T:
                if got[it.key] == "killed":
                    self.killer.setdefault(it.key, m.id)
            self._kept()
            U = [it for it in U if got.get(it.key) != "killed"]

    # -- §10.4 B --
    def run_b(self, detected_no: set) -> None:
        pending = [c for c in self.cands if self.status_of(c) is None]
        first = [c for c in pending if any(c in self.cand(it) for it in self.items if it.key in detected_no)]
        rest = [c for c in pending if c not in first]
        for c in sorted(first, key=lambda c: c.order) + sorted(rest, key=lambda c: c.order):
            R = [it for it in self.reaches(c) if (c.id, it.key) not in self.K
                 and (self.selected is None or it.unit in self.selected)]
            killed = False
            for i in range(0, len(R), B_CHUNK):
                chunk = R[i:i + B_CHUNK]
                refs = [x for it in chunk for x in it.refs]
                if not self.budget.allows(self.need(refs), self.closing_s):
                    self.cut = True
                    return
                try:
                    got = self._run(c, chunk, in_a=False)
                except SleepCut:            # 07 §9.3 step 4
                    self.cut = True
                    return
                self._kept()
                if "killed" in got.values():
                    killed = True
                    break
            if killed:
                continue

    # -- §9.2 --
    def status_of(self, c: Cand) -> str | None:
        if c.status in ("skipped_equivalent", "build_error", "no_coverage"):
            return c.status
        reach = self.reaches(c)
        ks = [self.K.get((c.id, it.key)) for it in reach]
        if "killed" in ks:
            return "killed"
        if not reach:
            return "no_coverage"
        if None in ks:
            return None
        if "noverdict" in ks:
            return "timeout"
        return "survived"

    def killed_by(self, c: Cand) -> list[tuple]:
        return [it.key for it in self.items if self.K.get((c.id, it.key)) == "killed"]

    # -- §11.2 --
    def detected(self, it: Item, closing_failed: bool) -> tuple[str, str | None, int]:
        tried = sum(1 for c in self.cands if c.id in self.tried[it.key]
                    and self.K.get((c.id, it.key)) in ("alive", "killed"))
        if not it.eligible:
            return "unknown", None, tried if it.eligible else 0
        if closing_failed:
            return "unknown", None, tried
        killers = [c for c in self.cands if self.K.get((c.id, it.key)) == "killed"]
        if killers:
            first = self.killer.get(it.key) or killers[0].id
            return "yes", first, tried
        if not self.applicable(it):
            return "not_applicable", None, 0
        cand = self.cand(it)
        untried = [c for c in cand if c.id not in self.tried[it.key]]
        alive = any(self.K.get((c.id, it.key)) == "alive" for c in cand)
        if cand and not untried and alive:
            return "no", None, tried
        return "unknown", None, tried

    def finished(self, it: Item) -> bool:
        """done()'s rule without its side effect (07 §12.4.1: the partial state's rowsDone, written after every
        run, must not name killers that a run left unnamed — the record of a stopped and resumed pair would differ
        from one that ran through)."""
        if any(self.K.get((c.id, it.key)) == "killed" for c in self.cands):
            return True
        return all(c.id in self.tried[it.key] for c in self.cand(it))

    def done(self, it: Item) -> bool:
        """§10.3 step 1 and rowsDone (§12.3), one rule: some K[m][t] is killed (a carried B result included — its
        killer is then the first killed m in order(t)), or every candidate is tried."""
        if any(self.K.get((c.id, it.key)) == "killed" for c in self.cands):
            if it.key not in self.killer:
                first = next((c for c in self.order(it) if self.K.get((c.id, it.key)) == "killed"), None) or \
                    next(c for c in self.cands if self.K.get((c.id, it.key)) == "killed")
                self.killer[it.key] = first.id
            return True
        return all(c.id in self.tried[it.key] for c in self.cand(it))

    def untried_left(self) -> bool:
        return any(it.eligible and not self.done(it) for it in self.items
                   if (self.selected is None or it.unit in self.selected))


# --- 07 §12 the unit hash and the state file ---


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _blocks_of(text: str, platform: str, screen: str, method: str) -> tuple[int, int] | None:
    """(start, end) line indexes (end exclusive) of a method's block in a generated test file (07 §12.2 step 3)."""
    lines = text.split("\n")
    if platform == "web":
        head = f'describe("{screen}.{method}", () => {{'
        for i, line in enumerate(lines):
            if line.strip() == head:
                indent = line[:len(line) - len(line.lstrip())]
                for j in range(i + 1, len(lines)):
                    if lines[j] == indent + "});":
                        return i, j + 1
                return None
        return None
    head = f"  // ===== {method} ====="
    for i, line in enumerate(lines):
        if line.rstrip() == head:
            for j in range(i + 1, len(lines)):
                if lines[j].startswith("  // ===== "):
                    return i, j
            last = max((j for j in range(i + 1, len(lines)) if lines[j].strip() == "}"), default=len(lines))
            return i, last
    return None


def _package_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _imports_of(path: Path, root: Path) -> set[str]:
    """The modules inside jsonui_test_cli this file imports (07 §12.2): `import` and `from … import`, read statically,
    at any depth (an import inside a function counts). Paths are relative to the package root."""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    rel_dir = path.parent.relative_to(root)
    out: set[str] = set()

    def add(parts: list[str]) -> None:
        base = root.joinpath(*parts)
        for cand in (base.with_suffix(".py"), base / "__init__.py"):
            if cand.is_file():
                out.add(cand.relative_to(root).as_posix())
                return

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "jsonui_test_cli" or a.name.startswith("jsonui_test_cli."):
                    add(a.name.split(".")[1:])
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = list(rel_dir.parts)
                if node.level > 1:
                    parts = parts[:len(parts) - (node.level - 1)] if node.level - 1 <= len(parts) else None
                if parts is None:
                    continue
            elif node.module and (node.module == "jsonui_test_cli" or node.module.startswith("jsonui_test_cli.")):
                parts = []
                node_module = node.module.split(".")[1:]
                add(node_module)
                for a in node.names:
                    add(node_module + [a.name])
                continue
            else:
                continue
            mod = node.module.split(".") if node.module else []
            add(parts + mod)
            for a in node.names:               # `from . import config` names a module
                add(parts + mod + [a.name])
    return out


def verdict_modules() -> list[str]:
    """07 §12.2: the modules reached by import from VERDICT_ROOTS, less VERDICT_EXCLUDED, in byte order. The walk goes
    through an excluded module too (what it imports may be a verdict module: mutator.py imports mutant_render.py)."""
    root = _package_root()
    seen: set[str] = set()
    stack = list(VERDICT_ROOTS)
    while stack:
        rel = stack.pop()
        if rel in seen:
            continue
        seen.add(rel)
        stack.extend(sorted(_imports_of(root / rel, root) - seen))
    return sorted((m for m in seen if m not in VERDICT_EXCLUDED), key=lambda m: m.encode("utf-8"))


_VERDICT_CACHE: list = []


def verdict_version() -> str:
    """07 §12.2 item 1: sha256 of VERDICT_VERSION and `<path>\t<sha256 of its bytes>` of each verdict module."""
    if not _VERDICT_CACHE:
        root = _package_root()
        lines = [f"{VERDICT_VERSION}\n"]
        for rel in verdict_modules():
            lines.append(f"{rel}\t{hashlib.sha256((root / rel).read_bytes()).hexdigest()}\n")
        _VERDICT_CACHE.append(_sha_text("".join(lines)))
    return _VERDICT_CACHE[0]


def _utf16(source: str, i: int) -> int:
    return len(source[:i].encode("utf-16-le")) // 2


_WRAP = {"token": "1", "cond": "2", "stmt": "3", "elem_ts": "4 W-TS-1", "elem_kt": "4 W-KT-1"}


def mutant_key(site, source: str) -> str:
    """07 §12.2 rule 1: the mutant's content — the id holds neither its place nor its after, so the same id can name
    another rewrite. sha256 of the JSON array [path, operator, before, after, alternative, wrap, C, start, end]."""
    wrap = _WRAP[site.shape]
    if site.shape == "elem_ts" and site.elem_short:
        wrap += " 省略形"
    cond = site.shape == "cond"
    arr = [site.path, site.operator, site.before, site.after, (site.alt or "") if cond else "", wrap,
           source[site.cond[0]:site.cond[1]] if cond and site.cond else "", _utf16(source, site.start),
           _utf16(source, site.end)]
    return _sha_text(json.dumps(arr, ensure_ascii=False, separators=(",", ":")))


def unit_hash(job: Job, unit: str, items: list[Item], board, repo_root: Path, dropped=frozenset()) -> str:
    """07 §12.2."""
    inputs = (job.run.get("inputs") or {}).get("files") or []
    by_path = sorted(inputs, key=lambda f: f["path"].encode("utf-8"))
    parts = [("verdict", verdict_version())]
    for f in by_path:
        if f["role"] in ("runtime", "harness", "mock"):
            parts.append((f"{f['role']}:{f['path']}", f["sha256"]))
    kind, name = unit.split(":", 1)
    if kind == "method":
        generated = [f for f in by_path if f["role"] == "generated-test"]
        for f in generated:
            try:
                text = (Path(repo_root) / f["path"]).read_text(encoding="utf-8")
            except OSError:
                parts.append(("test-preamble", f["sha256"]))
                continue
            lines = text.split("\n")
            methods = list(((job.spec or {}).get("branchContracts") or {}).get("methods") or {})
            spans = {m: _blocks_of(text, job.platform, job.screen, m) for m in methods}
            keep = [True] * len(lines)
            for span in spans.values():
                if span:
                    for i in range(*span):
                        keep[i] = False
            parts.append(("test-preamble", _sha_text("\n".join(x for x, k in zip(lines, keep) if k))))
            span = spans.get(name)
            parts.append(("test-block", _sha_text("\n".join(lines[span[0]:span[1]]) if span else "")))
    else:
        repo = os.path.realpath(repo_root)
        files = set()
        for u in job.unit_sites:
            if u.target == name:
                for site, _c in u.sites:
                    files.add(os.path.relpath(os.path.realpath(site), repo).replace(os.sep, "/"))
        for f in by_path:
            if f["role"] == "unit-test" and f["path"] in files:
                parts.append((f"test-file:{f['path']}", f["sha256"]))
    mine = [it for it in items if it.unit == unit and it.eligible]
    unknown = any(it.reach is None for it in mine)
    reached = set()
    for it in mine:
        if it.reach is not None:
            reached |= it.reach.entries
    for f in by_path:
        if f["role"] != "implementation":
            continue
        path = f["path"]
        if board is not None and path in board.switched and not unknown and path not in dropped:
            sf = board.files[path]
            cuts = []
            for fn in sf.functions:
                n = board.n_of.get((path, fn.decl_start))
                if n and -n not in dropped and n not in reached:
                    cuts.append((fn.body_open + 1, fn.body_close))
            text = sf.source
            for a, b in sorted(_outermost(cuts), reverse=True):
                text = text[:a] + text[b:]
            parts.append((f"impl:{path}", _sha_text(text)))
        else:
            parts.append((f"impl:{path}", f["sha256"]))
    return _sha_text("".join(f"{label}\t{sha}\n" for label, sha in parts))


def _outermost(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a >= out[-1][0] and b <= out[-1][1]:
            continue
        out.append((a, b))
    return out


def state_path(store_dir: Path, screen: str, platform: str) -> Path:
    return Path(store_dir) / ".mutate" / f"{screen}.{platform}.state.json"


def read_state(path: Path) -> dict | None:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    # 07 §12.3: `tool` and `operatorSetVersion` are not read; a version 1 file (no keys) is no state
    if not isinstance(doc, dict) or doc.get("format") != STATE_FORMAT or doc.get("version") not in STATE_VERSIONS_READ \
            or doc.get("verdictVersion") != verdict_version():
        return None
    if not _state_shape_ok(doc):
        return None
    doc.setdefault("partial", False)       # version 2 (07 §12.3)
    return doc


def baseline_estimate(path: Path) -> float | None:
    """07 §13 (the estimate before a pair starts): the previous state file's baselineWallS, read whatever its
    verdictVersion and inputsHash (only format and version must match); None when absent or not a positive finite
    number."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(doc, dict) or doc.get("format") != STATE_FORMAT or doc.get("version") not in STATE_VERSIONS_READ:
        return None
    v = doc.get("baselineWallS")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        return None
    return float(v)


def screen_budget_skip(pair_min: float, state_wall_s: float | None, run_duration_ms) -> str | None:
    """07 §13: the text a pair is skipped with (reason screen-budget) when its baseline alone would use up the
    screen budget `pair_min` (minutes, 0 = no limit), else None. From the last mutate's first baseline (it runs
    twice: 2E >= b) or, without one, the verify run's durationMs (it also holds the build: E >= b)."""
    if not pair_min or pair_min <= 0:
        return None
    b_s = pair_min * 60
    if state_wall_s is not None:
        if 2 * state_wall_s >= b_s:
            return (f"not started — the baseline takes about {state_wall_s / 60:.1f} min (last mutate) and runs "
                    f"twice, more than the screen budget ({pair_min:g} min)")
        return None
    if isinstance(run_duration_ms, bool) or not isinstance(run_duration_ms, (int, float)) \
            or not math.isfinite(run_duration_ms) or run_duration_ms <= 0:
        return None
    e = run_duration_ms / 1000
    if e >= b_s:
        return (f"not started — the last verify run took about {e / 60:.1f} min (verify run), longer than the "
                f"screen budget ({pair_min:g} min)")
    return None


def _sleep_dropped_of(state: dict) -> list[dict]:
    """07 §9.3 6a: the state's sleepDropped, its well-formed entries only; none without the key."""
    got = state.get("sleepDropped")
    if not isinstance(got, list):
        return []
    return [{"at": d["at"], "gapS": d["gapS"]} for d in got
            if isinstance(d, dict) and isinstance(d.get("at"), str) and isinstance(d.get("gapS"), int)
            and not isinstance(d.get("gapS"), bool)]


def _state_shape_ok(doc: dict) -> bool:
    """The state file's shape (07 §12.3); anything else is read as no state."""
    k_values = ("alive", "killed", "noverdict")
    if not isinstance(doc.get("units", {}), dict) or not isinstance(doc.get("tests", []), list) \
            or not isinstance(doc.get("mutants", {}), dict):
        return False
    for u in (doc.get("units") or {}).values():
        if not isinstance(u, dict) or not isinstance(u.get("unitHash"), str):
            return False
    for t in doc.get("tests") or []:
        if not isinstance(t, dict) or _key_from(t.get("key")) is None:
            return False
        for field_ in ("tried", "settled"):
            v = t.get(field_, {})
            if not isinstance(v, dict) or any(
                    not isinstance(a, str) or not isinstance(b, dict) or b.get("k") not in k_values
                    or not isinstance(b.get("key"), str) for a, b in v.items()):
                return False
        killer = t.get("killer")
        if killer is not None and not (isinstance(killer, dict) and isinstance(killer.get("id"), str)
                                       and isinstance(killer.get("key"), str)):
            return False
    return all(isinstance(v, bool) or v is None for v in (doc.get("rowsDone"), doc.get("baselineUnstable"))) \
        and isinstance(doc.get("partial", False), bool)


def _write_state(path: Path, doc: dict) -> None:
    """01 §2.2 steps 4-8 (07 §12.3): 0o700 folder, an O_EXCL 0o600 temporary file, fsync, os.replace."""
    _write_state_bytes(path, (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))


def _write_state_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _restore_state(store_dir, screen: str, platform: str, before: bytes | None) -> str | None:
    """07 §12.4.12 / §15.5 (record-rejected only): the pair's state file back to the bytes it had when the pair
    started — removed when there was none — so the next run does not carry this run's partial state into the same
    refusal. Touches one file: the path is built again from the screen and the platform (no path handed in), its
    name must be `<screen>.<platform>.state.json` and its real place `<store.dir>/.mutate` itself; a link is left
    as it is. Returns the line to say when it refused, else None."""
    name = f"{screen}.{platform}.state.json"
    if platform not in ORDER or not screen or screen.startswith(".") or "/" in screen or os.sep in screen \
            or "\0" in screen:
        return f"the state file was not put back (an odd name: {name!r})"
    folder = Path(store_dir) / ".mutate"
    path = state_path(store_dir, screen, platform)
    if path.name != name or path.parent != folder:
        return f"the state file was not put back (an odd name: {name!r})"
    if path.is_symlink():
        return f"the state file was not put back ({path} is a link)"
    if folder.is_symlink() or (folder.exists() and os.path.realpath(folder)
                               != os.path.join(os.path.realpath(store_dir), ".mutate")):
        return f"the state file was not put back ({path.parent} is not the store's own .mutate folder)"
    held = proc.hold_interrupts()
    try:
        if before is None:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        else:
            _write_state_bytes(path, before)
    finally:
        proc.release_interrupts(held)
    return None


def _key_json(key: tuple) -> list:
    return list(key)


def _key_from(value) -> tuple | None:
    """A row key ["row", method, branch, also] or a unit key ["unit", target, case] of the state file; None for
    anything else."""
    if not isinstance(value, list) or not value:
        return None
    if value[0] == "row" and len(value) == 4 and isinstance(value[1], str) and isinstance(value[2], int) \
            and not isinstance(value[2], bool) and (value[3] is None or isinstance(value[3], str)):
        return tuple(value)
    if value[0] == "unit" and len(value) == 3 and all(isinstance(x, str) for x in value[1:]):
        return tuple(value)
    return None


# --- the pairs (07 §2.2, §4) ---


@dataclass
class Pair:
    screen: str
    platform: str
    report: PairReport
    cfg: object = None
    run: dict | None = None
    named: bool = False
    exit: int = 0


def check_preconditions(pair: Pair, store, options: MutateOptions, app_dir: Path) -> None:
    """07 §4. Sets pair.report.state / reason / text and pair.run."""
    rep = pair.report
    screen, platform = pair.screen, pair.platform
    path = Path(store.dir) / record.record_name(screen, platform, "run")
    if not path.exists():
        rep.state, rep.reason = "skipped", "no-run-record"
        rep.text = f"no run record (run `jsonui-test verify run {screen} --platform {platform}` first)"
        return
    doc, why = record.read_record(path)
    if doc is None:
        rep.state, rep.reason, rep.text = "skipped", "bad-run-record", f"run record cannot be read ({why})"
        return
    # 07 §12.2: mutate reads the run record only through run_view (inputs, expected, the tests' and unit's status,
    # run.durationMs)
    from . import plan as vplan
    doc = vplan.run_view(doc)
    pair.run = doc
    rep.inputs_hash = (doc.get("inputs") or {}).get("hash")
    changed = []
    for f in (doc.get("inputs") or {}).get("files") or []:
        try:
            sha = record.sha256_file(os.path.normpath(os.path.join(store.repo_root, f["path"])))
        except OSError:
            sha = None
        if sha != f["sha256"]:
            changed.append(f["path"])
    if changed:
        changed.sort(key=lambda s: s.encode("utf-8"))
        rep.state, rep.reason = "skipped", "stale-run-record"
        rep.text = f"run record is stale ({len(changed)} file(s) changed: {', '.join(changed[:5])})"
        return
    passed_rows = {(t["method"], t["branch"], t["also"]) for t in doc.get("tests") or [] if t["status"] == "passed"}
    ok_rows = [e for e in doc.get("expected") or [] if (e["method"], e["branch"], e["also"]) in passed_rows]
    ok_units = [u for u in doc.get("unit") or [] if u["status"] == "passed"]
    if not ok_rows and not ok_units:
        rep.state, rep.reason, rep.text = "skipped", "baseline-red", "no test passed in the run record"
        return
    mpath = Path(store.dir) / record.record_name(screen, platform, "mutation")
    if not options.force and mpath.exists():
        mdoc, _why = record.read_record(mpath)
        state = read_state(state_path(store.dir, screen, platform))
        unstable = bool(state and state.get("baselineUnstable"))
        # 07 §12.1: the verdict's version (read_state refuses another verdictVersion) and the inputs decide, not
        # the tool's version — a release that changes nothing of the verdict leaves a complete pair cached
        same_state = state is not None and state.get("inputsHash") == rep.inputs_hash \
            and state.get("partial") is not True          # 07 §12.4.5: a partial state is never cached
        if mdoc is not None and (mdoc.get("inputs") or {}).get("hash") == rep.inputs_hash \
                and same_state and not unstable:
            rows_done = options.rows_only and state is not None and state.get("inputsHash") == rep.inputs_hash \
                and state.get("rowsDone") is True
            if mdoc.get("complete") is True or rows_done:
                rep.state, rep.record = "cached", str(mpath)
                rep.complete = mdoc.get("complete")
                rep.rows, rep.unit = _counts(mdoc["rows"]), _counts(mdoc["unit"])
                rep.mutants = _mutant_counts(mdoc["mutants"])
                rep.exit = pair_exit_of(mdoc["rows"], mdoc["unit"], False)
                rep.text = f"inputs {rep.inputs_hash[:7]}, {len(mdoc['rows'])} rows, {len(mdoc['unit'])} unit cases"
                return
    rep.state = "ready"


# --- the run ---


class _Run:
    def __init__(self, app_dir: Path, options: MutateOptions, say, err):
        self.app_dir = Path(app_dir)
        self.o = options
        self.say = say
        self.err = err
        self.started = time.monotonic()
        self.report = MutateReport(dry_run=options.dry_run)
        self._printed: set[int] = set()      # id() of the PairReports whose state line was printed
        self._pairs: list[Pair] = []
        self.store = None
        self.mcfg = None
        self.plan = None
        self.app_rules = None
        self.mocks_dir = None

    def line(self, pair: Pair | PairReport, text: str) -> None:
        p = pair.report if isinstance(pair, Pair) else pair
        self.say(f"verify mutate: {p.screen} [{p.platform}] {text}")

    # -- 07 §2.1, §3 step 1 --
    def start(self):
        from . import plan as vplan
        o = self.o
        screens = list(dict.fromkeys(o.screens))
        if o.methods and (len(screens) != 1 or screens[0] == "_app"):
            raise _CannotStart("--method needs exactly one screen (not _app)")
        if o.targets and len(screens) != 1:
            raise _CannotStart("--target needs exactly one screen or _app")
        for flag, value in (("--budget", o.budget), ("--screen-budget", o.screen_budget)):
            if value is not None and not (math.isfinite(value) and value >= 0):
                raise _CannotStart(f"{flag} must be 0 or more")
        record.verify_base()
        try:
            self.store = record.locate_store(self.app_dir)
        except record.VerifyStoreError as e:
            raise _CannotStart(str(e)) from None
        try:
            self.mcfg = vconfig.load_mutate(self.app_dir, repo_root=self.store.repo_root)
        except vconfig.VerifyConfigError as e:
            raise _CannotStart(str(e.args[0])) from None
        from . import workdir as wd
        reason = wd.unusable_root(wd.work_root(), self.app_dir, self.mcfg.clone_root, record.verify_base())
        if reason is not None:
            raise _CannotStart(f"JSONUI_TEST_VERIFY_WORK_DIR {wd.work_root()} cannot be used as the work directory "
                               f"({reason})")
        project = vconfig.project_platforms(self.app_dir)
        for p in o.platforms or []:
            if project is not None and p not in project:
                raise _CannotStart(f"{p} is not in jui.config.json platforms")
        try:
            plan = vplan._plan(self.app_dir, screens, o.platforms, "verify mutate")
        except vconfig.VerifyConfigError as e:
            raise _CannotStart(str(e.args[0])) from None
        except vplan._CannotStart as e:
            raise _CannotStart(str(e.args[0])) from None
        for name in screens:
            if name in plan.unknown:
                raise _CannotStart(plan.unknown[name])
        self.plan = plan
        self.mocks_dir = vconfig.mocks_dir(self.app_dir)
        if screens and (o.methods or o.targets):
            self._check_selection(screens[0])
        return plan

    def _spec(self, screen: str) -> dict:
        from ..branch_spec import _load_spec, resolve_spec_path
        from . import plan as vplan
        if screen == "_app":
            return {"unitContracts": [{"target": t} for t in vplan._app_targets(self.plan)]}
        return _load_spec(resolve_spec_path(screen, self.app_dir, None))

    def _check_selection(self, screen: str) -> None:
        try:
            spec = self._spec(screen)
        except Exception as e:   # an unreadable spec: the same as the plan's cannot-start
            raise _CannotStart(str(e)) from None
        methods = ((spec.get("branchContracts") or {}).get("methods") or {})
        for m in self.o.methods:
            if m not in methods:
                raise _CannotStart(f"{screen} declares no branch contract '{m}'")
        targets = {u.get("target") for u in spec.get("unitContracts") or [] if isinstance(u, dict)}
        if screen == "_app":
            targets = {c.target for c in self.plan.report.cases if c.app}
        for t in self.o.targets:
            if t not in targets:
                raise _CannotStart(f"{screen} declares no unit contract target '{t}'")

    # -- 07 §2.2 --
    def pairs(self) -> list[Pair]:
        plan = self.plan
        out = []
        for platform in plan.platforms:
            rows = plan.pairs[platform]
            order = sorted([r for r in rows if r[0] != "_app"], key=lambda r: r[0]) + [r for r in rows if r[0] == "_app"]
            for screen, kind, reason in order:
                rep = PairReport(screen, platform)
                pair = Pair(screen, platform, rep, named=platform in (self.o.platforms or []))
                if kind == "na":
                    rep.state, rep.reason, rep.text = "not_applicable", "not-declared", \
                        f"the screen is not declared for {platform}"
                elif kind == "cannot":
                    raise _CannotStart(reason)
                out.append(pair)
        return out

    def main(self) -> MutateReport:
        report = self.report
        self.start()
        pairs = self.pairs()
        cfgs: dict[str, object] = {}
        for pair in pairs:
            if pair.report.state == "not_applicable":
                continue
            p = pair.platform
            if p not in cfgs:
                try:
                    cfgs[p] = vconfig.load(self.app_dir, p)
                except vconfig.VerifyNotConfigured:
                    cfgs[p] = None
                except vconfig.VerifyConfigError as e:
                    raise _CannotStart(str(e.args[0])) from None
            if cfgs[p] is None:
                pair.report.state = "failed" if pair.named else "skipped"
                pair.report.reason = "not-configured"
                pair.report.text = f"test.verify.{p} is not set in jui.config.json"
                continue
            pair.cfg = cfgs[p]
            check_preconditions(pair, self.store, self.o, self.app_dir)
        shown = [p for p in pairs if self.o.screens or p.report.state != "cached"]
        report.pairs = [p.report for p in shown]
        self._pairs = shown
        for platform in ORDER:
            mine = [p for p in shown if p.platform == platform]
            for p in mine:
                if p.report.state != "ready":
                    self._print_state(p)
            ready = [p for p in mine if p.report.state == "ready"]
            ready = self._precheck(platform, ready)   # 07 §13: before the platform is prepared, dry run too
            if not ready:
                continue
            if self.o.dry_run:
                self._dry_run(ready)
                continue
            if not self._budget_left():         # 07 §13: before the platform is prepared
                for pair in ready:
                    self._fail(pair, "budget", f"not started — the overall budget ({self._total_min():g} min) "
                                               "was used up")
                continue
            self._platform(platform, ready)
        return self._finish()

    def _precheck(self, platform: str, ready: list[Pair]) -> list[Pair]:
        """07 §13 the estimate before a pair starts: skip (screen-budget) a pair whose baseline alone would use up
        the screen budget; returns the pairs that start."""
        if not ready:
            return ready
        b = self._pair_min(platform)
        out = []
        for pair in ready:
            text = screen_budget_skip(b, baseline_estimate(state_path(self.store.dir, pair.screen, platform)),
                                      ((pair.run or {}).get("run") or {}).get("durationMs"))
            if text is None:
                out.append(pair)
            else:
                self._fail(pair, "screen-budget", text)
        return out

    def _print_state(self, pair: Pair) -> None:
        rep = pair.report
        self._printed.add(id(rep))
        if rep.state == "not_applicable":
            self.line(pair, f"not applicable — {rep.text}")
        elif rep.state in ("skipped", "failed"):
            self.line(pair, f"{rep.state} — {rep.text}")
        elif rep.state == "cached":
            self.line(pair, f"cached — {rep.text}")
        rep.exit = self._state_exit(rep)

    @staticmethod
    def _state_exit(rep: PairReport) -> int:
        if rep.state == "failed":
            return EXIT_CANNOT_START
        if rep.state == "skipped":
            return EXIT_UNMEASURED
        return rep.exit

    def _finish(self) -> MutateReport:
        report = self.report
        composed = [p.exit for p in report.pairs if p.state != "not_applicable"]
        report.exit = compose_exit(composed) if composed else EXIT_PASS
        if self.o.dry_run and report.exit != EXIT_CANNOT_START:
            report.exit = EXIT_PASS
        n = len(composed)
        count = {s: sum(1 for p in report.pairs if p.state == s) for s in ("written", "cached", "skipped", "failed")}
        self.say(f"verify mutate: {n} pair(s) — {count['written']} written, {count['cached']} cached, "
                 f"{count['skipped']} skipped, {count['failed']} failed — exit {report.exit}")
        return report

    # -- jobs --
    def _job(self, pair: Pair) -> Job:
        from ..branch_spec import _load_spec, resolve_spec_path
        from .expected import bind_screen, expected_tests, expected_units
        from . import plan as vplan
        cfg, screen, platform = pair.cfg, pair.screen, pair.platform
        package = cfg.raw.get("package") if platform == "android" else None
        module = cfg.raw.get("module") if platform == "ios" else None
        rows: list[TestRef] = []
        spec: dict
        gen = [f["path"] for f in (pair.run.get("inputs") or {}).get("files") or [] if f["role"] == "generated-test"]
        if screen in self.plan.declaring:
            if self.app_rules is None:
                self.app_rules = vplan._app_rules(self.app_dir, self.plan)
            bound = bind_screen(screen, self.app_dir, None, self.mocks_dir, platform, package=package, module=module,
                                config_platforms=self.plan.project_platforms, app_rules=self.app_rules,
                                condition_controls=cfg.condition_controls)
            spec = bound.spec
            wanted = {(e["method"], e["branch"], e["also"]) for e in pair.run.get("expected") or []}
            for t in expected_tests(bound, platform, package):
                if t.control or (t.method, t.branch, t.also) not in wanted:
                    continue
                file = gen[0] if gen else ""
                titles = (t.container, t.name) if platform == "web" else ()
                rows.append(TestRef(("row", t.method, t.branch, t.also), f"method:{t.method}", file, titles,
                                    t.container, t.name))
        elif screen == "_app":
            spec = self._spec("_app")
        else:
            spec = _load_spec(resolve_spec_path(screen, self.app_dir, None))
        units = expected_units(self.plan.report, screen, platform, self.plan.project_platforms)
        return Job(screen, platform, cfg, spec, pair.run, rows=rows, unit_sites=units)

    # -- dry run --
    def _dry_run(self, ready: list[Pair]) -> None:
        for pair in ready:
            try:
                job = self._job(pair)
            except Exception as e:   # a spec the generator cannot bind: the pair fails
                self._fail(pair, "build-failed", str(e))
                continue
            # 07 §5.1: scopes and mutants for every unit (the ids do not depend on the selection); show the chosen
            plan = mx.plan_scopes(job, repo_root=self.store.repo_root)
            board = mx.Board({pair.screen: plan}, {pair.screen: self._method_order(pair)})
            pm = board.pairs[pair.screen]
            selected = self._selected()
            shown = [m for m in pm.mutants if selected is None or set(m.units) & selected]
            rep = pair.report
            rep.state = "planned"
            eq = sum(1 for m in shown if m.status == "skipped_equivalent")
            files = len({m.path for m in shown})
            self.line(pair, f"planned — {len(shown)} mutants ({eq} skipped_equivalent) in {files} file(s)")
            for unit in plan.units:
                if unit in plan.missing and (selected is None or unit in selected):
                    self.line(pair, f"{unit}: {plan.missing[unit]}")
            rep.plan = sorted(({**m.as_record(), "status": "skipped_equivalent" if m.status else "pending"}
                               for m in shown), key=record_order)
            rep.mutants = {"total": len(shown), "killed": 0, "survived": 0, "no_coverage": 0, "timeout": 0,
                           "build_error": 0, "skipped_equivalent": eq, "pending": len(shown) - eq}
            rep.exit = EXIT_PASS

    def _selected(self) -> set | None:
        if self.o.methods or self.o.targets:
            return {f"method:{x}" for x in self.o.methods} | {f"helper:{x}" for x in self.o.targets}
        return None

    def _method_order(self, pair: Pair) -> list[str]:
        return list(dict.fromkeys(e["method"] for e in pair.run.get("expected") or []))

    def _rejected(self, pair: Pair, e) -> None:
        """07 §2.3 record-rejected: the strict check refused the record (a tool error); no counts, no state."""
        self._fail(pair, "record-rejected", f"the record was not written ({e.args[0]})")

    def _command(self, pair: Pair) -> list[str]:
        """run.command (07 §14, 00 I6)."""
        command = ["jsonui-test", "verify", "mutate", pair.screen, "--platform", pair.platform]
        for m in self.o.methods:
            command += ["--method", m]
        for x in self.o.targets:
            command += ["--target", x]
        if self.o.rows_only:
            command.append("--rows-only")
        return command

    @staticmethod
    def _unwritten(rep: PairReport) -> None:
        """A pair that ends without a record carries no counts, reasons of incompleteness or carried units."""
        rep.rows = rep.unit = rep.mutants = rep.complete = None
        rep.incomplete, rep.carried_units = [], []
        rep.record = None

    def _fail(self, pair: Pair | PairReport, code: str | None, text: str, state: str | None = None) -> None:
        rep = pair.report if isinstance(pair, Pair) else pair
        self._printed.add(id(rep))
        rep.state = state or ("skipped" if code in ("inputs-changed", "budget", "screen-budget") else "failed")
        rep.reason, rep.text = code, text
        if rep.state != "cached":
            self._unwritten(rep)
        self.line(pair, f"{rep.state} — {text}")
        rep.exit = self._state_exit(rep)

    # -- one platform (07 §3 step 3) --
    def _platform(self, platform: str, ready: list[Pair]) -> None:
        from . import workdir as wd
        from . import plan as vplan
        try:
            work = wd.acquire(wd.work_root(), self.store.key, platform, self.o.lock_wait,
                              base=record.verify_base(), lock_name=vplan._tree_lock_name(self.app_dir, platform),
                              keep_held=True)
        except proc.LockBusy as e:
            for p in ready:
                self._fail(p, "locked", str(e))
            return
        current: dict = {"engine": None}    # the engine the finally closes (_prepare may replace it)
        try:
            work.keep = self.o.keep_work
            work.release()            # the signals acquire held until this try (07 §7.2.2)
            jobs: dict[str, Job] = {}
            for pair in ready:
                try:
                    jobs[pair.screen] = self._job(pair)
                except Exception as e:
                    self._fail(pair, "build-failed", str(e))
            live = [p for p in ready if p.screen in jobs]
            plans = {}
            for pair in live:
                job = jobs[pair.screen]
                # Every unit gets its scope and mutants: --method / --target narrow what runs (Strategy.selected);
                # the other units carry their results (07 §12.2).
                plan = mx.plan_scopes(job, repo_root=self.store.repo_root)
                job.scopes = plan
                plans[pair.screen] = plan
            # Pairs where no unit has a scope are written without an engine (07 §14, last paragraph).
            empty = [p for p in live if not plans[p.screen]]
            for pair in empty:
                self._write_empty(pair, jobs[pair.screen], plans[pair.screen])
            live = [p for p in live if plans[p.screen]]
            if not live:
                return
            board = mx.Board({p.screen: plans[p.screen] for p in live},
                             {p.screen: self._method_order(p) for p in live}, work=Path(work.path))
            for pair in live:
                job = jobs[pair.screen]
                job.mutants = board.pairs[pair.screen].mutants
            ids: dict[int, dict] = {}
            for pair in live:
                for m in board.pairs[pair.screen].mutants:
                    k = board.k(m.site)
                    if k:
                        ids.setdefault(k, {})[pair.screen] = m.id
            Path(work.path, "numbers.json").write_text(json.dumps(board.numbers_json(ids), indent=1),
                                                       encoding="utf-8")

            def render(job, dropped):
                paths = set(job.scopes.keys()) if job.scopes else set()
                return board.render(paths, dropped)

            current["engine"] = self._engine(platform, work, render, board)
            board.swiftc_version = lambda: getattr(current["engine"], "swiftc_version", "") or ""
            live = self._prepare(current, platform, live, jobs, work, render, board)
            engine = current["engine"]
            if not live:
                return
            for pair in live:
                if not self._budget_left():
                    self._fail(pair, "budget", f"not started — the overall budget ({self._total_min():g} min) "
                                               "was used up")
                    continue
                try:
                    self._pair(pair, jobs[pair.screen], engine, board, platform)
                except JobFailed as e:
                    self._fail(pair, e.code, e.text)
        finally:
            held = proc.hold_interrupts()   # 07 §7.2.2: the cleanup is not cut by a second signal
            try:
                try:
                    if current["engine"] is not None:
                        current["engine"].close()
                finally:
                    work.close(out=sys.stderr)
            finally:
                proc.release_interrupts(held)

    def _engine(self, platform, work, render, board):
        if platform == "web":
            from .engine_web import WebEngine as E
        elif platform == "android":
            from .engine_android import AndroidEngine as E
        else:
            from .engine_ios import IosEngine as E
        return E(self.app_dir, self.store, work, self.mcfg, render, out=sys.stderr, recover=board.recover)

    def _prepare(self, current: dict, platform, live, jobs, work, render, board) -> list:
        """engine.prepare for the live pairs. A failure naming pairs (JobFailed.screen / .screens: pairs that share
        what failed) fails those pairs only; the engine is closed and the copy removed — close first, then the
        removal, signals held — and a new engine, kept in `current` for _platform's finally, prepares the rest. A
        failure naming no pair fails them all."""
        while live:
            engine = current["engine"]
            try:
                engine.prepare([jobs[p.screen] for p in live])
                return live
            except JobFailed as e:
                screens = tuple(getattr(e, "screens", None) or (() if e.screen is None else (e.screen,)))
                gone = [p for p in live if p.screen in screens]
                if not gone:
                    for p in live:
                        self._fail(p, e.code, e.text)
                    return []
                for p in gone:
                    text = e.text
                    if e.code == "inputs-changed":
                        changed = self._changed(p.run)
                        text = f"inputs changed during the run ({len(changed)} file(s): {', '.join(changed[:5])})" \
                               " — nothing written" if changed else f"inputs changed during the run (1 file(s): " \
                               f"{text.split(' changed', 1)[0]}) — nothing written"
                    self._fail(p, e.code, text)
                live = [p for p in live if p not in gone]
                held = proc.hold_interrupts()      # 07 §7.2.2: close, then remove, not cut by a signal
                try:
                    try:
                        engine.close()
                    finally:
                        for name in ("clone", "web"):
                            work.remove_inside(name)
                    if live:
                        current["engine"] = self._engine(platform, work, render, board)
                finally:
                    proc.release_interrupts(held)
        return []

    def _changed(self, run: dict) -> list[str]:
        from .workdir import check_inputs
        return check_inputs(run, None, Path(self.store.repo_root))

    def _total_min(self) -> float:
        return self.o.budget if self.o.budget is not None else self.mcfg.budget_minutes

    def _pair_min(self, platform: str) -> float:
        return self.o.screen_budget if self.o.screen_budget is not None else self.mcfg.screen_budget_minutes[platform]

    def _budget_left(self) -> bool:
        total = self._total_min()
        return total <= 0 or time.monotonic() - self.started < total * 60

    # -- one pair --
    def _pair(self, pair: Pair, job: Job, engine, board, platform: str) -> None:
        rep = pair.report
        pm = board.pairs[pair.screen]
        plan = pm.plan
        run = pair.run
        budget = Budget(self._total_min(), self._pair_min(platform), self.started)
        eq = sum(1 for m in pm.mutants if m.status == "skipped_equivalent")
        files = len({m.path for m in pm.mutants})
        self.line(pair, f"{len(pm.mutants)} mutants ({eq} skipped_equivalent) in {files} file(s)")
        for unit in plan.units:
            if unit in plan.missing:
                self.line(pair, f"{unit}: {plan.missing[unit]}")
        at = _utc_now()
        t0 = time.monotonic()
        budget.pair_started = t0
        base_timeout = max(300.0, 20 * ((run.get("run") or {}).get("durationMs") or 0) / 1000)

        # 07 §9.3: every engine run of the pair (both baselines, the mutant runs, their reruns) spans no sleep
        # its line is 9.3 step 5's: "verify mutate: [<platform>] <screen>: …"
        guard = SleepGuard(lambda text: self.say(f"verify mutate: [{rep.platform}] {rep.screen}: {text}"))
        # 07 §8 the first baseline (with the web's recovery of switched sources that do not load)
        res = self._first_baseline(engine, job, board, base_timeout, guard)
        dropped = set(getattr(engine, "dropped", None) or ())

        items, units_refs = self._items(job, res, engine, platform)
        job.units = units_refs
        passed_rows = {(t["method"], t["branch"], t["also"]) for t in run.get("tests") or []
                       if t["status"] == "passed"}
        passed_units = {(u["target"], u["case"]) for u in run.get("unit") or [] if u["status"] == "passed"}
        verdicts = dict(res.verdicts)
        left: list[Item] = []
        for it in items:
            in_run = (it.key[1:] in passed_rows) if it.key[0] == "row" else (it.key[1:] in passed_units)
            here = [verdicts.get(r) for r in it.refs]
            ok = bool(it.refs) and all(v is not None and v.status == "passed" for v in here)
            it.eligible = in_run and ok
            if in_run and not ok:
                left.append(it)
        if any((it.key[1:] in passed_rows) if it.key[0] == "row" else (it.key[1:] in passed_units) for it in items) \
                and not any(it.eligible for it in items):
            text = "no test that passed in the run record passed with every mutant off"
            if platform in ("android", "ios") and res.exit is not None and not res.raw:
                # 07 §8 step 4: the run left no result at all — say why (06 §14.4's line)
                text += f": the test command produced no result (exit {res.exit})" + \
                    (f": {res.error_line}" if res.error_line else "")
            raise JobFailed(pair.screen, "baseline-diverged", text)
        b = {r: max(0.05, v.duration_s) for r, v in verdicts.items() if v is not None}
        S = max(1.0, res.wall_s - sum(b.values()))
        r_ok = sum(1 for it in items if it.eligible and it.key[0] == "row")
        u_ok = sum(1 for it in items if it.eligible and it.key[0] == "unit")
        self.line(pair, f"baseline ok — {r_ok}/{len(run.get('expected') or [])} rows, "
                        f"{u_ok}/{len(run.get('unit') or [])} unit cases, {res.wall_s:.1f} s")
        for it in left:
            self.line(pair, f"{it.label} did not pass with every mutant off — left unmeasured")
        self._check_entries(pair, items, board, plan, dropped)

        # candidates
        cands = []
        for i, m in enumerate(pm.mutants):
            k = board.k(m.site)
            status = m.status
            if status is None and (k == 0 or k in dropped or m.path in dropped):
                status = "build_error"
            cands.append(Cand(m.id, k, dict(m.units), m.operator, m.path, m.site.start, status, i))
        selected = self._selected()
        strat = Strategy(engine, job, items, cands, b, S, budget, res.wall_s, selected, guard=guard)
        strat.keys = {m.id: mutant_key(m.site, board.files[m.path].source) for m in pm.mutants}   # 07 §12.2 rule 1
        for c in cands:
            if c.status is None and not strat.reaches(c):
                c.status = "no_coverage"

        # 07 §12
        hashes = {u: unit_hash(job, u, items, board, self.store.repo_root, dropped) for u in plan.units}
        carried = self._carry(pair, strat, hashes, selected)
        rep.carried_units = sorted(carried)
        # 07 §2.3: after the entry check and the carry, before the first mutant run
        if self._picked_up:
            self.line(pair, f"picked up {self._picked_up} result(s) from a run that was stopped")
        # 07 §12.4: from here, after each mutant run whose result went into K. The state file as it was before
        # (its bytes, or None) is kept to put back if the record is refused (12.3: no state for a record that
        # cannot be written, or the next run carries the same results into the same refusal)
        try:
            before_state = state_path(self.store.dir, pair.screen, pair.platform).read_bytes()
        except FileNotFoundError:
            before_state = None
        strat.on_result = lambda: self._save_partial(pair, items, strat, hashes)

        strat.run_a()
        # 07 §12.3: every eligible test (selected or not) killed or out of candidates
        rows_done = all(strat.done(it) for it in items if it.eligible)
        if not self.o.rows_only and not strat.cut:
            no_keys = {it.key for it in items if strat.detected(it, False)[0] == "no"}
            strat.run_b(no_keys)

        # closing baseline (07 §8): only the tests that killed in this run (C), each as its own test; none, no run
        C = [it for it in items if it.eligible and it.key in strat.killed_here]
        if C:
            c_refs = [r for it in C for r in it.refs]
            closing = guard.run(lambda: engine.run(job, c_refs, 0, False, run_timeout(S, b, c_refs)))
            bad = [it for it in C if any(
                (closing.verdicts.get(r) is None or closing.verdicts[r].status != "passed") for r in it.refs)]
        else:
            closing, bad = None, []
        closing_failed = bool(bad)
        duration_ms = int((time.monotonic() - t0) * 1000)
        if closing is None:
            self.line(pair, "closing baseline skipped — no test killed a mutant in this run")
        elif closing_failed:
            self.line(pair, f"closing baseline failed — {', '.join(it.label for it in bad)} did not pass; every row "
                            "and unit case is unknown")
        else:
            self.line(pair, f"closing baseline ok — {closing.wall_s:.1f} s")

        # inputs again (07 §7.2.4 step 2)
        changed = self._changed_after(run, engine)
        if changed:
            self._fail(pair, "inputs-changed", f"inputs changed during the run ({len(changed)} file(s): "
                                               f"{', '.join(changed[:5])}) — nothing written")
            return

        doc, counts = self._record(pair, job, items, strat, closing_failed, at, duration_ms, pm, selected, carried,
                                   rows_done)
        try:
            path = record.write_record(self.store.dir, doc)
        except record.VerifyRecordError as e:
            refused = _restore_state(self.store.dir, pair.screen, pair.platform, before_state)
            if refused:
                self.line(pair, refused)
            self._rejected(pair, e)
            return
        self._save_state(pair, items, strat, hashes, rows_done, closing_failed)
        rep.state, rep.record = "written", str(path)
        rep.runs, rep.duration_ms = strat.runs, duration_ms
        rep.baseline_unstable = closing_failed
        y_r, y_u = counts["rows"]["yes"], counts["unit"]["yes"]
        mc = counts["mutants"]
        state = "complete" if doc["complete"] else "incomplete: " + ", ".join(rep.incomplete)
        for it in items:
            det, _killer, tried = strat.detected(it, closing_failed)
            if det == "no":
                self.line(pair, f"{it.label} not detected ({tried} mutants tried)")
        self.line(pair, f"rows {y_r}/{len(doc['rows'])} detected, unit {y_u}/{len(doc['unit'])} detected — "
                        f"killed {mc['killed']}, survived {mc['survived']}, no_coverage {mc['no_coverage']}, "
                        f"timeout {mc['timeout']}, build_error {mc['build_error']}, "
                        f"skipped_equivalent {mc['skipped_equivalent']} — {state}")
        self.line(pair, f"wrote {path.name}")

    def _first_baseline(self, engine, job, board, timeout, guard: SleepGuard | None = None) -> RunResult:
        attempt = 0
        retried = False
        guard = guard if guard is not None else SleepGuard()
        while True:
            # a dropped baseline's test durations (iOS keeps them for the allowance) are put back: they hold the sleep
            kept = dict(engine.durations) if isinstance(getattr(engine, "durations", None), dict) else None

            def undo():
                if kept is not None:
                    engine.durations.clear()
                    engine.durations.update(kept)
            res = guard.run(lambda: engine.run(job, list(job.rows), 0, True, timeout), undo=undo)
            if res.process == "build_error" and hasattr(engine, "apply_dropped"):
                outside = next((e for e in res.errors if e.path is None), None)
                if outside is not None:
                    raise JobFailed(job.screen, "build-failed", f"the build failed outside the switched sources: "
                                                                f"{outside.real}:{outside.line}: {outside.msg}")
                attempt += 1
                nxt = board.recover(res.errors, attempt, engine.dropped)
                if nxt is None:
                    e = res.errors[0]
                    raise JobFailed(job.screen, "build-failed", "the switched sources could not be made to build "
                                                                f"after {mx.RECOVER_PASSES} passes: "
                                                                f"{e.path}:{e.line}: {e.msg}")
                engine.apply_dropped(nxt)
                continue
            if res.process in ("timeout", "crash"):
                if not retried:
                    retried = True
                    continue
                last = (res.log_tail.strip().splitlines() or [""])[-1]
                raise JobFailed(job.screen, "baseline-diverged",
                                f"the baseline with every mutant off did not finish ({res.process}): {last}")
            if res.process == "build_error":
                raise JobFailed(job.screen, "build-failed", "the switched sources did not build at the baseline")
            return res

    def _items(self, job: Job, res: RunResult, engine, platform: str) -> tuple[list[Item], list[TestRef]]:
        from . import mutant_switch as ms
        from . import plan as vplan
        items: list[Item] = []
        reach = res.reach or {}
        for r in job.rows:
            items.append(Item(r.key, r.unit, [r], row_label(*r.key[1:]), True, reach.get(r)))
        repo = os.path.realpath(self.store.repo_root)
        units: list[TestRef] = []
        packages: dict = {}
        raw = res.raw or []
        unit_items = []
        unit_verdicts: dict = {}
        for u in job.unit_sites:
            refs = []
            if u.implemented:
                for r in raw:
                    for file, container in u.sites:
                        if vplan._unit_matches(platform, r, file, container, u.case, packages):
                            rec = os.path.relpath(os.path.realpath(file), repo).replace(os.sep, "/")
                            ref = TestRef(("unit", u.target, u.case), f"helper:{u.target}", rec,
                                          tuple(r.titles) if platform == "web" else (), r.container, r.name)
                            status = {"passed": "passed", "failed": "failed"}.get(r.status, "none")
                            v = Verdict(status, (r.duration_ms or 0) / 1000, "")
                            if ref not in refs:
                                refs.append(ref)
                                unit_verdicts[ref] = v
                            else:              # the same test reported twice: the worse one (07 §7.1)
                                unit_verdicts[ref] = worst([unit_verdicts[ref], v])
                            break
            units += refs
            unit_items.append(Item(("unit", u.target, u.case), f"helper:{u.target}", refs,
                                   unit_label(u.target, u.case)))
        if res.reach_file is not None and units:
            got = ms.read_reach(Path(res.reach_file), units, platform, engine.unmarked_refs(units))
        else:
            got = {}
        for it in unit_items:
            rs = [got.get(r) for r in it.refs]
            if not rs or any(x is None for x in rs):
                it.reach = None
            else:
                acc = ms.Reach()
                for x in rs:
                    acc.mutants |= x.mutants
                    acc.entries |= x.entries
                it.reach = acc
        res.verdicts.update(unit_verdicts)
        if res.reach is None:
            for it in items:
                it.reach = None
        return items + unit_items, units

    def _check_entries(self, pair, items, board, plan, dropped) -> None:
        """07 §8 step 6: a switched file none of whose function entries any test reached was not loaded — the pair
        fails. In a file that was loaded, a method unit with eligible rows whose depth-0 entry nobody reached gets a
        line: its rows run another function (a harness that calls a sibling of the method), not its body."""
        if any(it.reach is None for it in items if it.eligible):
            return
        reached = set()
        for it in items:
            if it.reach is not None:
                reached |= it.reach.entries
        for path, scopes in plan.items():
            if path in dropped:
                continue
            unreached = []
            for s in scopes:
                if s.depth != 0 or not s.entry or not s.unit.startswith("method:"):
                    continue
                if not any(it.eligible and it.unit == s.unit for it in items):
                    continue
                f = next((f for f in board.files[path].functions if f.body_open == s.body_open), None)
                n = board.n_of.get((path, f.decl_start)) if f is not None else None
                if not n or -n in dropped:
                    continue
                if n not in reached and s.unit not in unreached:
                    unreached.append(s.unit)
            if not unreached:
                continue
            entries = {n for (q, _d), n in board.n_of.items() if q == path and n and -n not in dropped}
            if not entries & reached:
                raise JobFailed(pair.screen, "baseline-diverged",
                                f"the switched source of {path} was not loaded (no entry was reached)")
            for unit in unreached:
                self.line(pair, f"{unit.split(':', 1)[1]}: the rows never entered its body "
                                "(the harness calls another function) — its mutants are reached by no test")

    def _carry(self, pair, strat: Strategy, hashes: dict, selected) -> list[str]:
        """07 §12: K / tried / killer by mutant id for the units whose hash did not change."""
        self._picked_up = 0
        if self.o.force and not selected:
            return []
        state = read_state(state_path(self.store.dir, pair.screen, pair.platform))
        if state is None or state.get("baselineUnstable"):
            return []
        same_inputs = state.get("inputsHash") == pair.run["inputs"]["hash"]
        old_units = state.get("units") or {}
        carry = []
        picked = 0
        for unit, h in hashes.items():
            if self.o.force and unit in selected:
                continue                      # --force with --method / --target drops the chosen units only
            old = old_units.get(unit)
            if isinstance(old, dict) and (same_inputs or old.get("unitHash") == h):
                carry.append(unit)
        by_key = {it.key: it for it in strat.items}
        by_id = {c.id: c for c in strat.cands}
        for t in state.get("tests") or []:
            key = _key_from(t.get("key"))
            it = by_key.get(key)
            if it is None or it.unit not in carry or not it.eligible:
                continue
            # 07 §12.2 rule 1: only mutants that are this test's candidates now (fixed statuses and mutants the
            # test no longer reaches drop out, and the killer with them)
            present = {c.id for c in strat.cand(it)}
            # 07 §12.2 rule 1: and only where the mutant's content key is the one written (the same id can name
            # another rewrite: a change of the scan or of an operator's after)
            keys = strat.keys
            for mid, v in (t.get("tried") or {}).items():
                if mid in present and v["k"] in ("alive", "killed", "noverdict") and keys.get(mid) == v["key"]:
                    strat.K[(mid, key)] = v["k"]
                    strat.tried[key].add(mid)
                    picked += 1
                    if v["k"] == "killed" and state.get("partial") is True:
                        strat.killed_here.add(key)
            for mid, v in (t.get("settled") or {}).items():
                if mid in present and mid in by_id and v["k"] in ("alive", "killed", "noverdict") \
                        and keys.get(mid) == v["key"]:
                    strat.K.setdefault((mid, key), v["k"])
                    picked += 1
                    if v["k"] == "killed" and state.get("partial") is True:
                        strat.killed_here.add(key)
            killer = t.get("killer")
            if isinstance(killer, dict) and keys.get(killer["id"]) == killer["key"] \
                    and strat.K.get((killer["id"], key)) == "killed":
                strat.killer[key] = killer["id"]
        # 07 §2.3 / §12.4.10: the results picked up from a run that was stopped
        self._picked_up = picked if state.get("partial") is True else 0
        if state.get("partial") is True:   # 07 §9.3 6a: the stopped run's drops come first, this run's after them
            strat.guard.dropped[:0] = _sleep_dropped_of(state)
        return carry

    def _changed_after(self, run: dict, engine) -> list[str]:
        from .workdir import check_inputs
        cm = getattr(engine, "copy_map", None)
        if cm is None:
            return check_inputs(run, None, Path(self.store.repo_root))
        outside = {"inputs": {"files": [f for f in (run.get("inputs") or {}).get("files") or []
                                        if (getattr(cm, "_copy_path", None) or cm.to_copy)(f["path"]) is None]}}
        return check_inputs(outside, None, Path(self.store.repo_root))

    def _record(self, pair, job, items, strat: Strategy, closing_failed, at, duration_ms, pm, selected, carried,
                rows_done):
        rep = pair.report
        run = pair.run
        mutants = []
        pending = 0
        for m, c in zip(pm.mutants, strat.cands):
            status = strat.status_of(c)
            if status is None:
                pending += 1
                continue
            d = m.as_record()
            d["status"] = status
            d["killedBy"] = [_killed_key(k) for k in strat.killed_by(c)] if status == "killed" else []
            mutants.append(d)
        # The record's order (07 §5.6, 01 §7): path bytes, (line, column), the operator NAME, id. The mutator's own
        # order (k, D3) ranks the operator instead.
        mutants.sort(key=record_order)
        by_key = {it.key: it for it in items}
        rows = []
        for e in run.get("expected") or []:
            key = ("row", e["method"], e["branch"], e["also"])
            it = by_key.get(key) or Item(key, f"method:{e['method']}", [], row_label(*key[1:]), False)
            det, killer, tried = strat.detected(it, closing_failed)
            rows.append({"method": e["method"], "branch": e["branch"], "also": e["also"], "detected": det,
                         "killer": killer, "mutantsTried": tried})
        units = []
        for u in run.get("unit") or []:
            key = ("unit", u["target"], u["case"])
            it = by_key.get(key) or Item(key, f"helper:{u['target']}", [], unit_label(u["target"], u["case"]), False)
            det, killer, tried = strat.detected(it, closing_failed)
            units.append({"target": u["target"], "case": u["case"], "detected": det, "killer": killer,
                          "mutantsTried": tried})
        incomplete = []
        if strat.cut:
            incomplete.append("budget")
        if self.o.rows_only:
            incomplete.append("rows-only")
        if selected is not None:
            outside = [u for u in pm.plan.units if u not in selected]
            if any(u not in carried for u in outside) or strat_untried_outside(strat, selected):
                incomplete.append("selection")
        if pm.capped:
            incomplete.append("site-cap")
        complete = not incomplete and pending == 0 and not strat.untried_left()
        if not complete and not incomplete:
            incomplete.append("selection" if selected is not None else "budget")
        rep.incomplete = incomplete if not complete else []
        exit_code = pair_exit_of(rows, units, closing_failed)
        command = self._command(pair)
        doc = {
            "format": record.FORMAT, "version": record.VERSION, "kind": "mutation",
            "screen": pair.screen, "platform": pair.platform,
            "tool": {"name": "jsonui-test", "version": __version__},
            "run": {"at": at, "durationMs": duration_ms, "command": command, "exit": exit_code},
            "inputs": run["inputs"], "complete": complete, "mutants": mutants, "rows": rows, "unit": units,
        }
        rep.complete = complete
        rep.exit = exit_code
        rep.rows, rep.unit = _counts(rows), _counts(units)
        rep.mutants = _mutant_counts(mutants, pending)
        return doc, {"rows": rep.rows, "unit": rep.unit, "mutants": rep.mutants}

    def _save_state(self, pair, items, strat: Strategy, hashes, rows_done, closing_failed) -> None:
        """07 §12.3 the end state (partial: false), over the partial state of this run if there is one (12.4.8)."""
        doc = self._state_doc(pair, items, strat, hashes, rows_done, closing_failed, partial=False)
        _write_state(state_path(self.store.dir, pair.screen, pair.platform), doc)

    def _save_partial(self, pair, items, strat: Strategy, hashes) -> None:
        """07 §12.4: after each mutant run whose result went into K, everything in memory (carried and found in
        this run) as partial: true, so a pair stopped midway loses only the run that was going. Written with the
        three signals held (12.4.3): the file is the old or the new content, and no temporary file stays."""
        rows_done = all(strat.finished(it) for it in items if it.eligible)
        doc = self._state_doc(pair, items, strat, hashes, rows_done, False, partial=True)
        held = proc.hold_interrupts()
        try:
            _write_state(state_path(self.store.dir, pair.screen, pair.platform), doc)
        finally:
            proc.release_interrupts(held)

    def _state_doc(self, pair, items, strat: Strategy, hashes, rows_done, closing_failed, *, partial: bool) -> dict:
        tests = []
        if not closing_failed:
            for it in items:
                reach = None
                if it.reach is not None:
                    reach = sorted(c.id for c in strat.cands if c.k and c.k in it.reach.mutants)
                killer = strat.killer.get(it.key)
                tests.append({"key": _key_json(it.key), "eligible": it.eligible, "reach": reach,
                              "tried": {cid: {"k": strat.K[(cid, it.key)], "key": strat.keys[cid]}
                                        for cid in sorted(strat.tried[it.key]) if (cid, it.key) in strat.K},
                              "killer": None if killer is None else {"id": killer, "key": strat.keys[killer]},
                              # K from B (10.4), apart from `tried` (not counted in mutantsTried)
                              "settled": {c.id: {"k": strat.K[(c.id, it.key)], "key": strat.keys[c.id]}
                                          for c in strat.cands
                                          if (c.id, it.key) in strat.K and c.id not in strat.tried[it.key]}})
        mutants = {} if closing_failed else {c.id: s for c in strat.cands for s in [strat.status_of(c)] if s}
        doc = {"format": STATE_FORMAT, "version": STATE_VERSION, "tool": __version__,
               "operatorSetVersion": mx.OPERATOR_SET_VERSION, "verdictVersion": verdict_version(),
               "inputsHash": pair.run["inputs"]["hash"], "partial": partial,
               "rowsDone": rows_done, "units": {u: {"unitHash": h} for u, h in sorted(hashes.items())},
               "tests": tests, "mutants": mutants, "baselineUnstable": closing_failed,
               "baselineWallS": round(strat.closing_s, 3),       # 07 §13: the first baseline's wall_s
               "sleepDropped": [dict(d) for d in strat.guard.dropped]}   # 07 §9.3 6a: for a look only, never a key
        return doc

    def _write_empty(self, pair: Pair, job: Job, plan) -> None:
        """07 §14, last paragraph: no unit has a scope; no engine, no baseline."""
        rep = pair.report
        run = pair.run
        self.line(pair, "0 mutants (0 skipped_equivalent) in 0 file(s)")
        for unit in plan.units:
            if unit in plan.missing:
                self.line(pair, f"{unit}: {plan.missing[unit]}")
        passed_rows = {(t["method"], t["branch"], t["also"]) for t in run.get("tests") or []
                       if t["status"] == "passed"}
        rows = [{"method": e["method"], "branch": e["branch"], "also": e["also"],
                 "detected": "not_applicable" if (e["method"], e["branch"], e["also"]) in passed_rows else "unknown",
                 "killer": None, "mutantsTried": 0} for e in run.get("expected") or []]
        units = [{"target": u["target"], "case": u["case"],
                  "detected": "not_applicable" if u["status"] == "passed" else "unknown", "killer": None,
                  "mutantsTried": 0} for u in run.get("unit") or []]
        exit_code = pair_exit_of(rows, units, False)
        command = self._command(pair)
        doc = {"format": record.FORMAT, "version": record.VERSION, "kind": "mutation", "screen": pair.screen,
               "platform": pair.platform, "tool": {"name": "jsonui-test", "version": __version__},
               "run": {"at": _utc_now(), "durationMs": 0, "command": command, "exit": exit_code},
               "inputs": run["inputs"], "complete": True, "mutants": [], "rows": rows, "unit": units}
        try:
            path = record.write_record(self.store.dir, doc)
        except record.VerifyRecordError as e:
            self._rejected(pair, e)
            return
        _write_state(state_path(self.store.dir, pair.screen, pair.platform),
                     {"format": STATE_FORMAT, "version": STATE_VERSION, "tool": __version__,
                      "operatorSetVersion": mx.OPERATOR_SET_VERSION, "verdictVersion": verdict_version(),
                      "inputsHash": run["inputs"]["hash"], "partial": False,
                      "rowsDone": True, "units": {}, "tests": [], "mutants": {}, "baselineUnstable": False})
        rep.state, rep.record, rep.complete, rep.exit = "written", str(path), True, exit_code
        rep.rows, rep.unit, rep.mutants = _counts(rows), _counts(units), _mutant_counts([])
        self.line(pair, f"rows 0/{len(rows)} detected, unit 0/{len(units)} detected — killed 0, survived 0, "
                        "no_coverage 0, timeout 0, build_error 0, skipped_equivalent 0 — complete")
        self.line(pair, f"wrote {path.name}")


def record_order(d: dict) -> tuple:
    """The order of mutation.json's `mutants` (07 §5.6, 01 §7)."""
    return (d["path"].encode("utf-8"), d["line"], d["column"], d["operator"], d["id"])


def strat_untried_outside(strat: Strategy, selected: set) -> bool:
    return any(it.eligible and it.unit not in selected and not strat.done(it) for it in strat.items)


def _killed_key(key: tuple) -> dict:
    if key[0] == "row":
        return {"method": key[1], "branch": key[2], "also": key[3]}
    return {"target": key[1], "case": key[2]}


def run_mutate(app_dir: Path, options: MutateOptions, progress=None) -> MutateReport:
    """07 §3. Never raises: what cannot start is report.error with exit 2; a signal ends with 128 + its number."""
    say = progress or (lambda _line: None)
    runner = _Run(app_dir, options, say, _say_err)
    held = proc.hold_interrupts()
    saved = proc.trap_interrupts()
    try:
        proc.release_interrupts(held)
        proc.keep_awake("verify mutate")   # 06 §16.4: after the handlers (2.4), before the first pair
        try:
            return runner.main()
        except _CannotStart as e:
            runner.report.error = str(e.args[0])
            runner.report.pairs = []
            runner.report.exit = EXIT_CANNOT_START
            _say_err(f"verify mutate: cannot start — {runner.report.error}")
            return runner.report
        except Exception as e:   # a tool error: report it rather than raise (07 §2.1)
            runner.report.error = f"{type(e).__name__}: {e}"
            _say_err(f"verify mutate: {runner.report.error}")
            for pair in runner._pairs:
                rep = pair.report
                if rep.state in ("ready", "planned") and not (runner.o.dry_run and rep.plan is not None):
                    # reason null: an error of the tool, not one of 2.3's codes (its text is report.error)
                    runner._fail(rep, None, runner.report.error)
                    rep.exit = EXIT_CANNOT_START
                elif id(rep) not in runner._printed and rep.state in ("skipped", "failed", "cached",
                                                                       "not_applicable"):
                    runner._print_state(pair)   # a later platform's pairs: their lines and exit codes still
            runner._finish()
            runner.report.exit = EXIT_CANNOT_START
            return runner.report
    except proc.Interrupted as e:
        runner.report.exit = 128 + int(e.args[0])
        return runner.report
    finally:
        proc.ignore_interrupts(saved)
        proc.kill_live()
        proc.stop_awake()
        proc.restore_interrupts(saved)
