# tpm - Termux Package Manager & Storage Analyzer

> GitHub: [tushardan29-web/TermuxPackageManager](https://github.com/tushardan29-web/TermuxPackageManager.git)

A safe, intelligent CLI/TUI tool that sits on top of your existing package
manager to answer: *What is consuming my storage? What depends on what?
What happens if I remove package X?*

**tpm does NOT replace apt/dpkg/pacman.** It analyzes, classifies, and
simulates -- then delegates actual operations to the real package manager.

## Quick Start

```sh
# Install
cd tpm && bash install.sh

# Or directly
pip install .

# Or from .deb (Termux)
dpkg -i dist/tpm_0.3.0_*.deb
```

```sh
# Index your installed packages
tpm scan

# See what is taking space
tpm list --largest
tpm storage            # Termux‑scoped overview (cached snapshot)
tpm analyze            # filterable storage analysis (--category, --tier, --search, etc.)
tpm duplicates         # find duplicate files (read‑only)
tpm clean --safe       # plan safe/rebuildable cleanup
tpm clean --suggestions # review user files as non‑selected suggestions
tpm restore --list     # list quarantined actions
tpm orphans

# Interactive TUI
tpm tui
```

## Features

| Category | Capabilities |
|----------|-------------|
| Package analysis | List, search, info, dependencies, reverse dependencies |
| Dependency classification | EXPLICIT, SHARED, SINGLE-USE, ORPHAN, ESSENTIAL |
| Removal simulation | Preview cascade effects before any system change |
| Storage analysis | Cached Termux scan: categories, tiers, user-file segregation, search/filter |
| Duplicate detection | Content-hash duplicate groups; keep one copy, quarantine the rest |
| Old versions | Detects old-version and leftover-installer files |
| Safe cleanup | Plan + recheck, permanent delete only for safe/rebuildable, quarantine for everything else |
| Restore & audit | List/restore quarantined actions; JSONL audit log |
| Cache cleanup | APT, pip, npm, cargo, gradle, pacman, uv -- with interactive confirmation |
| File listing | Per-package files, largest files, lazy-populated on demand |
| Health checks | Environment detection, dependency consistency, broken packages |
| Dual backend | apt/dpkg (Debian/Termux) + pacman (Arch) + uv (Python) with auto-detection |
| JSON output | Every command supports --json for scripting |
| Interactive TUI | curses TUI with mouse/touch, arrows, multi-select, storage screens |
| Delete operations | Package uninstall with simulation; storage cleanup with typed confirmation and quarantine |

## Installation Requirements

- Python 3.10 or later
- dpkg-query, pacman, or uv (for package data)
- No root required

## Supported Platforms

- **Termux** (Android) -- primary target
- **Debian/Ubuntu** -- fully supported
- **Arch Linux** -- fully supported via pacman backend

## Safety Model

- Never deletes package files directly
- Delegates to apt remove / pacman -R after explicit confirmation
- Simulate before every destructive operation
- Storage scans never follow symlinks or enter Android shared storage,
  other apps, or user content outside Termux
- User Downloads/Documents/media are shown separately and never
  auto-selected
- Only `safe`/`rebuildable` tiers can be permanently deleted; user
  content, backups, old versions, and duplicates are quarantined
- Every cleanup is rechecked immediately before acting
- Package names validated before any subprocess call
- SQLite database is a cache, never authoritative
- Running as root triggers a warning

## Documentation

- [User Guide](GUIDE.md) -- complete command reference with examples
- [Architecture](ARCHITECTURE.md) -- internal design and data flow
- [Security Model](SECURITY.md) -- safety guarantees and subprocess controls
- [Contributing](CONTRIBUTING.md) -- development workflow and test instructions

## Testing

```sh
python3 -m unittest discover -s tests
```

119 unit tests covering the package/dependency stack plus storage
walking, classification, duplicates, actions/quarantine, CLI, and TUI
helpers.

## License

MIT

See also [USAGE.md](USAGE.md) for a quick‑reference cheat‑sheet.
