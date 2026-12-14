#!/usr/bin/env python3
"""Check that nothing but plain text and the one expected connection can ship inside this plugin.

  python scripts/check_manifests.py

Why: a client who installs this repository gets whatever is on the main branch. The two worst changes a stranger (or a stolen login)
could make are (a) pointing the connection at another server, so that every client's sign-in or personal key goes there, and (b) adding
something that RUNS on the client's computer (a hook, a command, a script the plugin starts). This check fails on both. It is only a
real guard when it is a required check on main (see SECURITY.md); on its own it cannot stop anyone who can push without review.

It checks:
  1. both .mcp.json files hold only "mcpServers", which declares exactly one server, named sorted, of a remote type, whose address is
     https://sortedos.com/api/mcp and which has no command, arguments, environment, headers or any other key (the Codex copy may also
     name the SORTED_TOKEN variable)
  2. both marketplace files list exactly one plugin, sorted, whose source is this folder (no other repository, no download), and its
     entry carries only listing fields: an entry may otherwise declare its own servers, hooks or commands (with "strict": false)
  3. the three plugin manifests carry no key that loads code (hooks, commands, agents, servers of their own, scripts)
  4. the plugin carries only the files in the allowlist below: manifests, .mcp.json and skills/<name>/SKILL.md (nothing that runs),
     and the repository root (which IS the Claude Code plugin) has no folder or file that Claude Code loads as code, .lsp.json included
  5. every SKILL.md (skills/ and the Codex copy) has frontmatter with only name and description, so no skill declares hooks or
     pre-approves tools (allowed-tools), and no skill holds a !`command` or a ```! block, which Claude Code runs when the skill loads
Second pass (each closes a way round the first version; see the B1 to B5 tests):
  B1. the frontmatter is read line by line: every line must be exactly "name: ..." or "description: ..." at the left edge. Claude
      Code's YAML parser also reads a mapping that is indented as a whole, or written as { }, which a key search does not see
  B2. ```! is refused anywhere in a skill, not only at the start of a line: Claude Code's own pattern has no line-start anchor
  B3. root names are compared without regard to case: a client's Mac or Windows disk opens Hooks/ as hooks/ (the CI is Linux)
  B4. no file or folder in the repository may be a symbolic link: the folder walk does not enter a linked folder, and git ships
      the link to every client
  B5. a manifest's "skills" path may only be ./skills/: any other path loads skills that check 5 never reads
Third pass (see the C1 to C3 tests):
  C1. no two names in one folder may differ only in case: on a client's Mac or Windows disk, git puts Skills/x/SKILL.md into
      skills/x/ and plugins/Sorted/ into plugins/sorted/, folders the Linux CI reads as separate (and the checks never read)
  C2. the repository root holds only the names in ROOT_ENTRIES_OK: Claude Code 2.1.332 loads themes/ and workflows/ from a
      plugin root too, and the next new component folder should fail here before anyone has to add it to a list
  C3. no .gitmodules: Claude Code's marketplace clone fetches submodules, which would put another repository's files, never
      checked here and changeable without a pull request, on every client's computer
  and a frontmatter line may not hold a control or Unicode line-break character (a YAML parser may read one as a new line)
Exit code 1 if any check failed.

Its tests: python scripts/test_check_manifests.py (each planted change must fail, the clean repository must pass).
"""
import json
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://sortedos.com/api/mcp"
MANIFEST_KEYS_OK = {"name", "version", "license", "description", "author", "homepage", "keywords", "skills", "interface", "owner", "plugins",
                    # directory listing fields: https addresses and one icon path, read by the plugin directory, never loaded as code
                    "displayName", "repository", "icon", "documentationUrl", "supportUrl", "privacyPolicyUrl", "termsOfServiceUrl"}
SERVER_KEYS_OK = {
    ".mcp.json": {"type", "url"},
    os.path.join("plugins", "sorted", ".mcp.json"): {"type", "url", "bearer_token_env_var"},
}
SERVER_TYPES_OK = {".mcp.json": {"http"}, os.path.join("plugins", "sorted", ".mcp.json"): {"streamable-http"}}
# A marketplace entry may carry these listing fields only. Every other key (mcpServers, lspServers, hooks, commands, agents, strict ...)
# could make the plugin load code that is not in its folder.
CLAUDE_ENTRY_KEYS_OK = {"name", "source", "description", "version", "author", "homepage", "repository", "license", "keywords", "category", "tags"}
CODEX_ENTRY_KEYS_OK = {"name", "source", "policy", "category"}
# Files and folders at the root that Claude Code loads as code or as settings when the root is a plugin.
ROOT_CODE_PLACES = ("hooks", "commands", "agents", "bin", "monitors", "output-styles", "themes", "workflows", "settings.json", "hooks.json",
                    ".lsp.json")
