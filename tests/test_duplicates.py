import os
import shutil
import tempfile
import time
import unittest

from _path import *  # noqa: F401,F403
from tpm.storage.duplicates import choose_keep, find_duplicates
from tpm.storage.models import StorageItem


def _item(path, category="other", mtime=100):
    return StorageItem(
        path=path, root=os.path.dirname(path), kind="file",
        bytes=os.path.getsize(path), apparent_bytes=os.path.getsize(path),
        mtime=mtime, category=category, tier="review")


class TestDuplicates(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-dup-")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, name, data):
        path = os.path.join(self.tmpdir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_identical_files_grouped(self):
        a = self._write("a.bin", b"same-content" * 100)
        b = self._write("b.bin", b"same-content" * 100)
        groups = find_duplicates([_item(a), _item(b)], min_size=1)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].reclaimable_bytes, os.path.getsize(a))
        self.assertEqual(len(groups[0].copies), 1)

    def test_same_size_different_content_not_grouped(self):
        a = self._write("a.bin", b"A" * 500)
        b = self._write("b.bin", b"B" * 500)
        self.assertEqual(find_duplicates([_item(a), _item(b)], min_size=1), [])

    def test_min_size_filters(self):
        a = self._write("a.bin", b"x" * 10)
        b = self._write("b.bin", b"x" * 10)
        self.assertEqual(
            find_duplicates([_item(a), _item(b)], min_size=100), [])

    def test_choose_keep_prefers_user_file_then_oldest(self):
        a = self._write("old.bin", b"x" * 10)
        b = self._write("new.bin", b"x" * 10)
        keep = choose_keep([_item(a, mtime=1), _item(b, mtime=2)])
        self.assertEqual(keep.path, a)
        keep = choose_keep([
            _item(a, category="other", mtime=1),
            _item(b, category="user-file", mtime=2)])
        self.assertEqual(keep.path, b)

    def test_cancel_returns_empty(self):
        a = self._write("a.bin", b"x" * 10)
        b = self._write("b.bin", b"x" * 10)
        self.assertEqual(
            find_duplicates([_item(a), _item(b)], min_size=1,
                            cancel=lambda: True), [])


class TestOldVersions(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-ver-")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _version_dir(self, manager, name, mtime):
        path = os.path.join(self.tmpdir, manager, name)
        os.makedirs(path)
        with open(os.path.join(path, "file"), "w") as f:
            f.write(name)
        os.utime(path, (mtime, mtime))
        return StorageItem(
            path=path, root=self.tmpdir, kind="dir",
            bytes=100, apparent_bytes=100, mtime=mtime,
            category="other", tier="review")

    def test_symlink_marks_active_version_kept(self):
        tools = os.path.join(self.tmpdir, ".rustup", "toolchains")
        stable = self._version_dir(".rustup/toolchains", "stable", 100)
        nightly = self._version_dir(".rustup/toolchains", "nightly", 200)
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks unsupported")
        try:
            os.symlink(os.path.join(tools, "stable"),
                       os.path.join(tools, "current"))
        except OSError:
            self.skipTest("symlinks unsupported")
        from tpm.storage.versions import find_old_versions
        old = find_old_versions([stable, nightly])
        self.assertEqual([i.path for i in old], [nightly.path])
        self.assertIn("stable", old[0].reason)

    def test_no_pointer_keeps_newest(self):
        old = self._version_dir(".pyenv/versions", "3.10.0", 100)
        new = self._version_dir(".pyenv/versions", "3.12.0", 200)
        from tpm.storage.versions import find_old_versions
        found = find_old_versions([old, new])
        self.assertEqual([i.path for i in found], [old.path])


if __name__ == "__main__":
    unittest.main()
