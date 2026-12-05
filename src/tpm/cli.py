"""tpm CLI — argparse entry point.

Presentation layer only; all logic lives in the shared core library
(tpm.core, tpm.scanner, tpm.removal, tpm.storage) which the TUI also uses.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time

from . import __version__
from .database import Database
from .dependency.parser import group_satisfied
from .formatter import format_size
from .package.backend import detect_backend
from .removal.simulator import simulate_removal
from .scanner import ensure_fresh, is_stale, run_scan
from .storage.actions import (
    build_plan, execute_plan, list_quarantine, restore_action)
from .storage.analyzer import analyze as analyze_items
from .storage.analyzer import enrich, summarize
from .storage.duplicates import find_duplicates
from .storage.rules import effective_tier
from .storage.scanner import classify_path, detect_caches, largest_dirs, scan_dir_size
from .storage.service import build_snapshot, default_roots
from .storage.versions import find_old_versions
from .storage.walker import ScanProgress
from .validation import validate_package_name

# ---------------------------------------------------------------- colors


class UI:
    """Minimal output abstraction: rich tables on tty, plain otherwise,
    JSON-only mode for --json."""

    def __init__(self, json_mode=False, color=None):
        self.json_mode = json_mode
        self._rich = None
        if not json_mode and sys.stdout.isatty() and (color is not False):
            try:
                from rich.console import Console
                from rich.table import Table
                self._console = Console()
                self._Table = Table
                self._rich = True
            except ImportError:
                self._rich = False
        else:
            self._console = None
            self._rich = False

    def err(self, msg):
        print(f"tpm: error: {msg}", file=sys.stderr)

    def warn(self, msg):
        if not self.json_mode:
            print(f"warning: {msg}", file=sys.stderr)

    def emit_json(self, obj):
        json.dump(obj, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")

    def table(self, headers, rows):
        if self.json_mode:
            return
        if self._rich:
            t = self._Table(show_header=True, header_style="bold")
            for h in headers:
                t.add_column(h)
            for row in rows:
                t.add_row(*[str(c) for c in row])
            self._console.print(t)
        else:
            widths = [max([len(str(h))] + [len(str(r[i])) for r in rows])
                      for i, h in enumerate(headers)] if rows \
                else [len(h) for h in headers]
            print("  ".join(str(h).ljust(w)
                            for h, w in zip(headers, widths)))
            print("─" * sum(w + 2 for w in widths))
            for r in rows:
                print("  ".join(str(c).ljust(w)
                                for c, w in zip(r, widths)))

    def line(self, msg=""):
        if not self.json_mode:
            print(msg)

    def heading(self, title):
        if not self.json_mode:
            print(title)
            print("═" * max(len(title), 36))


# ---------------------------------------------------------------- helpers


def _load(db=None):
    from .core import load_state
    return load_state(db=db or Database())


def _check_backend(ui):
    backend = detect_backend()
    if backend is None:
        ui.err("no supported package manager found (need dpkg-query)")
        sys.exit(1)
    return backend


def _warn_stale(ui, db):
    stale, mtime = is_stale(db)
    if stale:
        ui.warn("system package database changed since last scan "
                "(run `tpm rescan`)")
    return stale


def _classification_rows(state, db):
    rows = []
    for name, row in sorted(state.graph.packages.items()):
        cls, count = state.classification(name)
        label = f"SHARED ×{count}" if cls == "SHARED" else cls
        rows.append((name, format_size(row["installed_size"]), label))
    return rows


# ---------------------------------------------------------------- commands


def cmd_scan(args, ui, db):
    n = run_scan(db=db)
    ui.heading("SCAN COMPLETE")
    ui.line(f"{n} packages indexed")
    return 0


def cmd_list(args, ui, db):
    state = _load(db)
    filters = [f for f in ("explicit", "dependencies", "shared", "orphans")
               if getattr(args, f)]
    by_largest = args.largest

    entries = []
    for name, row in state.graph.packages.items():
        cls, count = state.classification(name)
        entries.append((name, row["installed_size"] or 0, cls, count))

    if "explicit" in filters:
        entries = [e for e in entries if e[2] == "EXPLICIT"]
    if "dependencies" in filters:
        entries = [e for e in entries if e[2] in ("SINGLE-USE", "SHARED")]
    if "shared" in filters:
        entries = [e for e in entries if e[2] == "SHARED"]
    if "orphans" in filters:
        entries = [e for e in entries if e[2] == "ORPHAN"]
    if by_largest:
        entries.sort(key=lambda e: -(e[1] or 0))
    else:
        entries.sort(key=lambda e: -e[1])

    if args.json:
        ui.emit_json([{"name": n, "installed_size": s,
                       "type": c, "rdep_count": k}
                      for n, s, c, k in entries])
        return 0

    ui.heading("PACKAGES")
    ui.table(["NAME", "SIZE", "TYPE"],
             [(n, format_size(s), (f"SHARED ×{k}" if c == "SHARED" else c))
              for n, s, c, k in entries[:200]])
    ui.line(f"\n{len(entries)} packages")
    return 0


def cmd_search(args, ui, db):
    term = args.term.lower()
    state = _load(db)
    hits = []
    for name, row in state.graph.packages.items():
        desc = (row["description"] or "").lower()
        if term in name.lower() or term in desc:
            cls, count = state.classification(name)
            hits.append({"name": name, "description": row["description"],
                         "type": cls})
    if args.json:
        ui.emit_json(hits)
        return 0
    ui.heading(f"SEARCH: {args.term}")
    ui.table(["NAME", "TYPE", "DESCRIPTION"],
             [(h["name"], h["type"], (h["description"] or "")[:60])
              for h in hits[:50]])
    ui.line(f"\n{len(hits)} matches")
    return 0


def cmd_info(args, ui, db):
    name = validate_package_name(args.package)
    state = _load(db)
    entry = db.get_package(name)
    if entry is None:
        ui.err(f"package not indexed: {name} (try `tpm rescan`)")
        return 1
    row = entry["row"]
    g = state.graph

    # Lazy-populate files for accurate count
    if not db.files_populated(name):
        backend = detect_backend()
        if backend:
            file_list = backend.file_list(name)
            db.populate_files(name, file_list)
    file_count = db.file_count(name)

    def dep_lines():
        out = []
        installed_names = set(g.packages)
        for group in g.deps.get(name, []):
            for alt in group.alternatives:
                cls, cnt = g.classify(alt.name, state.explicit,
                                      state.essential) \
                    if alt.name in installed_names else ("MISSING", 0)
                label = f"SHARED ×{cnt}" if cls == "SHARED" else cls
                out.append((alt.name, label))
        return out

    data = {
        "name": name,
        "version": row["version"],
        "architecture": row["architecture"],
        "installed_size_bytes": row["installed_size"],
        "type": state.classify_label(name),
        "essential": bool(row["essential"]),
        "priority": row["priority"],
        "description": row["description"],
        "dependencies": [{"name": n, "type": t} for n, t in dep_lines()],
        "reverse_dependencies": g.direct_rdeps(name),
        "recursive_reverse_dependencies": g.recursive_rdeps(name),
        "file_count_indexed": file_count,
    }
    if args.json:
        ui.emit_json(data)
        return 0

    ui.heading(name.upper())
    ui.line(f"Version:             {row['version']}")
    ui.line(f"Architecture:        {row['architecture']}")
    ui.line(f"Installed size:      {format_size(row['installed_size'])}")
    ui.line(f"Type:                {data['type']}"
            + ("  [ESSENTIAL]" if row["essential"] else ""))
    ui.line(f"Files indexed:       {file_count}")

    deps = data["dependencies"]
    ui.line(f"\nDependencies ({len(deps)}):")
    for d in deps:
        ui.line(f"  {d['name']:<30} {d['type']}")
    rdeps = g.direct_rdeps(name)
    ui.line(f"\nReverse dependencies ({len(rdeps)}):")
    for rd in rdeps[:40]:
        ui.line(f"  {rd}")
    if len(rdeps) > 40:
        ui.line(f"  ... and {len(rdeps) - 40} more")
    return 0


def cmd_deps(args, ui, db):
    name = validate_package_name(args.package)
    state = _load(db)
    g = state.graph
    if name not in g.packages:
        ui.err(f"not installed: {name}")
        return 1
    names = g.recursive_deps(name) if args.recursive else g.direct_deps(name)
    if args.json:
        ui.emit_json({"package": name, "recursive": bool(args.recursive),
                      "dependencies": names})
        return 0
    mode = "RECURSIVE DEPENDENCIES" if args.recursive else "DEPENDENCIES"
    ui.heading(f"{mode}: {name}")
    for n in names:
        label = state.classify_label(n)
        ui.line(f"  {n:<32} [{label}]")
    if not names:
        ui.line("  (none)")
    return 0


def cmd_rdeps(args, ui, db):
    name = validate_package_name(args.package)
    state = _load(db)
    g = state.graph
    if name not in g.packages:
        ui.err(f"not installed: {name}")
        return 1
    names = g.recursive_rdeps(name) if args.recursive else g.direct_rdeps(name)
    if args.json:
        ui.emit_json({"package": name, "recursive": bool(args.recursive),
                      "required_by": names,
                      "count": len(names)})
        return 0
    mode = "REQUIRED BY (RECURSIVE)" if args.recursive else "REQUIRED BY"
    ui.heading(f"{mode}: {name}")
    for n in names:
        ui.line(f"  {n}")
    if not names:
        ui.line("  (nothing — orphan candidate)")
    else:
        ui.line(f"\ncount: {len(names)}")
    return 0


def cmd_orphans(args, ui, db):
    state = _load(db)
    orphans = []
    for name, row in state.graph.packages.items():
        if state.classification(name)[0] == "ORPHAN":
            orphans.append((name, row["installed_size"] or 0))
    orphans.sort(key=lambda x: -x[1])
    total = sum(s for _, s in orphans)
    if args.total:
        if args.json:
            ui.emit_json({"orphan_count": len(orphans),
                          "recovery_bytes": total})
        else:
            ui.line(format_size(total))
        return 0
    if args.json:
        ui.emit_json({"orphans": [{"name": n, "installed_size": s}
                                  for n, s in orphans],
                      "total_recovery_bytes": total})
        return 0
    ui.heading("ORPHANED PACKAGES")
    ui.table(["NAME", "SIZE"], [(n, format_size(s)) for n, s in orphans[:100]])
    ui.line(f"\nPotential recovery: {format_size(total)}"
            f"  ({len(orphans)} packages)")
    return 0


def cmd_files(args, ui, db):
    name = validate_package_name(args.package)
    backend = _check_backend(ui)
    # Lazy-populate: if files not cached yet, fetch from backend
    if not db.files_populated(name):
        ui.warn(f"fetching file list for {name}...")
        files = backend.file_list(name)
        db.populate_files(name, files)
    else:
        files = [(r["path"], r["size"]) for r in
                 db.conn.execute(
                     "SELECT path, size FROM files f JOIN packages p "
                     "ON p.id=f.package_id WHERE p.name=?",
                     (name,)).fetchall()]
    if not files:
        ui.err(f"no file list for: {name}")
        return 1
    if args.largest:
        files.sort(key=lambda f: -(f[1] or 0))
        files = files[:25]
    if args.json:
        ui.emit_json({"package": name, "files": [
            {"path": p, "size": s} for p, s in files]})
        return 0
    ui.heading(f"FILES: {name}" + (" (largest)" if args.largest else ""))
    for p, s in files:
        size = format_size(s) if s is not None else ""
        ui.line(f"{size:>12}  {p}")
    ui.line(f"\n{len(files)} shown")
    return 0


def parse_size(text, default=0):
    """Parse '10M', '1.5G', '500K', or a plain byte count."""
    if text is None:
        return default
    if isinstance(text, (int, float)):
        return int(text)
    raw = str(text).strip().lower().replace(" ", "")
    if not raw:
        return default
    mult = 1
    suffixes = (("t", 1024 ** 4), ("g", 1024 ** 3), ("m", 1024 ** 2),
                ("k", 1024), ("b", 1))
    for suffix, factor in suffixes:
        if raw.endswith(suffix):
            raw = raw[:-len(suffix)]
            mult = factor
            break
    try:
        return int(float(raw) * mult)
    except ValueError:
        return default


def parse_days(text, default=None):
    """Parse '30', '30d', '2w', '1y' into days."""
    if text is None:
        return default
    raw = str(text).strip().lower()
    if not raw:
        return default
    mult = 1
    if raw.endswith("d"):
        raw = raw[:-1]
    elif raw.endswith("w"):
        raw, mult = raw[:-1], 7
    elif raw.endswith("m"):
        raw, mult = raw[:-1], 30
    elif raw.endswith("y"):
        raw, mult = raw[:-1], 365
    try:
        return float(raw) * mult
    except ValueError:
        return default


def _progress_stop(progress, enabled):
    if not enabled:
        return lambda: None
    stop = threading.Event()

    def report():
        while not stop.wait(0.25):
            s = progress.snapshot()
            msg = (f"\rscanning: {s['dirs']} dirs, {s['files']} files, "
                   f"{format_size(s['bytes'])}   ")
            sys.stderr.write(msg)
            sys.stderr.flush()

    thread = threading.Thread(target=report, daemon=True)
    thread.start()

    def finish():
        stop.set()
        thread.join(timeout=1)
        if sys.stderr.isatty():
            sys.stderr.write("\r" + " " * 70 + "\r")
            sys.stderr.flush()

    return finish


def _snapshot(args, ui, db):
    roots = [os.path.abspath(os.path.expanduser(args.root))] \
        if getattr(args, "root", None) else default_roots()
    options = {"depth": getattr(args, "depth", 2)}
    progress = ScanProgress()
    enabled = sys.stderr.isatty() and not getattr(args, "json", False)
    finish = _progress_stop(progress, enabled)
    try:
        return build_snapshot(
            db, roots=roots, options=options,
            refresh=getattr(args, "refresh", False), progress=progress)
    finally:
        finish()


def cmd_storage(args, ui, db):
    # Legacy path mode: keep the existing breakdown/JSON shape.
    if args.path:
        path = os.path.abspath(os.path.expanduser(args.path))
        depth = args.depth
        if args.json:
            sizes = scan_dir_size(path, max_depth=depth)
            total = sum(v for k, v in sizes.items() if k != path)
            caches = detect_caches()
            ui.emit_json({
                "path": path,
                "depth": depth,
                "total_bytes": total,
                "breakdown": [{"path": p, "bytes": s}
                              for p, s in sorted(sizes.items(),
                                                 key=lambda kv: -kv[1])][:50],
                "caches": [{"path": c["path"], "label": c["label"],
                            "bytes": c["size"]} for c in caches],
            })
            return 0
        ui.heading("TERMUX STORAGE")
        sizes = scan_dir_size(path, max_depth=depth)
        top = [(p, s) for p, s in sizes.items() if p != path]
        top.sort(key=lambda x: -x[1])
        total = sum(s for _, s in top)
        ui.line(f"\n{format_size(total, 2)} under {path} (depth {depth})\n")
        for p, s in top[:20]:
            cat = classify_path(p)
            short = p.replace(os.path.expanduser("~"), "~")
            ui.line(f"{format_size(s, 1):>10}   {short}  [{cat}]")
        ui.line("\nCache categories:")
        for c in detect_caches():
            ui.line(f"{format_size(c['size'], 1):>10}   {c['label']}  "
                    f"({c['path'].replace(os.path.expanduser('~'), '~')})")
        return 0

    scan_id, items, scanned = _snapshot(args, ui, db)
    now = int(time.time())
    summary = summarize(items, now=now)
    user = summary["user_files"]
    largest = [i for i in items if i.kind == "file"]
    largest.sort(key=lambda i: -int(i.bytes or 0))

    if args.json:
        ui.emit_json({
            "roots": default_roots() if not getattr(args, "root", None)
            else [os.path.abspath(os.path.expanduser(args.root))],
            "total_bytes": summary["total_bytes"],
            "reclaimable_bytes": summary["reclaimable_bytes"],
            "categories": [
                {"category": c, "bytes": v["bytes"], "count": v["count"]}
                for c, v in sorted(summary["categories"].items(),
                                   key=lambda kv: -kv[1]["bytes"])],
            "tiers": [
                {"tier": t, "bytes": v["bytes"], "count": v["count"]}
                for t, v in sorted(summary["tiers"].items(),
                                   key=lambda kv: -kv[1]["bytes"])],
            "user_files": {
                "bytes": user["bytes"], "count": user["count"],
                "areas": [{"area": a, "bytes": v["bytes"],
                           "count": v["count"]}
                          for a, v in sorted(user["areas"].items(),
                                             key=lambda kv: -kv[1]["bytes"])],
            },
            "largest": [enrich(i, now=now) for i in largest[:20]],
            "scan": {"scan_id": scan_id, "scanned": scanned,
                     "cached": not scanned},
        })
        return 0

    ui.heading("TERMUX STORAGE")
    root_count = 1 if getattr(args, "root", None) else len(default_roots())
    ui.line(f"\nTotal: {format_size(summary['total_bytes'], 2)} "
            f"across {root_count} root(s)")
    ui.line(f"Safe/rebuildable recovery: "
            f"{format_size(summary['reclaimable_bytes'], 2)}")
    ui.line("")
    ui.table(["CATEGORY", "SIZE", "FILES"],
             [(c, format_size(v["bytes"], 1), v["count"])
              for c, v in sorted(summary["categories"].items(),
                                 key=lambda kv: -kv[1]["bytes"])])
    ui.line("")
    ui.line(f"User files (kept, never auto-deleted): "
            f"{format_size(user['bytes'], 2)} in {user['count']} files")
    for a, v in sorted(user["areas"].items(), key=lambda kv: -kv[1]["bytes"]):
        ui.line(f"  {format_size(v['bytes'], 1):>10}  {a}")
    ui.line("\nLargest files:")
    for i in largest[:10]:
        eff = enrich(i, now=now)["tier"]
        ui.line(f"{format_size(i.bytes, 1):>10}  [{i.category}/{eff}]  "
                f"{i.path.replace(os.path.expanduser('~'), '~')}")
    if not scanned:
        ui.line("\n(cached snapshot; use --refresh to rescan)")
    return 0


def cmd_analyze(args, ui, db):
    scan_id, items, scanned = _snapshot(args, ui, db)
    now = int(time.time())
    min_size = parse_size(args.min_size, 0)
    older = parse_days(args.older_than, None)

    if args.user_files:
        selected = analyze_items(
            items, category="user-file", search=args.search,
            min_size=min_size, older_than_days=older, sort=args.sort,
            limit=args.limit, now=now)
        user_items = selected
        suggestions = []
    elif args.suggestions:
        selected = [i for i in analyze_items(
            items, category="user-file", search=args.search,
            min_size=min_size, older_than_days=older, sort=args.sort,
            limit=args.limit, now=now) if i.kind == "file"]
        user_items = selected
        suggestions = selected
    else:
        selected = analyze_items(
            items, category=args.category, tier=args.tier,
            search=args.search, min_size=min_size,
            older_than_days=older, sort=args.sort, limit=args.limit,
            user_files=False, now=now)
        user_items = []
        suggestions = []

    payload = [enrich(i, now=now) for i in selected]
    if args.json:
        ui.emit_json({
            "roots": default_roots() if not getattr(args, "root", None)
            else [os.path.abspath(os.path.expanduser(args.root))],
            "filters": {
                "category": args.category, "tier": args.tier,
                "search": args.search, "min_size": min_size,
                "older_than_days": older, "sort": args.sort,
                "limit": args.limit, "user_files": args.user_files,
                "suggestions": args.suggestions,
            },
            "items": payload,
            "user_files": [enrich(i, now=now) for i in user_items],
            "suggestions": [enrich(i, now=now) for i in suggestions],
            "total_bytes": sum(int(i.bytes or 0) for i in selected
                               if i.kind == "file"),
            "scan": {"scan_id": scan_id, "scanned": scanned,
                     "cached": not scanned},
        })
        return 0

    title = "USER FILES (kept)" if args.user_files else \
        ("ADDITIONAL SUGGESTIONS (nothing selected)" if args.suggestions
         else "STORAGE ANALYSIS")
    ui.heading(title)
    if not selected:
        ui.line("No matching items.")
        return 0
    for data in payload:
        short = data["path"].replace(os.path.expanduser("~"), "~")
        ui.line(f"{format_size(data['bytes'], 1):>10}  "
                f"[{data['category']}/{data['tier']}]  {data['age_days']:>6}d  "
                f"{short}")
    total = sum(int(i.bytes or 0) for i in selected if i.kind == "file")
    ui.line(f"\n{len(selected)} items, {format_size(total, 2)}")
    if args.suggestions:
        ui.line("Nothing is selected. Remove individual items with confirmation.")
    return 0


def cmd_duplicates(args, ui, db):
    scan_id, items, scanned = _snapshot(args, ui, db)
    min_size = parse_size(args.min_size, 1024 * 1024)
    progress = ScanProgress()
    enabled = sys.stderr.isatty() and not args.json
    finish = _progress_stop(progress, enabled)
    try:
        groups = find_duplicates(items, min_size=min_size, progress=progress)
    finally:
        finish()
    old_versions = find_old_versions(items)
    reclaimable = sum(g.reclaimable_bytes for g in groups)

    if args.json:
        ui.emit_json({
            "roots": default_roots() if not getattr(args, "root", None)
            else [os.path.abspath(os.path.expanduser(args.root))],
            "groups": [g.to_dict() for g in groups],
            "old_versions": [i.to_dict() for i in old_versions],
            "reclaimable_bytes": reclaimable,
            "scan": {"scan_id": scan_id, "scanned": scanned,
                     "cached": not scanned},
        })
        return 0

    ui.heading("DUPLICATES (read-only)")
    if not groups:
        ui.line(f"No duplicate files at or above {format_size(min_size, 1)}.")
    for n, group in enumerate(groups, 1):
        keep = group.keep.path.replace(os.path.expanduser("~"), "~")
        ui.line(f"\n[{n}] {format_size(group.size, 1)} each, "
                f"reclaimable {format_size(group.reclaimable_bytes, 1)}")
        ui.line(f"  keep:  {keep}")
        for copy in group.copies:
            short = copy.path.replace(os.path.expanduser("~"), "~")
            ui.line(f"  extra: {short}")
    if old_versions:
        ui.line("\nInactive versions (review only):")
        for item in old_versions[:30]:
            short = item.path.replace(os.path.expanduser("~"), "~")
            ui.line(f"{format_size(item.bytes, 1):>10}  {short}")
    ui.line(f"\nPotential recovery: {format_size(reclaimable, 2)}")
    ui.line("Nothing was deleted.")
    return 0


def cmd_largest(args, ui, db):
    path = os.path.abspath(os.path.expanduser(args.path or "~"))
    items = largest_dirs(path, limit=15, max_depth=args.depth)
    if args.json:
        ui.emit_json({"path": path, "largest": [
            {"path": p, "bytes": s} for p, s in items]})
        return 0
    ui.heading("LARGEST DIRECTORIES")
    for p, s in items:
        ui.line(f"{format_size(s, 1):>10}  {p.replace(os.path.expanduser('~'), '~')}")
    return 0


def cmd_cache(args, ui, db):
    caches = detect_caches()
    total = sum(c["size"] for c in caches)
    if args.json:
        ui.emit_json({"caches": [{"path": c["path"], "label": c["label"],
                                  "bytes": c["size"]} for c in caches],
                      "potential_cleanup_bytes": total})
        return 0
    ui.heading("CACHE STORAGE")
    for c in caches:
        ui.line(f"{format_size(c['size'], 2):>10}   {c['label']}")
    ui.line(f"\nPotential cleanup: {format_size(total, 2)}")
    return 0


def _collapse_dirs(items):
    """Drop descendants when an ancestor directory is already selected."""
    ordered = sorted(items, key=lambda i: len(i.path))
    kept = []
    dirs = []
    for item in ordered:
        if any(item.path.startswith(d + os.sep) for d in dirs):
            continue
        kept.append(item)
        if item.kind == "dir":
            dirs.append(item.path)
    return kept


def _clean_storage(args, ui, db):
    scan_id, items, scanned = _snapshot(args, ui, db)
    now = int(time.time())

    if args.suggestions:
        pool = [i for i in analyze_items(items, category="user-file",
                                         sort="size", now=now)
                if i.kind == "file"]
    elif args.category:
        pool = analyze_items(items, category=args.category, sort="size",
                             now=now)
    elif args.select:
        pool = analyze_items(items, sort="size", now=now)
    else:
        pool = [i for i in analyze_items(items, sort="size", now=now)
                if effective_tier(i, now=now) in ("safe", "rebuildable")]

    pool = _collapse_dirs(pool)
    plan = build_plan(pool, now=now)
    actionable = [a for a in plan if a.method in ("delete", "quarantine")]
    total = sum(int(a.item.bytes or 0) for a in actionable)
    bytes_ = {"delete": 0, "quarantine": 0}
    for action in actionable:
        bytes_[action.method] += int(action.item.bytes or 0)

    if args.json and not args.yes:
        ui.emit_json({
            "dry_run": True,
            "plan": [{"path": a.item.path, "method": a.method,
                      "bytes": int(a.item.bytes or 0), "note": a.note}
                     for a in plan],
            "total_bytes": total,
            "delete_bytes": bytes_["delete"],
            "quarantine_bytes": bytes_["quarantine"],
            "scan": {"scan_id": scan_id, "scanned": scanned},
        })
        return 0

    ui.heading("CLEANUP PLAN")
    if not actionable:
        ui.line("Nothing to clean.")
        if args.json:
            ui.emit_json({"dry_run": True, "plan": [], "total_bytes": 0})
        return 0
    for action in plan[:100]:
        short = action.item.path.replace(os.path.expanduser("~"), "~")
        ui.line(f"{format_size(action.item.bytes, 1):>10}  "
                f"{action.method:<10} [{action.item.category}]  {short}")
    if len(plan) > 100:
        ui.line(f"... and {len(plan) - 100} more")
    ui.line(f"\n{len(actionable)} items, {format_size(total, 2)} "
            f"(delete {format_size(bytes_['delete'], 2)}, "
            f"quarantine {format_size(bytes_['quarantine'], 2)})")
    if args.suggestions:
        ui.line("These are user files. Nothing is selected by default; "
                "review each item before confirming.")

    proceed = args.yes and not args.dry_run
    if not args.yes:
        if not sys.stdin.isatty():
            ui.line("\n(non-interactive; nothing changed; "
                    "pass --yes explicitly to act)")
            if args.json:
                ui.emit_json({"dry_run": True, "plan": [
                    {"path": a.item.path, "method": a.method,
                     "bytes": int(a.item.bytes or 0)} for a in plan],
                    "total_bytes": total})
            return 0
        ui.line("\nType 'yes' to make these changes, anything else cancels: ",
                )
        answer = input("> ").strip().lower()
        if answer != "yes":
            ui.line("Nothing was changed.")
            return 0
        proceed = True

    result = execute_plan(plan, dry_run=not proceed,
                          confirm=lambda p: True,
                          quarantine_root=getattr(args, "quarantine_root",
                                                  None),
                          audit_path=getattr(args, "audit_path", None))
    if args.json:
        ui.emit_json(result.to_dict())
        return 0
    ui.line(f"\n{'Would change' if not proceed else 'Changed'}: "
            f"{format_size(result.bytes, 2)}")
    for entry in result.skipped:
        ui.warn(f"skipped {entry['path']}: {entry['reason']}")
    for entry in result.errors:
        ui.warn(f"error {entry}")
    if result.action_id and bytes_["quarantine"]:
        ui.line(f"Quarantine action: {result.action_id} "
                f"(restore with `tpm restore --id {result.action_id}`)")
    return 0


def cmd_restore(args, ui, db):
    if args.action_id:
        result = restore_action(args.action_id,
                                audit_path=getattr(args, "audit_path", None))
        if args.json:
            ui.emit_json(result.to_dict())
        else:
            ui.heading("RESTORE")
            ui.line(f"Restored: {format_size(result.bytes, 2)}")
            for entry in result.errors:
                ui.warn(str(entry))
    else:
        actions = list_quarantine()
        if args.json:
            ui.emit_json({"quarantine": actions})
            return 0
        ui.heading("QUARANTINE")
        if not actions:
            ui.line("Nothing in quarantine.")
        for action in actions:
            ui.line(f"\n{action['action_id']}")
            for entry in action["entries"]:
                ui.line(f"  {format_size(entry.get('size'), 1):>10}  "
                        f"{entry.get('original')}")
            ui.line(f"  restore: tpm restore --id {action['action_id']}")
    return 0


def cmd_clean(args, ui, db):
    """Interactive cleanup review with per-category confirmation.

    Never deletes without explicit user choice. Shows all detected
    caches + orphan packages, lets user pick what to clean.
    """
    if (getattr(args, "safe", False) or getattr(args, "select", False) or
            getattr(args, "category", None) or
            getattr(args, "suggestions", False) or
            getattr(args, "dry_run", False)):
        return _clean_storage(args, ui, db)
    from .cleanup import (clean_apt_cache, clean_pip_cache, clean_npm_cache,
                          clean_cargo_cache, clean_gradle_cache,
                          clean_pacman_cache, clean_orphans)
    from .core import load_state

    caches = [c for c in detect_caches() if c["size"] > 1024]

    # Also find orphan packages
    state = _load(db)
    orphans = []
    for name, row in state.graph.packages.items():
        if state.classification(name)[0] == "ORPHAN":
            orphans.append((name, row.get("installed_size") or 0))
    orphans.sort(key=lambda x: -x[1])
    orphan_total = sum(s for _, s in orphans)

    items = []
    for c in caches:
        items.append({"label": c["label"], "path": c["path"],
                      "size": c["size"], "type": "cache"})
    if orphans:
        items.append({"label": f"{len(orphans)} orphan packages",
                      "path": None, "size": orphan_total,
                      "type": "orphans"})

    total = sum(i["size"] for i in items)

    if args.json:
        ui.emit_json({"items": [{"label": i["label"], "bytes": i["size"],
                                 "type": i["type"]} for i in items],
                      "total_bytes": total})
        return 0

    ui.heading("CLEANUP")
    if not items:
        ui.line("Nothing to clean.")
        return 0
    for i, item in enumerate(items, 1):
        ui.line(f"[{i}] {item['label']:<30} {format_size(item['size'], 2):>10}")
    ui.line(f"\nTotal potential recovery: {format_size(total, 2)}")

    if not sys.stdin.isatty():
        ui.line("\n(non-interactive; nothing was deleted)")
        return 0

    ui.line("\nEnter numbers to clean (comma-separated), 'a' for all, 'q' to quit: ", )
    answer = input("> ").strip().lower()
    if answer in ("q", "", "quit"):
        ui.line("Nothing was deleted.")
        return 0

    if answer == "a":
        selected = list(range(len(items)))
    else:
        try:
            selected = [int(x.strip()) - 1 for x in answer.split(",")]
        except ValueError:
            ui.err("invalid input")
            return 1

    # Confirm each selected category
    to_clean = []
    for idx in selected:
        if idx < 0 or idx >= len(items):
            continue
        item = items[idx]
        ui.line(f"\nClean '{item['label']}' ({format_size(item['size'], 2)})? [y/N] ", )
        confirm = input("> ").strip().lower()
        if confirm == "y":
            to_clean.append(item)

    if not to_clean:
        ui.line("Nothing was deleted.")
        return 0

    # Execute cleaning
    total_cleaned = 0
    for item in to_clean:
        ui.line(f"Cleaning {item['label']}...", )
        result = None
        if item["label"] == f"{len(orphans)} orphan packages":
            result = clean_orphans(db, dry_run=False)
        elif "APT" in item["label"]:
            result = clean_apt_cache(dry_run=False)
        elif "pacman" in item["label"]:
            result = clean_pacman_cache(dry_run=False)
        elif "pip" in item["label"]:
            result = clean_pip_cache(dry_run=False)
        elif "npm" in item["label"]:
            result = clean_npm_cache(dry_run=False)
        elif "cargo" in item["label"]:
            result = clean_cargo_cache(dry_run=False)
        elif "gradle" in item["label"]:
            result = clean_gradle_cache(dry_run=False)
        if result:
            total_cleaned += result.cleaned_bytes
            if result.errors:
                for e in result.errors[:3]:
                    ui.warn(f"  {e}")
            ui.line(f"  Cleaned: {format_size(result.cleaned_bytes, 2)}")
        else:
            ui.warn(f"  No cleanup handler for: {item['label']}")

    ui.line(f"\nTotal cleaned: {format_size(total_cleaned, 2)}")
    return 0


def _print_plan(ui, sim, requested_name):
    ui.heading("REMOVAL SIMULATION")
    ui.line("")
    sizes = {}
    ui.line("Requested:")
    ui.line(f"  {requested_name}")
    ui.line("")
    ui.line("Would become removable:")
    if sim.cascade_removable:
        for n in sim.cascade_removable:
            ui.line(f"  {n}")
    else:
        ui.line("  (none)")
    ui.line("")
    ui.line("Shared dependencies retained:")
    for n in sim.retained_shared or ["(none)"]:
        ui.line(f"  {n}")
    if sim.broken:
        ui.line("")
        ui.line("BROKEN packages would result:")
        for b in sim.broken:
            ui.line(f"  {b}", )
    if sim.protected_essential:
        ui.line("")
        ui.line("PROTECTED essential packages (not removed):")
        for n in sim.protected_essential:
            ui.line(f"  {n}")
    if sim.blocked_reasons:
        ui.line("")
        for r in sim.blocked_reasons:
            ui.line(f"note: {r}")
    ui.line("")
    ui.line(f"Estimated package storage recovery: "
            f"{format_size(sim.total_recovery_bytes, 2)}")
    ui.line("\nNo changes were made.")


def cmd_remove(args, ui, db):
    name = validate_package_name(args.package)
    state = _load(db)
    g = state.graph
    if name not in g.packages:
        ui.err(f"not installed: {name}")
        return 1
    if name in state.essential:
        ui.err(f"{name} is ESSENTIAL — removal refused")
        return 1

    # Fresh metadata before any destructive consideration.
    refreshed = ensure_fresh(db)

    sim = simulate_removal(g, [name], state.explicit, state.essential)

    if args.json:
        data = sim.to_dict()
        data["refreshed_before_analysis"] = refreshed
        ui.emit_json(data)
        return 0

    _print_plan(ui, sim, name)
    if args.simulate or args.dry_run:
        return 0

    # Real removal path: explicit confirmation required.
    if args.yes and not sys.stdin.isatty():
        confirmed = True
    elif sys.stdin.isatty():
        answer = input("\nProceed with actual apt remove? Type 'yes': ").strip()
        confirmed = answer == "yes"
    else:
        ui.err("refusing interactive confirmation in non-tty without --yes")
        return 1
    if not confirmed:
        ui.line("Cancelled. No changes were made.")
        return 0

    # Final freshness check immediately before execution.
    ensure_fresh(db)
    backend = detect_backend()
    if backend is not None and backend.name == "pacman":
        proc = subprocess.run(["pacman", "-R", "--noconfirm", name])
    else:
        proc = subprocess.run(["apt", "remove", "-y", name])
    return proc.returncode


def cmd_doctor(args, ui, db):
    from .environment import detect_environment, warn_if_root
    checks = []

    def check(ok, msg, warn=False):
        checks.append({"ok": ok, "msg": msg, "warn": warn})

    env = detect_environment()
    check(env["termux"], "Termux environment detected"
          if env["termux"] else f"non-Termux Linux ({env['os_name'] or 'unknown'})",
          warn=not env["termux"])
    if warn_if_root():
        check(False, "running as root — tpm is designed for unprivileged use",
              warn=True)
    else:
        check(True, "running unprivileged")
    check(bool(env["manager"]), f"active package manager: {env['manager']}"
          if env["manager"] else "no package manager detected")
    backend = detect_backend(env)
    check(backend is not None, "package database detected "
          f"({backend.name})" if backend else "no supported package database")
    if backend:
        check(os.path.exists(backend.status_file), "dpkg status database readable")
        broken = backend.broken_packages()
        check(not broken, "dpkg audit clean" if not broken else broken,
              warn=bool(broken))
    try:
        state = _load(db)
        check(True, f"{len(state.graph.packages)} packages indexed")
        # dependency consistency: unsatisfied groups
        problems = []
        installed_names = set(state.graph.packages)
        for pkg, groups in state.graph.deps.items():
            for grp in groups:
                if not group_satisfied(grp, installed_names):
                    problems.append(f"{pkg} -> {'|'.join(a.name for a in grp.alternatives)}")
        check(not problems, "dependency graph valid"
              if not problems else f"{len(problems)} unsatisfied dependency groups",
              warn=True)
        orphans = [n for n in installed_names
                   if state.classification(n)[0] == "ORPHAN"]
        check(True, f"{len(orphans)} orphan packages", warn=bool(orphans))
    except Exception as e:
        check(False, f"index problem: {e}")
    stale, _ = is_stale(db)
    check(not stale, "index fresh" if not stale else "index STALE — run tpm rescan",
          warn=stale)

    if args.dependencies:
        if args.json:
            ui.emit_json({"checks": checks})
        else:
            for c in checks:
                mark = "✓" if c["ok"] else ("⚠" if c["warn"] else "✗")
                ui.line(f"{mark} {c['msg']}")
        return 0 if all(c["ok"] or c["warn"] for c in checks) else 1

    failed = [c for c in checks if not c["ok"] and not c["warn"]]
    if args.json:
        ui.emit_json({"healthy": not failed, "checks": checks})
        return 0 if not failed else 1
    ui.heading("TPM DOCTOR")
    for c in checks:
        mark = "✓" if c["ok"] else ("⚠" if c["warn"] else "✗")
        ui.line(f"{mark} {c['msg']}")
    return 0 if not failed else 1


def cmd_version(args, ui, db):
    ui.line(f"tpm {__version__}")
    return 0


def cmd_tui(args, ui, db):
    from .tui import run
    return run()


# ---------------------------------------------------------------- parser


def build_parser():
    p = argparse.ArgumentParser(
        prog="tpm",
        description="Termux Package Manager & Storage Analyzer")
    p.add_argument("--version", action="version",
                   version=f"tpm {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true",
                        help="machine-readable JSON output on stdout")
    common.add_argument("--no-color", action="store_true")

    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("scan", parents=[common],
                   help="scan installed packages into index").set_defaults(func=cmd_scan)
    sub.add_parser("rescan", parents=[common],
                   help="force full rescan").set_defaults(func=cmd_scan)

    lp = sub.add_parser("list", parents=[common], help="list packages")
    for flag in ("explicit", "dependencies", "shared", "orphans"):
        lp.add_argument(f"--{flag}", action="store_true")
    lp.add_argument("--largest", action="store_true")
    lp.set_defaults(func=cmd_list)

    sp = sub.add_parser("search", parents=[common], help="search installed packages")
    sp.add_argument("term")
    sp.set_defaults(func=cmd_search)

    ip = sub.add_parser("info", parents=[common], help="package details")
    ip.add_argument("package")
    ip.set_defaults(func=cmd_info)

    dp = sub.add_parser("deps", parents=[common], help="direct/recursive dependencies")
    dp.add_argument("package")
    dp.add_argument("--recursive", action="store_true")
    dp.set_defaults(func=cmd_deps)

    rp = sub.add_parser("rdeps", parents=[common], help="what requires this package")
    rp.add_argument("package")
    rp.add_argument("--recursive", action="store_true")
    rp.set_defaults(func=cmd_rdeps)

    op = sub.add_parser("orphans", parents=[common], help="packages nothing depends on")
    op.add_argument("--total", action="store_true")
    op.set_defaults(func=cmd_orphans)

    fp = sub.add_parser("files", parents=[common], help="files owned by a package")
    fp.add_argument("package")
    fp.add_argument("--largest", action="store_true")
    fp.set_defaults(func=cmd_files)

    st = sub.add_parser("storage", parents=[common], help="storage overview")
    st.add_argument("path", nargs="?", default=None)
    st.add_argument("--depth", type=int, default=2)
    st.add_argument("--root", default=None,
                    help="scan an explicit root instead of the defaults")
    st.add_argument("--refresh", action="store_true")
    st.set_defaults(func=cmd_storage)

    an = sub.add_parser("analyze", parents=[common],
                        help="filterable storage analysis")
    an.add_argument("root", nargs="?", default=None)
    an.add_argument("--category", default=None)
    an.add_argument("--tier", default=None,
                    choices=("safe", "rebuildable", "review", "keep"))
    an.add_argument("--search", default=None)
    an.add_argument("--min-size", default=None)
    an.add_argument("--older-than", default=None)
    an.add_argument("--sort", default="size",
                    choices=("size", "name", "age", "category"))
    an.add_argument("--limit", type=int, default=None)
    an.add_argument("--user-files", action="store_true")
    an.add_argument("--suggestions", action="store_true")
    an.add_argument("--refresh", action="store_true")
    an.set_defaults(func=cmd_analyze)

    dupp = sub.add_parser("duplicates", parents=[common],
                          help="find duplicate files (read-only)")
    dupp.add_argument("root", nargs="?", default=None)
    dupp.add_argument("--min-size", default=None)
    dupp.add_argument("--refresh", action="store_true")
    dupp.set_defaults(func=cmd_duplicates)

    lg = sub.add_parser("largest", parents=[common], help="largest directories")
    lg.add_argument("--path", default=None)
    lg.add_argument("--depth", type=int, default=3)
    lg.set_defaults(func=cmd_largest)

    cp = sub.add_parser("cache", parents=[common], help="detect caches")
    cp.set_defaults(func=cmd_cache)

    cl = sub.add_parser("clean", parents=[common], help="cleanup review")
    cl.add_argument("--yes", action="store_true")
    cl.add_argument("--safe", action="store_true",
                    help="plan safe/rebuildable items only")
    cl.add_argument("--select", action="store_true",
                    help="review all reclaimable items")
    cl.add_argument("--category", default=None)
    cl.add_argument("--suggestions", action="store_true",
                    help="review user files as suggestions (nothing selected)")
    cl.add_argument("--dry-run", action="store_true")
    cl.add_argument("--root", default=None)
    cl.add_argument("--refresh", action="store_true")
    cl.set_defaults(func=cmd_clean)

    rs = sub.add_parser("restore", parents=[common],
                        help="list or restore quarantined items")
    rs.add_argument("--list", action="store_true")
    rs.add_argument("--id", dest="action_id", default=None)
    rs.set_defaults(func=cmd_restore)

    rm = sub.add_parser("remove", parents=[common], help="remove a package (plan first)")
    rm.add_argument("package")
    rm.add_argument("--simulate", "--dry-run", dest="simulate",
                    action="store_true")
    rm.add_argument("--yes", action="store_true")
    rm.set_defaults(func=cmd_remove)

    doc = sub.add_parser("doctor", parents=[common], help="diagnostics")
    doc.add_argument("--dependencies", action="store_true")
    doc.set_defaults(func=cmd_doctor)

    sub.add_parser("tui", parents=[common], help="interactive TUI").set_defaults(func=cmd_tui)
    sub.add_parser("version", parents=[common], help="print version").set_defaults(func=cmd_version)
    sub.add_parser("help", parents=[common], help="show help").set_defaults(func=lambda a,u,d: (p.print_help(), 0)[-1])
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # bare `tpm` launches TUI when tty, help otherwise
        if sys.stdin.isatty() and sys.stdout.isatty():
            from .tui import run
            try:
                return run() or 0
            except KeyboardInterrupt:
                return 130
        parser.print_help()
        return 0
    ui = UI(json_mode=getattr(args, "json", False),
            color=(not getattr(args, "no_color", False)))
    try:
        db = Database()
        return args.func(args, ui, db) or 0
    except ValueError as e:
        ui.err(str(e))
        return 2
    except KeyboardInterrupt:
        ui.err("interrupted")
        return 130
    except Exception as e:
        ui.err(f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
