import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from helpers import load_script, read_bytes, read_json, write, write_json

bv = load_script("bump_version")


def make_repo(root, v="1.0.0", market_extra=None):
    write_json(root, ".claude-plugin/plugin.json", {"name": "sorted", "version": v})
    plugins = (market_extra or []) + [{"name": "sorted", "version": v}]
    write_json(root, ".claude-plugin/marketplace.json", {"plugins": plugins})
    write_json(root, "plugins/sorted/.codex-plugin/plugin.json", {"name": "sorted", "version": v})


def run(root, *args):
    out = io.StringIO()
    with mock.patch.object(bv, "ROOT", root), mock.patch("sys.argv", ["bump_version.py", *args]), contextlib.redirect_stdout(out):
        code = bv.main()
    return code, out.getvalue()


def read_versions(root):
    r = lambda rel: read_json(os.path.join(root, *rel.split("/")))
    return (r(".claude-plugin/plugin.json")["version"],
            [p for p in r(".claude-plugin/marketplace.json")["plugins"] if p["name"] == "sorted"][0]["version"],
            r("plugins/sorted/.codex-plugin/plugin.json")["version"])


class MarketplaceEntry(unittest.TestCase):
    def test_found_by_name_not_position(self):
        d = {"plugins": [{"name": "other", "version": "9"}, {"name": "sorted", "version": "1"}]}
        self.assertEqual(bv.marketplace_entry(d)["version"], "1")

    def test_zero_or_two_entries_refused(self):
        for plugins in ([], [{"name": "sorted"}, {"name": "sorted"}], ["not a dict"]):
            with self.assertRaises(ValueError):
                bv.marketplace_entry({"plugins": plugins})


class NewTextFor(unittest.TestCase):
    def test_changes_only_the_version_line(self):
        text = '{\n  "name": "sorted",\n  "version": "1.0.0",\n  "x": [1, 2]\n}\n'
        _, setter, getter = bv.PLACES[0]
        old, new = bv.new_text_for(text, setter, getter, "1.0.1")
        self.assertEqual(old, "1.0.0")
        self.assertEqual(new, text.replace('"1.0.0"', '"1.0.1"'))

    def test_falls_back_to_rewrite_when_version_text_appears_twice(self):
        text = '{"version": "1.0.0", "other": {"version": "1.0.0"}}'
        _, setter, getter = bv.PLACES[0]
        old, new = bv.new_text_for(text, setter, getter, "2.0.0")
        data = json.loads(new)
        self.assertEqual(data["version"], "2.0.0")
        self.assertEqual(data["other"]["version"], "1.0.0")  # only the real place changed
        self.assertTrue(new.endswith("\n"))

    def test_not_json_raises(self):
        _, setter, getter = bv.PLACES[0]
        with self.assertRaises(ValueError):
            bv.new_text_for("{nope", setter, getter, "1.0.1")


class Main(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        self.addCleanup(self._t.cleanup)

    def test_bad_version_strings_refused(self):
        make_repo(self.root)
        for bad in ("1.3", "v1.3.0", "1.3.0-rc1", "1.3.x", "١.٢.٣", "1.3.0 "):
            code, out = run(self.root, bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("digits 0 to 9 only", out)
        self.assertEqual(read_versions(self.root), ("1.0.0",) * 3)

    def test_dry_run_changes_nothing(self):
        make_repo(self.root)
        code, out = run(self.root, "1.0.1", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("dry run, unchanged"), 3)
        self.assertEqual(read_versions(self.root), ("1.0.0",) * 3)

    def test_real_run_sets_all_three_and_writes_no_bom(self):
        make_repo(self.root, market_extra=[{"name": "other", "version": "7.7.7"}])
        code, _ = run(self.root, "1.2.3")
        self.assertEqual(code, 0)
        self.assertEqual(read_versions(self.root), ("1.2.3",) * 3)
        other = read_json(os.path.join(self.root, ".claude-plugin", "marketplace.json"))["plugins"][0]
        self.assertEqual(other["version"], "7.7.7")
        for rel, _, _ in bv.PLACES:
            self.assertNotEqual(read_bytes(os.path.join(self.root, rel), 3), b"\xef\xbb\xbf")

    def test_one_broken_file_means_nothing_is_written(self):
        make_repo(self.root)
        write(self.root, "plugins/sorted/.codex-plugin/plugin.json", "{broken")
        code, out = run(self.root, "1.0.1")
        self.assertEqual(code, 2)
        self.assertIn("Nothing was written", out)
        self.assertEqual(read_versions_partial(self.root), ("1.0.0", "1.0.0"))

    def test_missing_file_means_nothing_is_written(self):
        make_repo(self.root)
        os.remove(os.path.join(self.root, "plugins", "sorted", ".codex-plugin", "plugin.json"))
        code, out = run(self.root, "1.0.1")
        self.assertEqual(code, 2)
        self.assertEqual(read_versions_partial(self.root), ("1.0.0", "1.0.0"))

    def test_marketplace_without_this_plugin_refused(self):
        make_repo(self.root)
        write_json(self.root, ".claude-plugin/marketplace.json", {"plugins": [{"name": "other", "version": "1"}]})
        code, out = run(self.root, "1.0.1")
        self.assertEqual(code, 2)
        self.assertIn("exactly one plugin", out)

    def test_read_only_file_stops_before_any_write(self):
        make_repo(self.root)
        target = os.path.join(self.root, "plugins", "sorted", ".codex-plugin", "plugin.json")
        real = os.access
        with mock.patch.object(bv.os, "access", lambda p, m: False if p == target else real(p, m)):
            code, out = run(self.root, "1.0.1")
        self.assertEqual(code, 2)
        self.assertIn("cannot be written to", out)
        self.assertEqual(read_versions(self.root), ("1.0.0",) * 3)

    def test_write_failure_midway_reports_how_many_were_changed(self):
        make_repo(self.root)
        real_open = open

        def flaky(path, mode="r", *a, **k):
            if "w" in mode and str(path).endswith(os.path.join(".claude-plugin", "marketplace.json")):
                raise OSError("disk full")
            return real_open(path, mode, *a, **k)
        with mock.patch("builtins.open", flaky):
            code, out = run(self.root, "1.0.1")
        self.assertEqual(code, 2)
        self.assertIn("1 of 3 files were already changed", out)


def read_versions_partial(root):
    r = lambda rel: read_json(os.path.join(root, *rel.split("/")))
    return (r(".claude-plugin/plugin.json")["version"], r(".claude-plugin/marketplace.json")["plugins"][0]["version"])


if __name__ == "__main__":
    unittest.main()
