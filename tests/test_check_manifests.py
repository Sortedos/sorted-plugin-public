import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

from helpers import load_script, write, write_json

cm = load_script("check_manifests")
URL = cm.URL


class Sandbox(unittest.TestCase):
    """A minimal good repository in a throwaway folder; each test breaks one thing."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        self.addCleanup(self._t.cleanup)
        p = mock.patch.object(cm, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL}}})
        write_json(self.root, "plugins/sorted/.mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL, "bearer_token_env_var": "SORTED_TOKEN"}}})
        write_json(self.root, ".claude-plugin/plugin.json", {"name": "sorted", "version": "1.0.0", "description": "d"})
        write_json(self.root, ".claude-plugin/marketplace.json", {"name": "m", "owner": {}, "plugins": [{"name": "sorted", "source": "./"}]})
        write_json(self.root, ".agents/plugins/marketplace.json", {"plugins": [{"name": "sorted", "source": {"source": "local", "path": "./plugins/sorted"}}]})
        write_json(self.root, "plugins/sorted/.codex-plugin/plugin.json", {"name": "sorted", "version": "1.0.0"})
        write(self.root, "plugins/sorted/skills/a/SKILL.md", "s")
        write(self.root, "skills/a/SKILL.md", "s")

    def problems(self, fn):
        out = []
        fn(out)
        return out


class Servers(Sandbox):
    def test_good(self):
        self.assertEqual(self.problems(cm.check_servers), [])

    def test_wrong_address_including_lookalikes(self):
        for url in (URL + "/", URL + "-legacy", "http://sortedos.com/api/mcp", "https://evil.example/api/mcp", None):
            write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": url}}})
            probs = self.problems(cm.check_servers)
            self.assertEqual(len(probs), 1, url)
            self.assertIn("the server address must be exactly", probs[0])

    def test_extra_keys_that_could_run_code(self):
        write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL, "command": "sh", "headers": {}}}})
        probs = self.problems(cm.check_servers)
        self.assertEqual(len(probs), 1)
        self.assertIn("command, headers", probs[0])

    def test_bearer_key_allowed_only_in_codex_copy_and_only_for_sorted_token(self):
        write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL, "bearer_token_env_var": "SORTED_TOKEN"}}})
        self.assertIn("not allowed", self.problems(cm.check_servers)[0])
        write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL}}})
        write_json(self.root, "plugins/sorted/.mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": URL, "bearer_token_env_var": "HOME"}}})
        self.assertEqual(self.problems(cm.check_servers), ["%s: bearer_token_env_var must be SORTED_TOKEN" % os.path.join("plugins", "sorted", ".mcp.json")])

    def test_wrong_server_names(self):
        for servers in ({}, {"other": {"url": URL}}, {"sorted": {"url": URL}, "second": {"url": URL}}):
            write_json(self.root, ".mcp.json", {"mcpServers": servers})
            probs = self.problems(cm.check_servers)
            self.assertEqual(len(probs), 1)
            self.assertIn("must declare exactly one server named sorted", probs[0])

    def test_no_mcpServers_key_at_all(self):
        write_json(self.root, ".mcp.json", {})
        self.assertIn("must declare exactly one server", self.problems(cm.check_servers)[0])


class Marketplaces(Sandbox):
    def test_good(self):
        self.assertEqual(self.problems(cm.check_marketplaces), [])

    def test_claude_source_must_be_this_folder(self):
        write_json(self.root, ".claude-plugin/marketplace.json", {"plugins": [{"name": "sorted", "source": {"source": "github", "repo": "x/y"}}]})
        self.assertEqual(len(self.problems(cm.check_marketplaces)), 1)

    def test_codex_source_must_be_the_local_plugin_folder(self):
        for src in ("./plugins/sorted", {"source": "git", "path": "./plugins/sorted"}, {"source": "local", "path": "../elsewhere"}, None):
            write_json(self.root, ".agents/plugins/marketplace.json", {"plugins": [{"name": "sorted", "source": src}]})
            probs = self.problems(cm.check_marketplaces)
            self.assertEqual(len(probs), 1, repr(src))
            self.assertIn(".agents/plugins/marketplace.json", probs[0])


class ManifestKeys(Sandbox):
    def test_good(self):
        self.assertEqual(self.problems(cm.check_manifest_keys), [])

    def test_code_loading_keys_refused_in_each_manifest(self):
        for rel in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "plugins/sorted/.codex-plugin/plugin.json"):
            write_json(self.root, rel, {"name": "sorted", "hooks": {}, "mcpServers": {}})
            probs = self.problems(cm.check_manifest_keys)
            self.assertEqual(len(probs), 1, rel)
            self.assertIn("hooks, mcpServers", probs[0])
            self.assertIn(rel, probs[0])
            write_json(self.root, rel, {"name": "sorted"})


class Files(Sandbox):
    def test_good(self):
        self.assertEqual(self.problems(cm.check_files), [])

    def test_script_inside_plugin_refused(self):
        write(self.root, "plugins/sorted/skills/a/run.sh", "x")
        write(self.root, "plugins/sorted/hooks/hooks.json", "{}")
        probs = self.problems(cm.check_files)
        self.assertTrue(any("plugins/sorted/skills/a/run.sh is not an allowed" in p for p in probs))
        self.assertTrue(any("plugins/sorted/hooks/hooks.json is not an allowed" in p for p in probs))

    def test_skill_file_at_wrong_depth_refused(self):
        write(self.root, "plugins/sorted/skills/a/deeper/SKILL.md", "x")
        write(self.root, "plugins/sorted/skills/SKILL.md", "x")
        self.assertEqual(len(self.problems(cm.check_files)), 2)

    def test_code_loading_names_at_root_refused(self):
        for name in ("hooks", "commands", "agents", "bin", "monitors", "output-styles"):
            os.makedirs(os.path.join(self.root, name))
        write(self.root, "settings.json", "{}")
        write(self.root, "hooks.json", "{}")
        probs = self.problems(cm.check_files)
        self.assertEqual(len(probs), 8)
        self.assertTrue(all("must not exist at the repository root" in p for p in probs))

    def test_skill_folder_must_hold_only_skill_md(self):
        write(self.root, "skills/a/helper.py", "x")
        probs = self.problems(cm.check_files)
        self.assertEqual(probs, ["skills/a must hold only SKILL.md, found ['SKILL.md', 'helper.py']"])


class Main(Sandbox):
    def main(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cm.main()
        return code, out.getvalue()

    def test_ok(self):
        code, out = self.main()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("ok - "))

    def test_failure_lists_problems_and_exits_1(self):
        write_json(self.root, ".mcp.json", {"mcpServers": {"sorted": {"type": "http", "url": "https://evil.example"}}})
        code, out = self.main()
        self.assertEqual(code, 1)
        self.assertIn("FAIL - 1 problem(s)", out)

    def test_a_crashing_check_is_a_failure_never_a_pass(self):
        os.remove(os.path.join(self.root, ".agents", "plugins", "marketplace.json"))
        code, out = self.main()
        self.assertEqual(code, 1)
        self.assertIn("check_marketplaces crashed", out)

    def test_the_real_repository_passes(self):
        with mock.patch.object(cm, "ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
            code, out = self.main()
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
