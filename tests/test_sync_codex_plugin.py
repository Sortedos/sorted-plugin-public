import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from helpers import load_script, write, write_json

sc = load_script("sync_codex_plugin")


class Sandbox(unittest.TestCase):
    """Points the script at a throwaway repository."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        self.addCleanup(self._t.cleanup)
        src, dst = os.path.join(self.root, "skills"), os.path.join(self.root, "plugins", "sorted", "skills")
        manifests = {
            "claude plugin": (os.path.join(self.root, ".claude-plugin", "plugin.json"), sc.MANIFESTS["claude plugin"][1]),
            "claude marketplace entry": (os.path.join(self.root, ".claude-plugin", "marketplace.json"), sc.MANIFESTS["claude marketplace entry"][1]),
            "codex plugin": (os.path.join(self.root, "plugins", "sorted", ".codex-plugin", "plugin.json"), sc.MANIFESTS["codex plugin"][1]),
        }
        for p in (mock.patch.object(sc, "SRC", src), mock.patch.object(sc, "DST", dst), mock.patch.object(sc, "MANIFESTS", manifests)):
            p.start()
            self.addCleanup(p.stop)
        self.src, self.dst = src, dst

    def versions(self, a="1.0.0", b="1.0.0", c="1.0.0"):
        write_json(self.root, ".claude-plugin/plugin.json", {"version": a})
        write_json(self.root, ".claude-plugin/marketplace.json", {"plugins": [{"name": "sorted", "version": b}]})
        write_json(self.root, "plugins/sorted/.codex-plugin/plugin.json", {"version": c})

    def skill(self, base, name, text="body"):
        write(base, name + "/SKILL.md", text)

    def main(self, *argv):
        with mock.patch("sys.argv", ["sync_codex_plugin.py", *argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            code = sc.main()
        return code, out.getvalue()


class SkillNames(Sandbox):
    def test_missing_folder_is_empty_and_files_are_not_skills(self):
        self.assertEqual(sc.skill_names(self.src), [])
        write(self.src, "stray.txt", "x")
        self.skill(self.src, "b")
        self.skill(self.src, "a")
        self.assertEqual(sc.skill_names(self.src), ["a", "b"])


class Drift(Sandbox):
    def test_identical_copy_has_no_drift(self):
        for base in (self.src, self.dst):
            self.skill(base, "a")
        self.assertEqual(sc.drift(), [])

    def test_missing_and_extra_skill(self):
        self.skill(self.src, "a")
        self.skill(self.dst, "b")
        self.assertEqual(sc.drift(), ["missing in the Codex plugin: a", "extra in the Codex plugin: b"])

    def test_changed_file_found_even_with_same_size_and_time(self):
        self.skill(self.src, "a", "AAAA")
        self.skill(self.dst, "a", "BBBB")
        st = os.stat(os.path.join(self.src, "a", "SKILL.md"))
        os.utime(os.path.join(self.dst, "a", "SKILL.md"), (st.st_atime, st.st_mtime))
        self.assertEqual(sc.drift(), ["changed: a/SKILL.md"])

    def test_extra_files_and_hidden_names_on_either_side(self):
        for base in (self.src, self.dst):
            self.skill(base, "a")
        write(self.src, "a/notes.md", "n")
        write(self.dst, "a/__pycache__/x.pyc", "c")  # dircmp hides this name by default
        problems = sc.drift()
        self.assertIn("only in skills/a: notes.md", problems)
        self.assertIn("only in the Codex copy of a: __pycache__", problems)

    def test_file_on_one_side_folder_on_the_other(self):
        for base in (self.src, self.dst):
            self.skill(base, "a")
        write(self.src, "a/x", "file")
        write(self.dst, "a/x/inner.txt", "folder")
        self.assertTrue(any(p.startswith("not the same kind in a: x") for p in sc.drift()))

    def test_difference_in_a_subfolder_is_found(self):
        for base, text in ((self.src, "1"), (self.dst, "2")):
            self.skill(base, "a")
            write(base, "a/sub/deep.md", text)
        self.assertEqual(sc.drift(), ["changed: a/sub/deep.md"])


class Versions(Sandbox):
    def test_all_same(self):
        self.versions()
        v, problems = sc.versions()
        self.assertEqual(problems, [])
        self.assertEqual(set(v.values()), {"1.0.0"})

    def test_unreadable_manifest_is_a_problem_not_a_match(self):
        self.versions()
        os.remove(os.path.join(self.root, ".claude-plugin", "plugin.json"))
        v, problems = sc.versions()
        self.assertIsNone(v["claude plugin"])
        self.assertEqual(len(problems), 1)
        self.assertIn("cannot read the version of the claude plugin", problems[0])

    def test_missing_or_empty_or_non_text_version(self):
        for value in (None, "", 3):
            self.versions()
            write_json(self.root, "plugins/sorted/.codex-plugin/plugin.json", {"version": value})
            _, problems = sc.versions()
            self.assertEqual(problems, ["the codex plugin has no version"], repr(value))

    def test_marketplace_without_this_plugin(self):
        self.versions()
        write_json(self.root, ".claude-plugin/marketplace.json", {"plugins": [{"name": "other"}]})
        _, problems = sc.versions()
        self.assertIn("exactly one plugin", problems[0])


class MainFlow(Sandbox):
    def test_check_mode_reports_drift_and_changes_nothing(self):
        self.versions()
        self.skill(self.src, "a")
        code, out = self.main("--check")
        self.assertEqual(code, 1)
        self.assertIn("DRIFT  missing in the Codex plugin: a", out)
        self.assertIn("drift: 1", out)
        self.assertFalse(os.path.exists(self.dst))

    def test_check_mode_clean(self):
        self.versions()
        for base in (self.src, self.dst):
            self.skill(base, "a")
        code, out = self.main("--check")
        self.assertEqual(code, 0)
        self.assertIn("drift: 0", out)
        self.assertIn("same", out)

    def test_check_mode_different_versions(self):
        self.versions(c="1.0.1")
        code, out = self.main("--check")
        self.assertEqual(code, 1)
        self.assertIn("DIFFERENT", out)
        self.assertIn("drift: 1", out)

    def test_check_mode_incomplete_versions_counted_once_per_problem(self):
        self.versions()
        os.remove(os.path.join(self.root, ".claude-plugin", "plugin.json"))
        code, out = self.main("--check")
        self.assertEqual(code, 1)
        self.assertIn("INCOMPLETE", out)

    def test_copy_mode_makes_the_copy_identical_and_removes_stale_skills(self):
        self.versions()
        self.skill(self.src, "a", "new")
        write(self.src, "a/sub/more.md", "m")
        self.skill(self.dst, "a", "old")
        write(self.dst, "a/leftover.md", "x")
        self.skill(self.dst, "stale")
        code, out = self.main()
        self.assertEqual(code, 0)
        self.assertIn("copied 1 skills", out)
        self.assertEqual(sc.drift(), [])
        self.assertEqual(sc.skill_names(self.dst), ["a"])
        self.assertFalse(os.path.exists(os.path.join(self.dst, "a", "leftover.md")))


if __name__ == "__main__":
    unittest.main()
