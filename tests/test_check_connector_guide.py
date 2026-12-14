import contextlib
import io
import json
import os
import tempfile
import unittest

from helpers import load_script, write, write_json

cg = load_script("check_connector_guide")

ADDR = "https://sortedos.com/api/mcp"
GOOD_GUIDE = ("Add `%s` in ChatGPT. Sign in with Sorted (OAuth). Tools: `define_feed`, `feed_numbers`, `list_feeds`, `end_feed`. "
              "Arguments such as `confirm_token` and `daily_cap` are not tools.") % ADDR
SERVER = {"define_feed": ["a"], "feed_numbers": ["b"], "list_feeds": [], "end_feed": ["c"]}


class ToolsFrom(unittest.TestCase):
    def test_bare_list_is_read(self):
        self.assertEqual(cg.tools_from([{"name": "x", "required": ["b", "a"]}]), {"x": ["a", "b"]})

    def test_schema_without_required_means_none(self):
        self.assertEqual(cg.tools_from({"tools": [{"name": "x", "inputSchema": {"type": "object"}}]}), {"x": []})
        self.assertEqual(cg.tools_from({"tools": [{"name": "x"}]}), {"x": []})

    def test_top_level_required_wins_over_schema(self):
        t = {"name": "x", "required": ["a"], "inputSchema": {"required": ["z"]}}
        self.assertEqual(cg.tools_from([t]), {"x": ["a"]})

    def test_refusals(self):
        bad = [{"error": {"code": 1}}, {"tools": 3}, "text", {"tools": ["str"]}, {"tools": [{"name": 5}]},
               {"tools": [{"name": "x", "required": "a"}]}, {"tools": [{"name": "x", "required": [1]}]},
               {"result": {"tools": [], "nextCursor": "p2"}}]
        for data in bad:
            with self.assertRaises(ValueError, msg=repr(data)):
                cg.tools_from(data)

    def test_error_with_tools_is_not_an_error_answer(self):
        self.assertEqual(cg.tools_from({"error": None, "tools": [{"name": "x"}]}), {"x": []})


class Readers(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)

    def test_utf8_bom_text_is_read(self):
        p = write(self.tmp, "a.md", b"\xef\xbb\xbfhello", binary=True)
        self.assertEqual(cg.read_text(p), "hello")

    def test_utf16_and_missing_and_broken_json_refused_with_plain_message(self):
        p = write(self.tmp, "u.json", "{}".encode("utf-16"), binary=True)
        with self.assertRaisesRegex(ValueError, "not UTF-8"):
            cg.read_text(p)
        with self.assertRaisesRegex(ValueError, "could not read"):
            cg.read_text(os.path.join(self.tmp, "missing.md"))
        b = write(self.tmp, "b.json", "{nope")
        with self.assertRaisesRegex(ValueError, "not valid JSON"):
            cg.read_json(b)


class GuideAddresses(unittest.TestCase):
    def test_trailing_sentence_punctuation_removed_only(self):
        self.assertEqual(cg.guide_addresses("Use %s." % ADDR), [ADDR])
        self.assertEqual(cg.guide_addresses("Use %s/v2." % ADDR), [ADDR + "/v2"])

    def test_no_address(self):
        self.assertEqual(cg.guide_addresses("nothing here"), [])

    def test_duplicates_collapse(self):
        self.assertEqual(cg.guide_addresses("%s and again %s" % (ADDR, ADDR)), [ADDR])


class Check(unittest.TestCase):
    def run_check(self, guide=GOOD_GUIDE, server=None, doc=None):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            problems = cg.check(guide, dict(SERVER if server is None else server), dict(SERVER if doc is None else doc), ADDR)
        return problems, out.getvalue()

    def test_good_guide_has_no_problems(self):
        problems, out = self.run_check()
        self.assertEqual(problems, [])
        self.assertIn("feed tools named in guide: 4 of 4; on the server: 4 of 4", out)

    def test_guide_missing_a_tool(self):
        problems, _ = self.run_check(guide=GOOD_GUIDE.replace("`end_feed`", "end"))
        self.assertEqual(problems, ["the guide does not name end_feed"])

    def test_server_missing_a_tool(self):
        server = {k: v for k, v in SERVER.items() if k != "list_feeds"}
        problems, _ = self.run_check(server=server)
        self.assertIn("the server does not offer list_feeds", problems)
        self.assertTrue(any("the guide names a tool the server does not offer: list_feeds" == p for p in problems))

    def test_unknown_tool_like_name(self):
        problems, _ = self.run_check(guide=GOOD_GUIDE + " Also `drop_all_tables`.")
        self.assertEqual(problems, ["the guide names a tool the server does not offer: drop_all_tables"])

    def test_wrong_or_extra_address(self):
        for guide in (GOOD_GUIDE.replace(ADDR, ADDR + "-legacy"), GOOD_GUIDE + " Or " + ADDR + "/v2", GOOD_GUIDE.replace(ADDR, "the server")):
            problems, _ = self.run_check(guide=guide)
            self.assertIn("server address mismatch", problems)

    def test_sign_in_words_needed(self):
        for guide in (GOOD_GUIDE.replace("OAuth", "login"), GOOD_GUIDE.replace("Sign in with Sorted", "Sign in")):
            problems, _ = self.run_check(guide=guide)
            self.assertEqual(problems, ["the guide does not explain the sign-in"])

    def test_doc_arguments_must_equal_server(self):
        doc = dict(SERVER, define_feed=["a", "extra"])
        problems, out = self.run_check(doc=doc)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/feed-tools.json required arguments differ for define_feed", problems[0])
        self.assertIn("equal the server's: 3 of 4", out)


class Main(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.guide = write(self.tmp, "guide.md", GOOD_GUIDE)
        self.doc = write_json(self.tmp, "feed-tools.json", {"tools": [{"name": k, "required": v} for k, v in SERVER.items()]})
        self.tools = write_json(self.tmp, "tools.json", {"jsonrpc": "2.0", "id": 1, "result": {"tools": [
            {"name": k, "inputSchema": {"type": "object", "required": v}} for k, v in SERVER.items()]}})

    def main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = cg.main(list(argv))
        return code, out.getvalue()

    def test_selftest_passes(self):
        code, out = self.main("--selftest")
        self.assertEqual(code, 0)
        self.assertIn("cases decided as expected", out)

    def test_tools_required(self):
        code, out = self.main()
        self.assertEqual(code, 2)
        self.assertIn("--tools is required", out)

    def test_full_run_ok(self):
        code, out = self.main("--guide", self.guide, "--tools", self.tools, "--feed-doc", self.doc)
        self.assertEqual((code, out.strip().splitlines()[-1]), (0, "problems: 0"))

    def test_full_run_with_mismatch_exits_1(self):
        write(self.tmp, "guide.md", GOOD_GUIDE.replace("`list_feeds`", "list"))
        code, out = self.main("--guide", self.guide, "--tools", self.tools, "--feed-doc", self.doc)
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM  the guide does not name list_feeds", out)

    def test_unusable_inputs_exit_2(self):
        for kw in ({"--guide": os.path.join(self.tmp, "none.md")}, {"--tools": os.path.join(self.tmp, "none.json")},
                   {"--feed-doc": os.path.join(self.tmp, "none.json")}):
            args = {"--guide": self.guide, "--tools": self.tools, "--feed-doc": self.doc, **kw}
            code, out = self.main(*[x for kv in args.items() for x in kv])
            self.assertEqual(code, 2)
            self.assertIn("cannot check:", out)


if __name__ == "__main__":
    unittest.main()
