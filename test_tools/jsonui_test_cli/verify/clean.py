"""`jsonui-test verify clean` (06 §2.6): remove the iOS DerivedData `verify run` keeps (06 §6.8).

Without --all, <base>/<store key>/_ios-derived/<tree id>/ of the app at the current directory; with --all, every
<16 hex>/_ios-derived/<16 hex>/ under <base>. Records, locks and _ios-packages are kept. Each folder is removed only
while its iOS tree lock (06 §15.2) is held, tried once without waiting.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import proc, record
from .runners import _HEX16, is_kept_derived_dir, kept_derived_dir, remove_kept_derived

EXIT_OK, EXIT_CANNOT = 0, 2


@dataclass
class CleanResult:
    removed: list = field(default_factory=list)   # [(path, bytes)]
    lines: list = field(default_factory=list)      # the text output, the last line `verify clean: exit <n>` added later
    exit: int = EXIT_OK


def _size(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _targets(app_dir: Path, all_apps: bool) -> list[Path]:
    base = record.verify_base()
    if not all_apps:
        d = kept_derived_dir(app_dir)
        return [d] if d.is_dir() else []
    out = []
    try:
        stores = sorted(p for p in base.iterdir() if _HEX16.fullmatch(p.name) and p.is_dir() and not p.is_symlink())
    except OSError:
        return []
    for store in stores:
        kept = store / "_ios-derived"
        try:
            out += sorted(p for p in kept.iterdir() if p.is_dir() and is_kept_derived_dir(p))
        except OSError:
            pass
    return out


def clean(app_dir, all_apps: bool) -> CleanResult:
    res = CleanResult()
    if not all_apps:
        try:
            record.locate_store(app_dir)
        except record.VerifyStoreError as e:
            res.lines.append(f"verify clean: {e}")
            res.exit = EXIT_CANNOT
            return res
    base = record.verify_base()
    for d in _targets(Path(app_dir), all_apps):
        try:
            with proc.lock(base, f"tree-{d.name}-ios.lock", 0):
                size = _size(d)
                remove_kept_derived(d)
        except proc.LockBusy as e:
            res.lines.append(f"verify clean: {e}")
            res.exit = EXIT_CANNOT
            continue
        except OSError as e:
            res.lines.append(f"verify clean: could not remove {d}: {e.strerror or e}")
            res.exit = EXIT_CANNOT
            continue
        res.removed.append((str(d), size))
        res.lines.append(f"verify clean: removed {d} ({size / (1024 * 1024):.1f} MiB)")
    if not res.removed and res.exit == EXIT_OK:
        res.lines.append("verify clean: nothing to remove")
    return res


def to_json(res: CleanResult) -> dict:
    return {"format": "jsonui-verify-clean", "version": 1,
            "removed": [{"path": p, "bytes": b} for p, b in res.removed], "exit": res.exit}
