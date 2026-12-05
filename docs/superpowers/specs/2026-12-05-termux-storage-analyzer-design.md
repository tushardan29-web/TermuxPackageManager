# TPM Termux Storage Analyzer — Design

- **Date:** 2026-12-05
- **Status:** Approved direction, pending reviewer check
- **Author:** tpm maintainers
- **Scope:** `tpm` v0.2 storage analysis & safe cleanup

## Intent

Termux users often run out of space without knowing what is safe to remove.
`tpm` already indexes packages and has small cache helpers, but it does not
give one trustworthy picture of everything Termux occupies, and the existing
filesystem scan is slow enough that screens feel frozen.

This feature makes `tpm` answer two questions:

1. **"What can I delete right now, safely?"** — an obvious, low-friction
   cleanup of regenerable junk.
2. **"What else is using space, and what happens if I remove it?"** — a
   detailed, filterable analysis where every item explains why it is safe,
   risky, or must be kept.

Everything is scoped to the Termux installation (`$PREFIX`) and the Termux
home (`$HOME`). `tpm` must never touch Android internal storage, shared
storage (`~/storage`), other apps, or files outside those roots.

## Goals

- One overview of total Termux storage, split into meaningful categories and
  safety tiers.
- Fast first paint and a visible progress indicator on long scans.
- Identify: temp files, caches, logs, build artifacts, backups, duplicate
  files, old versions/copies, essential/config files.
- **Segregate user files** (Downloads, Documents, Pictures, Movies, Music and
  similar) into their own visible bucket. They are never part of safe cleanup
  and never deleted blindly; at most they appear as non-selected "additional
  suggestions" that require explicit per-item review.
- Search and filtering by name, category, tier, size, age, and path.
- Safe deletion with an explicit confirmation before every change.
- Recoverable deletion for non-regenerable data (quarantine + restore).
- Consistent mouse/touch, arrow-key, multi-select interaction across list
  screens.
- Valid JSON for every command via `--json`.
- No regressions in existing package/dependency behaviour.

## Non-goals

- Deleting or inspecting Android shared storage, `/sdcard`, `~/storage`, other
  apps' data, or system partitions.
- Acting as an Android "phone cleaner".
- Automatically choosing which copy/version to keep without user review.
- Root/sudo operations.
- Network access or telemetry.
- Replacing `apt`/`pacman` package management.

## Anti-goals

- A command that deletes without showing a plan and receiving confirmation.
- Following symlinks out of `$HOME`/`$PREFIX`, or deleting through them.
- Counting cached files as user data, or user data as safe junk.
- Hiding risk behind a single "clean everything" button.
- Long, blocking scans that show no feedback.

## Constraints

- Python 3.10+, standard library only for core logic (`rich` remains optional
  for CLI presentation; curses for TUI).
- Works on Termux, Debian/Ubuntu, and Arch Linux.
- Read-only by default; destructive operations are opt-in.
- Subprocess argument arrays only, never shell strings.
- Preserve existing CLI commands and JSON contracts; additive changes only.
- Tests must never delete real user files.

## Scope roots and protected paths

**Allowed roots (canonical, resolved once at runtime):**

- `$HOME` (always).
- `$PREFIX` **only when Termux is detected** (prefix under the Termux app
  data dir). On Debian/Arch the fallback `PREFIX=/usr` is **not** in scope;
  analysis is `$HOME`-only there. `--root PATH` may explicitly add another
  root, but it must still pass the protected-path and device checks.
- `$TMPDIR` is in scope only when it resolves inside `$HOME` or `$PREFIX`.
  On Termux it is `$PREFIX/tmp`; on Linux `/tmp` is out of scope unless
  explicitly added with `--root`.

An operation is allowed only if the canonical path is inside one of the
active roots. Symlinks are never followed during scanning or deletion. A
symlink that points outside a root is skipped and reported as
`skipped: symlink`.

**Always protected (never offered for deletion, even under a root):**

- `$HOME/.ssh`, `$HOME/.gnupg`, `$HOME/.termux`, `$HOME/.config` (top-level
  config), shell startup files, `$HOME/.local/share/tpm`
- `.git` directories, repository roots without corroborating build markers
- `$PREFIX/bin`, `$PREFIX/lib`, `$PREFIX/etc`, package databases
- Key/credential-like names: `*.pem`, `*.key`, `*.p12`, `*.kdbx`, `*.ovpn`,
  `.env`, `id_*`, wallets, anything matching `secret`/`credential`
