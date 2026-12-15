"""The coverage side of each platform's runner (06 §8, §12.2-12.4), for verify run only (07 §12.2).

runners.py is one of mutate's verdict modules, so it imports neither coverage.py nor unexecuted.py, not even inside a
function; their read_coverage and arms live here, and only run.py imports this. Moved from runners.py without change.
A runner that is none of the three (a test's) keeps its own methods, which are called instead.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import coverage, runners, unexecuted


def _web_read(runner, job, execution, ctx):
    return coverage.read_web(Path(job.out), ctx)


def _web_arms(runner, job, cov, file_coverage, path, source, extents):
    return unexecuted.web_arms(path, source, file_coverage.raw)


def _android_read(runner, job, execution, ctx):
    state = execution.state or {}
    result = coverage.read_android(job.out, ctx, exec_path=state.get("exec"), exec_found=state.get("exec_found"))
    job.notes.extend(getattr(result, "notes", []))   # "jacoco: <n> source file(s) could not be resolved"
    return result


def _android_arms(runner, job, cov, file_coverage, path, source, extents):
    return unexecuted.android_arms(path, source, file_coverage.raw, extents)


def _ios_read(runner, job, execution, ctx):
    t0 = time.monotonic()
    try:
        return coverage.read_ios((execution.state or {}).get("derivedData") or runner.derived_data, job.out, ctx)
    finally:
        execution.duration_ms += int((time.monotonic() - t0) * 1000)   # the llvm-cov export (06 §14.2)


def _ios_arms(runner, job, cov, file_coverage, path, source, extents):
    return unexecuted.ios_arms(path, source, file_coverage.raw)


_BY_CLASS = {
    runners.WebRunner: (_web_read, _web_arms),
    runners.AndroidRunner: (_android_read, _android_arms),
    runners.IosRunner: (_ios_read, _ios_arms),
}


def read_coverage(runner, job, execution, ctx):
    impl = _BY_CLASS.get(type(runner))
    return impl[0](runner, job, execution, ctx) if impl else runner.read_coverage(job, execution, ctx)


def arms(runner, job, cov, file_coverage, path, source, extents):
    impl = _BY_CLASS.get(type(runner))
    return impl[1](runner, job, cov, file_coverage, path, source, extents) if impl else \
        runner.arms(job, cov, file_coverage, path, source, extents)
