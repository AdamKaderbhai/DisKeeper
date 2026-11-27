"""Static safety checks over Diskkeeper's own source code.

Asserts that no module deletes anything or reads file contents. If a module
legitimately needs to write its own manifest, add it to OPEN_ALLOWED with a
comment explaining why.
"""
import ast
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
SOURCES = sorted(p for p in PKG.rglob("*.py")
                 if "tests" not in p.parts and ".venv" not in p.parts)

# Calls that delete things.
FORBIDDEN_CALLS = {
    "remove", "unlink", "rmtree", "rmdir", "removedirs", "truncate",
}
# Calls that read (or could read) file contents.
CONTENT_CALLS = {"open", "read_text", "read_bytes", "fdopen"}
# Content calls are only allowed inside these classes (module -> class names).
# mover.Manifest reads/writes Diskkeeper's own manifest.json, never user files.
# weekly.Schedule writes/reads Diskkeeper's own LaunchAgent plist, and on
# uninstall moves that one file to the Trash. weekly.State keeps its own
# settings.json / last_weekly.json.
CONTENT_ALLOWED_IN = {"mover.py": {"Manifest"}, "weekly.py": {"Schedule", "State"}}
# File-system mutations other than shutil.move, allowed only in those classes.
MUTATING_CALLS = {"rename", "replace", "renames", "copy", "copy2", "copyfile",
                  "copytree", "chmod", "chown", "utime", "mkdir", "makedirs", "symlink", "link"}


def call_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                yield f.id, node.lineno
            elif isinstance(f, ast.Attribute):
                yield f.attr, node.lineno


class SafetyTest(unittest.TestCase):
    def test_sources_found(self):
        names = {p.name for p in SOURCES}
        self.assertTrue({"config.py", "rules.py", "scanner.py", "report.py", "mover.py"} <= names)

    def test_no_delete_calls(self):
        for src in SOURCES:
            tree = ast.parse(src.read_text())
            for name, line in call_names(tree):
                with self.subTest(file=src.name, line=line):
                    self.assertNotIn(name, FORBIDDEN_CALLS)

    def test_no_rm_subprocess(self):
        for src in SOURCES:
            tree = ast.parse(src.read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    with self.subTest(file=src.name, line=node.lineno):
                        self.assertNotIn(node.value.strip(), {"rm", "rmdir", "srm", "unlink"})

    def _calls_outside_allowed_classes(self, src, names):
        tree = ast.parse(src.read_text())
        allowed_lines = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in CONTENT_ALLOWED_IN.get(src.name, ()):
                allowed_lines.update(range(node.lineno, node.end_lineno + 1))
        return [(n, l) for n, l in call_names(tree) if n in names and l not in allowed_lines]

    def test_no_content_reads(self):
        for src in SOURCES:
            bad = self._calls_outside_allowed_classes(src, CONTENT_CALLS)
            self.assertEqual(bad, [], "%s reads file contents at %s" % (src.name, bad))

    def test_no_other_mutations(self):
        """Apart from shutil.move, nothing renames/copies/chmods outside Manifest."""
        for src in SOURCES:
            bad = self._calls_outside_allowed_classes(src, MUTATING_CALLS)
            self.assertEqual(bad, [], "%s mutates files at %s" % (src.name, bad))

    def test_moves_only_in_mover(self):
        for src in SOURCES:
            if src.name == "mover.py":
                continue
            bad = self._calls_outside_allowed_classes(src, {"move"})
            self.assertEqual(bad, [], "%s moves files at %s" % (src.name, bad))

    def test_weekly_never_imports_mover(self):
        tree = ast.parse((PKG / "weekly.py").read_text())
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.add(node.module or "")
        self.assertNotIn("mover", mods)
        self.assertNotIn("app", mods)

    def test_no_network_imports(self):
        banned = {"socket", "urllib", "http", "requests", "ftplib", "smtplib", "httpx"}
        for src in SOURCES:
            tree = ast.parse(src.read_text())
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    mods = [node.module]
                for m in mods:
                    with self.subTest(file=src.name, module=m):
                        self.assertNotIn(m.split(".")[0], banned)


if __name__ == "__main__":
    unittest.main()
