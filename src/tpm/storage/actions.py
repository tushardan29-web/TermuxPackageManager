"""Plan, re-check, and execute storage changes safely.

Permanent deletion is allowed only for safe/rebuildable items. Everything
else is quarantined so it can be restored. Every change is re-checked and
written to an audit log.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Sequence

from .models import StorageItem
from .rules import effective_tier, is_protected, is_within

CHUNK = 1024 * 1024


def default_data_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or \
        os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "tpm")


def default_quarantine_root() -> str:
    return os.path.join(default_data_dir(), "quarantine")


def default_audit_path() -> str:
    return os.path.join(default_data_dir(), "audit.jsonl")


@dataclass
class PlannedAction:
    item: StorageItem
    method: str = "quarantine"
    note: str = ""


@dataclass
class ActionResult:
    dry_run: bool = True
    done: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    bytes: int = 0
    action_id: str = ""

    def to_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "done": self.done,
            "skipped": self.skipped,
            "errors": self.errors,
            "bytes": self.bytes,
            "action_id": self.action_id,
        }


def _root_label(item: StorageItem) -> str:
    home = os.path.abspath(os.path.expanduser("~"))
    prefix = os.environ.get("PREFIX")
    if os.path.abspath(item.root) == home:
        return "home"
    if prefix and os.path.abspath(item.root) == os.path.abspath(prefix):
        return "prefix"
    return "root"


def build_plan(items: Iterable[StorageItem],
               allow_permanent_tiers: Sequence[str] = ("safe",
                                                       "rebuildable"),
               now: Optional[int] = None) -> list[PlannedAction]:
    now = int(now if now is not None else time.time())
    plan = []
    for item in items:
        if item.kind not in ("file", "dir"):
            plan.append(PlannedAction(item, "skip", "unsupported item"))
            continue
        if not is_within(item.path, item.root):
            plan.append(PlannedAction(item, "skip", "outside root"))
            continue
        if is_protected(item.path, [item.root]):
            plan.append(PlannedAction(item, "skip", "protected path"))
            continue
        if item.category == "user-file":
            if item.kind == "dir":
                plan.append(PlannedAction(
                    item, "skip",
                    "user content directory is never moved as a whole"))
            else:
                plan.append(PlannedAction(
                    item, "quarantine", "user content; quarantine only"))
            continue
        tier = effective_tier(item, now=now)
        if tier in allow_permanent_tiers:
            plan.append(PlannedAction(item, "delete", "regenerable"))
        else:
            plan.append(PlannedAction(
                item, "quarantine", f"{tier} item; quarantine"))
    return plan


def _disk_size(st) -> int:
    blocks = getattr(st, "st_blocks", 0) or 0
    return blocks * 512 if blocks else st.st_size


def recheck(item: StorageItem) -> tuple[bool, str]:
    """Verify an item is still exactly what the snapshot described."""
    path = item.path
    if not os.path.lexists(path):
        return False, "path no longer exists"
    try:
        if os.path.islink(path):
            return False, "path is now a symlink"
        st = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        return False, f"stat failed: {exc}"
    if not is_within(path, item.root):
        return False, "outside root"
    if is_protected(path, [item.root]):
        return False, "protected path"
    if int(st.st_mtime) != int(item.mtime or 0):
        return False, "modification time changed"
    if item.kind == "file":
        if _disk_size(st) != int(item.bytes or 0) or \
                st.st_size != int(item.apparent_bytes or 0):
            return False, "size changed"
    return True, ""


def _hash_file(path: str) -> str:
    h = hashlib.blake2b(digest_size=32)
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _tree_signature(path: str) -> tuple[int, int]:
    count = 0
    total = 0
    for base, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if not os.path.islink(
            os.path.join(base, d))]
        for name in files:
            full = os.path.join(base, name)
            if os.path.islink(full):
                continue
            st = os.stat(full, follow_symlinks=False)
            count += 1
            total += st.st_size
    return count, total


def _verify_copy(src: str, dst: str) -> bool:
    if os.path.isdir(src):
        if _tree_signature(src) != _tree_signature(dst):
            return False
        for base, _, files in os.walk(src):
            for name in files:
                full = os.path.join(base, name)
                rel = os.path.relpath(full, src)
                other = os.path.join(dst, rel)
                if not os.path.isfile(other):
                    return False
                if _hash_file(full) != _hash_file(other):
                    return False
        return True
    return os.path.getsize(src) == os.path.getsize(dst) and \
        _hash_file(src) == _hash_file(dst)


def _move(src: str, dst: str) -> None:
    parent = os.path.dirname(dst)
    os.makedirs(parent, exist_ok=True)
    try:
        os.rename(src, dst)
        return
    except OSError:
        pass
    if os.path.isdir(src):
        shutil.copytree(src, dst, symlinks=True)
        if not _verify_copy(src, dst):
            shutil.rmtree(dst, ignore_errors=True)
            raise OSError(f"copy verification failed: {src}")
        shutil.rmtree(src)
    else:
        shutil.copy2(src, dst)
        _fsync(dst)
        if not _verify_copy(src, dst):
            os.remove(dst)
            raise OSError(f"copy verification failed: {src}")
        os.remove(src)


def _fsync(path: str) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _append_manifest(action_dir: str, entry: dict) -> None:
    manifest = os.path.join(action_dir, "manifest.json")
    data = []
    if os.path.exists(manifest):
        try:
            with open(manifest) as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = []
    data.append(entry)
    with open(manifest, "w") as f:
        json.dump(data, f, indent=2)


def _unique_dest(dest: str) -> str:
    if not os.path.lexists(dest):
        return dest
    n = 1
    while True:
        candidate = f"{dest}~{n}"
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def quarantine_item(item: StorageItem, action_id: str,
                    quarantine_root: Optional[str] = None) -> str:
    root = quarantine_root or default_quarantine_root()
    rel = os.path.relpath(item.path, item.root)
    dest = _unique_dest(os.path.join(
        root, action_id, _root_label(item), rel))
    _move(item.path, dest)
    _append_manifest(os.path.join(root, action_id), {
        "original": os.path.abspath(item.path),
        "root": os.path.abspath(item.root),
        "dest": os.path.abspath(dest),
        "size": int(item.bytes or 0),
        "mtime": int(item.mtime or 0),
    })
    return dest


def _audit(record: dict, audit_path: Optional[str] = None) -> None:
    path = audit_path or default_audit_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except OSError:
        pass


def execute_plan(plan: Sequence[PlannedAction],
                 dry_run: bool = True,
                 confirm: Optional[Callable[[list], bool]] = None,
                 quarantine_root: Optional[str] = None,
                 audit_path: Optional[str] = None,
                 action_id: Optional[str] = None,
                 ) -> ActionResult:
    """Execute a plan. Dry-run unless explicitly asked and confirmed."""
    result = ActionResult(dry_run=dry_run)
    result.action_id = action_id or (
        time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
    actionable = [a for a in plan if a.method in ("delete", "quarantine")]
    if not dry_run:
        if confirm is None or not confirm(plan):
            result.errors.append("confirmation refused; nothing changed")
            return result
    for action in plan:
        item = action.item
        if action.method == "skip":
            result.skipped.append({"path": item.path, "reason": action.note})
            continue
        ok, reason = recheck(item)
        if not ok:
            result.skipped.append({"path": item.path, "reason": reason})
            _audit({"ts": int(time.time()), "action": action.method,
                    "path": item.path, "result": "skipped",
                    "detail": reason, "action_id": result.action_id},
                   audit_path)
            continue
        if dry_run:
            result.done.append({"path": item.path,
                                "method": action.method,
                                "bytes": int(item.bytes or 0)})
            result.bytes += int(item.bytes or 0)
            continue
        try:
            if action.method == "delete":
                if os.path.isdir(item.path):
                    shutil.rmtree(item.path)
                else:
                    os.remove(item.path)
                detail = "deleted"
            else:
                dest = quarantine_item(item, result.action_id,
                                       quarantine_root=quarantine_root)
                detail = f"quarantined to {dest}"
            result.done.append({"path": item.path,
                                "method": action.method,
                                "bytes": int(item.bytes or 0),
                                "detail": detail})
            result.bytes += int(item.bytes or 0)
            _audit({"ts": int(time.time()), "action": action.method,
                    "path": item.path, "result": "ok", "detail": detail,
                    "action_id": result.action_id}, audit_path)
        except OSError as exc:
            result.errors.append({"path": item.path, "error": str(exc)})
            _audit({"ts": int(time.time()), "action": action.method,
                    "path": item.path, "result": "error",
                    "detail": str(exc), "action_id": result.action_id},
                   audit_path)
    return result


def list_quarantine(quarantine_root: Optional[str] = None) -> list[dict]:
    root = quarantine_root or default_quarantine_root()
    out = []
    if not os.path.isdir(root):
        return out
    for action_id in sorted(os.listdir(root)):
        manifest = os.path.join(root, action_id, "manifest.json")
        if not os.path.isfile(manifest):
            continue
        try:
            with open(manifest) as f:
                entries = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({"action_id": action_id, "entries": entries})
    return out


def restore_action(action_id: str, quarantine_root: Optional[str] = None,
                   audit_path: Optional[str] = None) -> ActionResult:
    root = quarantine_root or default_quarantine_root()
    action_dir = os.path.join(root, action_id)
    manifest = os.path.join(action_dir, "manifest.json")
    result = ActionResult(dry_run=False, action_id=action_id)
    if not os.path.isfile(manifest):
        result.errors.append(f"no such quarantine action: {action_id}")
        return result
    with open(manifest) as f:
        entries = json.load(f)
    for entry in entries:
        original = entry["original"]
        dest = entry["dest"]
        original_root = entry.get("root") or os.path.dirname(original)
        if not is_within(original, original_root):
            result.errors.append(f"refusing outside-root restore: {original}")
            continue
        if os.path.lexists(original):
            result.errors.append(f"target exists: {original}")
            continue
        if not os.path.lexists(dest):
            result.errors.append(f"quarantined item missing: {dest}")
            continue
        try:
            _move(dest, original)
            result.done.append({"path": original, "method": "restore",
                                "bytes": int(entry.get("size") or 0)})
            result.bytes += int(entry.get("size") or 0)
            _audit({"ts": int(time.time()), "action": "restore",
                    "path": original, "result": "ok",
                    "detail": f"from {dest}", "action_id": action_id},
                   audit_path)
        except OSError as exc:
            result.errors.append({"path": original, "error": str(exc)})
    try:
        if not os.listdir(action_dir):
            os.rmdir(action_dir)
        else:
            os.remove(manifest)
    except OSError:
        pass
    return result