- The running Python environment and the `tpm` installation

**Cross-filesystem rule:** do not cross mount points. The scanner records the
device id of each root and refuses entries on a different device, so a mount
inside `$HOME` cannot leak the analysis to another volume.

## Concepts

- **StorageItem** — one file or directory worth reporting:
  `path`, `kind` (`file`/`dir`), `bytes` (on-disk), `apparent_bytes`,
  `mtime`, `root`, `category`, `tier`, `reason`, `flags`, optional
  `project`, `version`, `duplicate_group`.
- **Category** — what the thing is: `temp`, `cache`, `build`, `logs`,
  `backup`, `duplicate`, `old-version`, `packages`, `installer`, `media`,
  `user-file`, `essential`, `config`, `other`. `user-file` covers anything in
  the user's own content areas (`Downloads`, `Documents`, `Pictures`,
  `Movies`, `Music`, and similar), including installers/archives found there.
- **Tier** — how safe it is:
  - `safe` — regenerable, no user data (caches, temp, `__pycache__`).
  - `rebuildable` — safe but costs a rebuild/download (`node_modules`,
    `.venv`, `target` when a project marker proves it is build output).
  - `review` — user data or ambiguous (backups, duplicates, old versions,
    logs, old downloads).
  - `keep` — essential/config/credentials; shown for accounting only.
- **Scan snapshot** — a timestamped, cached result for a **set of roots** and
  an option set, reused by every view until invalidated. Each item records
  which root it belongs to, so totals, duplicate groups, and action plans do
  not double-count.

## Classification rules

Rules live in `src/tpm/storage/rules.py` as an ordered list of declarative
matchers. The **outermost matching named ancestor wins**, and everything
inside inherits its category/tier (a `node_modules` is one thing, not a heap
of unrelated files).

Examples (non-exhaustive):

| Match | Category | Tier | Reason |
|---|---|---|---|
| `$HOME/.cache/*` | cache | safe | tool cache, rebuilt on demand |
| `$PREFIX/var/cache/apt/archives/*.deb` | cache | safe | downloaded package cache |
| `$PREFIX/var/cache/pacman/pkg/*` | cache | safe | downloaded package cache |
| `**/__pycache__`, `**/*.pyc` | build | safe | regenerated by Python |
| `**/.pytest_cache`, `.mypy_cache`, `.ruff_cache` | cache | safe | tool cache |
| `$TMPDIR`, `$PREFIX/tmp/*` older than 7 days | temp | safe | stale temporary files |
| `**/node_modules` | build | rebuildable | reinstall dependencies |
| `**/.venv` + `pyvenv.cfg` | build | rebuildable | recreate environment |
| `**/target` + `Cargo.toml` | build | rebuildable | rebuild Rust output |
| `**/dist`, `.next`, `build` + project marker | build | rebuildable | rebuild output |
| `*.log` / `logs/` older than 30 days | logs | review | diagnostic history |
| `*.bak`, `*.old`, `*~`, `* (1)`, `* - Copy` | old-version | review | stale copy, verify first |
| `$HOME/.proot-distro/installed/*` | backup | review | distribution image |
| Anything under `Downloads`, `Documents`, `Pictures`, `Movies`, `Music` | user-file | keep | user content; never auto-deleted |
| Installers/archives inside a user-file area | user-file | keep | only a non-selected additional suggestion |
| `.ssh`, `.git`, `.config`, package DBs | essential | keep | never delete |

Ambiguity is resolved conservatively: if a marker file is missing, a rule
does not match. Bare `build`/`dist`/`target` names alone are never classified.
The classification list ships with unit tests for every rule.

**Age rules are evaluated at query/action time, not baked into the cached
snapshot.** The snapshot stores `mtime`, `category`, and a *base* tier; the
effective tier (e.g. temp older than 7 days, logs older than 30 days) is
computed whenever items are listed and again during the pre-action re-check.
This prevents a cached "safe" label from surviving a file crossing an age
threshold.

### User files are segregated and protected

User content is a first-class, separate bucket — not junk:

- `Downloads`, `Documents`, `Pictures`, `Movies`, `Music`, and equivalent
  user content areas are classified `user-file` / `keep`. They are shown on
  their own ("User files") in the overview and analyzer, with size, age, and
  search/filter, but are excluded from reclaimable totals.
