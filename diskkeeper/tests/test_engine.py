"""Tests for the JSON bridge the Swift app uses. Temp folders only."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import engine  # noqa: E402
from test_scanner import make_file  # noqa: E402

ENGINE = Path(__file__).resolve().parent.parent / "engine.py"


class EngineTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name).resolve()
        self.dl = base / "home" / "Downloads"
        self.trash = base / "home" / ".Trash"
        self.dl.mkdir(parents=True)
        self.trash.mkdir(parents=True)
        self.ctx = engine.Context(roots=[self.dl], trash=self.trash,
                                  manifest_path=base / "manifest.json",
                                  mover_kwargs={"in_use": lambda p, d: False, "running_apps": ()},
                                  min_size_mb=0.05)
        self.a = self.dl / "a.iso"
        make_file(self.a, 80, 400)
        make_file(self.dl / "passport.pdf", 80, 400)

    def tearDown(self):
        self._tmp.cleanup()

    def test_unknown_command(self):
        self.assertFalse(engine.handle("nope", {}, self.ctx)["ok"])

    def test_scan(self):
        s = engine.handle("scan", {}, self.ctx)
        self.assertTrue(s["ok"])
        self.assertEqual([i["name"] for i in s["items"]], ["a.iso"])
        self.assertEqual(s["items"][0]["root"], str(self.dl))
        self.assertEqual(s["skipped"]["sensitive"], 1)

    def test_preview_then_move_then_restore(self):
        p = engine.handle("preview_move", {"paths": [str(self.a)]}, self.ctx)
        self.assertEqual(p["count"], 1)
        self.assertTrue(self.a.exists())
        m = engine.handle("move", {"paths": [str(self.a)]}, self.ctx)
        self.assertEqual(m["count"], 1)
        self.assertFalse(self.a.exists())
        h = engine.handle("history", {}, self.ctx)
        self.assertEqual(h["runs"][0]["items"][0]["name"], "a.iso")
        rp = engine.handle("preview_restore", {"run_id": m["run_id"]}, self.ctx)
        self.assertEqual(rp["count"], 1)
        r = engine.handle("restore", {"run_id": m["run_id"]}, self.ctx)
        self.assertEqual(r["count"], 1)
        self.assertTrue(self.a.exists())

    def test_move_rechecks_sensitive(self):
        m = engine.handle("move", {"paths": [str(self.dl / "passport.pdf")]}, self.ctx)
        self.assertEqual(m["count"], 0)
        self.assertTrue((self.dl / "passport.pdf").exists())

    def test_bad_payload(self):
        self.assertFalse(engine.handle("move", {"paths": "x"}, self.ctx)["ok"])

    def test_cli_round_trip(self):
        out = subprocess.run([sys.executable, str(ENGINE), "nope"], input="{}",
                             capture_output=True, text=True)
        self.assertEqual(json.loads(out.stdout)["ok"], False)
        out = subprocess.run([sys.executable, str(ENGINE), "info"], input="",
                             capture_output=True, text=True)
        self.assertTrue(json.loads(out.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
