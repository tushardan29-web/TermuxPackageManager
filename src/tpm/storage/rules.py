"""Storage classification and protected-path rules.

The rule order is deliberate: protected paths first, then user content, then
outermost named ancestors (a ``node_modules`` is one thing). Leaf extension
rules run only when no ancestor matched.
"""

from __future__ import annotations

import os
from typing import Iterable, Sequence

from .models import StorageItem, USER_CONTENT_DIRS

PACKAGE_DIRS = ("bin", "lib", "libexec", "etc", "include")
CONFIG_DIRS = (".ssh", ".gnupg", ".termux", ".config")
SHELL_FILES = (
    ".bashrc", ".bash_profile", ".zshrc", ".zprofile", ".profile",
    ".inputrc", ".tmux.conf", ".gitconfig",
)
CREDENTIAL_SUFFIXES = (
    ".pem", ".key", ".p12", ".pfx", ".kdbx", ".ovpn", ".jks", ".keystore",
)
CREDENTIAL_NAMES = ("id_rsa", "id_ed25519", "id_ecdsa", "wallet.dat",
                    "credentials", "secrets")
CACHE_NAMES = (".cache", ".npm", ".yarn", ".pnpm-store", ".bun",
               ".cargo-registry", ".ccache")
BUILD_NAMES = ("node_modules", "target", "dist", "build", ".next", ".nuxt",
               ".svelte-kit", ".astro", ".turbo", ".parcel-cache",
               ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
               ".nox", "__pycache__")
VENV_NAMES = (".venv", "venv", "env")
BACKUP_NAMES = ("backup", "backups", ".backup", "backup-old")
PROJECT_MARKERS = (
    "package.json", "pyproject.toml", "setup.py", "setup.cfg",
    "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "settings.gradle",
    "Makefile", "CMakeLists.txt", "requirements.txt", "Gemfile",
)
TEMP_SUFFIXES = (".tmp", ".temp", ".swp", ".swo")
OLD_VERSION_SUFFIXES = (".bak", ".old", ".orig", ".rej", ".~")
INSTALLER_SUFFIXES = (".deb", ".rpm", ".apk", ".pkg", ".msi", ".dmg",
                      ".appimage", ".zip", ".tar", ".gz", ".xz", ".zst",
                      ".7z", ".rar")
MEDIA_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp3", ".mp4",
                  ".mkv", ".avi", ".mov", ".flac", ".ogg", ".wav")


def _parts(path):
    return [p for p in os.path.normpath(path).split(os.sep) if p]


def is_within(path: str, root: str) -> bool:
    path = os.path.abspath(path)
    root = os.path.abspath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def is_protected(path: str, roots: Sequence[str]) -> bool:
    """True if path must never be offered for deletion."""
    path = os.path.abspath(path)
    name = os.path.basename(path).lower()
    if name in CREDENTIAL_NAMES:
        return True
    if any(name.endswith(s) for s in CREDENTIAL_SUFFIXES):
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if "secret" in name or "credential" in name:
        return True
    for root in roots:
        if not is_within(path, root):
            continue
        rel = os.path.relpath(path, root)
        parts = _parts(rel)
        if not parts:
            return True
        if parts[0] in CONFIG_DIRS:
            return True
        if parts[0] in SHELL_FILES:
            return True
        if ".git" in parts:
            return True
        if parts[:3] == [".local", "share", "tpm"]:
            return True
        if parts[:2] in ([".local", "bin"], [".local", "lib"]):
            return True
        if parts[0] in PACKAGE_DIRS:
            return True
        joined = os.path.join(*parts)
        if joined.startswith(os.path.join("var", "lib", "dpkg")) or \
                joined.startswith(os.path.join("var", "lib", "pacman")):
            return True
    return False


def _has_marker(directory, markers=PROJECT_MARKERS):
    return any(os.path.exists(os.path.join(directory, m)) for m in markers)


def _is_build(name, prefix):
    if name in ("__pycache__", ".pytest_cache", ".mypy_cache",
                ".ruff_cache", ".tox", ".nox"):
        return True
    if name == "node_modules":
        return True
    parent = os.path.dirname(prefix)
    if name == "target":
        return os.path.exists(os.path.join(parent, "Cargo.toml"))
    if name in VENV_NAMES:
        return os.path.exists(os.path.join(prefix, "pyvenv.cfg"))
    if name in ("dist", "build", ".next", ".nuxt", ".svelte-kit", ".astro",
                ".turbo", ".parcel-cache"):
        return _has_marker(parent)
    return False


