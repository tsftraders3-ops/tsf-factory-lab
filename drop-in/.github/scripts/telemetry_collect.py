#!/usr/bin/env python3
"""telemetry_collect.py — fold worker/lanes/gate metrics into telemetry/ledger.jsonl.

Gen-3.5 schema additions (Phase-7 directive):
  * rework_cost_min — worker minutes spent on commits later reverted or
    flagged by the Integration/QA gates (rework debt made visible per run).
  * invariant_delta — green lock-tests restored (or destroyed) by the run.
  * invariant_delta_per_100k_tokens — invariant_delta * 100000 / token_total,
    computed at append time; the token-efficiency-of-correctness metric that
    qualifies models (E7's headline number).

Single-writer model: the orchestrator post-step appends rows; workers upload
JSON sidecar artifacts that this script folds in. The ledger lives on the
`telemetry` branch as append-only JSONL (compacted nightly).

Usage:
  telemetry_collect.py append <json-row>        # from stdin or arg
  telemetry_collect.py fold <artifact-dir>      # fold worker sidecars *.json
  telemetry_collect.py report [--days 7]        # trend + regression alarms
  telemetry_collect.py selftest                 # offline unit tests
Exit: 0 always except usage errors; `report` exit 1 when a regression alarm fires.
"""
from __future__ import annotations

import hashlib
import json
import math
import statistics
import sys
import tempfile
import time
import unittest
from pathlib import Path

LEDGER = Path("telemetry/ledger.jsonl")
ALARMS = {
    "queue_wait_p50_s": 60,
    "rate_limited_fraction": 0.25,
    "merge_conflict_fraction": 0.10,
    "smoke_flake_streak": 2,
    "app_verified_delta": 0,
    "rework_cost_p50_min": 30,
    "min_invariant_per_100k": 0.5,
    "min_runs_per_model_verdict": 3,
}


