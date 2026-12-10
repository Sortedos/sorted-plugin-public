#!/usr/bin/env python3
"""Check that nothing but plain text and the one expected connection can ship inside this plugin.

  python scripts/check_manifests.py

Why: a client who installs this repository gets whatever is on the main branch. The two worst changes a stranger (or a stolen login)
could make are (a) pointing the connection at another server, so that every client's sign-in or personal key goes there, and (b) adding
something that RUNS on the client's computer (a hook, a command, a script the plugin starts). This check fails on both. It is only a
real guard when it is a required check on main (see SECURITY.md); on its own it cannot stop anyone who can push without review.

It checks:
  1. the three .mcp.json files (root, Codex plugin, Claude directory-submit folder) declare exactly one server, named sorted, whose address is https://sortedos.com/api/mcp and which has no
     command, arguments, environment, headers or any other key (the Codex copy may also name the SORTED_TOKEN variable)
  2. both marketplace files list only this folder as the source (no other repository, no download)
  3. the plugin manifests (root, Codex, Claude directory-submit folder) carry no key that loads code (hooks, commands, agents, servers of their own, scripts)
  4. the plugin carries only the files in the allowlist below: manifests, .mcp.json and skills/<name>/SKILL.md (nothing that runs)
  5. plugins/sorted-claude (the folder submitted to Claude's plugin directory, sorted-code #777) holds exactly
     .claude-plugin/plugin.json, .mcp.json, assets/icon.png and skills/<name>/SKILL.md, each identical to the root's copy
Exit code 1 if any check failed.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://sortedos.com/api/mcp"
MANIFEST_KEYS_OK = {"name", "version", "license", "description", "author", "homepage", "keywords", "skills", "interface", "owner", "plugins",
                    # directory listing fields: https addresses and one icon path, read by the plugin directory, never loaded as code
                    "displayName", "repository", "icon", "documentationUrl", "supportUrl", "privacyPolicyUrl", "termsOfServiceUrl"}
SERVER_KEYS_OK = {
    ".mcp.json": {"type", "url"},
    os.path.join("plugins", "sorted", ".mcp.json"): {"type", "url", "bearer_token_env_var"},
    os.path.join("plugins", "sorted-claude", ".mcp.json"): {"type", "url"},
}
# Everything a published plugin may hold. A hooks, commands, agents, bin, monitors or settings file is not on this list on purpose.
PLUGIN_FILES_OK = {os.path.join(".codex-plugin", "plugin.json"), ".mcp.json"}
CLAUDE_SUBMIT = os.path.join("plugins", "sorted-claude")
CLAUDE_SUBMIT_FILES = {os.path.join(".claude-plugin", "plugin.json"), ".mcp.json", os.path.join("assets", "icon.png")}


def load(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return json.load(fh)


def check_servers(problems):
    for rel, allowed in SERVER_KEYS_OK.items():
        servers = load(rel).get("mcpServers", {})
        if list(servers) != ["sorted"]:
            problems.append("%s: must declare exactly one server named sorted, found %s" % (rel, list(servers)))
            continue
        s = servers["sorted"]
        extra = set(s) - allowed
        if extra:
            problems.append("%s: the sorted server has keys that are not allowed: %s" % (rel, ", ".join(sorted(extra))))
        if s.get("url") != URL:
            problems.append("%s: the server address must be exactly %s, found %r" % (rel, URL, s.get("url")))
        if "bearer_token_env_var" in s and s["bearer_token_env_var"] != "SORTED_TOKEN":
            problems.append("%s: bearer_token_env_var must be SORTED_TOKEN" % rel)


def check_marketplaces(problems):
    entries = load(os.path.join(".claude-plugin", "marketplace.json")).get("plugins", [])
    for e in entries:
        if e.get("source") != "./":
            problems.append(".claude-plugin/marketplace.json: source must be \"./\", found %r" % (e.get("source"),))
    entries = load(os.path.join(".agents", "plugins", "marketplace.json")).get("plugins", [])
    for e in entries:
        src = e.get("source")
        if not (isinstance(src, dict) and src.get("source") == "local" and src.get("path") == "./plugins/sorted"):
            problems.append(".agents/plugins/marketplace.json: source must be the local folder ./plugins/sorted, found %r" % (src,))


def check_manifest_keys(problems):
    for rel in (os.path.join(".claude-plugin", "plugin.json"), os.path.join(".claude-plugin", "marketplace.json"),
                os.path.join("plugins", "sorted", ".codex-plugin", "plugin.json"), os.path.join(CLAUDE_SUBMIT, ".claude-plugin", "plugin.json")):
        extra = set(load(rel)) - MANIFEST_KEYS_OK
        if extra:
            problems.append("%s: keys that could load code or servers are not allowed: %s" % (rel.replace("\\", "/"), ", ".join(sorted(extra))))


def check_files(problems):
    base = os.path.join(ROOT, "plugins", "sorted")
    for dirpath, dirnames, filenames in os.walk(base):
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), base)
            parts = rel.split(os.sep)
            if rel in PLUGIN_FILES_OK or (len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md"):
                continue
            problems.append("plugins/sorted/%s is not an allowed plugin file (only manifests, .mcp.json and skills/<name>/SKILL.md)" % rel.replace("\\", "/"))
    # The Claude Code plugin is the repository root: no code-loading folders or files there either.
    for name in ("hooks", "commands", "agents", "bin", "monitors", "output-styles", "settings.json", "hooks.json"):
        if os.path.exists(os.path.join(ROOT, name)):
            problems.append("%s must not exist at the repository root: the Claude Code plugin is the root, so it would load" % name)
    for f in os.listdir(os.path.join(ROOT, "skills")):
        sub = os.listdir(os.path.join(ROOT, "skills", f))
        if sub != ["SKILL.md"]:
            problems.append("skills/%s must hold only SKILL.md, found %s" % (f, sorted(sub)))


def check_claude_submit(problems):
    """The directory-submit folder: exactly the allowed files, every one present, each byte for byte the root's (skills/ included)."""
    base = os.path.join(ROOT, CLAUDE_SUBMIT)
    if not os.path.isdir(base):
        problems.append("plugins/sorted-claude is missing (run: python scripts/sync_codex_plugin.py)")
        return
    found = set()
    for dirpath, dirnames, filenames in os.walk(base):
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), base)
            parts = rel.split(os.sep)
            if not (rel in CLAUDE_SUBMIT_FILES or (len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md")):
                problems.append("plugins/sorted-claude/%s is not allowed there (only .claude-plugin/plugin.json, .mcp.json, assets/icon.png and skills/<name>/SKILL.md)" % rel.replace("\\", "/"))
                continue
            found.add(rel)
    want = set(CLAUDE_SUBMIT_FILES) | {os.path.join("skills", n, "SKILL.md") for n in os.listdir(os.path.join(ROOT, "skills"))}
    for rel in sorted(want - found):
        problems.append("plugins/sorted-claude/%s is missing" % rel.replace("\\", "/"))
    for rel in sorted(want & found):
        with open(os.path.join(ROOT, rel), "rb") as a, open(os.path.join(base, rel), "rb") as b:
            if a.read() != b.read():
                problems.append("plugins/sorted-claude/%s differs from the root's copy (run: python scripts/sync_codex_plugin.py)" % rel.replace("\\", "/"))


def main():
    problems = []
    for fn in (check_servers, check_marketplaces, check_manifest_keys, check_files, check_claude_submit):
        try:
            fn(problems)
        except Exception as e:  # a check that crashes is a failed check, never a silent pass
            problems.append("%s crashed: %s" % (fn.__name__, e))
    if problems:
        print("FAIL - %d problem(s): %s" % (len(problems), "; ".join(problems)))
        return 1
    print("ok - 3 server files point only at %s; marketplaces are local; manifests load no code; plugin holds only manifests, .mcp.json and SKILL.md files; plugins/sorted-claude holds exactly the root's plugin.json, .mcp.json, icon.png and skills" % URL)
    return 0


if __name__ == "__main__":
    sys.exit(main())