def _is_cache(name, prefix):
    if name in CACHE_NAMES:
        return True
    parent = os.path.basename(os.path.dirname(prefix))
    if name == "registry" and parent == ".cargo":
        return True
    if name == "caches" and parent == ".gradle":
        return True
    if name in ("pkg", "archives") and "cache" in _parts(prefix):
        return True
    return False


def _ancestor_match(prefix, name, root, depth, entry):
    """Return (category, tier, reason) for a matched ancestor, or None."""
    if is_protected(prefix, [root]):
        return ("essential", "keep", "protected configuration or credentials")
    if depth == 1 and name in USER_CONTENT_DIRS:
        return ("user-file", "keep", "user content — never auto-deleted")
    if name == ".git":
        return ("essential", "keep", "version-control history")
    if name in ("__pycache__", ".pytest_cache", ".mypy_cache",
                ".ruff_cache", ".tox", ".nox"):
        return ("build", "safe", "regenerated tool output")
    if _is_cache(name, prefix):
        return ("cache", "safe", "downloaded cache, rebuilt on demand")
    if depth == 1 and name in ("tmp", "temp") and \
            root != os.path.abspath(os.path.expanduser("~")):
        return ("temp", "safe", "temporary files")
    if _is_build(name, prefix):
        return ("build", "rebuildable", "build output, recreated on demand")
    if name in BACKUP_NAMES:
        return ("backup", "review", "backup — verify before removing")
    if ".proot-distro" in _parts(prefix) and name == "installed":
        return ("backup", "review", "proot distribution image")
    if name in ("log", "logs"):
        return ("logs", "review", "diagnostic logs")
    if depth == 1 and name in PACKAGE_DIRS:
        return ("packages", "keep", "installed package files")
    return None


def _leaf_match(path, name, is_dir):
    lower = name.lower()
    # Protection is handled by the ancestor loop; leaf rules handle content.
    if any(lower.endswith(s) for s in TEMP_SUFFIXES):
        return ("temp", "safe", "temporary file")
    if lower.endswith("~") or any(lower.endswith(s)
                                 for s in OLD_VERSION_SUFFIXES):
        return ("old-version", "review", "stale copy or backup")
    if "(1)" in name or "- copy" in lower or " copy" in lower:
        return ("old-version", "review", "duplicate-looking copy")
    if lower.endswith(".log"):
        return ("logs", "review", "diagnostic log")
    if lower.endswith(".pyc") or lower.endswith(".pyo"):
        return ("build", "safe", "regenerated Python bytecode")
    if any(lower.endswith(s) for s in INSTALLER_SUFFIXES):
        return ("installer", "review", "installer or archive")
    if any(lower.endswith(s) for s in MEDIA_SUFFIXES):
        return ("media", "review", "media file")
    if is_dir:
        return ("other", "review", "directory")
    return ("other", "review", "file")


def classify(entry, now=None) -> tuple[str, str, str]:
    """Return (category, base_tier, reason) for a WalkEntry/StorageItem."""
    path = os.path.abspath(entry.path)
    root = os.path.abspath(entry.root)
    rel = os.path.relpath(path, root)
    parts = _parts(rel)
    if not parts:
        return ("other", "review", "scan root")
    is_dir = getattr(entry, "kind", "file") == "dir"
    current = root
    for depth, name in enumerate(parts, start=1):
        current = os.path.join(current, name)
        matched = _ancestor_match(current, name, root, depth, entry)
        if matched is not None:
            return matched
    return _leaf_match(path, parts[-1], is_dir)


def effective_tier(item: StorageItem, now=None) -> str:
    """Age-dependent tier, recomputed at query/action time."""
    if item.tier == "keep":
        return "keep"
    if item.tier != "safe":
        return item.tier
    if item.category not in ("temp",):
        return item.tier
    if now is None:
        import time
        now = int(time.time())
    age = now - int(item.mtime or 0)
    if age < 7 * 86400:
        return "review"
    return "safe"
