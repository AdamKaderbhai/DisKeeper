import sys
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Set

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import rules  # noqa: E402

DAY = 86400
MB = 1024 * 1024
NOW = 1_800_000_000.0
HOME = Path("/Users/someone")


def sensitive(name, is_dir=False):
    return rules.is_sensitive_name(name, config.SENSITIVE_WORDS, config.SENSITIVE_PREFIXES,
                                   config.SENSITIVE_PHRASES, config.SOFTWARE_LICENSE_FILENAMES,
                                   config.SENSITIVE_WORDS_DOC_ONLY, config.DOC_EXTENSIONS,
                                   is_dir)


@dataclass
class FakeNode:
    path: Path
    size: int = 0
    last_used: float = 0.0
    newest_mtime: float = 0.0
    blockers: Set[str] = field(default_factory=set)
    children: List["FakeNode"] = field(default_factory=list)
    kind: str = "dir"


def policy(**kw):
    base = dict(
        home=HOME,
        roots=(HOME / "Downloads", HOME / "Library/Caches"),
        protected=(HOME / "Pictures", HOME / "Library/Mail", HOME / "Documents",
                   HOME / "Library/Application Support/Claude"),
        sandbox=HOME / "Library/Application Support/Claude/vm_bundles",
        min_size_mb=200, inactive_days=180, recent_hours=24,
    )
    base.update(kw)
    return rules.Policy(**base)


def old_big(path, size=300 * MB, age_days=400):
    t = NOW - age_days * DAY
    return FakeNode(Path(path), size=size, last_used=t, newest_mtime=t)


class SensitiveNames(unittest.TestCase):
    def test_positive(self):
        for name in [
            "passport.pdf", "MyPassport_2023.jpg", "Driver License.png", "drivers_licence.pdf",
            "ID.jpg", "id_card.png", "scan-ID-front.heic", "MyID.png", "ID123.pdf", "IDcard.png",
            "SSN.txt", "ssn_scan.pdf", "Social Security Card.pdf", "socialsecurity.png",
            "Taxes 2023", "tax_return.pdf", "TaxReturn2022.pdf", "W2_2023.pdf", "1099-INT.pdf",
            "Bank Statement March.pdf", "bankstatement.pdf", "Chase Statement.pdf",
            "Visa application", "birth_certificate.pdf", "BirthCertificate.png",
            "Medical Records", "insurance card.jpg", "Passwords.xlsx", "payslip_jan.pdf",
            "green card.jpg", "Immigration docs", "my will.docx",
        ]:
            with self.subTest(name=name):
                self.assertTrue(sensitive(name), name)

    def test_negative(self):
        for name in [
            "video.mp4", "android-sdk", "Xcode", "node_modules", "idea.txt", "ideas",
            "com.apple.Safari", "Spotify", "syntax.json", "Homebrew", "pip", "Google",
            "DerivedData", "ubuntu.iso", "movie_2019.mkv", "Zoom.pkg", "LICENSE", "LICENSE.txt",
            "license.md", "COPYING",
        ]:
            with self.subTest(name=name):
                self.assertFalse(sensitive(name), name)

    def test_doc_only_words(self):
        # Ambiguous short words count for documents/images and folders...
        for name in ["ID.jpg", "id_card.png", "scan-ID-front.heic", "MyID.png", "ID123.pdf",
                     "W2_2023.pdf", "1099-INT.pdf", "1040.pdf", "DL scan.jpeg"]:
            with self.subTest(name=name):
                self.assertTrue(sensitive(name))
        for name in ["ID", "IDs", "1099", "id stuff"]:
            with self.subTest(folder=name):
                self.assertTrue(sensitive(name, is_dir=True))
        # ...but not for cache/index files.
        for name in ["css.id", "sih.vue.id.index", "IdIndex.index.version.fast",
                     "dirty-file-ids", "x_userId_0_0_IdentifierZone.record", "1099", "chunk_1040.bin"]:
            with self.subTest(name=name):
                self.assertFalse(sensitive(name))
        for name in ["sih.css.id", "javafx.id.name", "sih.IdIndex"]:
            with self.subTest(dotted_folder=name):
                self.assertFalse(sensitive(name, is_dir=True))
        # Strong words still match dotted folders.
        self.assertTrue(sensitive("scans.passport", is_dir=True))

    def test_license_exemption_is_narrow(self):
        self.assertTrue(sensitive("license_scan.pdf"))
        self.assertTrue(sensitive("DriversLicense.jpg"))


class Paths(unittest.TestCase):
    def test_home_and_top_level(self):
        self.assertTrue(rules.is_home_or_top_level(HOME, HOME))
        self.assertTrue(rules.is_home_or_top_level(HOME / "Downloads", HOME))
        self.assertTrue(rules.is_home_or_top_level(HOME / "Library", HOME))
        self.assertFalse(rules.is_home_or_top_level(HOME / "Downloads/x.iso", HOME))

    def test_protected_inside_and_containing(self):
        prot = [HOME / "Library/Mail"]
        self.assertTrue(rules.is_protected(HOME / "Library/Mail", prot))
        self.assertTrue(rules.is_protected(HOME / "Library/Mail/V10/x", prot))
        self.assertTrue(rules.is_protected(HOME / "Library", prot))  # contains Mail
        self.assertFalse(rules.is_protected(HOME / "Library/Caches", prot))
        self.assertFalse(rules.is_protected(HOME / "Library/MailOld", prot))  # not a prefix match

    def test_allowed_root_is_strict(self):
        roots = [HOME / "Downloads"]
        self.assertFalse(rules.is_inside_allowed_root(HOME / "Downloads", roots))
        self.assertTrue(rules.is_inside_allowed_root(HOME / "Downloads/a", roots))
        self.assertFalse(rules.is_inside_allowed_root(HOME / "DownloadsOld/a", roots))
        self.assertFalse(rules.is_inside_allowed_root(HOME / "Documents/a", roots))

    def test_sandbox(self):
        sb = HOME / "Library/Application Support/Claude/vm_bundles"
        self.assertTrue(rules.touches_claude_sandbox(sb, sb))
        self.assertTrue(rules.touches_claude_sandbox(sb / "x", sb))
        self.assertTrue(rules.touches_claude_sandbox(sb.parent, sb))
        self.assertFalse(rules.touches_claude_sandbox(HOME / "Library/Caches", sb))


