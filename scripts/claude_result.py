#!/usr/bin/env python3
"""
claude_result.py — read one `claude -p --output-format json` result for run-review.sh.

Same subcommands as codex_result.py, so the runner picks a reader and nothing else:

    usage JSONL JOB MODEL LOGFILE   append one trader-usage row; exits 0 always
    retryable JSONL                 exit 0 if a second attempt could answer
                                    differently, 1 if not
    reason JSONL                    print one line saying why the run failed
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any

from codex_result import RETRYABLE_STATUS, RETRYABLE_TEXT, _STATUS, read_events


def result_event(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    for event in reversed(events):
        if event.get("type") == "result":
            return event
    return None


def usage_row(events: list[dict[str, Any]], job: str, model: str, day: str, env: str) -> dict[str, Any] | None:
    result = result_event(events)
    usage = result.get("usage") if result else None
    if not result or not isinstance(usage, dict):
        return None
    row: dict[str, Any] = {
        "date": day,
        "job": job,
        # claude_run.py records which credential answered: "anthropic-api" is the
        # metered area key, "anthropic" the subscription token.
        "provider": result.get("fleet_provider") or "anthropic",
        "model": model,
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read_tokens": int(usage.get("cache_read_input_tokens") or 0),
        "cache_write_tokens": int(usage.get("cache_creation_input_tokens") or 0),
        "env": env,
    }
    if result.get("total_cost_usd") is not None:
        row["cost_usd"] = result["total_cost_usd"]
    return row


def reason(events: list[dict[str, Any]]) -> str:
    if not events:
        return "no event stream (the CLI produced no output)"
    result = result_event(events) or {}
    text = str(result.get("result") or result.get("subtype") or "").strip()
    return text.splitlines()[0][:300] if text else "failed without a message"


def is_retryable(events: list[dict[str, Any]]) -> bool:
    if not events:
        return True
    result = result_event(events)
    if not result or not result.get("is_error"):
        return False
    message = str(result.get("result") or "")
    if any(int(m.group(1)) in RETRYABLE_STATUS for m in _STATUS.finditer(message)):
        return True
    # "API Error: 529 ..." carries the status with no "status" or "HTTP" before it.
    if any(f"API Error: {code}" in message for code in RETRYABLE_STATUS):
        return True
    return any(text in message.lower() for text in RETRYABLE_TEXT)


def main(argv: list[str]) -> int:
    if len(argv) == 5 and argv[0] == "usage":
        _, jsonl, job, model, logfile = argv
        try:
            row = usage_row(read_events(Path(jsonl)), job, model,
                            datetime.date.today().isoformat(), os.environ.get("TRADER_ENV", "prod"))
            if row is not None:
                log = Path(logfile)
                log.parent.mkdir(parents=True, exist_ok=True)
                with log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row) + "\n")
        except Exception:
            pass  # usage capture must never fail the review
        return 0
    if len(argv) == 2 and argv[0] == "retryable":
        return 0 if is_retryable(read_events(Path(argv[1]))) else 1
    if len(argv) == 2 and argv[0] == "reason":
        print(reason(read_events(Path(argv[1]))))
        return 0
    print("usage: claude_result.py usage|retryable|reason ...", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
