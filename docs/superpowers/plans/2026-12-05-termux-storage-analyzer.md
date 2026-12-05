# Termux Storage Analyzer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a fast, safe, filterable Termux-only storage analyzer with user-file segregation, duplicate/old-version detection, per-change confirmation, quarantine/restore, and mouse/touch multi-select TUI screens.

**Architecture:** A cached scan snapshot (SQLite) feeds a rules classifier and analyzer, so every CLI/TUI view is fast. A separate action layer builds plans, re-checks each item immediately before acting, permanently deletes only `safe`/`rebuildable` items, and quarantines everything else. CLI and TUI share all logic.

**Tech Stack:** Python 3.10+, standard library (`os`, `hashlib`, `sqlite3`, `concurrent.futures`, `curses`), optional `rich` for CLI presentation.

**Spec:** `docs/superpowers/specs/2026-12-05-termux-storage-analyzer-design.md`

## Global Constraints

- Python 3.10+; core logic uses the standard library only.
- Allowed roots: `$HOME` always; `$PREFIX` only on Termux; Linux is `$HOME`-only unless `--root` is given.
- Never follow symlinks; never cross filesystem boundaries; never touch paths outside allowed roots or protected paths.
- Confirmation before every change; `--yes` is explicit only; `--json` never deletes unless `--yes` is also present.
- `user-file` items (Downloads/Documents/Pictures/Movies/Music) are `keep`: excluded from reclaimable totals, safe cleanup, default selection and select-all; only offered under Additional suggestions with per-item typed confirmation + quarantine.
- Age-dependent tiers are computed at query/action time, not cached.
- Tests never delete real user files; destructive tests use `dry_run=True` or `tempfile` trees.
- Existing CLI behaviour and JSON shape for `tpm storage PATH` are preserved additively.
- Subprocess argument arrays only; never shell strings.

## Review Focus

1. A symlink or mount point escaping a root must be skipped, never traversed or deleted.
2. A cached snapshot must not authorize deletion of a file whose size/mtime/symlink status changed.
3. A user file must never enter safe cleanup, select-all, or any default plan.
4. Cross-filesystem quarantine must verify the copy before removing the original, and fail closed on low space.
5. TUI click/wheel row mapping must never delete or activate a row other than the one visibly under the pointer.

---

### Task 1: Models, fast walker, cached index

**Files:**
- Create: `src/tpm/storage/models.py`
- Create: `src/tpm/storage/walker.py`
- Create: `src/tpm/storage/index.py`
- Modify: `src/tpm/database.py`
- Test: `tests/test_walker.py`
- Test: `tests/test_index.py`

**Interfaces:**
- Consumes: existing `tpm.database.Database`, `tpm.environment.detect_environment`.
- Produces:
  - `models.TIERS: tuple[str, ...]`, `models.CATEGORIES: tuple[str, ...]`
  - `models.StorageItem` dataclass with fields `path, root, kind, bytes, apparent_bytes, mtime, category, tier, reason, flags`, method `to_dict()`.
  - `walker.WalkEntry` dataclass with `path, root, kind, size, apparent_size, mtime, dev, ino`.
  - `walker.ScanProgress` with thread-safe counters `dirs`, `files`, `bytes`, `current`, `done`, and `snapshot() -> dict`.
  - `walker.walk_roots(roots: Sequence[str], progress: ScanProgress | None = None, workers: int = 8, exclude: Callable[[str], bool] | None = None) -> list[WalkEntry]`.
  - `index.options_hash(roots: Sequence[str], options: dict) -> str`.
  - `index.save_snapshot(db, items, roots, options) -> str`.
  - `index.load_snapshot(db, roots, options, max_age=600) -> tuple[str, list[StorageItem]] | None`.
  - `Database.save_storage_scan(...)`, `Database.load_storage_scan(...)`, `Database.save_storage_items(...)`, `Database.load_storage_items(...)`.