class Thresholds(unittest.TestCase):
    def test_heavy_boundary(self):
        self.assertTrue(rules.is_heavy(200 * MB, 200))
        self.assertFalse(rules.is_heavy(200 * MB - 1, 200))

    def test_inactive_boundary(self):
        self.assertFalse(rules.is_inactive(NOW - 180 * DAY, NOW, 180))
        self.assertTrue(rules.is_inactive(NOW - 180 * DAY - 1, NOW, 180))

    def test_recent(self):
        self.assertTrue(rules.is_recently_modified(NOW - 3600, NOW, 24))
        self.assertFalse(rules.is_recently_modified(NOW - 25 * 3600, NOW, 24))

    def test_pick_last_used_takes_newest(self):
        self.assertEqual(rules.pick_last_used(10, 20, None), 20)
        self.assertEqual(rules.pick_last_used(10, 20, 30), 30)
        self.assertEqual(rules.pick_last_used(50, 20, 30), 50)


class Evaluate(unittest.TestCase):
    def ev(self, node, **kw):
        return rules.evaluate(node, policy(**kw), NOW)

    def test_flags_heavy_and_inactive(self):
        self.assertTrue(self.ev(old_big(HOME / "Downloads/old.iso")).flag)

    def test_needs_both(self):
        self.assertFalse(self.ev(old_big(HOME / "Downloads/a", size=10 * MB)).flag)
        self.assertFalse(self.ev(old_big(HOME / "Downloads/a", age_days=30)).flag)

    def test_never_home_or_top_level(self):
        self.assertFalse(self.ev(old_big(HOME)).flag)
        self.assertFalse(self.ev(old_big(HOME / "Downloads")).flag)
        self.assertFalse(self.ev(old_big(HOME / "Library")).flag)

    def test_never_outside_roots(self):
        self.assertFalse(self.ev(old_big(HOME / "Movies/old.mov")).flag)
        self.assertFalse(self.ev(old_big("/Applications/Old.app")).flag)

    def test_never_protected(self):
        n = old_big(HOME / "Library/Caches/x")
        d = self.ev(n, protected=(HOME / "Library/Caches/x",))
        self.assertFalse(d.flag)

    def test_never_sandbox(self):
        sb = HOME / "Downloads/vm_bundles"
        self.assertFalse(self.ev(old_big(sb), sandbox=sb).flag)

    def test_blockers(self):
        for b in rules.BLOCKER_LABELS:
            n = old_big(HOME / "Downloads/stuff")
            n.blockers = {b}
            with self.subTest(blocker=b):
                d = self.ev(n)
                self.assertFalse(d.flag)
                self.assertIn("held back", d.reason)

    def test_recent_mtime_blocks_even_if_last_used_old(self):
        n = old_big(HOME / "Downloads/a")
        n.newest_mtime = NOW - 3600
        self.assertFalse(self.ev(n).flag)


class SelectCandidates(unittest.TestCase):
    def test_takes_whole_folder_and_does_not_descend(self):
        child = old_big(HOME / "Downloads/folder/inner")
        parent = old_big(HOME / "Downloads/folder")
        parent.children = [child]
        root = FakeNode(HOME / "Downloads", children=[parent])
        flagged = rules.select_candidates([root], policy(), NOW)
        self.assertEqual([n.path for n in flagged], [parent.path])

    def test_descends_into_blocked_folder(self):
        good = old_big(HOME / "Downloads/folder/old_vm")
        parent = old_big(HOME / "Downloads/folder")
        parent.blockers = {"sensitive"}
        parent.children = [good]
        root = FakeNode(HOME / "Downloads", children=[parent])
        flagged = rules.select_candidates([root], policy(), NOW)
        self.assertEqual([n.path for n in flagged], [good.path])

    def test_descends_into_active_folder(self):
        stale = old_big(HOME / "Library/Caches/big/stale")
        active = old_big(HOME / "Library/Caches/big", age_days=1)
        active.children = [stale]
        root = FakeNode(HOME / "Library/Caches", children=[active])
        flagged = rules.select_candidates([root], policy(), NOW)
        self.assertEqual([n.path for n in flagged], [stale.path])

    def test_root_never_flagged(self):
        root = old_big(HOME / "Downloads")
        self.assertEqual(rules.select_candidates([root], policy(), NOW), [])

    def test_sorted_by_size(self):
        a = old_big(HOME / "Downloads/a", size=300 * MB)
        b = old_big(HOME / "Downloads/b", size=900 * MB)
        root = FakeNode(HOME / "Downloads", children=[a, b])
        flagged = rules.select_candidates([root], policy(), NOW)
        self.assertEqual([n.path.name for n in flagged], ["b", "a"])


if __name__ == "__main__":
    unittest.main()
