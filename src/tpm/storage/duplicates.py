"""Content-based duplicate detection.

Size grouping first, then a head/middle/tail sample hash, then a full hash.
Only candidates that survive all three stages are read completely. Read-only.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from .models import StorageItem

SAMPLE = 16 * 1024
CHUNK = 1024 * 1024
COPY_MARKERS = ("(1)", "- copy", " copy", ".bak", ".old", "~")


@dataclass
class DuplicateGroup:
    digest: str
    size: int
    keep: StorageItem
    copies: list[StorageItem] = field(default_factory=list)

    @property
    def reclaimable_bytes(self) -> int:
        return int(self.size) * len(self.copies)

    def to_dict(self) -> dict:
        return {
            "digest": self.digest,
            "size": self.size,
            "keep": self.keep.to_dict(),
            "copies": [c.to_dict() for c in self.copies],
            "reclaimable_bytes": self.reclaimable_bytes,
        }


def _is_copy_name(path: str) -> bool:
    lower = os.path.basename(path).lower()
    return any(m in lower for m in COPY_MARKERS)


def choose_keep(items: Iterable[StorageItem]) -> StorageItem:
    """Pick the copy to keep: user content first, then oldest, shortest path."""
    return min(items, key=lambda i: (
        0 if i.category == "user-file" else 1,
        int(i.mtime or 0),
        len(i.path),
        1 if _is_copy_name(i.path) else 0,
        i.path,
    ))


def _sample_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        if size <= SAMPLE * 3:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
            return h.hexdigest()
        offsets = (0, max(0, size // 2 - SAMPLE // 2), max(0, size - SAMPLE))
        for offset in offsets:
            f.seek(offset)
            h.update(f.read(SAMPLE))
    return h.hexdigest()


def _full_hash(path: str) -> str:
    h = hashlib.blake2b(digest_size=32)
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _hardlink_key(path: str):
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if st.st_nlink > 1:
        return (st.st_dev, st.st_ino)
    return None


def find_duplicates(items: Iterable[StorageItem], min_size: int = 1024 * 1024,
                    progress=None,
                    cancel: Optional[Callable[[], bool]] = None,
                    ) -> list[DuplicateGroup]:
    """Return duplicate groups sorted by reclaimable bytes (read-only)."""
    candidates = []
    seen_links = set()
    for item in items:
        if getattr(item, "kind", "file") != "file":
            continue
        if int(item.bytes or 0) < min_size:
            continue
        if item.category in ("essential", "packages", "config"):
            continue
        if not os.path.isfile(item.path) or os.path.islink(item.path):
            continue
        key = _hardlink_key(item.path)
        if key is not None:
            if key in seen_links:
                continue
            seen_links.add(key)
        candidates.append(item)

    by_size = {}
    for item in candidates:
        by_size.setdefault(int(item.bytes), []).append(item)

    by_sample = {}
    for size, group in by_size.items():
        if len(group) < 2:
            continue
        for item in group:
            if cancel is not None and cancel():
                return []
            try:
                digest = _sample_hash(item.path, size)
            except OSError:
                continue
            if progress is not None:
                progress.add(files=1, current=item.path)
            by_sample.setdefault((size, digest), []).append(item)

    groups = []
    for (size, _), group in by_sample.items():
        if len(group) < 2:
            continue
        by_full = {}
        for item in group:
            if cancel is not None and cancel():
                break
            try:
                digest = _full_hash(item.path)
            except OSError:
                continue
            if progress is not None:
                progress.add(files=1, current=item.path)
            by_full.setdefault(digest, []).append(item)
        for digest, matches in by_full.items():
            if len(matches) < 2:
                continue
            keep = choose_keep(matches)
            copies = [m for m in matches if m is not keep]
            groups.append(DuplicateGroup(
                digest=digest, size=int(keep.bytes or size), keep=keep,
                copies=copies))
    groups.sort(key=lambda g: -g.reclaimable_bytes)
    return groups
