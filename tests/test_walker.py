import os
import shutil
import tempfile
import unittest

from _path import *  # noqa: F401,F403
from tpm.storage.walker import ScanProgress, walk_roots


class TestWalker(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-walk-")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, name, data=b"x"):
        path = os.path.join(self.tmpdir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_does_not_follow_symlink_outside_root(self):
        self._write("inside.txt", b"inside")
        outside = tempfile.mkdtemp(prefix="tpm-outside-")
        try:
            outside_file = os.path.join(outside, "secret.txt")
            with open(outside_file, "wb") as f:
                f.write(b"secret")
            os.symlink(outside_file, os.path.join(self.tmpdir, "link.txt"))
            entries = walk_roots([self.tmpdir])
            paths = {e.path for e in entries}
            self.assertNotIn(outside_file, paths)
            self.assertNotIn(os.path.join(self.tmpdir, "link.txt"), paths)
            self.assertIn(os.path.join(self.tmpdir, "inside.txt"), paths)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_symlink_loop_terminates(self):
        loop = os.path.join(self.tmpdir, "loop")
        os.makedirs(loop)
        os.symlink(self.tmpdir, os.path.join(loop, "back"))
        entries = walk_roots([self.tmpdir])
        self.assertTrue(entries)

    def test_hardlink_counted_once(self):
        first = self._write("first.txt", b"0123456789")
        second = os.path.join(self.tmpdir, "second.txt")
        if not hasattr(os, "link"):
            self.skipTest("hardlinks unsupported here")
        try:
            os.link(first, second)
        except OSError:
            self.skipTest("hardlinks unsupported here")
        entries = walk_roots([self.tmpdir])
        files = [e for e in entries if e.kind == "file"]
        self.assertEqual(len(files), 1)
        self.assertIn(files[0].path, (first, second))

    def test_progress_counts(self):
        self._write("a.txt", b"12345")
        self._write("sub/b.txt", b"12345")
        progress = ScanProgress()
        walk_roots([self.tmpdir], progress=progress)
        snap = progress.snapshot()
        self.assertTrue(snap["done"])
        self.assertGreaterEqual(snap["files"], 2)
        self.assertGreaterEqual(snap["dirs"], 2)
        self.assertGreaterEqual(snap["bytes"], 10)
        self.assertTrue(snap["current"])

    def test_unreadable_directory_does_not_crash(self):
        locked = os.path.join(self.tmpdir, "locked")
        os.makedirs(locked)
        self._write("locked/file.txt", b"x")
        os.chmod(locked, 0)
        try:
            entries = walk_roots([self.tmpdir])
            self.assertIsInstance(entries, list)
        finally:
            os.chmod(locked, 0o700)

    def test_directory_sizes_aggregate(self):
        self._write("sub/a.txt", b"1234")
        self._write("sub/deep/b.txt", b"5678")
        entries = walk_roots([self.tmpdir])
        by_path = {e.path: e for e in entries}
        sub = by_path[os.path.join(self.tmpdir, "sub")]
        deep = by_path[os.path.join(self.tmpdir, "sub", "deep")]
        self.assertGreaterEqual(sub.size, deep.size)
        self.assertGreater(deep.size, 0)


if __name__ == "__main__":
    unittest.main()
