import shutil
import tempfile
import unittest

from _path import *  # noqa: F401,F403
from tpm.database import Database
from tpm.storage.index import load_snapshot, options_hash, save_snapshot
from tpm.storage.models import StorageItem


def _item(path="/tmp/x", size=10, category="cache", tier="safe"):
    return StorageItem(
        path=path, root="/tmp", kind="file", bytes=size,
        apparent_bytes=size, mtime=100, category=category, tier=tier,
        reason="test")


class TestIndex(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-index-")
        self.db = Database(f"{self.tmpdir}/tpm.db")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_roundtrip(self):
        items = [_item(), _item("/tmp/y", 20)]
        scan_id = save_snapshot(self.db, items, ["/tmp"], {"depth": 2}, now=1000)
        loaded = load_snapshot(self.db, ["/tmp"], {"depth": 2}, now=1001)
        self.assertIsNotNone(loaded)
        got_id, got_items = loaded
        self.assertEqual(got_id, scan_id)
        self.assertEqual({i.path for i in got_items}, {"/tmp/x", "/tmp/y"})
        self.assertEqual(sum(i.bytes for i in got_items), 30)

    def test_options_hash_changes(self):
        self.assertNotEqual(
            options_hash(["/a"], {"x": 1}),
            options_hash(["/a"], {"x": 2}))

    def test_ttl_expiry(self):
        save_snapshot(self.db, [_item()], ["/tmp"], {}, now=1000)
        self.assertIsNone(
            load_snapshot(self.db, ["/tmp"], {}, max_age=10, now=2000))

    def test_missing_after_wipe(self):
        save_snapshot(self.db, [_item()], ["/tmp"], {}, now=1000)
        self.db.wipe()
        self.assertIsNone(load_snapshot(self.db, ["/tmp"], {}, now=1001))


if __name__ == "__main__":
    unittest.main()
