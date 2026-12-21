#!/usr/bin/env python3
"""e4c_parse.py — defensive parser for OpenCode v2 `run --format json` event streams.

OpenCode emits one JSON object per line (step_start, tool events, text parts,
step_finish with per-step token usage, errors). This parser harvests:
  - total events / event-type census / tool calls
  - token usage from any tokens/usage dict (incl. nested cache.read/write)
  - the FIRST error event with its time offset and the token totals BEFORE it
    (minutes-to-429 and tokens-before-429 for session-scale probes)
  - free-limit detection and retryAfterMs

Usage: e4c_parse.py <session.jsonl>       # prints one metrics JSON line
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TOKEN_KEYS = {"input", "output", "reasoning", "cacheRead", "cacheWrite", "total"}


def harvest_tokens(obj):
    """Recursively collect token usage from dicts named tokens/usage (incl. the
    nested cache.read / cache.write shape observed live 2026-12-21)."""
    found = {}
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for key in ("tokens", "usage"):
                sub = cur.get(key)
                if isinstance(sub, dict):
                    for k, v in sub.items():
                        if k in TOKEN_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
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


def _find_free_limit(obj) -> bool:
    """Round-21 (P3): recursive free-limit search over the error subtree."""
    if isinstance(obj, dict):
        t = str(obj.get("type", ""))
        s = obj.get("status")
        # Round-22 (P3): a STRING status ('429') previously read as
        # not-a-limit — normalize numeric strings before comparing.
        try:
            s_num = int(s) if isinstance(s, str) and s.strip().isdigit() else s
        except (TypeError, ValueError):
            s_num = s
        if "free-limit" in t.lower() or s_num == 429:
            return True
        return any(_find_free_limit(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_find_free_limit(v) for v in obj)
    if isinstance(obj, str):
        return "free-limit" in obj.lower() or "FreeUsageLimit" in obj
    return False


def _find_retry_after(obj):
    if isinstance(obj, dict):
        for k in ("retryAfterMs", "retry_after_ms", "retry-after-ms"):
            v = obj.get(k)
            if isinstance(v, bool):
                continue
            # Round-22 (P3): numeric STRINGS coerce; garbage ('soon') is
            # None — a string value previously flowed raw into the driver's
            # JSON fragment and corrupted the metrics row.
            if isinstance(v, str):
                if v.strip().isdigit():
                    return int(v)
                continue
            if isinstance(v, (int, float)):
                return v
        for v in obj.values():
            r = _find_retry_after(v)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_retry_after(v)
            if r is not None:
                return r
    return None


def parse(path: str) -> dict:
    events = []
    deep_free_limit = False
    deep_retry_after = None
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
    tokens_before_error = {}
    saw_error = False
    tool_calls = 0
    tool_calls_before_error = 0
    errors = []
    texts = []
    first_error_ms_offset = None
    t0_ms = None
    for ev in events:
        ts = ev.get("timestamp")
        if isinstance(ts, (int, float)) and t0_ms is None:
            t0_ms = ts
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
                if not saw_error:
                    tool_calls_before_error += 1
            if pt == "text":
                texts.append(str(part.get("text", "")))
        if ev.get("type") == "error":
            saw_error = True
            if first_error_ms_offset is None and t0_ms is not None and isinstance(ts, (int, float)):
                first_error_ms_offset = int(ts - t0_ms)
            err = ev.get("error")
            if isinstance(err, dict):
                errors.append({
                    "type": err.get("type"),
                    "status": err.get("status"),
                    "retryAfterMs": err.get("retryAfterMs"),
                })
            # Round-21 (P3): free-limit detection searches the WHOLE error
            # subtree — only a dict error with top-level type/status matched
            # before, so nested error.data.status, string errors, or renamed
            # fields read as free_limited=false and a post-error clean exit
            # was misread as 'pool alive' (accumulated into the return dict).
            if _find_free_limit(ev.get("error")):
                deep_free_limit = True
                deep_retry = _find_retry_after(ev.get("error"))
                if deep_retry is not None:
                    deep_retry_after = deep_retry
        tok = harvest_tokens(ev)
        if tok:
            if not saw_error:
                for k, v in tok.items():
                    tokens_before_error[k] = tokens_before_error.get(k, 0) + v
            for k, v in tok.items():
                tokens[k] = tokens.get(k, 0) + v
    text_blob = "\n".join(texts)
    return {
        "events": len(events),
        # Round-13 (P2): a REAL opencode session always emits at least one
        # event — zero valid events means the file is empty, truncated, or
        # all-malformed: a parser/session failure, NEVER a clean zero-event
        # session (which masqueraded as free_limit=0 and green evidence).
        "parse_failed": len(events) == 0,
        "event_types": types,
        "tool_calls": tool_calls,
        "tool_calls_before_error": tool_calls_before_error,
        "tokens": tokens,
        "tokens_before_error": tokens_before_error,
        "errors": errors,
        "first_error_ms_offset": first_error_ms_offset,
        "free_limited": any(
            e.get("type") == "provider.free-limit" or e.get("status") == 429
            for e in errors
        ) or deep_free_limit,
        "retry_after_ms": next(
            (e["retryAfterMs"] for e in errors if e.get("retryAfterMs")), None
        ) if not deep_retry_after else deep_retry_after,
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
