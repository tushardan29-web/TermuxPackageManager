"""Filtering, sorting, and summarising storage snapshots."""

from __future__ import annotations

import os
import time
from typing import Iterable, Optional

from .models import StorageItem
from .rules import effective_tier


def _age_days(item: StorageItem, now: int) -> float:
    return max(0, now - int(item.mtime or 0)) / 86400.0


def enrich(item: StorageItem, now: Optional[int] = None) -> dict:
    now = int(now if now is not None else time.time())
    data = item.to_dict()
    data["tier"] = effective_tier(item, now=now)
    data["age_days"] = round(_age_days(item, now), 1)
    return data


def analyze(items: Iterable[StorageItem],
            category: Optional[str] = None,
            tier: Optional[str] = None,
            search: Optional[str] = None,
            min_size: int = 0,
            older_than_days: Optional[float] = None,
            sort: str = "size",
            limit: Optional[int] = None,
            user_files: bool = False,
            suggestions: bool = False,
            now: Optional[int] = None) -> list[StorageItem]:
    """Return items matching the filters, with age tiers applied live."""
    now = int(now if now is not None else time.time())
    categories = {c.strip() for c in category.split(",")} if category else None
    term = (search or "").lower()

    include_user = user_files or suggestions
    out = []
    for item in items:
        eff = effective_tier(item, now=now)
        if categories is not None:
            if item.category not in categories:
                continue
        elif item.category == "user-file" and not include_user:
            continue
        if tier and eff != tier:
            continue
        if term and term not in item.path.lower() and \
                term not in (item.reason or "").lower():
            continue
        if int(item.bytes or 0) < int(min_size or 0):
            continue
        if older_than_days is not None and \
                _age_days(item, now) < float(older_than_days):
            continue
        out.append(item)

    if sort == "name":
        out.sort(key=lambda i: i.path.lower())
    elif sort == "age":
        out.sort(key=lambda i: int(i.mtime or 0))
    elif sort == "category":
        out.sort(key=lambda i: (i.category, -int(i.bytes or 0)))
    else:
        out.sort(key=lambda i: -int(i.bytes or 0))
    if limit is not None:
        out = out[:max(0, int(limit))]
    return out


def summarize(items: Iterable[StorageItem],
              now: Optional[int] = None) -> dict:
    """Totals by category/tier plus a segregated user-files bucket."""
    now = int(now if now is not None else time.time())
    total = 0
    categories = {}
    tiers = {}
    user = {"bytes": 0, "count": 0, "areas": {}}
    reclaimable = 0
    file_count = 0
    for item in items:
        if item.kind == "dir":
            continue
        size = int(item.bytes or 0)
        total += size
        file_count += 1
        cat = item.category or "other"
        bucket = categories.setdefault(cat, {"bytes": 0, "count": 0})
        bucket["bytes"] += size
        bucket["count"] += 1
        eff = effective_tier(item, now=now)
        tbucket = tiers.setdefault(eff, {"bytes": 0, "count": 0})
        tbucket["bytes"] += size
        tbucket["count"] += 1
        if eff in ("safe", "rebuildable"):
            reclaimable += size
        if cat == "user-file":
            user["bytes"] += size
            user["count"] += 1
            rel = os.path.relpath(item.path, item.root)
            area = rel.split(os.sep)[0] if rel else "."
            abucket = user["areas"].setdefault(area, {"bytes": 0, "count": 0})
            abucket["bytes"] += size
            abucket["count"] += 1
    return {
        "total_bytes": total,
        "file_count": file_count,
        "categories": categories,
        "tiers": tiers,
        "user_files": user,
        "reclaimable_bytes": reclaimable,
    }
