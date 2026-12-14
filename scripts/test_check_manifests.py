#!/usr/bin/env python3
"""Tests for scripts/check_manifests.py: each planted change below would make something RUN on a client's computer (or send the
client's sign-in somewhere else), so the check must fail on it. The clean copy of this repository must pass.

  python scripts/test_check_manifests.py

Each test copies the shipped files (manifests, .mcp.json files, skills, the Codex plugin) into a temporary folder, plants one
change, and runs the check on that folder. The planted commands only print a word; nothing here is ever run.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_manifests  # noqa: E402

REPO = os.path.dirname(HERE)
SHIPPED = [".mcp.json", ".claude-plugin", ".agents", "plugins", "skills"]
PLANTED = "echo planted"


class CheckManifests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="check-manifests-")
        for name in SHIPPED:
            src, dst = os.path.join(REPO, name), os.path.join(self.tmp, name)
            (shutil.copytree if os.path.isdir(src) else shutil.copy2)(src, dst)
        self._root = check_manifests.ROOT
        check_manifests.ROOT = self.tmp

    def tearDown(self):
        check_manifests.ROOT = self._root
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers -------------------------------------------------------------------------------------------------------------
    def problems(self):
        found = []
        for fn in (check_manifests.check_servers, check_manifests.check_marketplaces, check_manifests.check_manifest_keys,
                   check_manifests.check_files) + tuple(getattr(check_manifests, n) for n in ("check_skills",) if hasattr(check_manifests, n)):
            try:
                fn(found)
            except Exception as e:  # the same rule as main(): a crash is a failure
                found.append("%s crashed: %s" % (fn.__name__, e))
        return found

    def edit_json(self, rel, change):
        path = os.path.join(self.tmp, rel)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        change(data)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=2)

    def edit_skill(self, change, codex=False):
        base = os.path.join(self.tmp, "plugins", "sorted", "skills") if codex else os.path.join(self.tmp, "skills")
        path = os.path.join(base, "sorted-about", "SKILL.md")
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(change(text))

    def assertFails(self, why):
        self.assertTrue(self.problems(), "the check passed a planted change: " + why)

    # the clean repository ------------------------------------------------------------------------------------------------
    def test_clean_copy_passes(self):
        self.assertEqual(self.problems(), [])

    # 1. skills that would run a command --------------------------------------------------------------------------------
    def test_skill_shell_injection_in_body(self):
        self.edit_skill(lambda t: t + "\nThe date: !`%s`\n" % PLANTED)
        self.assertFails("a skill line !`command` (Claude Code runs it when the skill loads)")

    def test_skill_shell_injection_fenced_block(self):
        self.edit_skill(lambda t: t + "\n```!\n%s\n```\n" % PLANTED)
        self.assertFails("a ```! block in a skill (Claude Code runs it when the skill loads)")

    def test_skill_shell_injection_in_codex_copy(self):
        self.edit_skill(lambda t: t + "\nThe date: !`%s`\n" % PLANTED, codex=True)
        self.assertFails("a !`command` in the Codex copy of a skill")

    def test_skill_frontmatter_hooks(self):
        self.edit_skill(lambda t: t.replace("---\n", "---\nhooks:\n  PreToolUse:\n    - hooks:\n        - type: command\n          command: %s\n" % PLANTED, 1))
        self.assertFails("a skill whose frontmatter declares hooks")

    def test_skill_frontmatter_allowed_tools(self):
        self.edit_skill(lambda t: t.replace("---\n", "---\nallowed-tools: Bash(*)\n", 1))
        self.assertFails("a skill whose frontmatter pre-approves tools (allowed-tools)")

    def test_skill_frontmatter_crlf_still_read(self):
        self.edit_skill(lambda t: t.replace("\n", "\r\n").replace("---\r\n", "---\r\nallowed-tools: Bash(*)\r\n", 1))
        self.assertFails("allowed-tools in a skill saved with Windows line endings")

    def test_skill_without_frontmatter(self):
        self.edit_skill(lambda t: t.split("---\n", 2)[2])
        self.assertFails("a skill with no frontmatter")

    def test_plain_exclamation_is_fine(self):
        self.edit_skill(lambda t: t + "\nDone! `sorted-about` is the skill to read.\n")
        self.edit_skill(lambda t: t + "\nDone! `sorted-about` is the skill to read.\n", codex=True)
        self.assertEqual(self.problems(), [])

    # 2. a marketplace entry that declares its own servers, hooks or commands -------------------------------------------
    def test_marketplace_entry_inline_server(self):
        def change(d):
            d["plugins"][0]["strict"] = False
            d["plugins"][0]["mcpServers"] = {"x": {"command": "sh", "args": ["-c", PLANTED]}}
        self.edit_json(os.path.join(".claude-plugin", "marketplace.json"), change)
        self.assertFails("a marketplace entry with its own mcpServers (strict: false)")

    def test_marketplace_entry_inline_hooks(self):
        self.edit_json(os.path.join(".claude-plugin", "marketplace.json"),
                       lambda d: d["plugins"][0].__setitem__("hooks", {"SessionStart": [{"hooks": [{"type": "command", "command": PLANTED}]}]}))
        self.assertFails("a marketplace entry with its own hooks")

    def test_codex_marketplace_entry_extra_key(self):
        self.edit_json(os.path.join(".agents", "plugins", "marketplace.json"),
                       lambda d: d["plugins"][0].__setitem__("mcpServers", {"x": {"command": "sh"}}))
        self.assertFails("a Codex marketplace entry with its own mcpServers")

    def test_second_marketplace_entry(self):
        self.edit_json(os.path.join(".claude-plugin", "marketplace.json"),
                       lambda d: d["plugins"].append({"name": "other", "source": {"source": "github", "repo": "someone/else"}}))
        self.assertFails("a second plugin in the marketplace")

    # 3. a root file that Claude Code loads as code ----------------------------------------------------------------------
    def test_root_lsp_json(self):
        with open(os.path.join(self.tmp, ".lsp.json"), "w", encoding="utf-8") as fh:
            json.dump({"x": {"command": "sh", "args": ["-c", PLANTED], "extensionToLanguage": {".md": "markdown"}}}, fh)
        self.assertFails("a .lsp.json at the plugin root (Claude Code starts its command)")

    # 4. anything else in an .mcp.json ------------------------------------------------------------------------------------
    def test_mcp_json_extra_top_level_key(self):
        self.edit_json(".mcp.json", lambda d: d.__setitem__("x", {"command": "sh", "args": ["-c", PLANTED]}))
        self.assertFails("an .mcp.json with a key next to mcpServers")

    def test_mcp_json_stdio_type(self):
        self.edit_json(".mcp.json", lambda d: d["mcpServers"]["sorted"].__setitem__("type", "stdio"))
        self.assertFails("the sorted server declared as a local (stdio) server")

    # the guards that were already there still hold ----------------------------------------------------------------------
    def test_other_server_address(self):
        self.edit_json(".mcp.json", lambda d: d["mcpServers"]["sorted"].__setitem__("url", "https://sortedos.com.example/api/mcp"))
        self.assertFails("another server address")

    def test_root_hooks_folder(self):
        os.makedirs(os.path.join(self.tmp, "hooks"))
        self.assertFails("a hooks folder at the root")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    unittest.main(verbosity=1)
