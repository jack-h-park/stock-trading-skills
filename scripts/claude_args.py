#!/usr/bin/env python3
"""
claude_args.py — the `claude -p` argument list for one review job.

The counterpart of codex_args.py, for a trader profile whose primary is
Anthropic. It takes the same options and the same tool tuples, so the two CLIs
cannot drift in what they may read.

  * TOOLS. `--restricted` removes Bash, the other code-running tools and
    WebFetch, and ignores user, project and local settings. `--tools` then names
    the built-ins that exist at all, `--permission-mode dontAsk` denies whatever
    `--allowedTools` does not list, and the only writes listed are under logs/.
  * MCP. `--strict-mcp-config` drops every other server. Robinhood is reached
    only through mcp-robinhood-proxy.py --read-only, which refuses every write.
    The digest gets no server.
  * READS. `--restricted` confines the file tools to the working directory, so
    every other directory a prompt names is passed as `--read-dir`. They stay
    read-only because the one write rule is logs/.
  * PROMPT. It goes on stdin (claude_run.py): `--allowedTools` and `--tools`
    take several values and would swallow a trailing argument.

Usage (one argument per output line):  claude_args.py read|digest <codex_args options>
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from codex_args import ROBINHOOD_READ_TOOLS, SHEETS_READ_TOOLS

BUILTIN_TOOLS = ("Read", "Grep", "Glob", "Edit", "Write")


def build(argv: list[str]) -> list[str]:
    parser = argparse.ArgumentParser(prog="claude_args.py")
    parser.add_argument("job", choices=["read", "digest"])
    parser.add_argument("--model", required=True)
    parser.add_argument("--repo", required=True)
    for name in ("rh-python", "rh-proxy", "sheets-python", "sheets-script", "sa-key", "sheet-id"):
        parser.add_argument(f"--{name}", default="")
    parser.add_argument("--read-dir", action="append", default=[])
    ns = parser.parse_args(argv)
    # An Edit rule covers every file-writing tool; "//" makes the path absolute.
    allowed = ["Read", "Grep", "Glob", f"Edit(//{ns.repo.strip('/')}/logs/**)"]
    args = [
        "--print",
        "--model", ns.model,
        "--restricted",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--permission-mode", "dontAsk",
        "--output-format", "json",
        "--tools", ",".join(BUILTIN_TOOLS),
    ]
    for path in ns.read_dir:
        if os.path.isdir(path):
            args += ["--add-dir", path]
    if ns.job == "read":
        missing = [n for n in ("rh_python", "rh_proxy", "sheets_python", "sheets_script") if not getattr(ns, n)]
        if missing:
            parser.error("read jobs need " + ", ".join("--" + m.replace("_", "-") for m in missing))
        servers = {
            "robinhood": {"command": ns.rh_python, "args": [ns.rh_proxy, "--read-only"]},
            "google-drive": {
                "command": ns.sheets_python,
                "args": [ns.sheets_script],
                "env": {"GOOGLE_APPLICATION_CREDENTIALS": ns.sa_key, "HOLDINGS_SHEET_ID": ns.sheet_id},
            },
        }
        allowed += [f"mcp__robinhood__{t}" for t in ROBINHOOD_READ_TOOLS]
        allowed += [f"mcp__google-drive__{t}" for t in SHEETS_READ_TOOLS]
        args += ["--mcp-config", json.dumps({"mcpServers": servers})]
    return args + ["--allowedTools", ",".join(allowed)]


def main(argv: list[str]) -> int:
    for arg in build(argv):
        if "\n" in arg:
            raise SystemExit(f"claude_args: newline in argument {arg!r}")
        print(arg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
