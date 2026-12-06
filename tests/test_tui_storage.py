import unittest

from _path import *  # noqa: F401,F403
from tpm.tui import (AnalyzerScreen, App, DuplicatesScreen, RestoreScreen,
                     Screen, StorageOverview, _collapse_dirs,
                     _make_screen, _as_quarantine_copy)
from tpm.storage.models import StorageItem


def _item(path, size=100, kind="file", category="cache", tier="safe"):
    return StorageItem(path=path, root="/tmp", kind=kind, bytes=size,
                       apparent_bytes=size, mtime=0, category=category,
                       tier=tier)


class TestTuiHelpers(unittest.TestCase):
    def test_row_at(self):
        s = Screen()
        self.assertEqual(s.row_at(4, 2, 0, 10), 2)
        self.assertEqual(s.row_at(4, 2, 3, 10), 5)
        self.assertIsNone(s.row_at(0, 2, 0, 10))
        self.assertIsNone(s.row_at(20, 2, 0, 10))

    def test_handle_nav_pages_and_clamps(self):
        s = Screen()
        s.handle_nav(ord('j'), 5)
        self.assertEqual(s.sel, 1)
        s.handle_nav(ord('G'), 5)
        self.assertEqual(s.sel, 4)
        s.handle_nav(ord('g'), 5)
        self.assertEqual(s.sel, 0)
        s.handle_nav(ord('k'), 5)
        self.assertEqual(s.sel, 0)

    def test_mouse_scroll_clamps(self):
        s = Screen()
        s.mouse_scroll(-5, 10)
        self.assertEqual(s.sel, 0)
        s.mouse_scroll(100, 10)
        self.assertEqual(s.sel, 9)

    def test_collapse_dirs_keeps_ancestor(self):
        parent = _item("/tmp/.cache", kind="dir", size=500)
        child = _item("/tmp/.cache/pip/file", size=500)
        other = _item("/tmp/logs/a.log", size=10)
        kept = _collapse_dirs([child, other, parent])
        self.assertEqual([i.path for i in kept],
                         ["/tmp/.cache", "/tmp/logs/a.log"])

    def test_quarantine_copy_is_never_permanent(self):
        source = _item("/tmp/Downloads/a.mp4", category="user-file",
                       tier="keep")
        copy = _as_quarantine_copy(source)
        self.assertEqual(copy.category, "duplicate")
        self.assertEqual(copy.tier, "review")

    def test_screen_factory(self):
        self.assertIsInstance(_make_screen("push:overview"),
                              StorageOverview)
        self.assertIsInstance(_make_screen("push:duplicates"),
                              DuplicatesScreen)
        self.assertIsInstance(_make_screen("push:restore"), RestoreScreen)
        self.assertIsInstance(_make_screen("push:analyzer:cache"),
                              AnalyzerScreen)

    def test_analyzer_toggle_row(self):
        screen = AnalyzerScreen(category="cache")
        screen.items = [_item("/tmp/a"), _item("/tmp/b")]
        screen._build_rows()
        screen.toggle_row(0)
        self.assertIn("/tmp/a", screen.selected)
        screen.toggle_row(0)
        self.assertNotIn("/tmp/a", screen.selected)
        screen.toggle_row(99)
        self.assertEqual(screen.selected, set())

    def test_analyzer_hierarchy_collapses_subfolders(self):
        screen = AnalyzerScreen()
        parent = _item("/tmp/cache", size=500, kind="dir")
        child = _item("/tmp/cache/file", size=500)
        screen.items = [parent, child]
        screen._build_rows()
        self.assertEqual([r[0].path for r in screen.rows], ["/tmp/cache"])
        screen._toggle_expand(0)
        self.assertEqual([r[0].path for r in screen.rows],
                         ["/tmp/cache", "/tmp/cache/file"])
        self.assertEqual(screen.rows[1][1], 1)
        screen._collapse_row(0)
        self.assertEqual([r[0].path for r in screen.rows], ["/tmp/cache"])

    def test_row_count(self):
        class Dummy:
            items = [1, 2, 3]
        self.assertEqual(App._row_count(Dummy()), 3)
        self.assertEqual(App._row_count(object()), 0)


if __name__ == "__main__":
    unittest.main()
