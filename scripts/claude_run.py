#!/usr/bin/env python3
"""
claude_run.py — run `claude` for one review job with the trader profile's credential.

    claude_run.py --provider anthropic-api|anthropic [--claude BIN]
                  [--env-file PATH] -- <claude args...> <prompt>

The last argument is the prompt and is sent on stdin. The credential is read
from the trader profile's .env here, so it never passes through the shell or a
command line, and the child gets exactly one: whatever Anthropic variable the
parent had is removed first.

`anthropic-api` uses the area key (ANTHROPIC_FLEET_API_KEY) and, when the key
itself is refused or out of credit, the profile's setup-token, as the profile's
own chain would. `anthropic` uses the setup-token alone. Overloads and rate
limits are left to run-review.sh's retry.

stdout is the CLI's result object plus `fleet_provider`, the credential that
answered. The exit code is 1 for any error result, whatever the CLI returned.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

CREDENTIALS = {
    "anthropic-api": ("ANTHROPIC_FLEET_API_KEY", "ANTHROPIC_API_KEY"),
    "anthropic": ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
}
CHAIN = {"anthropic-api": ("anthropic-api", "anthropic"), "anthropic": ("anthropic",)}
INHERITED = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
             "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_FLEET_API_KEY")
# The credential is the problem, so another one can answer.
CREDENTIAL_FAILURES = ("credit balance", "api error: 401", "api error: 402", "api error: 403",
                       "invalid x-api-key", "invalid api key", "authentication_error",
                       "billing_error", "spend limit", "usage limit")


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return values
    for line in lines:
        line = line.strip().removeprefix("export ")
        key, sep, value = line.partition("=")
        if sep and not line.startswith("#"):
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    return values


def call(claude: str, args: list[str], prompt: str, env: dict[str, str]) -> tuple[dict, str]:
    done = subprocess.run([claude, *args], input=prompt, capture_output=True, text=True, env=env)
    for line in reversed(done.stdout.splitlines()):
        try:
            result = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict) and result.get("type") == "result":
            if done.returncode != 0:
                result["is_error"] = True
            return result, done.stderr
    text = (done.stderr or done.stdout).strip() or f"claude exited {done.returncode} with no result"
    return {"type": "result", "is_error": True, "result": text.splitlines()[-1][:300]}, done.stderr


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="claude_run.py")
    parser.add_argument("--provider", required=True, choices=sorted(CHAIN))
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--env-file", default=str(Path.home() / ".hermes/profiles/trader/.env"))
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    ns = parser.parse_args(argv)
    rest = ns.rest[1:] if ns.rest[:1] == ["--"] else ns.rest
    if not rest:
        parser.error("no prompt")
    args, prompt = rest[:-1], rest[-1]
    stored = read_env(Path(ns.env_file))
    base = {k: v for k, v in os.environ.items() if k not in INHERITED}
    # Its own config directory: the runtime user's login and settings stay out.
    base.setdefault("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude-trader-review"))

    result = {"type": "result", "is_error": True,
              "result": f"no credential for provider {ns.provider} in {ns.env_file}"}
    for provider in CHAIN[ns.provider]:
        source, target = CREDENTIALS[provider]
        if not stored.get(source):
            continue
        result, stderr = call(ns.claude, args, prompt, {**base, target: stored[source]})
        result["fleet_provider"] = provider
        sys.stderr.write(stderr)
        message = str(result.get("result") or "")
        if not (result.get("is_error") and any(t in message.lower() for t in CREDENTIAL_FAILURES)):
            break
        print(f"claude_run: {provider} refused: {message.splitlines()[0][:200]}", file=sys.stderr)
    print(json.dumps(result))
    return 1 if result.get("is_error") else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
