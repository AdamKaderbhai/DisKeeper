"""Scanner tests against a fake home folder in a temp directory."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rules  # noqa: E402
import scanner  # noqa: E402

DAY = 86400
KB = 1024


def make_file(path: Path, size_kb: int, age_days: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:  # test fixture only, never user data
        f.write(os.urandom(size_kb * KB))
    t = time.time() - age_days * DAY
    os.utime(path, (t, t))


def age_dir(path: Path, age_days: float):
    t = time.time() - age_days * DAY
    os.utime(path, (t, t))


class ScannerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve() / "home"
        self.dl = self.home / "Downloads"
        self.caches = self.home / "Library" / "Caches"
        self.docs = self.home / "Documents"
        self.sandbox = self.home / "Library/Application Support/Claude/vm_bundles"
        for d in (self.dl, self.caches, self.docs):
            d.mkdir(parents=True)
        self.protected = [self.docs, self.home / "Library/Application Support/Claude"]

    def tearDown(self):
        self._tmp.cleanup()

    def run_scan(self, roots=None, running=(), spotlight=lambda p: None, **policy_kw):
        roots = roots or [self.dl, self.caches]
        sc = scanner.Scanner(roots=roots, protected=self.protected, home=self.home,
                             sandbox=self.sandbox, running_apps=running, spotlight=spotlight)
        result = sc.scan()
        kw = dict(home=self.home, roots=tuple(roots), protected=tuple(self.protected),
                  sandbox=self.sandbox, min_size_mb=0.05, inactive_days=180, recent_hours=24)
        kw.update(policy_kw)
        pol = rules.Policy(**kw)
        flagged = rules.select_candidates(result.roots, pol, time.time())
        return result, flagged

    @staticmethod
    def all_paths(result):
        out = []
        stack = list(result.roots)
        while stack:
            n = stack.pop()
            out.append(str(n.path))
            stack.extend(n.children)
        return out

    # ------------------------------------------------------------------
    def test_flags_old_big_folder_only(self):
        make_file(self.dl / "old_folder/a.bin", 80, 400)
        age_dir(self.dl / "old_folder", 400)
        make_file(self.dl / "new_folder/a.bin", 80, 2)
        make_file(self.dl / "small_old.bin", 1, 400)
        make_file(self.dl / "big_old.iso", 80, 400)
        _, flagged = self.run_scan()
        names = sorted(n.path.name for n in flagged)
        self.assertEqual(names, ["big_old.iso", "old_folder"])

    def test_recent_file_inside_old_folder_blocks_it(self):
        make_file(self.dl / "mixed/old.bin", 80, 400)
        make_file(self.dl / "mixed/today.txt", 1, 0.1)
        age_dir(self.dl / "mixed", 400)
        _, flagged = self.run_scan()
        # The folder isn't flagged; the old file inside it still can be.
        self.assertEqual([n.path.name for n in flagged], ["old.bin"])

    def test_sensitive_names_never_surface(self):
        make_file(self.dl / "stuff/passport_scan.pdf", 80, 400)
        make_file(self.dl / "stuff/old_vm.img", 80, 400)
        make_file(self.dl / "Tax Docs/2019.pdf", 80, 400)
        age_dir(self.dl / "Tax Docs", 400)
        age_dir(self.dl / "stuff", 400)
        result, flagged = self.run_scan()
        # The folder holding the passport must not move as a whole...
        self.assertNotIn("stuff", [n.path.name for n in flagged])
        # ...but its non-sensitive sibling can.
        self.assertIn("old_vm.img", [n.path.name for n in flagged])
        for p in self.all_paths(result):
            self.assertNotIn("passport", p.lower())
            self.assertNotIn("tax", p.lower())
        self.assertEqual(result.skipped.sensitive, 2)

    def test_code_folders_skipped(self):
        (self.dl / "proj/.git").mkdir(parents=True)
        make_file(self.dl / "proj/big.bin", 80, 400)
        age_dir(self.dl / "proj", 400)
        result, flagged = self.run_scan()
        self.assertEqual(flagged, [])
        self.assertFalse(any("proj" in p for p in self.all_paths(result)))
        self.assertEqual(result.skipped.code, 1)
        dl_node = [r for r in result.roots if r.path == self.dl][0]
        self.assertIn("code", dl_node.blockers)

    def test_symlinks_not_followed(self):
        outside = Path(self._tmp.name) / "outside"
        make_file(outside / "huge.bin", 200, 400)
        os.symlink(outside, self.dl / "link_to_outside")
        result, flagged = self.run_scan()
        self.assertEqual(flagged, [])
        dl_node = [r for r in result.roots if r.path == self.dl][0]
        self.assertLess(dl_node.size, 100 * KB)

    def test_protected_inside_root_skipped(self):
        self.protected.append(self.caches / "keepme")
        make_file(self.caches / "keepme/big.bin", 80, 400)
        result, flagged = self.run_scan()
        self.assertEqual(flagged, [])
        self.assertFalse(any("keepme" in p for p in self.all_paths(result)))
        self.assertEqual(result.skipped.protected, 1)

    def test_running_app_not_flagged(self):
        app = self.dl / "Old.app"
        make_file(app / "Contents/MacOS/Old", 80, 400)
        age_dir(app / "Contents/MacOS", 400)
        age_dir(app / "Contents", 400)
        age_dir(app, 400)
        _, flagged = self.run_scan()
        self.assertEqual([n.path.name for n in flagged], ["Old.app"])
        _, flagged = self.run_scan(running={str(app)})
        self.assertEqual(flagged, [])

    def test_app_uses_spotlight_date(self):
        app = self.dl / "Old.app"
        make_file(app / "Contents/MacOS/Old", 80, 400)
        for d in (app / "Contents/MacOS", app / "Contents", app):
            age_dir(d, 400)
        recent = time.time() - 5 * DAY
        _, flagged = self.run_scan(spotlight=lambda p: recent)
        self.assertEqual(flagged, [])

    def test_app_children_never_candidates(self):
        app = self.dl / "Thing.app"
        make_file(app / "Contents/Resources/big.dat", 80, 400)
        make_file(app / "Contents/MacOS/Thing", 1, 0.1)  # recently updated binary
        result, flagged = self.run_scan()
        self.assertEqual(flagged, [])
        app_node = [c for r in result.roots for c in r.children if c.path == app][0]
        self.assertEqual(app_node.children, [])

    def test_sandbox_in_scope_is_not_listed(self):
        make_file(self.sandbox / "bundle.img", 80, 400)
        support = self.home / "Library/Application Support"
        # Protected parent is removed here to prove the sandbox check stands alone.
        self.protected = [self.docs]
        result, flagged = self.run_scan(roots=[support])
        self.assertTrue(result.claude_sandbox_in_scope)
        self.assertTrue(result.claude_sandbox_exists)
        self.assertFalse(any("vm_bundles" in p for p in self.all_paths(result)))
        self.assertNotIn("Claude", [n.path.name for n in flagged])

    def test_home_root_refused(self):
        result, _ = self.run_scan(roots=[self.home])
        self.assertEqual(result.roots, [])
        self.assertEqual(result.refused_roots[0][0], self.home)

    def test_protected_root_refused(self):
        result, _ = self.run_scan(roots=[self.docs])
        self.assertEqual(result.roots, [])

    def test_missing_root(self):
        result, _ = self.run_scan(roots=[self.home / "Nope"])
        self.assertEqual(result.missing_roots, [self.home / "Nope"])

    def test_unreadable_folder_blocks_parent(self):
        bad = self.dl / "locked/inner"
        make_file(bad / "x.bin", 80, 400)
        os.chmod(bad, 0)
        try:
            result, flagged = self.run_scan()
            self.assertNotIn("locked", [n.path.name for n in flagged])
            self.assertGreaterEqual(result.skipped.unreadable, 1)
        finally:
            os.chmod(bad, 0o755)


if __name__ == "__main__":
    unittest.main()
