"""Fast, safe filesystem walker.

Never follows symlinks, never crosses a device boundary, counts a hardlink
once, and tolerates unreadable entries. Progress is thread-safe so a TUI can
render it from the main thread while workers scan.
"""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable, Optional, Sequence


@dataclass
class WalkEntry:
    path: str
    root: str
    kind: str
    size: int
    apparent_size: int
    mtime: int
    dev: int
    ino: int


class ScanProgress:
    """Thread-safe scan counters."""

    def __init__(self):
        self._lock = threading.Lock()
        self.dirs = 0
        self.files = 0
        self.bytes = 0
        self.skipped = 0
        self.errors = 0
        self.current = ""
        self.done = False

    def add(self, dirs=0, files=0, nbytes=0, skipped=0, errors=0,
            current=None):
        with self._lock:
            self.dirs += dirs
            self.files += files
            self.bytes += nbytes
            self.skipped += skipped
            self.errors += errors
            if current is not None:
                self.current = current

    def finish(self):
        with self._lock:
            self.done = True

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "dirs": self.dirs,
                "files": self.files,
                "bytes": self.bytes,
                "skipped": self.skipped,
                "errors": self.errors,
                "current": self.current,
                "done": self.done,
            }


def _on_disk_size(st):
    """Return on-disk bytes, falling back to apparent size."""
    blocks = getattr(st, "st_blocks", 0) or 0
    if blocks:
        return blocks * 512
    return st.st_size


def _record_entry(entry, root, st, kind, seen, lock, progress):
    key = (st.st_dev, st.st_ino)
    with lock:
        if key in seen:
            progress.add(skipped=1)
            return None
        seen.add(key)
    return WalkEntry(
        path=entry.path,
        root=root,
        kind=kind,
        size=_on_disk_size(st),
        apparent_size=st.st_size,
        mtime=int(st.st_mtime),
        dev=st.st_dev,
        ino=st.st_ino,
    )


def _scan_subtree(top, root, root_dev, progress, exclude, seen, lock):
    """Scan one top-level subtree. Returns (files, dirs)."""
    files = []
    dirs = []
    try:
        top_st = os.stat(top, follow_symlinks=False)
        dirs.append(WalkEntry(
            path=top, root=root, kind="dir", size=0, apparent_size=0,
            mtime=int(top_st.st_mtime), dev=top_st.st_dev,
            ino=top_st.st_ino))
    except OSError:
        progress.add(errors=1)
        return files, dirs
    stack = [top]
    while stack:
        current = stack.pop()
        progress.add(dirs=1, current=current)
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if exclude is not None:
                        try:
                            if exclude(entry.path):
                                progress.add(skipped=1)
                                continue
                        except Exception:
                            pass
                    try:
                        if entry.is_symlink():
                            progress.add(skipped=1)
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        progress.add(errors=1)
                        continue
                    if st.st_dev != root_dev:
                        progress.add(skipped=1)
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        is_file = entry.is_file(follow_symlinks=False)
                    except OSError:
                        progress.add(errors=1)
                        continue
                    if is_dir:
                        dirs.append(WalkEntry(
                            path=entry.path, root=root, kind="dir", size=0,
                            apparent_size=0, mtime=int(st.st_mtime),
                            dev=st.st_dev, ino=st.st_ino))
                        stack.append(entry.path)
                    elif is_file:
                        item = _record_entry(
                            entry, root, st, "file", seen, lock, progress)
                        if item is not None:
                            files.append(item)
                            progress.add(files=1, nbytes=item.size)
        except OSError:
            progress.add(errors=1)
            continue
    return files, dirs


def _aggregate_dirs(root, dir_entries, file_entries):
    """Add file sizes to each ancestor directory under root."""
    by_path = {d.path: d for d in dir_entries}
    root_prefix = root.rstrip(os.sep) + os.sep
    for f in file_entries:
        parent = os.path.dirname(f.path)
        while parent and parent != root and parent.startswith(root_prefix):
            d = by_path.get(parent)
            if d is not None:
                d.size += f.size
                d.apparent_size += f.apparent_size
            parent = os.path.dirname(parent)


def walk_roots(root_paths: Sequence[str],
               progress: Optional[ScanProgress] = None,
               workers: int = 8,
               exclude: Optional[Callable[[str], bool]] = None,
               ) -> list[WalkEntry]:
    """Walk each root and return file + directory entries.

    Roots are canonicalized once. Symlinks inside a root are skipped, entries
    on a different device are skipped, and a hardlink is counted once.
    """
    progress = progress or ScanProgress()
    try:
        all_entries = []
        seen = set()
        lock = threading.Lock()
        for raw_root in root_paths:
            try:
                root = os.path.realpath(raw_root)
                root_st = os.stat(root)
            except OSError:
                progress.add(errors=1)
                continue
            if not os.path.isdir(root):
                progress.add(errors=1)
                continue
            progress.add(dirs=1, current=root)
            if exclude is not None:
                try:
                    if exclude(root):
                        progress.add(skipped=1)
                        continue
                except Exception:
                    pass
            try:
                top_entries = list(os.scandir(root))
            except OSError:
                progress.add(errors=1)
                continue

            root_files = []
            root_dirs = []
            subtrees = []
            for entry in top_entries:
                if exclude is not None:
                    try:
                        if exclude(entry.path):
                            progress.add(skipped=1)
                            continue
                    except Exception:
                        pass
                try:
                    if entry.is_symlink():
                        progress.add(skipped=1)
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    progress.add(errors=1)
                    continue
                if st.st_dev != root_st.st_dev:
                    progress.add(skipped=1)
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        subtrees.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        item = _record_entry(
                            entry, root, st, "file", seen, lock, progress)
                        if item is not None:
                            root_files.append(item)
                            progress.add(files=1, nbytes=item.size)
                except OSError:
                    progress.add(errors=1)

            if subtrees:
                with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                    futures = [
                        pool.submit(_scan_subtree, path, root,
                                    root_st.st_dev, progress, exclude,
                                    seen, lock)
                        for path in subtrees]
                    for fut in as_completed(futures):
                        try:
                            sub_files, sub_dirs = fut.result()
                        except Exception:
                            progress.add(errors=1)
                            continue
                        root_files.extend(sub_files)
                        root_dirs.extend(sub_dirs)

            _aggregate_dirs(root, root_dirs, root_files)
            all_entries.extend(root_files)
            all_entries.extend(root_dirs)
        return all_entries
    finally:
        progress.finish()
