import os
import shutil
import tempfile
import time
import unittest

from _path import *  # noqa: F401,F403
from tpm.storage.models import StorageItem
from tpm.storage.rules import classify, effective_tier, is_protected
from tpm.storage.walker import WalkEntry

DAY = 86400


def _entry(path, root, kind="file", mtime=None):
    return WalkEntry(
        path=path, root=root, kind=kind, size=10, apparent_size=10,
        mtime=int(mtime if mtime is not None else time.time()),
        dev=0, ino=0)


class TestRules(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tpm-rules-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _classify(self, rel, kind="file", make=False):
        path = os.path.join(self.root, rel)
        if make:
            if kind == "dir":
                os.makedirs(path, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, "a").close()
        return classify(_entry(path, self.root, kind))

    def test_user_content_is_keep(self):
        self.assertEqual(self._classify("Downloads/notes.txt")[:2],
                         ("user-file", "keep"))
        self.assertEqual(self._classify("Documents/report.zip")[:2],
                         ("user-file", "keep"))

    def test_user_content_beats_installer_and_temp(self):
        self.assertEqual(self._classify("Downloads/setup.deb")[:2],
                         ("user-file", "keep"))
        self.assertEqual(self._classify("Downloads/x.tmp")[:2],
                         ("user-file", "keep"))

    def test_cache(self):
        self.assertEqual(self._classify(".cache/pip/http/x")[:2],
                         ("cache", "safe"))
        self.assertEqual(
            self._classify("var/cache/apt/archives/x.deb")[:2],
            ("cache", "safe"))

    def test_python_bytecode(self):
        self.assertEqual(self._classify("pkg/__pycache__/m.pyc")[:2],
                         ("build", "safe"))

    def test_node_modules(self):
        self.assertEqual(self._classify("proj/node_modules/a/b.js")[:2],
                         ("build", "rebuildable"))

    def test_bare_build_not_classified_without_marker(self):
        result = self._classify("build/out.o")
        self.assertNotEqual(result[0], "build")
        os.makedirs(os.path.join(self.root, "proj"), exist_ok=True)
        open(os.path.join(self.root, "proj", "package.json"), "a").close()
        result = self._classify("proj/build/out.o")
        self.assertEqual(result[:2], ("build", "rebuildable"))

    def test_target_requires_cargo_toml(self):
        self.assertNotEqual(self._classify("target/bin")[0], "build")
        os.makedirs(os.path.join(self.root, "rust"), exist_ok=True)
        open(os.path.join(self.root, "rust", "Cargo.toml"), "a").close()
        self.assertEqual(
            self._classify("rust/target/bin")[:2], ("build", "rebuildable"))

    def test_venv_requires_pyvenv(self):
        os.makedirs(os.path.join(self.root, ".venv"), exist_ok=True)
        self.assertNotEqual(self._classify(".venv/lib/x")[0], "build")
        open(os.path.join(self.root, ".venv", "pyvenv.cfg"), "a").close()
        self.assertEqual(self._classify(".venv/lib/x")[:2],
                         ("build", "rebuildable"))

    def test_protected_config_and_credentials(self):
        self.assertEqual(self._classify(".ssh/id_ed25519")[:2],
                         ("essential", "keep"))
        self.assertEqual(self._classify("proj/.env")[:2],
                         ("essential", "keep"))
        self.assertTrue(is_protected(
            os.path.join(self.root, ".config", "tpm", "x"), [self.root]))
        self.assertTrue(is_protected(
            os.path.join(self.root, "proj", ".git", "config"), [self.root]))

    def test_logs_and_old_versions(self):
        self.assertEqual(self._classify("app.log")[:2], ("logs", "review"))
        self.assertEqual(self._classify("notes (1).txt")[:2],
                         ("old-version", "review"))
        self.assertEqual(self._classify("notes.txt.bak")[:2],
                         ("old-version", "review"))

    def test_installer_outside_user_area(self):
        self.assertEqual(self._classify("tool.deb")[:2],
                         ("installer", "review"))

    def test_temp_tier_is_age_dependent(self):
        path = os.path.join(self.root, "tmp", "scratch")
        item = StorageItem(
            path=path, root=self.root, kind="file", bytes=1,
            apparent_bytes=1, mtime=int(time.time()), category="temp",
            tier="safe")
        self.assertEqual(effective_tier(item, now=int(time.time())), "review")
        item.mtime = int(time.time()) - 8 * DAY
        self.assertEqual(effective_tier(item, now=int(time.time())), "safe")


class TestAnalyzer(unittest.TestCase):
    def setUp(self):
        from tpm.storage import analyzer
        self.analyzer = analyzer
        self.now = 1_000_000_000

    def _item(self, name, size, category, tier, age=0, root="/home/u",
              kind="file"):
        return StorageItem(
            path=os.path.join(root, name), root=root, kind=kind, bytes=size,
            apparent_bytes=size, mtime=self.now - age, category=category,
            tier=tier)

    def test_summary_excludes_user_files_from_reclaimable(self):
        items = [
            self._item(".cache/a", 100, "cache", "safe"),
            self._item("proj/node_modules/b", 200, "build", "rebuildable"),
            self._item("Downloads/c", 900, "user-file", "keep"),
        ]
        s = self.analyzer.summarize(items, now=self.now)
        self.assertEqual(s["total_bytes"], 1200)
        self.assertEqual(s["reclaimable_bytes"], 300)
        self.assertEqual(s["user_files"]["bytes"], 900)
        self.assertEqual(s["user_files"]["count"], 1)

    def test_analyze_excludes_user_files_by_default(self):
        items = [
            self._item(".cache/a", 100, "cache", "safe"),
            self._item("Downloads/c", 900, "user-file", "keep"),
        ]
        got = self.analyzer.analyze(items, now=self.now)
        self.assertEqual([i.path for i in got],
                         [os.path.join("/home/u", ".cache/a")])
        got = self.analyzer.analyze(items, now=self.now, suggestions=True)
        self.assertEqual(len(got), 2)
        got = self.analyzer.analyze(items, now=self.now, category="user-file")
        self.assertEqual(len(got), 1)

    def test_filters(self):
        items = [
            self._item(".cache/a", 100, "cache", "safe"),
            self._item(".cache/b", 500, "cache", "safe", age=40 * DAY),
            self._item("Downloads/c", 900, "user-file", "keep"),
        ]
        self.assertEqual(len(self.analyzer.analyze(
            items, min_size=200, now=self.now)), 1)
        self.assertEqual(len(self.analyzer.analyze(
            items, older_than_days=30, now=self.now)), 1)
        self.assertEqual(len(self.analyzer.analyze(
            items, search="b", now=self.now)), 1)
        self.assertEqual(len(self.analyzer.analyze(
            items, tier="safe", now=self.now)), 2)

    def test_sort_and_limit(self):
        items = [
            self._item(".cache/a", 100, "cache", "safe"),
            self._item(".cache/b", 300, "cache", "safe"),
        ]
        got = self.analyzer.analyze(items, now=self.now, sort="size")
        self.assertEqual([i.bytes for i in got], [300, 100])
        got = self.analyzer.analyze(items, now=self.now, sort="size", limit=1)
        self.assertEqual(len(got), 1)


if __name__ == "__main__":
    unittest.main()
