"""Conservative old-version detection for common version managers."""

from __future__ import annotations

import os
from typing import Iterable

from .models import StorageItem

VERSION_MANAGERS = (
    ("rustup", (".rustup", "toolchains")),
    ("nvm", (".nvm", "versions", "node")),
    ("pyenv", (".pyenv", "versions")),
    ("rbenv", (".rbenv", "versions")),
    ("go", ("go", "pkg", "mod")),
)


def _tail_matches(path, parts):
    normalized = os.path.normpath(path).replace(os.sep, "/")
    tail = normalized.split("/")[-len(parts):]
    return tail == list(parts)


def _active_target(parent):
    for name in ("current", "default"):
        candidate = os.path.join(parent, name)
        if os.path.islink(candidate):
            try:
                return os.path.realpath(candidate)
            except OSError:
                continue
    return None


def find_old_versions(items: Iterable[StorageItem],
                      now=None) -> list[StorageItem]:
    """Return inactive version directories (read-only, never preselects)."""
    groups = {}
    for item in items:
        if getattr(item, "kind", "file") != "dir":
            continue
        parent = os.path.dirname(item.path)
        for label, parts in VERSION_MANAGERS:
            if _tail_matches(parent, parts):
                groups.setdefault((label, parent), []).append(item)
                break

    out = []
    for (label, parent), group in groups.items():
        if len(group) < 2:
            continue
        active = _active_target(parent)
        keep = None
        if active:
            for item in group:
                if os.path.realpath(item.path) == active:
                    keep = item
                    break
        if keep is None:
            keep = max(group, key=lambda i: int(i.mtime or 0))
        for item in group:
            if item is keep:
                continue
            out.append(StorageItem(
                path=item.path, root=item.root, kind="dir",
                bytes=item.bytes, apparent_bytes=item.apparent_bytes,
                mtime=item.mtime, category="old-version", tier="review",
                reason=(f"inactive {label} version; keeping "
                        f"{os.path.basename(keep.path)}"),
                flags=("old-version",)))
    out.sort(key=lambda i: -int(i.bytes or 0))
    return out