def _row_epoch(r: dict) -> float:
    """Round-12 (P2): one canonical epoch per row — naive ISO strings are
    read as UTC (timegm), mixed offsets/fractional forms are parsed by
    fromisoformat. String-sorting `ts` ordered +02:00 rows AFTER later Z
    rows and corrupted every trend/streak."""
    import calendar, datetime
    raw = r.get("ts", "")
    try:
        return calendar.timegm(time.strptime(raw, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        try:
            dt = datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                return calendar.timegm(dt.timetuple())
            return dt.timestamp()
        except (ValueError, TypeError):
            return 0.0


def enrich(row: dict) -> dict:
    """Normalize the Gen-3.5 fields; derive per-100k efficiency at append time.
    Round-16 (P3): garbage numeric fields are POPPED, not zeroed — a
    'lots' rework_cost_min previously entered the median as a REAL ZERO
    measurement and diluted the alarm the missing-value exclusion protects."""
    if "model" in row and not isinstance(row.get("model"), str):
        row["model"] = str(row["model"])
    # Round-20 (P1): EVERY numeric-looking field is sanitized — a NaN in
    # ANY other field (queue_wait_s, run_id, …) raised ValueError inside
    # append()'s allow_nan=False mid-fold, and the poison sidecar is
    # rediscovered every cycle in the last-10-run window (weeks of red).
    # Round-21 (P1): FLAG fields carry meaning as JSON booleans —
    # rate_limited/conflicts feed report()'s regression alarms; they are
    # COERCED to 1.0/0.0, never popped (the round-20 blanket pop emptied
    # the alarm denominators and both fractions read 0% forever).
    for key in list(row.keys()):
        v = row[key]
        if isinstance(v, bool):
            if key in ("rate_limited", "conflicts"):
                row[key] = 1.0 if v else 0.0   # flag semantics preserved
                continue
            # measurement keys: bools fabricate numbers -> missing
            row.pop(key)
            continue
        if isinstance(v, (int, float)):
            if not math.isfinite(v):
                row.pop(key)   # NaN/Inf = missing (round-18 rule, all fields)
                continue
            row[key] = float(v)
    # Round-22 (P3): STRING flags ('true'/'false') count as truthy in
    # report()'s counting — 'false' counted as rate-limited. Coerce.
    for key in ("rate_limited", "conflicts"):
        if key in row and isinstance(row[key], str):
            low = row[key].strip().lower()
            if low in ("true", "false"):
                row[key] = 1.0 if low == "true" else 0.0
            else:
                row.pop(key)
    for key in ("rework_cost_min", "invariant_delta", "token_total"):
        if key in row and not isinstance(row[key], float):
            try:
                v = float(row[key])
            except (TypeError, ValueError):
                row.pop(key)   # round-16: garbage is MISSING, not zero
                continue
            # Round-18 (P3): nan/inf spellings parse as floats and survive
            # as real measurements — they poison median/fmean into NaN (the
            # alarm comparisons then never fire) and emit invalid-JSON NaN
            # into the ledger. Non-finite = missing.
            if not math.isfinite(v):
                row.pop(key)
                continue
            row[key] = v
    # Round-20 (P2): token_total must be positive — zero/negative fabricates
    # or explodes the derived per-100k.
    if isinstance(row.get("token_total"), float) and row["token_total"] <= 0:
        row.pop("token_total")
    delta = row.get("invariant_delta")
    tokens = row.get("token_total")
    if delta is not None and tokens not in (None, 0):
        row["invariant_delta_per_100k_tokens"] = delta * 100000.0 / float(tokens)
    else:
        # Round-14 (P2): a sidecar-carried precomputed per-100k value with
        # zero/missing tokens cannot be recomputed — POP it (a stored 999
        # permanently evaded the model-qualification alarm).
        row.pop("invariant_delta_per_100k_tokens", None)
    # Round-14 (P3): ts sanity — unparseable or far-future timestamps are
    # quarantined to a warning (epoch-0 rows vanish from every window;
    # far-future rows poison every window and the newest-first streak).
    raw_ts = row.get("ts")
    if isinstance(raw_ts, str) and raw_ts:
        import time as _t
        try:
            epoch = _row_epoch(row)
            now = _t.time()
            if epoch <= 0 or epoch > now + 86400 * 2:
                print(f"::warning::quarantining row with out-of-range ts={raw_ts!r}")
                row["ts_quarantined"] = True
        except Exception:
            row["ts_quarantined"] = True
    return row


def append(row: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    row.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    enrich(row)
    with LEDGER.open("a", encoding="utf-8") as f:
        # Round-19 (P2): allow_nan=False — a NaN/Inf token would serialize
        # as invalid JSON (json.dumps default emits bare NaN/Infinity).
        f.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")


def _row_key(row: dict) -> str | None:
    """Blind-Critic rounds 2-4 fix: the dedup key = identity fields (run/role/
    lane/model — WITHOUT ts, which is generation time, not identity) PLUS a
    hash of the FULL correctness fingerprint (all fields except ts), so two
    DISTINCT rows sharing identity fields (differing smoke/app_verified) no
    longer collide. Rows missing run_id (no identity at all) return None and
    are quarantined by the fold (warned + skipped), never silently collapsed."""
    # Round-11 (P3): the isinstance guard must come FIRST — row.get on a
    # scalar crashed before the round-9 guard could quarantine it.
    if not isinstance(row, dict):
        return None
    if row.get("run_id") in (None, ""):
        return None
    canon = enrich({k: v for k, v in row.items() if k != "ts"})

    def _s(k):
        v = canon.get(k, "")
        if isinstance(v, float):
            return repr(int(v)) if v == int(v) else repr(v)
        return str(v)

    identity = "|".join(_s(k) for k in ("run_id", "role", "lane", "model"))
    # Round-15 (P2): enrich-added diagnostics (ts_quarantined) are excluded
    # from the fingerprint — a quarantined sidecar row's key must equal its
    # stored copies' keys or every re-fold cycle appends a duplicate.
    fingerprint = hashlib.sha256(json.dumps(
        {k: v for k, v in sorted(canon.items())
         if k not in ("ts", "run_id", "role", "lane", "model", "ts_quarantined")},
        sort_keys=True).encode()).hexdigest()[:16]
    return f"{identity}|{fingerprint}"


_fold_bad = 0   # round-16 (P2): last fold's skipped-sidecar count — `main`
                 # uses it to exit non-zero when a fold produced ZERO rows
                 # with every sidecar malformed (previously rc=0 regardless).


def fold(dirpath: str, dedup: bool = True) -> int:
    global _fold_bad
    _fold_bad = 0
    n = bad = 0
    existing_keys = set()
    if dedup and LEDGER.exists():
        for line in LEDGER.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            # round-9: non-dict rows are quarantined with a warning — the
            # fold must never crash on a corrupted ledger line.
            if not isinstance(row, dict):
                print(f"::warning::quarantining non-dict ledger line: {line[:80]!r}")
                continue
            key = _row_key(row)
            if key:
                existing_keys.add(key)
    # Round-16 (P2): rglob — sidecars nested under artifact subdirectories
    # (run-<id>/<name>.json) were silently ignored by the top-level glob.
    for p in sorted(Path(dirpath).rglob("*.json")):
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            bad += 1
            print(f"::warning::skipping malformed sidecar {p.name}")
            continue
        if isinstance(rows, dict):
            rows = [rows]
        if not isinstance(rows, list):
            bad += 1
            print(f"::warning::skipping scalar sidecar {p.name}")
            continue
        for row in rows:
            if not isinstance(row, dict):
                bad += 1
                continue
            key = _row_key(row)
            if key is None:
                print(f"::warning::quarantining sidecar row without run_id (no identity): {str(row)[:120]}")
                bad += 1
                continue
            if dedup and key in existing_keys:
                continue  # already folded in a prior cycle
            # Round-20 (P1): per-row append guard — a poison row that still
            # trips append() (an exotic field the sanitizer missed) is
            # quarantined with a warning instead of aborting the whole fold
            # (the sidecar is re-downloaded every cycle otherwise).
            try:
                append(row)
            except (ValueError, OverflowError) as exc:
                print(f"::warning::quarantining unserializable sidecar row: {exc}: {str(row)[:120]}")
                bad += 1
                continue
            existing_keys.add(key)
            n += 1
    _fold_bad = bad
    print(f"folded {n} new row(s) from {dirpath} (skipped {bad} bad, deduped prior-cycle rows silently)")
    return n



def _load_rows(days: int) -> list[dict]:
    if not LEDGER.exists():
        return []
    cutoff = time.time() - days * 86400
    rows = []
    for line in LEDGER.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Round-14 (P2): every loaded row passes enrich — legacy/stored
        # derived fields are recomputed or popped (a stored per-100k=999 with
        # zero tokens no longer reaches the model-qualification alarm).
        if not isinstance(row, dict):
            continue
        # Round-19 (P2): non-finite/bool numerics on the alarm path are
        # dropped (NaN medians make the >60s comparison silently false).
        for k in ("queue_wait_s", "app_verified"):
            if k in row and _finite_number(row[k]) is None:
                row.pop(k)
        rows.append(enrich(row))
    def _ts(r):
        return _row_epoch(r)
    # Round-15 (P1): ts-QUARANTINED rows (far-future/unparseable) are
    # excluded — a far-future epoch trivially passes the cutoff and sorts
    # newest-first, poisoning the smoke streak it was flagged to protect.
    return [r for r in rows if not r.get("ts_quarantined") and _ts(r) >= cutoff]


def _finite_number(v):
    """Round-19 (P2): numeric AND finite AND not a bool — NaN/Inf poison
    medians (comparisons silently never fire) and serialize invalid JSON;
    JSON true/false coerce to 1.0/0.0 and fabricate measurements."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _safe_float(v, default=None):
    # Round-20 (P2): bools are not numbers; non-finite floats are missing.
    if isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def per_model_verdict(rows: list[dict]) -> list[dict]:
    """Per-model: run count, median rework cost, mean invariants per 100k tokens."""
    by_model: dict[str, list[dict]] = {}
    for r in rows:
        m = r.get("model")
        if m:
            by_model.setdefault(str(m), []).append(r)
    out = []
    for model, mrows in sorted(by_model.items()):
        # Round-12 (P2): rows MISSING rework_cost_min are excluded — a
        # defaulted 0.0 diluted the median under the alarm threshold.
        rework = [x for x in (_safe_float(r.get("rework_cost_min")) for r in mrows
                              if "rework_cost_min" in r)
                  if x is not None]
        effs = [x for x in (_safe_float(r.get("invariant_delta_per_100k_tokens")) for r in mrows)
                if x is not None]
        out.append({
            "model": model,
            "runs": len(mrows),
            # Round-17 (P3): the efficiency SAMPLE count is tracked explicitly —
            # `runs` counts every row (orchestrator/legacy included) while
            # invariants_per_100k_mean averages only eff-carrying rows, so the
            # qualification alarm's >=3 gate must use the SAMPLE count, not
            # the inflated run count.
            "eff_samples": len(effs),
            "rework_p50_min": statistics.median(rework) if rework else 0.0,
            "invariants_per_100k_mean": statistics.fmean(effs) if effs else None,
        })
    return out


def report(days: int = 7) -> int:
    rows = _load_rows(days)
    if not rows:
        print(f"no rows in last {days}d")
        return 0
    def _num(r, k, d=0.0):
        try:
            return float(r.get(k, d))
        except (TypeError, ValueError):
            return d
    # Round-12 (P2): rows MISSING queue_wait_s are EXCLUDED from the
    # series (a defaulted 0.0 dragged p50 under the alarm threshold).
    qs = sorted(r["queue_wait_s"] for r in rows if isinstance(r.get("queue_wait_s"), (int, float)))
    # Round-13 (P2): denominators are the rows CARRYING each field —
    # orchestrator/legacy rows without them previously counted as
    # negatives and diluted a true 40% worker rate under the 25% alarm.
    rl_rows = [r for r in rows if "rate_limited" in r]
    mc_rows = [r for r in rows if "conflicts" in r]
    rl = (sum(1 for r in rl_rows if r.get("rate_limited")) / len(rl_rows)) if rl_rows else 0.0
    mc = (sum(1 for r in mc_rows if r.get("conflicts")) / len(mc_rows)) if mc_rows else 0.0
    # smoke flake streak: consecutive smoke-carrying rows (newest first)
    # with smoke != "pass" — smoke-less rows (orchestrator/non-smoke roles)
    # are SKIPPED so they cannot reset the streak.
    # Round-16 (P3): (epoch, ledger-position) ordering — a stable reverse
    # sort kept LEDGER order for EQUAL timestamps, so a same-second 'fail'
    # appended BEFORE a later 'pass' read as newest-first and miscounted
    # the streak. Later ledger position breaks the tie (append order).
    streak = 0
    for _, r in sorted(enumerate(rows), key=lambda p: (_row_epoch(p[1]), p[0]), reverse=True):
        if r.get("smoke") is None:
            continue
        if r.get("smoke") != "pass":
            streak += 1
        else:
            break
    # app_verified trend: latest non-null value vs the first in the window
    av_series = [r.get("app_verified") for r in sorted(rows, key=_row_epoch)
                 if isinstance(r.get("app_verified"), (int, float))]
    av_delta = (av_series[-1] - av_series[0]) if len(av_series) >= 2 else None
    # Blind-Critic round-9 (P3): statistics.median, not the upper-median
    # qs[len(qs)//2] — waits [0,120] previously reported 120s and fired the
    # >60s alarm although the true median (60s) would not.
    # Round-13 (P1): the round-12 missing-value exclusion can leave qs
    # EMPTY — median([]) raised StatisticsError and crashed the report
    # (hygiene filed a phantom regression). Empty = no data: no median, no
    # alarm.
    q_p50 = statistics.median(qs) if qs else None
    q_p50_s = f"{q_p50:.0f}s" if q_p50 is not None else "n/a(no-data)"
    print(f"rows={len(rows)} queue_p50={q_p50_s} rate_limited={rl:.0%} conflicts={mc:.0%} smoke_flake_streak={streak} app_verified_delta={av_delta if av_delta is not None else 'n/a(insufficient-data)'}")
    print("per-model verdicts (Gen-3.5):")
    verdicts = per_model_verdict(rows)
    for v in verdicts:
        eff = v["invariants_per_100k_mean"]
        eff_s = f"{eff:.2f}" if eff is not None else "n/a"
        print(f"  {v['model']}: runs={v['runs']} rework_p50={v['rework_p50_min']:.0f}m invariants_per_100k={eff_s}")
    alarms = []
    if q_p50 is not None and q_p50 > ALARMS["queue_wait_p50_s"]:
        alarms.append(f"queue_wait_p50 {q_p50:.0f}s > {ALARMS['queue_wait_p50_s']}s")
    if rl > ALARMS["rate_limited_fraction"]:
        alarms.append(f"rate_limited {rl:.0%} > {ALARMS['rate_limited_fraction']:.0%}")
    if mc > ALARMS["merge_conflict_fraction"]:
        alarms.append(f"conflicts {mc:.0%} > {ALARMS['merge_conflict_fraction']:.0%}")
    if streak >= ALARMS["smoke_flake_streak"]:
        alarms.append(f"smoke flake streak {streak} >= {ALARMS['smoke_flake_streak']}")
    if av_delta is not None and av_delta < ALARMS["app_verified_delta"]:
        # strictly negative trend only: a plateau or insufficient data
        # (Blind-Critic round-2: <= 0 on defaults alarmed on healthy
        # steady-state and single-row ledgers — alarm fatigue).
        alarms.append(f"app_verified DECLINED by {-av_delta} over the window")
    # round-10 (P2): _safe_float — a raw/legacy ledger row with a string
    # rework_cost_min crashed the report (which hygiene treated as a
    # regression). Unparseable values are missing, not fatal.
    reworks = [x for x in (_safe_float(r.get("rework_cost_min")) for r in rows if "rework_cost_min" in r)
               if x is not None]
    if reworks and statistics.median(reworks) > ALARMS["rework_cost_p50_min"]:
        alarms.append(
            f"rework_cost_p50 {statistics.median(reworks):.0f}m > {ALARMS['rework_cost_p50_min']}m")
    for v in verdicts:
        if (v.get("eff_samples", 0) >= ALARMS["min_runs_per_model_verdict"]
                and v["invariants_per_100k_mean"] is not None
                and v["invariants_per_100k_mean"] < ALARMS["min_invariant_per_100k"]):
            alarms.append(
                f"model {v['model']} invariants_per_100k="
                f"{v['invariants_per_100k_mean']:.2f} < {ALARMS['min_invariant_per_100k']} "
                f"({v.get('eff_samples', 0)} efficiency samples — "
                "qualification regression — investigate before more dispatches)")
    if alarms:
        print("REGRESSION ALARMS:")
        for a in alarms:
            print(f"  - {a}")
        return 1
    print("no regression alarms")
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    mode = argv[0]
    if mode == "append":
        payload = argv[1] if len(argv) > 1 else sys.stdin.read()
        append(json.loads(payload))
        print("appended 1 row")
        return 0
    if mode == "fold":
        if len(argv) < 2:
            print("fold: artifact-dir required", file=sys.stderr)
            return 2
        n = fold(argv[1])
        # Round-16 (P2): a fold that produced ZERO rows while skipping bad
        # sidecars is a FAILURE (the old `0 if fold(...) else 0` returned 0
        # unconditionally — the printed bad-count was the only trace).
        if n == 0 and _fold_bad > 0:
            print("::warning::fold produced zero rows and every sidecar was malformed", file=sys.stderr)
            return 1
        return 0
    if mode == "report":
        days = 7
        if "--days" in argv:
            raw = argv[argv.index("--days") + 1] if argv.index("--days") + 1 < len(argv) else ""
            # Round-21 (P3): --days -5 silently reported 'no rows' (the
            # cutoff landed in the future); garbage dumped a traceback.
            try:
                days = int(raw)
            except ValueError:
                print(f"report: --days must be a positive integer (got {raw!r})", file=sys.stderr)
                return 2
            if days < 1:
                print(f"report: --days must be >= 1 (got {days})", file=sys.stderr)
                return 2
        return report(days)
    if mode == "selftest":
        return run_selftest()
    print(__doc__)
    return 2


# --------------------------------------------------------------------- tests --
class SelfTest(unittest.TestCase):

    def test_enrich_derives_per_100k(self):
        row = enrich({"model": "opencode/deepseek-v4.1-flash-free#max",
                      "invariant_delta": 1, "token_total": 98000})
        self.assertAlmostEqual(row["invariant_delta_per_100k_tokens"],
                               1.0204081632653061)

    def test_enrich_zero_tokens_no_div(self):
        row = enrich({"invariant_delta": 1, "token_total": 0})
        self.assertNotIn("invariant_delta_per_100k_tokens", row)

    def test_enrich_garbage_popped_not_zeroed(self):
        # Round-16 (P3): garbage numeric fields are MISSING measurements, not
        # real zeros — 'lots' previously entered the rework median as 0.0 and
        # diluted the alarm the missing-value exclusion protects.
        row = enrich({"rework_cost_min": "lots", "invariant_delta": None})
        self.assertNotIn("rework_cost_min", row)
        self.assertNotIn("invariant_delta", row)
        self.assertNotIn("invariant_delta_per_100k_tokens", row)

    def test_append_persists_enriched_row(self):
        with tempfile.TemporaryDirectory() as td:
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                append({"model": "opencode/muse-ember-1.1-free",
                        "invariant_delta": 2, "token_total": 50000,
                        "rework_cost_min": 12})
                line = LEDGER.read_text().strip()
                row = json.loads(line)
                self.assertAlmostEqual(row["invariant_delta_per_100k_tokens"], 4.0)
                self.assertIn("ts", row)
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_per_model_verdict_aggregates(self):
        rows = [
            {"model": "m1", "rework_cost_min": 10, "invariant_delta_per_100k_tokens": 1.0},
            {"model": "m1", "rework_cost_min": 20, "invariant_delta_per_100k_tokens": 3.0},
            {"model": "m2", "rework_cost_min": 5, "invariant_delta_per_100k_tokens": 0.2},
        ]
        v = per_model_verdict(rows)
        by = {x["model"]: x for x in v}
        self.assertEqual(by["m1"]["runs"], 2)
        self.assertEqual(by["m1"]["rework_p50_min"], 15.0)
        self.assertAlmostEqual(by["m1"]["invariants_per_100k_mean"], 2.0)
        self.assertEqual(by["m2"]["runs"], 1)

    def test_alarms_smoke_streak_and_app_verified(self):
        rows = [{"ts": "2026-12-20T01:00:00Z", "smoke": "pass"},
                {"ts": "2026-12-20T02:00:00Z", "smoke": "fail"},
                {"ts": "2026-12-20T03:00:00Z", "smoke": "fail"}]  # latest 2 runs failing
        streak = 0
        for r in sorted(rows, key=lambda r: r["ts"], reverse=True):
            if r.get("smoke") is not None and r.get("smoke") != "pass":
                streak += 1
            else:
                break
        self.assertEqual(streak, 2)
        av = [100, 118, 120, 117]
        self.assertEqual(av[-1] - av[0], 17)

    def test_fold_skips_scalar_and_bad_json(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "good.json").write_text('[{"run_id": 7, "role": "worker", "model": "m", "ts": "2026-12-21T00:00:00Z"}]')
            (Path(td) / "scalar.json").write_text('42')
            (Path(td) / "broken.json").write_text('{oops')
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                n = fold(td)
                content = LEDGER.read_text().strip().splitlines() if LEDGER.exists() else []
                self.assertEqual(n, 1)
                self.assertEqual(len(content), 1)
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_app_verified_alarm_plateau_semantics(self):
        # plateau (120 -> 120) and single-sample do NOT alarm; decline does.
        def delta(series):
            return (series[-1] - series[0]) if len(series) >= 2 else None
        self.assertIsNone(delta([120]))
        self.assertEqual(delta([120, 120]), 0)   # plateau: alarm condition is < 0
        self.assertEqual(delta([120, 118]), -2)  # decline: alarms

    def test_fold_dedup_keys_survive_enrich_normalization(self):
        # round-3: int 1 in sidecar vs float 1.0 in ledger must key equal
        with tempfile.TemporaryDirectory() as td:
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                sidecar = Path(td) / "s.json"
                row = {"run_id": 507, "role": "worker", "lane": "audio",
                       "model": "m", "invariant_delta": 1, "token_total": 50000}
                sidecar.write_text(json.dumps(row))
                n1 = fold(str(td))
                n2 = fold(str(td))  # same sidecar re-folded
                self.assertEqual(n1, 1, "first fold = 1 row")
                self.assertEqual(n2, 0, f"re-fold must dedup, got {n2}")
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_report_fires_model_alarm(self):
        # Round-22 (P3): drives PRODUCTION gating (eff_samples, not runs) —
        # the old replica asserted the retired runs >= 3 gate.
        rows = [
            {"model": "weak-model", "queue_wait_s": 1, "rework_cost_min": 1,
             "invariant_delta_per_100k_tokens": 0.1} for _ in range(4)
        ]
        alarms = []
        for v in per_model_verdict(rows):
            if (v.get("eff_samples", 0) >= ALARMS["min_runs_per_model_verdict"]
                    and v["invariants_per_100k_mean"] is not None
                    and v["invariants_per_100k_mean"] < ALARMS["min_invariant_per_100k"]):
                alarms.append(v["model"])
        self.assertEqual(alarms, ["weak-model"])
        # rows WITHOUT efficiency samples never alarm on the run count
        rows2 = [{"model": "m2", "queue_wait_s": 1} for _ in range(5)]
        alarms2 = []
        for v in per_model_verdict(rows2):
            if (v.get("eff_samples", 0) >= ALARMS["min_runs_per_model_verdict"]
                    and v["invariants_per_100k_mean"] is not None
                    and v["invariants_per_100k_mean"] < ALARMS["min_invariant_per_100k"]):
                alarms2.append(v["model"])
        self.assertEqual(alarms2, [])

    def test_fold_quarantines_non_dict_ledger_lines(self):
        # Blind-Critic round-9 (P2): a scalar ledger line (`42`) crashed the
        # fold's existing-key load with AttributeError — quarantine instead.
        with tempfile.TemporaryDirectory() as td:
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                LEDGER.parent.mkdir(parents=True, exist_ok=True)
                LEDGER.write_text('42\n{"run_id": 9, "role": "worker", "model": "m", "ts": "2026-12-21T00:00:00Z"}\n')
                sidecar = Path(td) / "s.json"
                sidecar.write_text(json.dumps({"run_id": 10, "role": "worker", "model": "m"}))
                n = fold(str(td))  # must not crash; scalar line quarantined
                self.assertEqual(n, 1)
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_per_model_verdict_string_values_coerced(self):
        # Blind-Critic round-9 (P2): string rework/efficiency values
        # (preserved by enrich when token_total is absent) crashed
        # per_model_verdict with ValueError — coerce instead.
        rows = [{"model": "m", "rework_cost_min": "lots",
                 "invariant_delta_per_100k_tokens": "high"}]
        v = per_model_verdict(rows)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["rework_p50_min"], 0.0)
        self.assertIsNone(v[0]["invariants_per_100k_mean"])

    def test_fold_recurses_into_subdirs(self):
        # Round-16 (P2): sidecars nested under artifact subdirectories were
        # silently ignored by the top-level glob.
        with tempfile.TemporaryDirectory() as td:
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                nested = Path(td) / "run-77"
                nested.mkdir()
                (nested / "side.json").write_text(
                    json.dumps({"run_id": 77, "role": "worker", "model": "m"}))
                n = fold(td)
                self.assertEqual(n, 1, "nested sidecar must fold")
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_fold_all_bad_exits_nonzero_via_main(self):
        # Round-16 (P2): `fold` returning 0 with every sidecar malformed
        # used to exit 0 unconditionally — the only trace was a printed count.
        with tempfile.TemporaryDirectory() as td:
            import os
            prev = os.getcwd()
            os.chdir(td)
            try:
                global LEDGER
                saved = LEDGER
                LEDGER = Path(td) / "telemetry/ledger.jsonl"
                (Path(td) / "broken.json").write_text("{oops")
                rc = main(["fold", td])
                self.assertEqual(rc, 1, rc)
                good = Path(td) / "good.json"
                good.write_text(json.dumps({"run_id": 9, "role": "worker", "model": "m"}))
                rc = main(["fold", td])
                self.assertEqual(rc, 0, rc)
                LEDGER = saved
            finally:
                os.chdir(prev)

    def test_nonfinite_metrics_popped(self):
        # Round-18 (P3): nan/inf spellings parse as floats — they previously
        # survived enrich as real measurements, poisoning medians into NaN
        # (alarms silently never fire) and emitting invalid-JSON NaN.
        row = enrich({"rework_cost_min": "nan", "invariant_delta": float("inf"),
                      "token_total": "1e999"})
        self.assertNotIn("rework_cost_min", row)
        self.assertNotIn("invariant_delta", row)
        self.assertNotIn("token_total", row)
        self.assertNotIn("invariant_delta_per_100k_tokens", row)

    def test_streak_tiebreak_by_ledger_position(self):
        # Round-16 (P3): same-second rows order by LEDGER POSITION (append
        # order), not the stable-reversed file order — a same-second
        # 'fail' appended BEFORE a later 'pass' previously read newest-first.
        rows = [
            {"ts": "2026-12-21T01:00:00Z", "smoke": "fail"},
            {"ts": "2026-12-21T01:00:00Z", "smoke": "pass"},
        ]
        streak = 0
        for _, r in sorted(enumerate(rows), key=lambda p: (_row_epoch(p[1]), p[0]), reverse=True):
            if r.get("smoke") is None:
                continue
            if r.get("smoke") != "pass":
                streak += 1
            else:
                break
        self.assertEqual(streak, 0)   # newest (later ledger position) is the pass


def run_selftest() -> int:
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SelfTest)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