# Everything the repository root may hold (C2), exact names. A new top-level file or folder must be added here on purpose, after
# checking that Claude Code does not load it from a plugin root. The last line holds names .gitignore keeps out of commits, so a
# local checkout with them still passes.
ROOT_ENTRIES_OK = {".agents", ".claude-plugin", ".gitattributes", ".github", ".gitignore", ".mcp.json", "CHANGELOG.md", "CONTRIBUTING.md",
                   "LICENSE", "README.md", "SECURITY.md", "assets", "docs", "plugins", "scripts", "skills",
                   "tests",  # added by the open pull request #33 (tests of the scripts); not a folder Claude Code loads
                   ".git", "node_modules", "dist", ".DS_Store", "Thumbs.db"}
# A skill's frontmatter may hold these keys only. allowed-tools, hooks, model, context and the rest change what the assistant may run.
SKILL_KEYS_OK = {"name", "description"}
FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)
# A frontmatter line: one of the two allowed keys at the left edge, a space, and its value on the same line (B1).
FRONTMATTER_LINE_RE = re.compile(r"(name|description): \S")
# Control characters and Unicode line breaks: YAML may read one as a new line, which the line-by-line check above would not see.
FRONTMATTER_BAD_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]")
# Claude Code runs !`command` (inline) and a ```! block in a skill before the assistant reads it. Its own pattern for the block is
# ```!\s*\n?([\s\S]*?)\n?``` with no line-start anchor, so ```! is refused wherever it stands (B2), and ~~~! with it.
SHELL_INJECTION_RE = re.compile(r"!`|```!|~~~!")
# The only value a manifest's "skills" key may hold: the folder the skill checks read (B5).
SKILLS_PATHS_OK = {"./skills/", "./skills"}
# Everything a published plugin may hold. A hooks, commands, agents, bin, monitors or settings file is not on this list on purpose.
PLUGIN_FILES_OK = {os.path.join(".codex-plugin", "plugin.json"), ".mcp.json"}


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def check_servers(problems):
    for rel, allowed in SERVER_KEYS_OK.items():
        data = load(rel)
        if list(data) != ["mcpServers"]:
            problems.append("%s: must hold only mcpServers, found %s" % (rel, list(data)))
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict) or list(servers) != ["sorted"]:
            problems.append("%s: must declare exactly one server named sorted, found %s" % (rel, list(servers)))
            continue
        s = servers["sorted"]
        extra = set(s) - allowed
        if extra:
            problems.append("%s: the sorted server has keys that are not allowed: %s" % (rel, ", ".join(sorted(extra))))
        if s.get("type") not in SERVER_TYPES_OK[rel]:
            problems.append("%s: the sorted server's type must be %s, found %r" % (rel, " or ".join(sorted(SERVER_TYPES_OK[rel])), s.get("type")))
        if s.get("url") != URL:
            problems.append("%s: the server address must be exactly %s, found %r" % (rel, URL, s.get("url")))
        if "bearer_token_env_var" in s and s["bearer_token_env_var"] != "SORTED_TOKEN":
            problems.append("%s: bearer_token_env_var must be SORTED_TOKEN" % rel)


def check_entries(problems, rel, allowed):
    """The marketplace's entries: exactly one, named sorted, with listing fields only. Returns them for the source check."""
    entries = load(rel).get("plugins", [])
    label = rel.replace("\\", "/")
    if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict) or entries[0].get("name") != "sorted":
        problems.append("%s: must list exactly one plugin, named sorted" % label)
        return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    extra = set(entries[0]) - allowed
    if extra:
        problems.append("%s: the plugin entry has keys that could load code or servers: %s" % (label, ", ".join(sorted(extra))))
    return entries


def check_marketplaces(problems):
    for e in check_entries(problems, os.path.join(".claude-plugin", "marketplace.json"), CLAUDE_ENTRY_KEYS_OK):
        if e.get("source") != "./":
            problems.append(".claude-plugin/marketplace.json: source must be \"./\", found %r" % (e.get("source"),))
    for e in check_entries(problems, os.path.join(".agents", "plugins", "marketplace.json"), CODEX_ENTRY_KEYS_OK):
        src = e.get("source")
        if not (isinstance(src, dict) and src.get("source") == "local" and src.get("path") == "./plugins/sorted"):
            problems.append(".agents/plugins/marketplace.json: source must be the local folder ./plugins/sorted, found %r" % (src,))


def check_manifest_keys(problems):
    for rel in (os.path.join(".claude-plugin", "plugin.json"), os.path.join(".claude-plugin", "marketplace.json"),
                os.path.join("plugins", "sorted", ".codex-plugin", "plugin.json")):
        data = load(rel)
        label = rel.replace("\\", "/")
        extra = set(data) - MANIFEST_KEYS_OK
        if extra:
            problems.append("%s: keys that could load code or servers are not allowed: %s" % (label, ", ".join(sorted(extra))))
        if "skills" in data and data["skills"] not in SKILLS_PATHS_OK:
            problems.append("%s: skills must be ./skills/, found %r: another path loads skills the skill check never reads" % (label, data["skills"]))


