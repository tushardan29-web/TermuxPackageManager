"""Shared snapshot builder used by CLI and TUI."""

from __future__ import annotations

import os
import time
from typing import Optional, Sequence

from ..environment import detect_environment
from .index import load_snapshot, save_snapshot
from .models import StorageItem
from .rules import classify
from .walker import ScanProgress, WalkEntry, walk_roots


def default_roots() -> list[str]:
    home = os.path.expanduser("~")
    roots = [home]
    env = detect_environment()
    if env.get("termux"):
        prefix = env.get("prefix")
        if prefix and os.path.isdir(prefix) and prefix not in roots:
            roots.append(prefix)
    return roots


def _to_item(entry: WalkEntry, now: int) -> StorageItem:
    category, tier, reason = classify(entry, now=now)
    return StorageItem(
        path=entry.path,
        root=entry.root,
        kind=entry.kind,
        bytes=entry.size,
        apparent_bytes=entry.apparent_size,
        mtime=entry.mtime,
        category=category,
        tier=tier,
        reason=reason,
    )


def build_snapshot(db, roots: Optional[Sequence[str]] = None,
                   options: Optional[dict] = None,
                   refresh: bool = False,
                   max_age: int = 600,
                   progress: Optional[ScanProgress] = None,
                   ) -> tuple[str, list[StorageItem], bool]:
    """Return (scan_id, items, was_scanned).

    Uses the cached snapshot unless ``refresh`` is set or it is stale.
    """
    roots = list(roots or default_roots())
    options = options or {"depth": 2}
    if not refresh:
        cached = load_snapshot(db, roots, options, max_age=max_age)
        if cached is not None:
            return cached[0], cached[1], False
    progress = progress or ScanProgress()
    entries = walk_roots(roots, progress=progress)
    now = int(time.time())
    items = [_to_item(e, now) for e in entries]
    scan_id = save_snapshot(db, items, roots, options, now=now)
    return scan_id, items, True
