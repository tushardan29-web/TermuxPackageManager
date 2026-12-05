"""Shared storage-analysis data types and vocabulary."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

TIERS = ("safe", "rebuildable", "review", "keep")

CATEGORIES = (
    "temp",
    "cache",
    "build",
    "logs",
    "backup",
    "duplicate",
    "old-version",
    "packages",
    "installer",
    "media",
    "user-file",
    "essential",
    "config",
    "other",
)

USER_CONTENT_DIRS = (
    "Downloads",
    "Documents",
    "Pictures",
    "Movies",
    "Music",
    "Videos",
    "DCIM",
    "Desktop",
)


@dataclass
class StorageItem:
    """One file or directory worth reporting.

    ``tier`` stored in a snapshot is the *base* tier. Age-dependent tiers
    are recomputed by :func:`tpm.storage.rules.effective_tier`.
    """

    path: str
    root: str
    kind: str
    bytes: int
    apparent_bytes: int
    mtime: int
    category: str = "other"
    tier: str = "review"
    reason: str = ""
    flags: Tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "root": self.root,
            "kind": self.kind,
            "bytes": self.bytes,
            "apparent_bytes": self.apparent_bytes,
            "mtime": self.mtime,
            "category": self.category,
            "tier": self.tier,
            "reason": self.reason,
            "flags": list(self.flags),
        }
