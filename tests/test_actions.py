import json
import os
import shutil
import tempfile
import time
import unittest

from _path import *  # noqa: F401,F403
from tpm.storage.actions import (
    build_plan, execute_plan, list_quarantine, recheck, restore_action)
from tpm.storage.models import StorageItem


def _disk_size(path):
    st = os.stat(path, follow_symlinks=False)
    blocks = getattr(st, "st_blocks", 0) or 0
    return blocks * 512 if blocks else st.st_size


class TestActions(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-actions-")
        self.quarantine = os.path.join(self.tmpdir, "quarantine")
        self.audit = os.path.join(self.tmpdir, "audit.jsonl")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _file(self, name, data=b"data", root=None):
        root = root or self.tmpdir
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        st = os.stat(path, follow_symlinks=False)
        return StorageItem(
            path=path, root=root, kind="file", bytes=_disk_size(path),
            apparent_bytes=st.st_size, mtime=int(st.st_mtime))

    def test_build_plan_methods(self):
        safe = self._file("cache.bin")
        safe.category, safe.tier = "cache", "safe"
        review = self._file("backup.bin")
        review.category, review.tier = "backup", "review"
        user = self._file("Downloads/movie.mp4")
        user.category, user.tier = "user-file", "keep"
        protected = self._file(".ssh/id_rsa")
        protected.category, protected.tier = "essential", "keep"
        plan = build_plan([safe, review, user, protected])
        methods = {os.path.basename(a.item.path): a.method for a in plan}
        self.assertEqual(methods["cache.bin"], "delete")
        self.assertEqual(methods["backup.bin"], "quarantine")
        self.assertEqual(methods["movie.mp4"], "quarantine")
        self.assertEqual(methods["id_rsa"], "skip")

    def test_recheck_detects_changes(self):
        item = self._file("a.bin", b"1234")
        self.assertTrue(recheck(item)[0])
        with open(item.path, "ab") as f:
            f.write(b"x")
        self.assertFalse(recheck(item)[0])
        missing = self._file("gone.bin")
        os.remove(missing.path)
        self.assertFalse(recheck(missing)[0])

    def test_recheck_symlink_and_outside_root(self):
        item = self._file("a.bin")
        os.remove(item.path)
        if hasattr(os, "symlink"):
            os.symlink("/etc/passwd", item.path)
            self.assertFalse(recheck(item)[0])
        outside_dir = tempfile.mkdtemp(prefix="tpm-outside-")
        try:
            outside = self._file("out.bin", b"x", root=outside_dir)
            outside.root = self.tmpdir
            self.assertFalse(recheck(outside)[0])
        finally:
            shutil.rmtree(outside_dir, ignore_errors=True)

    def test_dry_run_changes_nothing(self):
        item = self._file("a.bin")
        item.category, item.tier = "cache", "safe"
        plan = build_plan([item])
        result = execute_plan(plan, dry_run=True, audit_path=self.audit,
                              quarantine_root=self.quarantine)
        self.assertTrue(result.dry_run)
        self.assertTrue(os.path.exists(item.path))
        self.assertEqual(result.bytes, item.bytes)

    def test_confirmation_refusal_changes_nothing(self):
        item = self._file("a.bin")
        item.category, item.tier = "cache", "safe"
        plan = build_plan([item])
        result = execute_plan(plan, dry_run=False, confirm=lambda p: False,
                              audit_path=self.audit,
                              quarantine_root=self.quarantine)
        self.assertTrue(os.path.exists(item.path))
        self.assertTrue(result.errors)

    def test_quarantine_and_restore_roundtrip(self):
        item = self._file("a.bin", b"payload")
        item.category, item.tier = "backup", "review"
        plan = build_plan([item])
        result = execute_plan(plan, dry_run=False, confirm=lambda p: True,
                              audit_path=self.audit,
                              quarantine_root=self.quarantine)
        self.assertFalse(os.path.exists(item.path))
        self.assertEqual(result.done[0]["method"], "quarantine")
        actions = list_quarantine(self.quarantine)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["entries"][0]["original"], item.path)
        restored = restore_action(actions[0]["action_id"],
                                  quarantine_root=self.quarantine,
                                  audit_path=self.audit)
        self.assertTrue(os.path.exists(item.path))
        self.assertFalse(restored.errors)
        with open(item.path, "rb") as f:
            self.assertEqual(f.read(), b"payload")

    def test_audit_log_written(self):
        item = self._file("a.bin")
        item.category, item.tier = "cache", "safe"
        execute_plan(build_plan([item]), dry_run=False,
                     confirm=lambda p: True, audit_path=self.audit,
                     quarantine_root=self.quarantine)
        self.assertTrue(os.path.exists(self.audit))
        with open(self.audit) as f:
            lines = [json.loads(line) for line in f if line.strip()]
        self.assertTrue(lines)
        self.assertEqual(lines[-1]["result"], "ok")

    def test_restore_refuses_existing_target(self):
        item = self._file("a.bin", b"payload")
        item.category, item.tier = "backup", "review"
        execute_plan(build_plan([item]), dry_run=False,
                     confirm=lambda p: True, audit_path=self.audit,
                     quarantine_root=self.quarantine)
        with open(item.path, "wb") as f:
            f.write(b"new-file")
        actions = list_quarantine(self.quarantine)
        restored = restore_action(actions[0]["action_id"],
                                  quarantine_root=self.quarantine,
                                  audit_path=self.audit)
        self.assertTrue(restored.errors)
        with open(item.path, "rb") as f:
            self.assertEqual(f.read(), b"new-file")


if __name__ == "__main__":
    unittest.main()
