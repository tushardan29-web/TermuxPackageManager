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


class TestCliActions(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="tpm-cli-act-")
        self.db = Database(os.path.join(self.tmpdir, "test.db"))
        os.makedirs(os.path.join(self.tmpdir, ".cache", "pip"))
        os.makedirs(os.path.join(self.tmpdir, "Downloads"))
        self.cache_file = os.path.join(self.tmpdir, ".cache", "pip", "blob")
        self.user_file = os.path.join(self.tmpdir, "Downloads", "movie.mp4")
        with open(self.cache_file, "wb") as f:
            f.write(b"c" * 2048)
        with open(self.user_file, "wb") as f:
            f.write(b"u" * 2048)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run(self, argv):
        parser = build_parser()
        args = parser.parse_args(argv)
        args.json = True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = args.func(args, UI(json_mode=True), self.db)
        return rc, json.loads(buf.getvalue())

    def test_safe_dry_run_deletes_nothing(self):
        rc, data = self._run([
            "clean", "--root", self.tmpdir, "--safe", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["dry_run"])
        self.assertTrue(os.path.exists(self.cache_file))
        paths = [p["path"] for p in data["plan"]]
        cache_dir = os.path.join(self.tmpdir, ".cache")
        self.assertTrue(self.cache_file in paths or cache_dir in paths)
        self.assertNotIn(self.user_file, paths)
        self.assertNotIn(os.path.join(self.tmpdir, "Downloads"), paths)

    def test_json_without_yes_is_dry_run(self):
        rc, data = self._run([
            "clean", "--root", self.tmpdir, "--safe", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["dry_run"])
        self.assertTrue(os.path.exists(self.cache_file))

    def test_suggestions_are_not_selected_by_default(self):
        rc, data = self._run([
            "clean", "--root", self.tmpdir, "--suggestions", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(data["dry_run"])
        methods = {p["path"]: p["method"] for p in data["plan"]}
        self.assertEqual(methods.get(self.user_file), "quarantine")
        self.assertTrue(os.path.exists(self.user_file))
        self.assertTrue(os.path.exists(self.cache_file))


if __name__ == "__main__":
    unittest.main()
