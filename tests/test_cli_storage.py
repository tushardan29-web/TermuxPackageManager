import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from _path import *  # noqa: F401,F403
from tpm.cli import UI, build_parser
from tpm.database import Database


class TestCliStorage(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-cli-")
        self.db = Database(os.path.join(self.tmpdir, "test.db"))
        os.makedirs(os.path.join(self.tmpdir, ".cache", "pip"))
        os.makedirs(os.path.join(self.tmpdir, "Downloads"))
        os.makedirs(os.path.join(self.tmpdir, "proj", "node_modules"))
        self._write(".cache/pip/blob", 2000)
        self._write("Downloads/movie.mp4", 4000)
        self._write("proj/node_modules/a.js", 3000)
        with open(os.path.join(self.tmpdir, "proj", "package.json"), "w") as f:
            f.write("{}")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _write(self, rel, size):
        with open(os.path.join(self.tmpdir, rel), "wb") as f:
            f.write(b"x" * size)

    def _run(self, argv):
        parser = build_parser()
        args = parser.parse_args(argv)
        args.json = True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = args.func(args, UI(json_mode=True), self.db)
        return rc, json.loads(buf.getvalue())

    def test_storage_path_keeps_legacy_shape(self):
        rc, data = self._run(["storage", self.tmpdir, "--depth", "1",
                              "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("path", data)
        self.assertIn("breakdown", data)
        self.assertIn("caches", data)

    def test_storage_overview_shape(self):
        rc, data = self._run(["storage", "--root", self.tmpdir, "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("roots", data)
        self.assertIn("categories", data)
        self.assertIn("tiers", data)
        self.assertIn("user_files", data)
        self.assertGreater(data["total_bytes"], 0)
        self.assertGreater(data["user_files"]["bytes"], 0)

    def test_analyze_excludes_user_files_by_default(self):
        rc, data = self._run(["analyze", self.tmpdir, "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(all(i["category"] != "user-file"
                            for i in data["items"]))
        self.assertEqual(data["suggestions"], [])

    def test_analyze_user_files_view(self):
        rc, data = self._run(["analyze", self.tmpdir, "--user-files",
                              "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["user_files"])
        self.assertTrue(all(i["category"] == "user-file"
                            for i in data["user_files"]))


if __name__ == "__main__":
    unittest.main()
