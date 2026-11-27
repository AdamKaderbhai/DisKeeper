"""Tests for the UI bridge (app.Api). No window, no pywebview needed.
Everything happens in a temp folder."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
from test_scanner import age_dir, make_file  # noqa: E402


class ApiTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name).resolve()
        self.dl = base / "home" / "Downloads"
        self.trash = base / "home" / ".Trash"
        self.dl.mkdir(parents=True)
        self.trash.mkdir(parents=True)
        self.api = app.Api(roots=[self.dl], trash=self.trash, manifest_path=base / "manifest.json",
                           mover_kwargs={"in_use": lambda p, d: False, "running_apps": ()},
                           min_size_mb=0.05)
        self.a = self.dl / "a.iso"
        self.b = self.dl / "b.iso"
        make_file(self.a, 80, 400)
        make_file(self.b, 80, 400)
        make_file(self.dl / "new.bin", 80, 1)

    def tearDown(self):
        self._tmp.cleanup()

    def test_scan_lists_only_flagged(self):
        s = self.api.scan()
        self.assertTrue(s["ok"])
        self.assertEqual(sorted(i["name"] for i in s["items"]), ["a.iso", "b.iso"])

    def test_move_requires_preview_token(self):
        self.api.scan()
        self.assertFalse(self.api.move("made-up")["ok"])
        self.assertTrue(self.a.exists() and self.b.exists())

    def test_move_only_what_was_previewed(self):
        self.api.scan()
        p = self.api.preview_move([str(self.a)])
        self.assertTrue(p["ok"])
        self.assertEqual(p["count"], 1)
        self.assertTrue(self.a.exists())  # preview moves nothing
        out = self.api.move(p["token"])
        self.assertTrue(out["ok"])
        self.assertFalse(self.a.exists())
        self.assertTrue(self.b.exists())
        self.assertTrue((self.trash / "a.iso").exists())

    def test_token_is_single_use(self):
        self.api.scan()
        p = self.api.preview_move([str(self.a)])
        self.api.move(p["token"])
        again = self.api.move(p["token"])
        self.assertFalse(again["ok"])

    def test_new_preview_invalidates_old_token(self):
        self.api.scan()
        p1 = self.api.preview_move([str(self.a)])
        self.api.preview_move([str(self.b)])
        self.assertFalse(self.api.move(p1["token"])["ok"])
        self.assertTrue(self.a.exists())

    def test_rescan_invalidates_token(self):
        self.api.scan()
        p = self.api.preview_move([str(self.a)])
        self.api.scan()
        self.assertFalse(self.api.move(p["token"])["ok"])

    def test_rejects_paths_not_in_scan(self):
        self.api.scan()
        out = self.api.preview_move([str(self.dl / "new.bin")])
        self.assertFalse(out["ok"])
        out = self.api.preview_move(["/etc/hosts"])
        self.assertFalse(out["ok"])

    def test_history_and_restore(self):
        self.api.scan()
        p = self.api.preview_move([str(self.a), str(self.b)])
        moved = self.api.move(p["token"])
        h = self.api.history()
        self.assertEqual(len(h["runs"]), 1)
        self.assertEqual(h["runs"][0]["count"], 2)
        self.assertFalse(self.api.restore("nope")["ok"])
        rp = self.api.preview_restore(moved["run_id"])
        self.assertEqual(rp["count"], 2)
        self.assertFalse(self.a.exists())
        out = self.api.restore(rp["token"])
        self.assertEqual(out["count"], 2)
        self.assertTrue(self.a.exists() and self.b.exists())
        self.assertEqual(self.api.history()["runs"][0]["restored"], 2)


if __name__ == "__main__":
    unittest.main()
