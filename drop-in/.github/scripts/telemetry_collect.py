#!/usr/bin/env python3
"""telemetry_collect.py — fold worker/lanes/gate metrics into telemetry/ledger.jsonl.

Single-writer model: the orchestrator post-step appends rows; workers upload JSON
sidecar artifacts that this script folds in. The ledger lives on the
`telemetry` branch as append-only JSONL (compacted nightly).

Usage:
  telemetry_collect.py append <json-row>        # from stdin or arg
  telemetry_collect.py fold <artifact-dir>       # fold worker sidecars *.json
  telemetry_collect.py report [--days 7]        # trend summary + regression alarms
Exit: 0 always except usage errors; `report` exit 1 when a regression alarm fires.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

LEDGER = Path("telemetry/ledger.jsonl")
ALARMS = {
    "queue_wait_p50_s": 60,
    "rate_limited_fraction": 0.25,
    "merge_conflict_fraction": 0.10,
    "smoke_flake_streak": 2,
    "app_verified_delta": 0,
}


def append(row: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    row.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, separators=(",", ":")) + "\n")


def fold(dirpath: str) -> int:
    n = 0
    for p in sorted(Path(dirpath).glob("*.json")):
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(rows, dict):
            rows = [rows]
        for row in rows:
            append(row)
            n += 1
    print(f"folded {n} row(s) from {dirpath}")
    return n


def report(days: int = 7) -> int:
    if not LEDGER.exists():
        print("no ledger yet")
        return 0
    cutoff = time.time() - days * 86400
    rows = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    rows = [r for r in rows if time.mktime(time.strptime(r.get("ts", "1970-01-01T00:00:00Z"),
                                                        "%Y-%m-%dT%H:%M:%SZ")) >= cutoff]
    if not rows:
        print(f"no rows in last {days}d")
        return 0
    qs = sorted(float(r.get("queue_wait_s", 0)) for r in rows)
    rl = sum(1 for r in rows if r.get("rate_limited")) / len(rows)
    mc = sum(1 for r in rows if r.get("conflicts")) / len(rows)
    q_p50 = qs[len(qs) // 2]
    print(f"rows={len(rows)} queue_p50={q_p50:.0f}s rate_limited={rl:.0%} conflicts={mc:.0%}")
    alarms = []
    if q_p50 > ALARMS["queue_wait_p50_s"]:
        alarms.append(f"queue_wait_p50 {q_p50:.0f}s > {ALARMS['queue_wait_p50_s']}s")
    if rl > ALARMS["rate_limited_fraction"]:
        alarms.append(f"rate_limited {rl:.0%} > {ALARMS['rate_limited_fraction']:.0%}")
    if mc > ALARMS["merge_conflict_fraction"]:
        alarms.append(f"conflicts {mc:.0%} > {ALARMS['merge_conflict_fraction']:.0%}")
    if alarms:
        print("REGRESSION ALARMS:")
        for a in alarms:
            print(f"  - {a}")
        return 1
    print("no regression alarms")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    mode = argv[1]
    if mode == "append":
        payload = argv[2] if len(argv) > 2 else sys.stdin.read()
        append(json.loads(payload))
        print("appended 1 row")
        return 0
    if mode == "fold":
        return 0 if fold(argv[2]) else 0
    if mode == "report":
        days = int(argv[argv.index("--days") + 1]) if "--days" in argv else 7
        return report(days)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