- `clean --safe` and the default `clean --select` plan **never** include
  `user-file` items, and no user file is ever pre-selected.
- Large, old, or duplicate-looking user files may be surfaced only under an
  **Additional suggestions** view. Entering that view requires an explicit
  flag (`--suggestions` / `S` in the TUI), starts with nothing selected, and
  every deletion is per-item, quarantined, and requires typed confirmation.
- A duplicate group that contains a user file keeps the user-file copy
  preferentially and only ever suggests removing verified non-kept copies.
- The analyzer never assumes a file is disposable because of its name or
  location alone.

## Duplicate detection

Read-only, opt-in, and separate from the fast scan because hashing is
expensive.

- Candidate files must be >= `--min-size` (default 1 MiB), regular files,
  inside an allowed root, not protected, not symlinks, and not hardlinks
  already counted.
- Group by size; quick-hash a sample (head/middle/tail, 16 KiB each); only
  full-hash survivors (`hashlib.blake2b`, chunked, cancellable).
- A group needs at least two byte-identical files. Keep one copy chosen by:
  oldest mtime, then shortest path, then non-`(1)`/`copy` name. Never
  pre-select any other copy for deletion.
- Report reclaimable bytes as `group total - kept copy`. Groups are sorted by
  reclaimable size.
- Deletion is per-item and confirmed; duplicate deletions always go to
  quarantine, and the kept copy is re-hashed immediately before acting.
- Skip tiny files unless they are a same-size sibling of an original (e.g.
  `notes (1).txt` beside `notes.txt`).

## Old versions and copies

"Updated versions" is a review category, never auto-deleted.

- Detect **active** versions via symlinks/pointers (`current`, `default`,
  `versions/*/` with `.current`), package-manager state, or the version
  referenced by an installed package. Active version is `keep`.
- Detect **inactive** toolchain/version directories (e.g. rustup toolchains,
  Node/Python version managers, proot images, side-by-side package versions)
  as `old-version` / `review`.
- Detect same-name copy patterns (`(1)`, `- Copy`, `.bak`, `.old`, `~`) as
  `old-version`.
- Every such item displays the inferred version, why it is considered
  inactive, and what would be kept. Nothing is selected by default.

## Safety model

This is the most important part of the design.

1. **Confirmation before every change.** The TUI always opens a confirmation
   modal. The CLI always prints the plan and prompts. There is no implicit
   deletion. `--yes` is an explicit, documented opt-in for scripts and is
   never implied by other flags. `--json` never deletes unless `--yes` is
   also present.
2. **Plan → re-check → act.** Before touching any path, re-verify: still
   exists, still a regular file/dir (not a symlink), same size and mtime as
   the snapshot, still inside an allowed root, still not protected.
   Mismatches are skipped and reported.
3. **Quarantine for non-regenerable data.** `review`/`danger` deletions move
   items to
   `$HOME/.local/share/tpm/quarantine/<action-id>/<root-label>/<relative-path>`
   where `root-label` is `home` or `prefix` (so identical relative paths from
   different roots never collide). A `manifest.json` in the action directory
   records original absolute path, root, size, mtime, and hash where known.
   Same-filesystem moves use `os.rename`. Cross-filesystem moves (possible on
   Debian/Arch) use copy + fsync + verify + remove, and are refused when free
   space is insufficient or verification fails. `safe`/`rebuildable` items may
   be removed permanently after confirmation.
4. **Restore.** `tpm restore --list`, `tpm restore --id <action-id>`, and a
   TUI restore screen can move quarantined items back. Restore never
   overwrites: conflicting paths are refused and reported.
5. **Audit log.** Every action appends JSONL to
   `$HOME/.local/share/tpm/audit.jsonl` (timestamp, action, paths, bytes,
   result, errors).
6. **Protected-path guard is centralized.** One `is_protected(path, root)`
   function used by scanning, selection, deletion, and restore. Tests must
   cover each protected pattern and symlink escapes.
7. **Never follow symlinks**; use `lstat`/`follow_symlinks=False`.
8. **No shell strings** for any command execution; argument arrays only.
9. **User files are opt-in only.** `user-file` items are excluded from safe
   cleanup, default selections, select-all, and reclaimable totals. They may
   only be acted on from the explicit Additional suggestions view, one item at
   a time, always quarantined, with typed confirmation.

