"""Cached storage snapshots backed by SQLite."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Optional, Sequence

from .models import StorageItem


def options_hash(roots: Sequence[str], options: dict) -> str:
    payload = {
        "roots": sorted(str(r) for r in roots),
        "options": options or {},
    }
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:20]


def save_snapshot(db, items: Sequence[StorageItem], roots: Sequence[str],
                  options: dict, started_at: Optional[int] = None,
                  now: Optional[int] = None) -> str:
    now = int(now if now is not None else time.time())
    started_at = int(started_at if started_at is not None else now)
    scan_id = uuid.uuid4().hex
    total = sum(int(i.bytes or 0) for i in items if i.kind == "file")
    db.save_storage_scan(
        scan_id, roots, options_hash(roots, options), started_at, now,
        total, len(items))
    db.save_storage_items(scan_id, items)
    db.prune_storage_scans(keep=5)
    return scan_id


def load_snapshot(db, roots: Sequence[str], options: dict,
                  max_age: int = 600,
                  now: Optional[int] = None,
                  ) -> Optional[tuple[str, list[StorageItem]]]:
    row = db.load_storage_scan(options_hash(roots, options))
    if row is None:
        return None
    now = int(now if now is not None else time.time())
    if max_age is not None and max_age >= 0:
        finished = int(row["finished_at"] or 0)
        if finished and now - finished > max_age:
            return None
    items = []
    for r in db.load_storage_items(row["scan_id"]):
        try:
            flags = tuple(json.loads(r["flags"] or "[]"))
        except (TypeError, ValueError):
            flags = ()
        items.append(StorageItem(
            path=r["path"],
            root=r["root"] or "",
            kind=r["kind"] or "file",
            bytes=int(r["bytes"] or 0),
            apparent_bytes=int(r["apparent_bytes"] or 0),
            mtime=int(r["mtime"] or 0),
            category=r["category"] or "other",
            tier=r["tier"] or "review",
            reason=r["reason"] or "",
            flags=flags,
        ))
    return row["scan_id"], items
