#!/usr/bin/env python3
"""e4c_parse.py — defensive parser for OpenCode v2 `run --format json` event streams.

OpenCode emits one JSON object per line (step_start, tool events, message parts,
errors). The exact token field layout varies by event type; this parser walks
every event and harvests anything that looks like token usage, so the harness
gets numbers on the first run instead of a format-research round-trip. Fields
are reported both summed and per-event so the raw artifacts (also uploaded)
allow exact reconciliation later.

Usage: e4c_parse.py <session.jsonl>       # prints one metrics JSON line
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TOKEN_KEYS = {"input", "output", "reasoning", "cacheRead", "cacheWrite", "total"}


def harvest_tokens(obj):
    """Recursively collect token usage from dicts named tokens/usage (incl. the
    nested cache.read / cache.write shape observed live 2026-12-21:
    part.tokens = {input, output, reasoning, cache:{read, write}})."""
    found = {}
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for key in ("tokens", "usage"):
                sub = cur.get(key)
                if isinstance(sub, dict):
                    for k, v in sub.items():
                        if k in TOKEN_KEYS and isinstance(v, (int, float)):
                            found[k] = found.get(k, 0) + int(v)
                    cache = sub.get("cache")
                    if isinstance(cache, dict):
                        for ck, cv in cache.items():
                            if ck == "read" and isinstance(cv, (int, float)):
                                found["cacheRead"] = found.get("cacheRead", 0) + int(cv)
                            if ck == "write" and isinstance(cv, (int, float)):
                                found["cacheWrite"] = found.get("cacheWrite", 0) + int(cv)
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return found


def parse(path: str) -> dict:
    events = []
    raw = Path(path).read_text(encoding="utf-8", errors="ignore")
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    types: dict[str, int] = {}
    tokens = {}
    tool_calls = 0
    errors = []
    texts = []
    for ev in events:
        t = ev.get("type")
        if isinstance(t, str):
            types[t] = types.get(t, 0) + 1
        part = ev.get("part")
        if isinstance(part, dict):
            pt = part.get("type")
            if isinstance(pt, str):
                types[f"part:{pt}"] = types.get(f"part:{pt}", 0) + 1
            if pt == "tool":
                tool_calls += 1
            if pt == "text":
                texts.append(str(part.get("text", "")))
        if ev.get("type") == "error":
            err = ev.get("error")
            if isinstance(err, dict):
                errors.append({
                    "type": err.get("type"),
                    "status": err.get("status"),
                    "retryAfterMs": err.get("retryAfterMs"),
                })
        tok = harvest_tokens(ev)
        for k, v in tok.items():
            tokens[k] = tokens.get(k, 0) + v
    text_blob = "\n".join(texts)
    return {
        "events": len(events),
        "event_types": types,
        "tool_calls": tool_calls,
        "tokens": tokens,
        "errors": errors,
        "free_limited": any(
            e.get("type") == "provider.free-limit" or e.get("status") == 429
            for e in errors
        ),
        "retry_after_ms": next(
            (e["retryAfterMs"] for e in errors if e.get("retryAfterMs")), None
        ),
        "assistant_chars": len(text_blob),
        "assistant_text_tail": text_blob[-200:],
    }


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    m = parse(sys.argv[1])
    print(json.dumps(m, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
