# AGENTS.md

## Project

tpm v0.3.0 -- Termux Package Manager & Storage Analyzer.
Works on Termux (Android), Debian/Ubuntu, and Arch Linux.
Python 3.10+, curses for TUI, SQLite for index.

## Key Modules

| Module | Purpose |
|--------|---------|
| `src/tpm/cli.py` | 21 CLI commands, argparse, JSON output |
| `src/tpm/tui.py` | curses TUI, mouse/touch, multi-select, storage screens |
| `src/tpm/core.py` | SystemState loading, freshness checks |
| `src/tpm/scanner.py` | Scan orchestration, staleness detection |
| `src/tpm/database.py` | SQLite index, schema, read/write |
| `src/tpm/config.py` | TOML-like config reader |
| `src/tpm/cleanup.py` | Cache cleanup backends |
| `src/tpm/environment.py` | Termux vs Linux detection |
| `src/tpm/formatter.py` | Binary size formatting |
| `src/tpm/validation.py` | Package name validation |
| `src/tpm/dependency/parser.py` | Debian dependency expressions |
| `src/tpm/dependency/graph.py` | Adjacency graph, classification |
| `src/tpm/removal/simulator.py` | Graph reachability simulation |
| `src/tpm/package/backend.py` | AptBackend + PacmanBackend |
| `src/tpm/storage/scanner.py` | Legacy filesystem scanner, cache detection |
| `src/tpm/storage/walker.py` | Depth-limited walker, symlink/protected pruning |
| `src/tpm/storage/rules.py` | Category/tier classification, protection |
| `src/tpm/storage/analyzer.py` | Filtering, sorting, summaries, suggestions |
| `src/tpm/storage/service.py` | Root detection, cached snapshot orchestration |
| `src/tpm/storage/duplicates.py` | Content-hash duplicate detection |
| `src/tpm/storage/versions.py` | Old-version and leftover-installer detection |
| `src/tpm/storage/actions.py` | Plans, recheck, quarantine, restore, audit |

## Backend Details

Both backends produce identical record dicts:
- `name`, `version`, `architecture`, `status`, `installed_size`,
  `explicitly_installed`, `essential`, `priority`, `source`, `description`,
  `depends_groups`

**AptBackend**: reads dpkg status via `dpkg-query -W -f=...` with STX
separator; `apt-mark showmanual` for explicit list.

**PacmanBackend**: reads `$PREFIX/var/lib/pacman/local/*/desc` files
directly; `pacman -Ql` for file lists; `%REASON%` for explicit/dependency.

## Testing

```sh
python3 -m unittest discover -s tests
```

Storage tests: test_walker, test_index, test_rules, test_cli_storage,
test_duplicates, test_actions, test_cli_actions, test_tui_storage.
Legacy tests: parser, graph, simulator, formatter, validation, database,
pacman, cleanup.

## Safety Rules

- Never run `apt remove` or `pacman -R` in tests/development
- Never delete package files directly
- Read-only inspection only during development
- Subprocess argument arrays, never shell strings
- Validate package names via `tpm.validation`
- Storage scans are read-only; never follow symlinks or enter
  Android shared storage / other apps
- Only `safe`/`rebuildable` tiers may be permanently deleted; user
  content, backups, old versions and duplicates go to quarantine
- Destructive CLI paths require explicit `--yes`; TUI requires typed `yes`

## CLI Commands

scan, rescan, list, search, info, deps, rdeps, orphans, files,
storage, analyze, duplicates, largest, cache, clean, restore,
remove, doctor, tui, version, help

## JSON Output

Every command supports `--json`. Stdout is valid JSON only; errors
go to stderr.

## Installation

```sh
pip install -e .       # development
pip install .          # install
dpkg -i dist/*.deb     # Termux .deb
bash install.sh        # guided install
```