- [ ] **Step 1: Write failing walker tests** in `tests/test_walker.py`: skip symlink pointing outside root; do not follow a symlink loop; dedupe a hardlink counted once; tolerate an unreadable dir without raising; progress `dirs`/`files` increment; `current` ends non-empty.
- [ ] **Step 2: Run them to confirm failure:** `python3 -m unittest discover -s tests -p 'test_walker.py' -v` → import errors.
- [ ] **Step 3: Implement `models.py` constants/dataclass and `walker.py`** using iterative `os.scandir`, `entry.stat(follow_symlinks=False)`, `st_blocks * 512` with `st_size` fallback, `(st_dev, st_ino)` hardlink dedupe, device check against each root, and a bounded `ThreadPoolExecutor` for top-level children. Never call `os.path.realpath()` per entry; canonicalize only the roots.
- [ ] **Step 4: Run walker tests:** PASS.
- [ ] **Step 5: Add failing index tests** in `tests/test_index.py`: round-trip items; different options hash misses; TTL expiry misses; `load_snapshot` returns `None` after `Database.wipe()`.
- [ ] **Step 6: Add `storage_scans`/`storage_items` tables and methods to `database.py`** exactly as in the spec (`roots` is JSON text; `tier` is the base tier). `save_snapshot` writes both tables and returns a new `scan_id`; `load_snapshot` applies TTL and options hash.
- [ ] **Step 7: Implement `index.py`; run index tests:** PASS.
- [ ] **Step 8: Run the full suite:** `python3 -m unittest discover -s tests -v` → all pass.
- [ ] **Step 9: Commit and push.**

```bash
git add src/tpm/storage/models.py src/tpm/storage/walker.py src/tpm/storage/index.py \
  src/tpm/database.py tests/test_walker.py tests/test_index.py
git commit -m "feat(storage): fast walker and cached scan index"
git fetch https://github.com/tushardan29-web/TermuxPackageManager.git main
git rebase FETCH_HEAD
git push https://github.com/tushardan29-web/TermuxPackageManager.git HEAD:main
```

---

### Task 2: Classification rules, analyzer, `storage`/`analyze` CLI

**Files:**
- Create: `src/tpm/storage/rules.py`
- Create: `src/tpm/storage/analyzer.py`
- Modify: `src/tpm/cli.py`
- Modify: `src/tpm/tui.py` (overview only; no new input yet)
- Test: `tests/test_rules.py`
- Test: `tests/test_analyzer.py`

**Interfaces:**
- Consumes: Task 1 models/walker/index.
- Produces:
  - `rules.USER_CONTENT_DIRS: tuple[str, ...]`
  - `rules.is_protected(path: str, roots: Sequence[str]) -> bool`
  - `rules.classify(entry: WalkEntry, now: int | None = None) -> tuple[str, str, str]` → `(category, base_tier, reason)`.
  - `rules.effective_tier(item: StorageItem, now: int | None = None) -> str`.
  - `analyzer.analyze(items, category=None, tier=None, search=None, min_size=0, older_than_days=None, sort="size", limit=None, user_files=True, suggestions=False) -> list[StorageItem]`.
  - `analyzer.summarize(items) -> dict` with `total_bytes`, `categories`, `tiers`, `user_files`, `reclaimable_bytes`.
  - CLI `cmd_storage`, `cmd_analyze`, parser flags `--category --tier --search --min-size --older-than --sort --limit --suggestions --user-files --refresh --root`.

- [ ] **Step 1: Write failing rule tests:** every table row in the spec; marker-file requirement (bare `build` not classified, `build` + `package.json` is); outermost ancestor inheritance; `Downloads/notes.txt` → `user-file`/`keep`; `.ssh/id_ed25519` and `.env` → protected/`essential`; symlink outside root refused.
- [ ] **Step 2: Run them (fail), then implement `rules.py`.** Age modifiers are functions of stored `mtime` evaluated in `effective_tier`, never written to the cached base tier.
- [ ] **Step 3: Write failing analyzer tests:** summarise excludes `user-file` from `reclaimable_bytes`; filters by category/tier/search/min-size/older-than; sorts by size/name/age; `suggestions=False` omits user files, `suggestions=True` lists them with `tier == "keep"` but nothing pre-flagged.
- [ ] **Step 4: Implement `analyzer.py`; run rule + analyzer tests:** PASS.
- [ ] **Step 5: Update `cli.py`:**
  - Preserve `tpm storage PATH` legacy output and JSON keys.
  - No-arg `tpm storage` builds/loads a snapshot over default roots and prints overview + separate User files line; `--json` uses the spec shape.
  - Add `tpm analyze` with filters; `--json` includes `user_files` and empty `suggestions` unless requested.
  - Print progress on stderr only.
- [ ] **Step 6: Add CLI tests** in `tests/test_analyzer.py` or a new `tests/test_cli_storage.py`: `--json` parses; `storage PATH` keeps old keys; `analyze --user-files` never returns non-user files; dry overview with `--refresh` works on a temp `--root`.
- [ ] **Step 7: Wire a cached overview into `tui.py` Dashboard/Storage** without changing existing keys.
- [ ] **Step 8: Full suite, commit, push** (same git command pattern as Task 1, message `feat(storage): classify and analyze storage`).