## Deletion UX

**CLI**

- `tpm storage` — **no-argument overview**: total across the default roots,
  per-category and per-tier totals, top directories, cache summary; `--json`.
  Backward compatibility: `tpm storage PATH` keeps the existing path-breakdown
  behaviour and JSON shape, with new keys added additively.
- `tpm analyze [root]` — detailed items with `--category`, `--tier`,
  `--search`, `--min-size`, `--older-than`, `--sort`, `--limit`, `--json`.
  With no root it uses the same default root set as `storage`. User files are
  shown in their own section; `--suggestions` additionally lists large/old/
  duplicate-looking user files, none selected.
- `tpm analyze --user-files` — dedicated user-content view: Downloads,
  Documents, media, with size/age/search and no delete actions in the default
  view.
- `tpm duplicates [root]` — read-only duplicate groups and reclaimable bytes.
- `tpm clean --safe` — scan, show safe-tier plan, confirm once, then remove
  safe/rebuildable items (preview lists every path). It **never** includes
  `user-file` items, and it does **not** run `apt autoremove`/`pacman -Rns`
  or remove packages.
- `tpm clean --select` — interactive multi-select plan (default plan is
  nothing selected; user files are absent unless the Additional suggestions
  view is entered).
- `tpm clean --category cache --tier review` — explicit filtered cleanup;
  review items are quarantined.
- `tpm restore --list` / `tpm restore --id ID` — undo quarantined changes.
- Plain `tpm clean` keeps its existing package-manager/orphan interactive
  behaviour. Package cache removal continues to use the audited backends in
  `cleanup.py`; filesystem analysis/cleanup is the new `storage/actions.py`
  path. `--safe`/`--select`/`--category` never fall through to package
  manager commands.

Every destructive command supports `--dry-run` and prints the same plan it
would execute. Non-interactive stdin prints the plan and does nothing unless
`--yes`.

**TUI**

- New **Storage Overview** screen: category/tier summary, total size,
  drill-down, filter (`/`), sort, refresh (`r`), safe-clean (`c`), duplicate
  scan (`D`), restore (`R`), help (`?`). A separate **User files** row opens
  the user-content view and is visually distinct from reclaimable space.
- **Analyzer** screen: scrollable/filterable item list with category, tier,
  size, age, reason; multi-select; detail pane.
- **User files** screen: Downloads, Documents, Pictures, Movies, Music with
  size/age/search; no delete key by default; an `S` "Additional suggestions"
  mode lists only explicit, non-selected candidates and requires typed
  confirmation + quarantine.
- **Duplicates** screen: groups with kept copy marked, selectable extras;
  groups containing user files keep the user-file copy and label the rest as
  suggestions only.
- **Confirm modal** reused everywhere: count, bytes, tier mix, destination
  (delete vs quarantine), and `y` for safe / type `yes` for review/danger.
- Progress overlay while scanning or hashing, showing current path, dirs,
  files, and bytes found; main loop stays responsive.

## Interaction model (mouse, touch, arrows, multi-select)

Applies to **every** list screen, not only storage.

- **Arrow keys / `j` `k`**: move selection; `PgUp`/`PgDn`, `Home`/`End`.
- **Mouse/touch click**: select the row under the pointer.
- **Click selected row again / double-click**: activate (open/confirm).
- **Click checkbox column** (`[ ]`/`[x]`): toggle multi-select without
  opening.
- **Mouse wheel**: scroll the list, move selection when at the edge.
- **Space**: toggle current item in multi-select.
- **`a`**: select all visible (filtered) items; pressing again clears.
- **Esc**: clear filter, then selection, then go back.
- **Footer hints** always show the keys available on that screen and are
  tappable where practical (shortcuts are also single letters).
- Multi-select state is per screen, survives scrolling and filtering, and is
  cleared after an action.
- Clicking header/footer/empty space does nothing destructive.
- Mouse handling is centralized in `App` + `Screen` helpers so screens share
  one tested implementation.

## Performance and progress

Problems today: `Storage._load` rescans on every draw; `detect_caches` scans
each cache repeatedly; `scan_dir_size` calls `realpath` per entry and
re-walks subtrees.

Design:

- A single iterative `os.scandir` walker that uses
  `entry.stat(follow_symlinks=False)`, `st_blocks * 512` for on-disk size
  (fallback `st_size`), deduplicates hardlinks by `(st_dev, st_ino)`, and
  never follows symlinks or crosses devices.
