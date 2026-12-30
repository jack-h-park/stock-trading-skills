"""The review's claude path: envelope, credential choice and result parsing.

Run: python3 -m pytest tests/test_claude_path.py
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import claude_args as ca  # noqa: E402
import claude_result as cr  # noqa: E402
import codex_args  # noqa: E402

READ = [
    "read", "--model", "claude-sonnet-5-6", "--repo", "/repo",
    "--rh-python", "py", "--rh-proxy", "/repo/proxy.py",
    "--sheets-python", "venvpy", "--sheets-script", "/repo/sheets.py",
    "--sa-key", "/k.json", "--sheet-id", "sheet",
]
DIGEST = ["digest", "--model", "claude-sonnet-5-6", "--repo", "/repo"]


def value(args, flag):
    return args[args.index(flag) + 1]


def test_the_envelope_is_closed():
    args = ca.build(READ)
    assert "--restricted" in args and "--strict-mcp-config" in args
    assert value(args, "--permission-mode") == "dontAsk"
    assert value(args, "--tools") == "Read,Grep,Glob,Edit,Write"
    assert "--dangerously-skip-permissions" not in args


def test_only_the_codex_reads_are_allowed_and_writes_stay_under_logs():
    allowed = value(ca.build(READ), "--allowedTools").split(",")
    mcp = [a for a in allowed if a.startswith("mcp__")]
    assert mcp == [f"mcp__robinhood__{t}" for t in codex_args.ROBINHOOD_READ_TOOLS] + [
        f"mcp__google-drive__{t}" for t in codex_args.SHEETS_READ_TOOLS
    ]
    assert [a for a in allowed if not a.startswith("mcp__")] == ["Read", "Grep", "Glob", "Edit(//repo/logs/**)"]


def test_robinhood_is_only_reached_read_only():
    servers = json.loads(value(ca.build(READ), "--mcp-config"))["mcpServers"]
    assert servers["robinhood"]["args"] == ["/repo/proxy.py", "--read-only"]
    assert servers["google-drive"]["env"]["HOLDINGS_SHEET_ID"] == "sheet"


def test_the_digest_gets_no_server():
    args = ca.build(DIGEST)
    assert "--mcp-config" not in args
    assert "mcp__" not in value(args, "--allowedTools")


def test_read_dirs_are_added_when_they_exist_and_never_writable(tmp_path):
    args = ca.build(DIGEST + ["--read-dir", str(tmp_path), "--read-dir", str(tmp_path / "absent")])
    assert [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"] == [str(tmp_path)]
    assert str(tmp_path) not in value(args, "--allowedTools")


def fake_claude(tmp_path, api_key_result):
    """A claude that records the credential it was given and answers by it."""
    path = tmp_path / "claude"
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "key = os.environ.get('ANTHROPIC_API_KEY'); tok = os.environ.get('CLAUDE_CODE_OAUTH_TOKEN')\n"
        f"with open({str(tmp_path / 'calls')!r}, 'a') as f:\n"
        "    f.write(json.dumps([key, tok, os.environ.get('ANTHROPIC_AUTH_TOKEN'), sys.stdin.read()]) + '\\n')\n"
        f"bad = key and {api_key_result!r}\n"
        "out = {'type': 'result', 'is_error': bool(bad), 'result': bad or 'OK',\n"
        "       'usage': {'input_tokens': 3, 'output_tokens': 5, 'cache_read_input_tokens': 7,\n"
        "                 'cache_creation_input_tokens': 11}, 'total_cost_usd': 0.25}\n"
        "print(json.dumps(out)); sys.exit(1 if bad else 0)\n"
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def run(tmp_path, provider, env_text, api_key_result=None):
    env_file = tmp_path / ".env"
    env_file.write_text(env_text)
    out = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "claude_run.py"), "--provider", provider,
         "--claude", str(fake_claude(tmp_path, api_key_result)), "--env-file", str(env_file),
         "--", "--print", "the prompt"],
        capture_output=True, text=True,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "ANTHROPIC_AUTH_TOKEN": "inherited"},
    )
    calls = tmp_path / "calls"
    return out, [json.loads(x) for x in calls.read_text().splitlines()] if calls.exists() else []


BOTH = "export ANTHROPIC_FLEET_API_KEY='fleet'\nCLAUDE_CODE_OAUTH_TOKEN=setup\n"


def test_the_api_provider_uses_the_area_key_and_passes_the_prompt_on_stdin(tmp_path):
    out, calls = run(tmp_path, "anthropic-api", BOTH)
    assert out.returncode == 0
    assert calls == [["fleet", None, None, "the prompt"]]
    assert json.loads(out.stdout)["fleet_provider"] == "anthropic-api"


def test_the_subscription_provider_never_sees_the_key(tmp_path):
    _, calls = run(tmp_path, "anthropic", BOTH)
    assert calls == [[None, "setup", None, "the prompt"]]


def test_a_failing_key_falls_back_to_the_setup_token(tmp_path):
    out, calls = run(tmp_path, "anthropic-api", BOTH, "Credit balance is too low")
    assert out.returncode == 0 and [c[:2] for c in calls] == [["fleet", None], [None, "setup"]]
    assert json.loads(out.stdout)["fleet_provider"] == "anthropic"
    assert "Credit balance is too low" in out.stderr


def test_an_overload_is_left_to_the_outer_retry(tmp_path):
    out, calls = run(tmp_path, "anthropic-api", BOTH, "API Error: 529 Overloaded")
    assert out.returncode == 1 and len(calls) == 1


def test_no_credential_is_a_failed_result_not_a_borrowed_login(tmp_path):
    out, calls = run(tmp_path, "anthropic-api", "")
    assert out.returncode == 1 and calls == []
    assert "no credential" in json.loads(out.stdout)["result"]


def events(tmp_path, **fields):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"type": "result", **fields}) + "\n")
    return path


def test_usage_row_keeps_cache_reads_and_writes_apart(tmp_path):
    path = events(
        tmp_path, is_error=False, result="OK", fleet_provider="anthropic-api", total_cost_usd=0.25,
        usage={"input_tokens": 3, "output_tokens": 5, "cache_read_input_tokens": 7,
               "cache_creation_input_tokens": 11},
    )
    log = tmp_path / "usage.jsonl"
    assert cr.main(["usage", str(path), "trading-review", "claude-sonnet-5-6", str(log)]) == 0
    row = json.loads(log.read_text())
    assert (row["provider"], row["cost_usd"]) == ("anthropic-api", 0.25)
    assert (row["input_tokens"], row["cache_read_tokens"], row["cache_write_tokens"]) == (3, 7, 11)


def test_retryable_and_reason(tmp_path):
    busy = events(tmp_path, is_error=True, result="API Error: 529 Overloaded")
    assert cr.main(["retryable", str(busy)]) == 0
    denied = events(tmp_path, is_error=True, result="API Error: 401 invalid x-api-key")
    assert cr.main(["retryable", str(denied)]) == 1
    assert cr.reason(cr.read_events(denied)) == "API Error: 401 invalid x-api-key"
