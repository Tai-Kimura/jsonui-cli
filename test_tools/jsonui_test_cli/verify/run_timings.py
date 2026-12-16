"""verify run: where a pair's time went (06 §6.9, the record's run.phases, --json's screens[].phases and
platforms[].sharedMs).

The run side only: run.py takes the clock around its own steps, and the native commands' span is split afterwards
from what they left behind (their logs and result files) and, on iOS, the build's end the runner hands back in
Execution.state; mutate's verdict modules do not reach this file (07 §12.2).
"""
from __future__ import annotations

import glob
import json
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

#: run.phases (01 §6.1 runPhases), in its order
KEYS = ("prepareMs", "buildMs", "launchMs", "testMs", "afterMs")
#: --json platforms[].sharedMs: the times of a platform that go in no pair
SHARED_KEYS = ("launchOnlyMs", "coverageReportMs")

#: XCTest's suite lines in the xcodebuild log: the time with ms, in this machine's time zone
_SUITE_STARTED = re.compile(r"^Test Suite '[^']+' started at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})")
_SUITE_ENDED = re.compile(r"^Test Suite '[^']+' (?:passed|failed) at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})")


@dataclass
class NativeSplit:
    """Wall times inside the native command; None = not found."""
    build_end: float | None = None
    test_start: float | None = None
    test_end: float | None = None


@dataclass
class Clock:
    """One pair: monotonic for run.py's own steps, and the wall time the native command started, to compare with
    the times of its files."""
    started: float = field(default_factory=time.monotonic)
    native_start: float | None = None        # monotonic
    native_wall: float | None = None         # time.time() when the native command started
    native_end: float | None = None          # monotonic
    not_after_ms: int = 0                    # time after the native command that is no pair's (the launch-only run)
    split: NativeSplit | None = None

    def native_begins(self) -> None:
        self.native_start, self.native_wall = time.monotonic(), time.time()

    def native_ends(self) -> None:
        if self.native_start is not None:
            self.native_end = time.monotonic()


def _ms(seconds: float) -> int | None:
    """A negative time (the clocks disagree) is null (§6.9)."""
    return None if seconds < 0 else int(round(seconds * 1000))


def phases(clock: Clock, now: float | None = None) -> dict:
    """run.phases of the pair, taken at `now` (just before the record is written, or at the pair's end)."""
    now = time.monotonic() if now is None else now
    out = dict.fromkeys(KEYS)
    if clock.native_start is None:
        # no native command was started: all of it was preparing
        out["prepareMs"] = _ms(now - clock.started)
        return out
    out["prepareMs"] = _ms(clock.native_start - clock.started)
    end = clock.native_end if clock.native_end is not None else now
    out["afterMs"] = _ms(now - end - clock.not_after_ms / 1000)
    s = clock.split
    if s is None or s.test_start is None or s.test_end is None:
        return out   # unread, or no test ran: the three inside the native command are null
    w0 = clock.native_wall
    out["testMs"] = _ms(s.test_end - s.test_start)
    if s.build_end is not None:
        out["buildMs"] = _ms(s.build_end - w0)
        out["launchMs"] = _ms(s.test_start - s.build_end)
    else:
        out["buildMs"] = _ms(s.test_start - w0)
    return out


def shared(launch_only_ms: int | None = None, coverage_report_ms: int | None = None) -> dict:
    return {"launchOnlyMs": launch_only_ms, "coverageReportMs": coverage_report_ms}


# --- splitting the native command from what it left ---


def split_native(platform: str, out_dir, execution, job, since: float) -> NativeSplit | None:
    """since: the wall time the native command started. A timing that cannot be read never changes the run."""
    try:
        if platform == "ios":
            return _split_ios(Path(out_dir), execution.state or {}, since)
        if platform == "android":
            return _split_android(job, since)
        if platform == "web":
            return _split_web(Path(out_dir))
    except Exception:   # noqa: BLE001 — the split is only left out
        return None
    return None


def _local(stamp: str) -> float:
    return datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S.%f").timestamp()


def _split_ios(out: Path, state: dict, since: float) -> NativeSplit:
    """The suite lines of the test command's stdout.log, and the build's end from the runner (06 §6.5): a pair that
    ran build-for-testing has its end (state buildEnd); a pair on the run's earlier build ran none, so its build
    ends where the native command started (buildMs 0, and launchMs is test-without-building's start up to the
    first suite)."""
    started = ended = None
    try:
        text = (out / "stdout.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        m = _SUITE_STARTED.match(line)
        if m:
            if started is None:
                started = _local(m.group(1))
            continue
        m = _SUITE_ENDED.match(line)
        if m:
            ended = _local(m.group(1))
    build_end = None
    if isinstance(state.get("buildEnd"), (int, float)):
        build_end = float(state["buildEnd"])
    elif state.get("built") is False:
        build_end = since
    return NativeSplit(build_end=build_end, test_start=started, test_end=ended)


def _gradle_stamp(stamp: str) -> float:
    """The suite's start: `2026-12-16T07:59:56.955Z` (this Gradle) or `2026-12-16T07:59:56`; no zone = UTC
    (06 §20 A5)."""
    text = stamp[:-1] if stamp.endswith("Z") else stamp
    fmt = "%Y-%m-%dT%H:%M:%S.%f" if "." in text else "%Y-%m-%dT%H:%M:%S"
    return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp()


def _split_android(job, since: float) -> NativeSplit:
    from . import runners
    results = Path(job.cfg.cwd) / job.cfg.raw["resultsDir"]
    classes, _reasons = runners.android_classes(job)
    starts, ends = [], []
    for c in classes:
        for p in glob.glob(str(results / f"TEST-{glob.escape(c).replace('[*]', '*')}.xml")):
            if Path(p).stat().st_mtime < since - 1:
                continue   # not written by this command (§6.4 removes the classes' files before it)
            root = ET.parse(p).getroot()
            stamp, took = root.get("timestamp"), root.get("time")
            if not stamp or took is None:
                continue
            start = _gradle_stamp(stamp)
            starts.append(start)
            ends.append(start + float(took))
    if not starts:
        return NativeSplit()
    return NativeSplit(test_start=min(starts), test_end=max(ends))


def _split_web(out: Path) -> NativeSplit:
    doc = json.loads((out / "vitest.json").read_text(encoding="utf-8"))
    files = [r for r in doc.get("testResults") or [] if isinstance(r, dict)]
    starts = [r["startTime"] for r in files if isinstance(r.get("startTime"), (int, float))]
    ends = [r["endTime"] for r in files if isinstance(r.get("endTime"), (int, float))]
    if not starts or not ends:
        return NativeSplit()
    return NativeSplit(test_start=min(starts) / 1000, test_end=max(ends) / 1000)