- Parallelize across top-level children with a bounded
  `ThreadPoolExecutor` (I/O-bound); a thread-safe progress counter.
- Scan once, cache the snapshot in SQLite (`storage_items` + `storage_scans`)
  with an options hash; default TTL 10 minutes, `--refresh` forces a rescan,
  and a root/dir mtime check enables cheap early invalidation.
- Load screens from the cached snapshot; never scan from `draw()`. Scanning
  runs on a background thread in the TUI while the main thread redraws a
  progress overlay (only the main thread touches curses).
- CLI uses `rich.progress` on a TTY and quiet/percent lines otherwise; JSON
  commands remain valid JSON on stdout with progress on stderr.
- Hash pass is chunked and cancellable, and reports progress the same way.

## Data model changes

Additive SQLite tables (created via `CREATE TABLE IF NOT EXISTS`):

- `storage_scans(scan_id TEXT PRIMARY KEY, roots TEXT, options_hash TEXT,
  started_at INTEGER, finished_at INTEGER, total_bytes INTEGER,
  item_count INTEGER)` — `roots` is a JSON array of canonical roots.
- `storage_items(scan_id TEXT, path TEXT, root TEXT, kind TEXT, bytes INTEGER,
  apparent_bytes INTEGER, mtime INTEGER, category TEXT, tier TEXT,
  reason TEXT, flags TEXT, PRIMARY KEY(scan_id, path))` — `tier` is the base
  tier; age-dependent effective tiers are computed at query time.

Existing `storage_paths` remains for backward compatibility. Old databases
upgrade automatically; deleting the DB remains safe.

## CLI/JSON contracts

- All read commands keep stdout valid JSON in `--json` mode; diagnostics and
  progress go to stderr.
- `storage` JSON: `{roots, total_bytes, categories: [...], tiers: [...],
  user_files: {bytes, count, areas: [...]}, largest: [...], scan: {...}}`.
- `analyze` JSON: `{roots, filters, items: [{path, bytes, category, tier,
  reason, mtime}], user_files: [...], suggestions: [...], total_bytes,
  scan}`. `suggestions` is always present but empty unless `--suggestions`
  is passed, and is never selected by default.
- `duplicates` JSON: `{groups: [{hash, size, keep, copies: [...],
  reclaimable_bytes}], reclaimable_bytes}`.
- `clean` JSON: `{dry_run, items, total_bytes, results: [...]}`.
- `restore` JSON: `{entries: [...]}`.
- Exit codes: `0` success/no-op, `1` error/refused, `2` usage.

## Architecture

New modules under `src/tpm/storage/`:

| Module | Responsibility |
|---|---|
| `walker.py` | Fast async/parallel filesystem walker, progress, hardlink/device safety |
| `rules.py` | Declarative classification and protected-path matcher |
| `index.py` | Scan snapshot caching, options hash, TTL/invalidation |
| `analyzer.py` | Builds categorized `StorageItem`s, totals, filters, search/sort |
| `duplicates.py` | Size/sample/full hashing, grouping, keep-copy choice |
| `actions.py` | Plan, re-check, delete/quarantine, restore, audit log |
| `models.py` | `StorageItem`, tier/category constants, serialization |

Updated: `storage/scanner.py` (delegate/replace slow helpers),
`cli.py` (new commands/options), `tui.py` (new screens + shared input
helpers), `database.py` (schema), `docs`/`README`/`AGENTS.md`.

## Testing

Existing suite must keep passing: `python3 -m unittest discover -s tests`.

New tests (temp dirs only, never real user files):

- walker: symlink skip, device-boundary refusal, hardlink dedupe, permission
  errors, progress callbacks, cache invalidation.
- rules: every table rule, outermost-ancestor inheritance, marker-file
  requirements, protected paths/credentials.
- analyzer: totals, search, filters (category/tier/size/age), sorting.
- user files: Downloads/Documents/media are `user-file`/`keep`; excluded from
  reclaimable totals, `clean --safe`, default selection and select-all; only
  appear under `--suggestions` with nothing preselected; deletion requires
  typed confirmation and quarantine.
- duplicates: size grouping, sample/full hash, keep-copy choice, hardlink
  exclusion, min-size, cancelling.
- actions: plan construction, confirmation gate, re-check on changed
  size/mtime/symlink, quarantine/restore round-trip, audit entries,
  protected/outside-root refusal.
