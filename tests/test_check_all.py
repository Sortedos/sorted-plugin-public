import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

from helpers import load_script, write, write_json

ca = load_script("check_all")


class Sandbox(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        self.addCleanup(self._t.cleanup)
        p = mock.patch.object(ca, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)


class Run(Sandbox):
    def test_returns_code_and_last_line(self):
        code, last = ca.run([sys.executable, "-c", "print('a'); print('b')"])
        self.assertEqual((code, last), (0, "b"))

    def test_stderr_counts_and_failure_code_kept(self):
        code, last = ca.run([sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"])
        self.assertEqual((code, last), (3, "bad"))

    def test_no_output(self):
        self.assertEqual(ca.run([sys.executable, "-c", "pass"]), (0, ""))


class Bom(Sandbox):
    def test_clean_files_pass_and_hidden_folders_are_walked(self):
        write(self.root, ".hidden/a.json", "{}")
        write(self.root, "b.json", "{}")
        write(self.root, "c.txt", "x")
        ok, detail = ca.check_bom()
        self.assertTrue(ok)
        self.assertIn("2 of 2", detail)

    def test_bom_found_in_hidden_folder_and_git_and_node_modules_skipped(self):
        write(self.root, ".claude-plugin/a.json", b"\xef\xbb\xbf{}", binary=True)
        write(self.root, ".git/x.json", b"\xef\xbb\xbf{}", binary=True)
        write(self.root, "node_modules/y.json", b"\xef\xbb\xbf{}", binary=True)
        ok, detail = ca.check_bom()
        self.assertFalse(ok)
        self.assertIn("0 of 1", detail)
        self.assertIn("a.json", detail)


class ToolNames(Sandbox):
    def setUp(self):
        super().setUp()
        write_json(self.root, "docs/feed-tools.json", {"tools": [{"name": n} for n in ("define_feed", "feed_numbers", "list_feeds", "end_feed")]})
        write(self.root, "README.md", "Use `define_feed`.")

    def test_known_names_pass(self):
        write(self.root, "skills/a/SKILL.md", "`feed_numbers` then `end_feed`")
        write(self.root, "docs/guide.md", "`list_feeds`")
        ok, detail = ca.check_tool_names()
        self.assertTrue(ok)
        self.assertIn("in 3 files", detail)
        self.assertIn("unknown: none", detail)

    def test_unknown_name_found_in_any_file(self):
        write(self.root, "skills/a/SKILL.md", "`delete_feed` and `feed_all` and `my_feeds`")
        ok, detail = ca.check_tool_names()
        self.assertFalse(ok)
        self.assertIn("delete_feed, feed_all, my_feeds", detail)

    def test_other_backticked_words_ignored(self):
        write(self.root, "README.md", "`some_variable` `feed` `x_y`")
        self.assertTrue(ca.check_tool_names()[0])


class Wrappers(unittest.TestCase):
    def test_leaks_skipped_without_denylist_and_not_a_pass(self):
        with mock.patch.dict(os.environ, {}, clear=False) as env:
            env.pop("SORTED_DENYLIST", None)
            with mock.patch.object(ca, "run", return_value=(0, "selftest ok")):
                ok, detail = ca.check_leaks()
        self.assertIsNone(ok)
        self.assertIn("skipped", detail)

    def test_leaks_selftest_failure_is_a_failure(self):
        with mock.patch.dict(os.environ, {}, clear=False) as env:
            env.pop("SORTED_DENYLIST", None)
            with mock.patch.object(ca, "run", return_value=(1, "boom")):
                ok, detail = ca.check_leaks()
        self.assertIs(ok, False)
        self.assertIn("boom", detail)

    def test_leaks_with_denylist_runs_the_real_scan(self):
        calls = []
        with mock.patch.dict(os.environ, {"SORTED_DENYLIST": "list.txt"}), mock.patch.object(ca, "run", side_effect=lambda c: calls.append(c) or (0, "clean")):
            ok, _ = ca.check_leaks()
        self.assertTrue(ok)
        self.assertIn("--denylist", calls[0])
        self.assertIn("list.txt", calls[0])

    def test_lint_skipped_when_node_missing(self):
        with mock.patch.object(ca.shutil, "which", return_value=None):
            self.assertEqual(ca.check_lint()[0], None)

    def test_lint_uses_exit_code(self):
        with mock.patch.object(ca.shutil, "which", return_value="node"), mock.patch.object(ca, "run", return_value=(1, "bad skill")):
            self.assertEqual(ca.check_lint(), (False, "bad skill"))

    def test_validate_skipped_when_claude_missing(self):
        with mock.patch.object(ca.shutil, "which", return_value=None):
            self.assertIsNone(ca.check_validate()[0])

    def test_validate_reports_failed_targets_and_old_version_note(self):
        def fake(cmd):
            if "--version" in cmd:
                return 0, "2.1.288 (Claude Code)"
            return (1 if cmd[3] == ".claude-plugin/plugin.json" else 0), ""
        with mock.patch.object(ca.shutil, "which", return_value="claude"), mock.patch.object(ca, "run", side_effect=fake):
            ok, detail = ca.check_validate()
        self.assertFalse(ok)
        self.assertIn("2 of 3 passed", detail)
        self.assertIn("failed: .claude-plugin/plugin.json", detail)
        self.assertIn("before Claude Code 2.1.289", detail)

    def test_claude_version_parsing(self):
        with mock.patch.object(ca, "run", return_value=(0, "2.1.332 (Claude Code)")):
            self.assertEqual(ca.claude_version("claude"), (2, 1, 332))
        with mock.patch.object(ca, "run", return_value=(0, "no number")):
            self.assertIsNone(ca.claude_version("claude"))
        with mock.patch.object(ca, "run", return_value=(1, "2.1.332")):
            self.assertIsNone(ca.claude_version("claude"))

    def test_validate_unknown_version_noted(self):
        with mock.patch.object(ca.shutil, "which", return_value="claude"), mock.patch.object(ca, "claude_version", return_value=None), \
                mock.patch.object(ca, "run", return_value=(0, "")):
            ok, detail = ca.check_validate()
        self.assertTrue(ok)
        self.assertIn("version unknown", detail)
        self.assertIn("NOTE", detail)


class Main(unittest.TestCase):
    def run_main(self, results):
        names = ["check_leaks", "check_lint", "check_codex_copy", "check_tool_names", "check_bom", "check_feed_checker", "check_manifests", "check_validate"]
        patches = [mock.patch.object(ca, n, results[i]) for i, n in enumerate(names)]
        for p in patches:
            p.start()
        try:
            with mock.patch("sys.argv", ["check_all.py"]), contextlib.redirect_stdout(io.StringIO()) as out:
                code = ca.main()
        finally:
            for p in patches:
                p.stop()
        return code, out.getvalue()

    def test_counts_and_exit_code(self):
        ok, skip = (lambda: (True, "d")), (lambda: (None, "s"))
        code, out = self.run_main([skip] + [ok] * 7)
        self.assertEqual(code, 0)
        self.assertIn("checks: 7 passed, 0 failed, 1 skipped", out)

    def test_failure_and_crash_both_fail(self):
        def crash():
            raise RuntimeError("kaboom")
        ok = lambda: (True, "d")
        code, out = self.run_main([ok, lambda: (False, "bad"), crash] + [ok] * 5)
        self.assertEqual(code, 1)
        self.assertIn("FAIL  skill lint", out)
        self.assertIn("crashed: kaboom", out)
        self.assertIn("checks: 6 passed, 2 failed, 0 skipped", out)


if __name__ == "__main__":
    unittest.main()
