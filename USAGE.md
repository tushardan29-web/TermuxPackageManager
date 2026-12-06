# tpm v0.3.0 – Termux Package Manager & Storage Analyzer

> **Installed** via `pip install tpm` (or `dpkg -i dist/tpm_0.3.0_*.deb` on Termux).

---

## 📦 Quick installation (already done)

```bash
# From this repo (development)
pip install -e .

# Or from the built .deb (Termux) / wheel
dpkg -i dist/tpm_0.3.0_*.deb          # Termux / AArch64
pip install tpm                         # any platform
```

The first run creates a SQLite cache at `~/.local/share/tpm/tpm.db` and a quarantine directory at `~/.local/share/tpm/quarantine/`.

---

## 🛠️ Core commands (alphabetical)

| Command | What it does | Typical flags |
|---------|--------------|---------------|
| **`tpm scan`** | Index installed packages (apt/dpkg/pacman/uv). | `--refresh` force full rescan |
| **`tpm rescan`** | Force a full rescan of the package cache. | — |
| **`tpm list`** | List all packages (optionally filtered). | `--explicit`, `--shared`, `--orphans`, `--search <text>` |
| **`tpm search <term>`** | Grep package names/description. | — |
| **`tpm info <pkg>`** | Show detailed info for a package (JSON supported). | `--json` |
| **`tpm deps <pkg>`** | Show direct/recursive dependencies. | `--reverse` (what depends on it) |
| **`tpm rdeps <pkg>`** | Show reverse dependencies. | — |
| **`tpm orphans`** | List packages that no other package depends on. | `--json` |
| **`tpm files <pkg>`** | List files owned by a package. | `--json` |
| **`tpm storage`** | **Termux‑scoped storage overview** – cached snapshot of categories, reclaimable space, user‑file bucket. | `--depth N`, `--root PATH`, `--refresh`, `--json` |
| **`tpm storage <path>`** | Legacy drill‑down into a specific directory. | `--depth N` |
| **`tpm analyze`** | Filter & inspect the cached snapshot. | `--category`, `--tier`, `--search`, `--min‑size`, `--older‑than N`, `--sort`, `--limit`, `--user‑files`, `--suggestions`, `--refresh`, `--json` |
| **`tpm duplicates`** | Find content‑identical files (≥ 1 MiB by default). One copy kept, copies quarantined. | `--min‑size`, `--json` |
| **`tpm clean`** | Safe/rebuildable storage cleanup. | `--safe` (only safe/rebuildable), `--select` (all reclaimable), `--category <cat>`, `--suggestions` (user files as non‑selected suggestions), `--dry‑run`, `--yes` (act without prompting), `--root PATH`, `--json` |
| **`tpm restore`** | List or restore quarantined items. | `--list`, `--id <action‑id>`, `--json` |
| **`tpm cache`** | Detect and optionally clean APT/pip/npm/cargo/gradle/pacman/uv caches (interactive confirmation). | `--json` |
| **`tpm doctor`** | Diagnostics – broken deps, stale cache, root warning. | `--json` |
| **`tpm tui`** | Curses‑based TUI (mouse / touch, arrows, multi‑select). | — |
| **`tpm version`** | Print `tpm 0.3.0`. | — |
| **`tpm help`** | Show built‑in help. | — |

---

## 📁 Storage‑analyzer quick‑start

```bash
# 1️⃣ First scan (creates the snapshot, ~seconds on Termux)
tpm storage

# 2️⃣ Overview with totals & reclaimable space
tpm storage --json   # pure JSON for scripts

# 3️⃣ Look only at “safe” items (temp / cache that can be deleted)
tpm analyze --tier safe --json

# 4️⃣ Find duplicate files (read‑only)
tpm duplicates --json

# 5️⃣ Clean only the safe / rebuildable items (plan + re‑check)
tpm clean --safe          # shows the plan
tpm clean --safe --dry-run   # same, but makes no changes
tpm clean --safe --yes     # apply the plan after you’ve seen it

# 6️⃣ Quarantine‑only items (everything else)
tpm clean --suggestions   # user files listed, nothing auto‑selected
tpm restore --list       # see what’s in quarantine
tpm restore --id <id>    # restore a single quarantine action
```

*Every destructive action (clean, restore, duplicate quarantine) first shows a **plan** and then asks you to type **yes** before anything is actually moved/deleted. Non‑interactive scripts should use `--yes` **or** `--json` (dry‑run).*

---

## 🖥️ TUI (mouse / touch‑friendly)

```bash
tpm tui
```

- **j / k / ↑ / ↓** – move cursor  
- **Space** – toggle selection of the current row  
- **Enter** – on a folder: expand/collapse it; on a file: toggle selection  
- **← / → or h / l** – collapse / expand the selected folder  
- **a** – select/deselect all *visible* rows (user‑files are excluded on the suggestions screen)  
- **c** – open the **CacheScreen** (per‑item selection, “yes”‑confirmation)  
- **d** – delete the selected item(s) (after typed **yes**)  
- **r** – refresh the scan (storage overview, duplicates)  
- **u** – jump to “User files” view (never auto‑selected)  
- **D** – open **DuplicatesScreen** (per‑copy selection, quarantine)  
- **R** – open **RestoreScreen** (list & restore quarantined actions, typed **yes**)  
- **/** – filter/search input mode  
- **q / Esc** – go back / quit  

The storage list is a **collapsible hierarchy**: folders are shown once with
their aggregated size and a `+`/`-` marker; expand a folder to reveal its
subfolders and files. This avoids showing a parent folder and its children as
duplicate-looking rows. Searching or the user-files view switches to a flat
list so matches stay easy to inspect.

Mouse clicks work the same way: tap a row to select, tap again to toggle, tap the leading `[ ]` checkbox to select without opening, wheel scrolls.

---

## 🛡️ Safety guarantees (excerpt)

- **No direct `rm -rf`** – only `safe`/`rebuildable` items may be permanently deleted; everything else is **quarantined** (moved to `~/.local/share/tpm/quarantine/<action‑id>/` with a `manifest.json`).
- **Re‑check before act** – every plan is verified (size, mtime, root containment) immediately before execution.
- **User content excluded** – `Downloads`, `Documents`, media, etc. are always `keep` and never selected by `a` or mouse‑select‑all.
- **Root warning** – `tpm` prints a warning if started as root; all operations are designed for a normal user.
- **Subprocess safety** – all package‑manager calls use **argument arrays**, never shell strings; time‑outs and `capture_output=True` are enforced.
- **Database is a cache** – `tpm rescan` rebuilds the SQLite index from the real system; deleting the DB is always safe.

---

## 📚 Where to find more info

- **Full command reference** – `tpm help` (or read the `GUIDE.md` in the repo).  
- **Architecture & data‑flow** – `ARCHITECTURE.md`.  
- **Security model** – `SECURITY.md`.  
- **TUI screens & key‑maps** – `tui.py` source (docstrings & comments).  

Enjoy the new storage‑analysis power and the mouse‑friendly TUI! If you hit any edge‑case, run `tpm doctor --json` and file an issue on the repo.