- CLI: `--json` validity for storage/analyze/duplicates/clean/restore,
  dry-run prints plan and deletes nothing, non-interactive does nothing.
- TUI: shared input helper unit tests (mouse row mapping, toggle vs
  activate, wheel, select-all); no curses integration required.

## Milestones

Each milestone ends with tests + `git add`/`commit`/`push`.

1. **Foundation:** `models.py`, `walker.py`, `index.py`, DB tables, progress,
   tests. No new deletion paths.
2. **Classification:** `rules.py`, `analyzer.py`, enhanced `storage` and new
   `analyze` commands, search/filter/sort, JSON, TUI overview from cache.
3. **Findings:** `duplicates.py`, old-version/copy detection, read-only
   `duplicates` command and TUI screen.
4. **Safe actions:** `actions.py`, confirmation gate, re-check, quarantine,
   restore, audit, `clean --safe/--select/--category`, tests.
5. **Interaction:** shared mouse/touch/wheel/multi-select helpers across all
   list screens; progress overlay; TUI polish.
6. **Docs & release:** README/GUIDE/ARCHITECTURE/AGENTS updates, packaging
   check, full test run.

## Resolved reviewer questions

1. **Linux roots** — `/usr` is not in scope on Debian/Arch; analysis is
   `$HOME`-only there, while Termux adds `$PREFIX`. Explicit `--root` can add
   a root but not bypass safety checks.
2. **`storage` JSON** — no-arg `storage` gets the new overview shape;
   `storage PATH` preserves the old shape and keys, adding new keys
   additively. `analyze` covers detailed filtered views.
3. **`clean` vs `cleanup.py`** — plain `clean` keeps package/orphan
   behaviour and the audited backends. The new `--safe`/`--select`/
   `--category` paths operate on filesystem items only and never invoke
   package-manager removal.
4. **Cross-filesystem quarantine** — same-fs rename; otherwise copy + fsync +
   verify + remove, refused if free space is insufficient or verification
   fails. Layout is `<action-id>/<root-label>/<relative-path>` plus a
   `manifest.json`; `restore --id` refers to one action.
5. **Snapshot roots** — one `scan_id` covers a **set** of roots stored as
   JSON; each item records its root; totals and duplicate groups de-duplicate
   across roots; invalidation is per options hash and per root mtime.
6. **Age rules** — evaluated at query/action time from stored `mtime`; the
   snapshot stores a base tier only.
7. **`$TMPDIR` outside roots** — out of scope unless explicitly added with
   `--root`; on Termux it is inside `$PREFIX`.

## Risks

- Termux/Android filesystem quirks (hardlinks, permission errors, unusual
  mounts): handled by defensive errors and device checks; never crash.
- Hashing very large files is slow: opt-in, size-gated, cancellable,
  progress-reported.
- Version inference can be wrong: old versions are always `review`, never
  preselected; active version is `keep`.
- Cache can go stale: TTL + `--refresh`, and re-check before acting.
- TUI threading: only the main thread draws; worker communicates via a
  thread-safe progress object.

## Calls made by the builder (review these)

- Duplicate default minimum size: 1 MiB.
- `node_modules`/`.venv`/`target` are `rebuildable`, not `safe`.
- Safe clean may permanently delete only `safe`/`rebuildable` items; every
  other tier goes to quarantine.
- Cache TTL: 10 minutes, plus `--refresh`.
- `--yes` remains available for scripting but is never implicit.
- Logs and old downloads default to 30 days; temp defaults to 7 days.
- Default roots: `$HOME` always; `$PREFIX` only on Termux; Linux is
  `$HOME`-only unless `--root` is given.
- Age-dependent labels are computed at query/action time, not cached.
- `storage PATH` keeps its legacy JSON shape; no-arg `storage` is the new
  overview.
- Cross-filesystem quarantine uses verified copy, not a silent refusal, and
  fails closed on insufficient space or verification error.
- User content areas are `user-file`/`keep`, shown separately, excluded from
  reclaimable totals and safe cleanup, and only offered as non-selected
  Additional suggestions behind an explicit flag with per-item typed
  confirmation + quarantine.

## What is left to the builder

Implementation details of matching patterns, exact wording of reasons,
progress rendering, and the internal shape of the TUI detail pane. These do
not change the safety model or the user-visible contract above.