---

### Task 3: Duplicates and old-version detection

**Files:**
- Create: `src/tpm/storage/duplicates.py`
- Modify: `src/tpm/storage/rules.py` (old-version/copy rules)
- Modify: `src/tpm/cli.py` (`tpm duplicates`)
- Test: `tests/test_duplicates.py`

**Interfaces:**
- Consumes: Task 1/2 `StorageItem`.
- Produces:
  - `duplicates.DuplicateGroup` dataclass: `digest, size, keep: StorageItem, copies: list[StorageItem]`, property `reclaimable_bytes`.
  - `duplicates.choose_keep(items) -> StorageItem` (oldest mtime, then shortest path, then non-copy name; user-file copy wins over non-user copy).
  - `duplicates.find_duplicates(items, min_size=1024*1024, progress=None, cancel=None) -> list[DuplicateGroup]`.
  - CLI `cmd_duplicates` + `--min-size`, `--json`.
  - Old-version rule: active version detected by `current`/`default` pointer or newest referenced version is `keep`; inactive versions are `old-version`/`review`.

- [ ] **Step 1: Write failing duplicate tests** with temp files: same size different content not grouped; identical files grouped; sample+full hash path; keep-copy choice incl. user-file preference; hardlinks excluded; below min-size excluded; cancel returns promptly.
- [ ] **Step 2: Implement `duplicates.py`** with size grouping → 16 KiB head/middle/tail sample → chunked full `blake2b`; progress reported through `ScanProgress`.
- [ ] **Step 3: Add old-version tests:** symlinked `current` is kept; older sibling dir is `old-version`; `(1)`/`.bak` copies detected; nothing auto-selected.
- [ ] **Step 4: Extend `rules.py`; run duplicate + rule tests:** PASS.
- [ ] **Step 5: Add `tpm duplicates` CLI (read-only) and JSON shape** from the spec; never deletes.
- [ ] **Step 6: Full suite, commit, push** (`feat(storage): detect duplicates and old versions`).

---

### Task 4: Safe actions, confirmation, quarantine, restore, audit

**Files:**
- Create: `src/tpm/storage/actions.py`
- Modify: `src/tpm/cli.py` (`clean --safe/--select/--category/--suggestions`, `restore`, `--dry-run`)
- Modify: `src/tpm/cleanup.py` (deprecate nothing; plain `clean` unchanged)
- Test: `tests/test_actions.py`

**Interfaces:**
- Consumes: Task 1-3 items/groups.
- Produces:
  - `actions.PlannedAction` dataclass: `item, method` (`"delete"` or `"quarantine"`).
  - `actions.build_plan(items, allow_permanent_tiers=("safe", "rebuildable")) -> list[PlannedAction]`.
  - `actions.recheck(item) -> tuple[bool, str]`.
  - `actions.execute_plan(plan, dry_run=True, confirm=None, quarantine_root=None, audit_path=None) -> ActionResult` with `done, skipped, errors, bytes, dry_run`.
  - `actions.quarantine_item(item, action_id, ...) -> str`, `actions.list_quarantine(...)`, `actions.restore_action(action_id, ...)`.
  - `ActionResult.to_dict()`.
  - CLI: `clean --safe`, `clean --select`, `clean --category`, `clean --suggestions`, `restore --list/--id`, `--dry-run`, `--yes`.

- [ ] **Step 1: Write failing plan tests:** safe/rebuildable → `delete`; review/keep/user-file → `quarantine`; `user-file` never in a default plan; `--suggestions` plan starts empty and only includes explicitly passed items.
- [ ] **Step 2: Implement `build_plan`; run tests (pass).**
- [ ] **Step 3: Write failing re-check tests:** changed size, changed mtime, now-symlink, vanished path, outside-root path, protected path → `(False, reason)`; unchanged → `(True, "")`.
- [ ] **Step 4: Implement `recheck`; run tests (pass).**
- [ ] **Step 5: Write failing action tests (all `dry_run=True` except temp-dir quarantine round-trip):** dry run changes nothing; confirm callback rejection changes nothing; quarantine round-trip restores; cross-fs copy verifies and original removed only after match; audit JSONL written; protected/outside root refused.
- [ ] **Step 6: Implement `execute_plan`, quarantine/restore, audit.** Layout `<action-id>/<root-label>/<relative-path>` + `manifest.json`; same-fs rename else verified copy; fail closed.
- [ ] **Step 7: Wire CLI commands.** Plain `tpm clean` keeps existing package/orphan path; new flags never call `cleanup.py` package commands. Non-interactive stdin prints plan and does nothing without `--yes`; `--json` without `--yes` is a dry run.
- [ ] **Step 8: Full suite, commit, push** (`feat(storage): safe cleanup with quarantine and restore`).

