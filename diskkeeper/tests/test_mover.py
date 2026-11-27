"""Mover tests. Everything happens in a temp folder; the real Trash and the
real manifest are never touched."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mover  # noqa: E402
import rules  # noqa: E402
from test_scanner import age_dir, make_file  # noqa: E402

DAY = 86400


class MoverTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name).resolve()
        self.home = base / "home"
        self.dl = self.home / "Downloads"
        self.docs = self.home / "Documents"
        self.trash = self.home / ".Trash"
        for d in (self.dl, self.docs, self.trash):
            d.mkdir(parents=True)
        self.manifest_path = base / "manifest.json"
        self.policy = rules.Policy(
            home=self.home, roots=(self.dl,), protected=(self.docs, self.trash),
            sandbox=self.home / "Library/Application Support/Claude/vm_bundles",
            min_size_mb=0.05, inactive_days=180, recent_hours=24,
        )
        self.in_use_calls = []

    def tearDown(self):
        self._tmp.cleanup()

    def make_mover(self, in_use=None):
        def default_in_use(path, is_dir):
            self.in_use_calls.append(path)
            return False
        return mover.Mover(self.policy, trash=self.trash, manifest_path=self.manifest_path,
                           in_use=in_use or default_in_use, running_apps=())

    def old_file(self, name, kb=80, age=400):
        p = self.dl / name
        make_file(p, kb, age)
        return p

    def manifest(self):
        with open(self.manifest_path) as f:
            return json.load(f)

    # ------------------------------------------------------------------
    def test_dry_run_moves_nothing(self):
        p = self.old_file("old.iso")
        out = self.make_mover().run([p])
        self.assertEqual(out["results"][0]["status"], "would_move")
        self.assertTrue(p.exists())
        self.assertEqual(list(self.trash.iterdir()), [])
        self.assertFalse(self.manifest_path.exists())

    def test_apply_moves_and_logs(self):
        p = self.old_file("old.iso")
        folder = self.dl / "old_folder"
        make_file(folder / "a.bin", 80, 400)
        age_dir(folder, 400)
        out = self.make_mover().run([p, folder], apply=True)
        self.assertEqual([r["status"] for r in out["results"]], ["moved", "moved"])
        self.assertFalse(p.exists())
        self.assertTrue((self.trash / "old.iso").exists())
        self.assertTrue((self.trash / "old_folder/a.bin").exists())
        moves = self.manifest()["moves"]
        self.assertEqual(len(moves), 2)
        for key in ("original_path", "trash_path", "size_bytes", "last_used", "timestamp", "run_id"):
            self.assertIn(key, moves[0])
        self.assertEqual(moves[0]["original_path"], str(p))
        self.assertEqual(moves[0]["trash_path"], str(self.trash / "old.iso"))
        self.assertGreater(moves[0]["size_bytes"], 0)
        self.assertEqual(moves[0]["run_id"], moves[1]["run_id"])

    def test_name_collision_in_trash(self):
        make_file(self.trash / "old.iso", 1, 1)
        p = self.old_file("old.iso")
        out = self.make_mover().run([p], apply=True)
        dest = Path(out["results"][0]["trash_path"])
        self.assertNotEqual(dest.name, "old.iso")
        self.assertTrue(dest.name.startswith("old ") and dest.name.endswith(".iso"))
        self.assertTrue((self.trash / "old.iso").exists())  # the original Trash item is untouched

    def test_rechecks_before_moving(self):
        p = self.old_file("old.iso")
        m = self.make_mover()
        plan = m.run([p])
        self.assertEqual(plan["results"][0]["status"], "would_move")
        os.utime(p, None)  # touched after the scan
        out = m.run([p], apply=True)
        self.assertEqual(out["results"][0]["status"], "skipped")
        self.assertTrue(p.exists())

    def test_refuses_ineligible_paths_passed_directly(self):
        sens = self.old_file("passport.pdf")
        small = self.old_file("small.bin", kb=1)
        prot = self.docs / "old.iso"
        make_file(prot, 80, 400)
        outside = Path(self._tmp.name) / "elsewhere.iso"
        make_file(outside, 80, 400)
        in_sensitive_folder = self.dl / "Tax 2019" / "big.bin"
        make_file(in_sensitive_folder, 80, 400)
        out = self.make_mover().run(
            [sens, small, prot, outside, self.dl, self.home, in_sensitive_folder], apply=True)
        self.assertTrue(all(r["status"] == "skipped" for r in out["results"]), out)
        for p in (sens, small, prot, outside, in_sensitive_folder):
            self.assertTrue(p.exists())
        self.assertEqual(list(self.trash.iterdir()), [])

    def test_in_use_skipped(self):
        p = self.old_file("old.iso")
        out = self.make_mover(in_use=lambda path, d: True).run([p], apply=True)
        self.assertEqual(out["results"][0]["reason"], "open in another app")
        self.assertTrue(p.exists())

    def test_unknown_in_use_skipped(self):
        p = self.old_file("old.iso")
        out = self.make_mover(in_use=lambda path, d: None).run([p], apply=True)
        self.assertEqual(out["results"][0]["status"], "skipped")
        self.assertTrue(p.exists())

    def test_running_app_skipped(self):
        app = self.dl / "Old.app"
        make_file(app / "Contents/MacOS/Old", 80, 400)
        for d in (app / "Contents/MacOS", app / "Contents", app):
            age_dir(d, 400)
        m = mover.Mover(self.policy, trash=self.trash, manifest_path=self.manifest_path,
                        in_use=lambda p, d: False, running_apps={str(app)})
        out = m.run([app], apply=True)
        self.assertEqual(out["results"][0]["status"], "skipped")
        self.assertTrue(app.exists())

    def test_broken_manifest_blocks_apply(self):
        self.manifest_path.write_text("{not json")
        p = self.old_file("old.iso")
        with self.assertRaises(mover.ManifestError):
            self.make_mover().run([p], apply=True)
        self.assertTrue(p.exists())
        self.assertEqual(self.manifest_path.read_text(), "{not json")

    def test_manifest_only_grows(self):
        a, b = self.old_file("a.iso"), self.old_file("b.iso")
        m = self.make_mover()
        m.run([a], apply=True)
        first = self.manifest()["moves"]
        m.run([b], apply=True)
        second = self.manifest()["moves"]
        self.assertEqual(second[: len(first)], first)
        self.assertEqual(len(second), 2)

    def test_restore_roundtrip(self):
        p = self.old_file("old.iso")
        m = self.make_mover()
        run = m.run([p], apply=True)
        dry = m.restore(run["run_id"])
        self.assertEqual(dry["results"][0]["status"], "would_restore")
        self.assertFalse(p.exists())
        out = m.restore(run["run_id"], apply=True)
        self.assertEqual(out["results"][0]["status"], "restored")
        self.assertTrue(p.exists())
        data = self.manifest()
        self.assertEqual(len(data["moves"]), 1)        # move log kept
        self.assertEqual(len(data["restores"]), 1)
        again = m.restore(run["run_id"], apply=True)
        self.assertEqual(again["results"][0]["reason"], "already restored")

    def test_restore_will_not_overwrite(self):
        p = self.old_file("old.iso")
        m = self.make_mover()
        run = m.run([p], apply=True)
        make_file(p, 1, 0)  # something new now sits at the original path
        out = m.restore(run["run_id"], apply=True)
        self.assertEqual(out["results"][0]["status"], "skipped")
        self.assertTrue((self.trash / "old.iso").exists())

    def test_trash_inside_home_rejected(self):
        with self.assertRaises(ValueError):
            mover.check_trash(Path.home() / "Downloads")

    def test_trash_name_helper(self):
        now = time.time()
        self.assertEqual(mover.trash_destination(Path("/x/A.app"), self.trash, now),
                         self.trash / "A.app")
        (self.trash / "A.app").mkdir()
        d = mover.trash_destination(Path("/x/A.app"), self.trash, now)
        self.assertTrue(d.name.endswith(".app") and d.name != "A.app")


if __name__ == "__main__":
    unittest.main()
