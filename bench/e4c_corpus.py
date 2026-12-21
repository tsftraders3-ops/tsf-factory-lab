#!/usr/bin/env python3
"""e4c_corpus.py — deterministic synthetic workload corpus for E4c session-scale probes.

Simulates the file surface of a real coding session WITHOUT touching any real repo:
N module-spec markdown files (~2.5 KB each) under bench/workload/specs/, plus an
empty worklog. Content is generated deterministically from (idx, seed) so every
job in a variant processes byte-identical payloads — reproducible load.

Usage: e4c_corpus.py <count> <seed> [--out DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import random
import string
from pathlib import Path

TOPICS = [
    "playback queue persistence", "crossfade DSP chain", "session-vibe ranking",
    "bounded LRU map eviction", "sqlite ledger migration", "artist boundary matching",
    "yt cipher cache TTL", "prefetch learning window", "replaygain normalization",
    "hindi lexicon loading", "sleep timer drift", "karaoke lyric gating",
    "image prewarm budget", "volume bus ramping", "cancellation propagation",
    "adaptive layout thresholds", "share card spec", "mindbeat bandit store",
    "decade radio weights", "focus picks scoring", "queue optimizer merge",
    "rescue promotion rules", "safe search gating", "engagement decay curve",
]
CONSTRAINT_POOL = [
    "p95 latency must stay under {ms} ms at {n} candidates",
    "memory footprint capped at {mb} MB for the {name} cache",
    "no synchronous I/O on the main thread after {phase}",
    "every public API is pure or injectable (no ambient singletons)",
    "deterministic ordering: score desc, then id asc, always",
    "cancellation must propagate within one frame ({ms} ms bound)",
    "serialization format stable across versions {v1}..{v2}",
    "failure mode is best-effort: never crash the host surface",
    "bounded retries: at most {n} attempts, {ms} ms apart",
    "observability: one structured row per decision, no free-form logging",
]


def synth_spec(rng: random.Random, idx: int) -> str:
    topic = TOPICS[idx % len(TOPICS)]
    variants = topic.split()
    code_name = "".join(w.capitalize() for w in variants)
    lines = [
        f"# Module spec M{idx:03d} — {topic}",
        "",
        f"**Module code:** `{code_name}` · **Layer:** core · **Owner lane:** "
        f"lane/{TOPICS[idx % 8].split()[0]}",
        "",
        "## Purpose",
        "",
        f"The `{code_name}` module owns {topic} for the TSF-MUSIC native app. "
        "It is a pure-Kotlin core unit: no Android framework imports, no I/O, "
        "no reflection. All effects are injected through its port interfaces.",
        "",
        "## Constraints (load-bearing)",
        "",
    ]
    for c in range(6):
        tmpl = CONSTRAINT_POOL[(idx * 7 + c) % len(CONSTRAINT_POOL)]
        lines.append(
            f"{c + 1}. " + tmpl.format(
                ms=rng.choice([4, 10, 16, 40, 120]), n=rng.choice([60, 128, 512]),
                mb=rng.choice([8, 16, 32]), phase=rng.choice(["bind", "resume", "first frame"]),
                v1=rng.choice(["v1", "v2"]), v2=rng.choice(["v3", "v4"]),
                name=code_name,
            )
        )
    lines += [
        "",
        "## Data contract",
        "",
        f"```kotlin",
        f"data class {code_name}Input(",
        f"    val id: String,",
        f"    val weight: Double, // 0.0..1.0, defaults 0.5",
        f"    val tags: List<String> = emptyList(),",
        f")",
        f"```",
        "",
        "The unit must return `Result<Row>`; a rejected input maps to "
        "`Result.failure(RejectedInput)` and never to null.",
        "",
        "## Invariants",
        "",
        f"- I{idx:03d}-1: total ordering is deterministic for identical inputs.",
        f"- I{idx:03d}-2: bounded work — never exceeds O(n log n) on the hot path.",
        f"- I{idx:03d}-3: all public functions carry KDoc with the invariant IDs.",
        "",
        "## Verification",
        "",
        "One JUnit-5 lock test per invariant ID, named exactly `i{idx:03d}_1` etc. "
        "No mocks in shipped paths; fakes only inside the test source set.",
        "",
    ]
    body = "\n".join(lines)
    # pad to ~2.5 KB with a stable appendix so file sizes are comparable
    pad_target = 2560
    k = 0
    while len(body) < pad_target:
        body += f"\nnote {idx}-{k}: " + "".join(
            rng.choice(string.ascii_letters) for _ in range(48)
        ) + " stability appendix"
        k += 1
    return body[: pad_target + 240]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("count", type=int)
    ap.add_argument("seed", type=int)
    ap.add_argument("--out", default="bench/workload")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    out = Path(args.out)
    specs = out / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    for i in range(args.count):
        text = synth_spec(rng, i)
        digest = hashlib.sha1(text.encode()).hexdigest()[:8]
        (specs / f"M{i:03d}.md").write_text(text, encoding="utf-8")
    worklog = out / "worklog"
    worklog.mkdir(parents=True, exist_ok=True)
    (worklog / "PROGRESS.md").write_text("# E4c worklog\n\n", encoding="utf-8")
    print(f"corpus: {args.count} specs, seed={args.seed}, out={out}")
    print(f"determinism marker: {digest}")


if __name__ == "__main__":
    main()