---

### Task 5: TUI mouse/touch, arrows, multi-select everywhere

**Files:**
- Modify: `src/tpm/tui.py`
- Test: `tests/test_tui_input.py`

**Interfaces:**
- Consumes: Task 1-4 APIs.
- Produces:
  - `Screen.move(delta)`, `Screen.toggle_select()`, `Screen.select_all_visible()`, `Screen.clear_selection()`, `Screen.activate()`.
  - `Screen.row_at(y: int, start_y: int, scroll: int, count: int) -> int | None` (pure, testable).
  - `Screen.handle_nav(k) -> bool` covering arrows, `j/k`, `PgUp/PgDn`, `Home/End`.
  - `App._mouse_to_row(my) -> int | None`; click selects; second click on selected row activates; `BUTTON1_CLICKED` on checkbox toggles; `BUTTON4/5` scrolls.
  - Screens: `StorageOverview`, `Analyzer`, `UserFiles`, `Duplicates`, `Restore`, shared `ConfirmAction` modal, `ProgressOverlay`.
- [ ] **Step 1: Write failing pure tests** for `row_at` (boundaries, scroll, empty), `handle_nav`, toggle, select-all-visible, and mouse row mapping.
- [ ] **Step 2: Refactor `Screen` helpers; run tests (pass).**
- [ ] **Step 3: Update `CacheScreen`, `Orphans`, `PkgList`, `Search`, `Storage` to use shared helpers** so mouse/touch/wheel/multi-select work on every list screen.
- [ ] **Step 4: Add the new storage screens and confirmation modal.** User files never delete by default; `S` opens Additional suggestions with nothing selected; typed `yes` for review/quarantine, `y` for safe.
- [ ] **Step 5: Add background scan/hash progress overlay** (worker thread updates counters; only the main thread draws curses).
- [ ] **Step 6: Smoke-test via `tpm tui` in a pty if available; otherwise verify `_smoke()` still works.** Full suite, commit, push (`feat(tui): storage screens with mouse and multi-select`).

---

### Task 6: Docs, installer, packaging, version

**Files:**
- Modify: `README.md`, `GUIDE.md`, `ARCHITECTURE.md`, `AGENTS.md`
- Modify: `install.sh`, `build-deb.sh`
- Modify: `pyproject.toml`, `src/tpm/__init__.py` (version `0.2.0`)
- Test: full suite + shell syntax checks

**Interfaces:**
- Consumes: all prior tasks.
- Produces: documented commands, safety model, user-file segregation, quarantine/restore, and installer directories for quarantine/audit.

- [ ] **Step 1: Update `README.md`/`GUIDE.md`** with `storage`, `analyze`, `duplicates`, `clean --safe/--select/--suggestions`, `restore`, JSON examples, and the safety/confirmation rules.
- [ ] **Step 2: Update `ARCHITECTURE.md`/`AGENTS.md`** module table and testing count.
- [ ] **Step 3: Update `install.sh`** to create `$XDG_DATA/tpm/quarantine` and `$XDG_STATE/tpm` and print the new quick-start commands; keep it non-destructive.
- [ ] **Step 4: Update `build-deb.sh`** version default and include new docs/modules (source copy already covers `src/tpm`; verify).
- [ ] **Step 5: Bump version to `0.2.0`** in `pyproject.toml` and `src/tpm/__init__.py`; update README artifact name.
- [ ] **Step 6: Verify:** `bash -n install.sh`, `bash -n build-deb.sh`, `python3 -m unittest discover -s tests -v` all pass.
- [ ] **Step 7: Commit and push** (`docs(storage): document v0.2 storage analyzer`).

---

## Self-Review Checklist

- [ ] Every spec section maps to a task (fast scan, classification, duplicates, old versions, safety, user files, CLI, TUI, docs).
- [ ] Every Review Focus line has a test in its owning task.
- [ ] Names/types match across tasks (`StorageItem`, `WalkEntry`, `PlannedAction`, `ActionResult`).
- [ ] No task deletes real user files; action tests use temp trees and `dry_run=True`.
- [ ] Plan is shorter than the spec and leaves implementation bodies to the executor.