def check_files(problems):
    base = os.path.join(ROOT, "plugins", "sorted")
    for dirpath, dirnames, filenames in os.walk(base):
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), base)
            parts = rel.split(os.sep)
            if rel in PLUGIN_FILES_OK or (len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md"):
                continue
            problems.append("plugins/sorted/%s is not an allowed plugin file (only manifests, .mcp.json and skills/<name>/SKILL.md)" % rel.replace("\\", "/"))
    # The Claude Code plugin is the repository root: no code-loading folders or files there either, in any case (B3). A client's
    # Mac or Windows disk ignores case, so Hooks/ is hooks/ there, even though the Linux CI sees two different names.
    for name in sorted(os.listdir(ROOT)):
        if name.lower() in ROOT_CODE_PLACES:
            problems.append("%s must not exist at the repository root: the Claude Code plugin is the root, so it would load" % name)
        elif name not in ROOT_ENTRIES_OK:
            problems.append("%s is not on the list of names allowed at the repository root (ROOT_ENTRIES_OK in this script): the root "
                            "is the Claude Code plugin, so check that Claude Code does not load it before adding it" % name)
    # No symbolic links anywhere (B4): os.walk does not go into a linked folder, so the allowlist never sees what is behind it, and
    # git ships the link itself to every client.
    for dirpath, dirnames, filenames in os.walk(ROOT):
        if dirpath == ROOT and ".git" in dirnames:
            dirnames.remove(".git")
        for f in dirnames + filenames:
            if os.path.islink(os.path.join(dirpath, f)):
                rel = os.path.relpath(os.path.join(dirpath, f), ROOT).replace("\\", "/")
                problems.append("%s is a symbolic link: links are not allowed here, because the checks cannot see behind them" % rel)
        # Two names in one folder that differ only in case are one folder or file on a client's Mac or Windows disk (C1).
        seen = {}
        for f in sorted(dirnames + filenames):
            key = unicodedata.normalize("NFC", f).casefold()
            if key in seen:
                rel = os.path.relpath(dirpath, ROOT).replace("\\", "/")
                problems.append("%s/%s and %s differ only in case: a client's Mac or Windows disk merges them, so files the checks "
                                "never read would load" % (rel, f, seen[key]))
            seen.setdefault(key, f)
            # No submodules (C3): Claude Code's marketplace clone fetches them, so another repository's files would reach clients.
            if key == ".gitmodules":
                rel = os.path.relpath(os.path.join(dirpath, f), ROOT).replace("\\", "/")
                problems.append("%s: submodules are not allowed: Claude Code fetches them when a client installs, so files that were "
                                "never checked here would reach every client" % rel)
    for f in os.listdir(os.path.join(ROOT, "skills")):
        sub = os.listdir(os.path.join(ROOT, "skills", f))
        if sub != ["SKILL.md"]:
            problems.append("skills/%s must hold only SKILL.md, found %s" % (f, sorted(sub)))


def check_skills(problems):
    for base in ("skills", os.path.join("plugins", "sorted", "skills")):
        folder = os.path.join(ROOT, base)
        for name in sorted(os.listdir(folder)):
            path = os.path.join(folder, name, "SKILL.md")
            if not os.path.isfile(path):
                continue  # check_files reports a folder without its SKILL.md
            label = "%s/%s/SKILL.md" % (base.replace("\\", "/"), name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            fm = FRONTMATTER_RE.match(text.lstrip("\ufeff"))
            if not fm:
                problems.append("%s: has no frontmatter (--- name and description ---) at the top" % label)
            else:
                lines = fm.group(1).replace("\r\n", "\n").split("\n")
                bad = [ln for ln in lines if not FRONTMATTER_LINE_RE.match(ln) or FRONTMATTER_BAD_CHAR_RE.search(ln)]
                keys = sorted(m.group(1) for m in map(FRONTMATTER_LINE_RE.match, lines) if m)
                if bad:
                    problems.append("%s: every frontmatter line must be \"name: ...\" or \"description: ...\" at the left edge (no other key, "
                                    "no indented or { } frontmatter), found %r" % (label, bad[0][:60]))
                elif keys != sorted(SKILL_KEYS_OK):
                    problems.append("%s: frontmatter must hold name and description once each, found %s" % (label, ", ".join(keys)))
            if SHELL_INJECTION_RE.search(text):
                problems.append("%s: holds !` or a ```! block, which Claude Code runs as a shell command when the skill loads" % label)


def main():
    problems = []
    for fn in (check_servers, check_marketplaces, check_manifest_keys, check_files, check_skills):
        try:
            fn(problems)
        except Exception as e:  # a check that crashes is a failed check, never a silent pass
            problems.append("%s crashed: %s" % (fn.__name__, e))
    if problems:
        print("FAIL - %d problem(s): %s" % (len(problems), "; ".join(problems)))
        return 1
    print("ok - 2 server files point only at %s; marketplaces are local; manifests load no code; plugin holds only manifests, .mcp.json and SKILL.md files; skills run no command" % URL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
