# PHASE 4/7 — Rate-Limit Engineering & Strict-Model Routing (Gen-3.5)

**Agent 2 · 2026-12-21.** Live-measured evidence is marked **[LIVE]** with run IDs;
design decisions are marked **[DESIGN]**. Nothing here dumbs down model reasoning:
throughput is bought with systems engineering, not by shrinking intelligence.

---

## 1. Why GitHub Actions runner IPs hit 429s faster than a laptop — the empirical mechanism

**[LIVE] E1 runner-IP census (36 jobs, lab repo, 2026-12-21):**
- 36 probe jobs → 36 *distinct* egress IPs — zero exact-IP reuse across or within
  runs (`bench/raw/e1_n12_ips.txt`, `e1_cap_ips.txt`).
- But 100% of those IPs belong to Microsoft Azure datacenter ranges.
- Strong prefix clustering: `3.42.157.x` served 4 different jobs across two runs.

**Conclusion (mechanism, not guess):** the production observation "3–4 clean
autonomous hours on a laptop IP vs rapid 429s from Actions runner IPs" is
**egress-reputation pooling**: every GitHub-hosted runner NATs out of Azure
datacenter prefixes shared simultaneously by every other Actions tenant. A
free-tier provider throttles by IP *and* by prefix reputation; a residential
IP has no aggregate-abuse history, while the Azure prefix pool carries the
aggregate volume of all of GitHub Actions at that moment.

## 2. STRICT MODEL ALLOWLIST (Gen-3.5 — the 5-model ring is RETIRED) **[LIVE + DESIGN]**

**[LIVE] The live catalog** (`opencode models`, 2026-12-21) has 10 free models:
deepseek-v4.1-flash-free, hy4-flash-free, flint-v1.1-free, iceman-free,
mimo-v2.6-flash-free, muse-ember-1.1-free, nemotron-3.5-lightning-free,
nemotron-3.5-super-vl-free, subq-savant-1.4-free, big-pickle. Gen-3 proposed a
5-family failover ring across them. **Gen-3.5 kills the ring**: weak models
corrupt the codebase and create rework debt — building on broken code is
unacceptable, and a lane that "stays busy" on a weak model is worse than a lane
that waits honestly.

**The strict allowlist (enforced by `factory_common_v3_additions.sh:
assert_model_allowlisted`, wired into every factory workflow):**

| Tier | Models | Role |
|---|---|---|
| T1/T2 primary | `opencode/deepseek-v4.1-flash-free#max` | Orchestrator, Integration Lane, Feature Workers, QA |
| T1/T2 co-primary | `opencode/muse-ember-1.1-free` | The ONLY failover; also runs any of the above roles |
| Sub-agent tier | `opencode/muse-ember-1.1-free` (preferred), `opencode/hy4-flash-free` (secondary) | Read-only scout delegation — available to ALL sessions (workers and orchestrator alike), never to primary work |
| FORBIDDEN | everything else (flint, iceman, mimo, nemotron, subq, big-pickle, ...) | No use anywhere, at any tier, for any reason |

**ZERO-DOWNGRADE RULE:** never fall back to any other free model. If both
`deepseek-v4.1-flash-free#max` and `muse-ember-1.1-free` hit
`provider.free-limit`, the lane checkpoints cleanly, honors `retryAfterMs`,
and exits honestly. A weaker model corrupting code is rework debt that costs
more than the wait.

**[LIVE] Why the co-primary failover is REAL redundancy (E4c pool probes,
2026-12-21, `e4c-wave2` runs 50751551377):** after a deepseek session died
free-limited, immediate single-turn probes of `muse-ember-1.1-free` on the
SAME runner IP were CLEAN (2/2, rc=0, ok_text=1); the mirror experiment
(muse dies → deepseek probed) was also CLEAN (2/2). **The two families have
independently-measured quota pools** — the allowlist failover is not a
paper redundancy. (The same-IP control probe of the dead model was also
clean ~100 s later: the lockout applies to sustained sessions, not to
single-turn probes — see §3.)

**[LIVE] The allowlist models pass a real qualification benchmark (E7,
`tsf-music-bench-slice` run 50751554259, deterministic injected regression
in `Rank.kt`, 62-test module):**

| Config | Wall-clock | Gate | invariant_delta | tokens | invariants/100k | tool calls |
|---|---|---|---|---|---|---|
| deepseek#max solo | 53 s | **green** | +1 | 20,233 | **4.94** | 5 (read,read,shell,edit,shell) |
| muse-ember solo | 52 s | **green** | +1 | 18,139 | **5.51** | 9 |
| deepseek#max + muse scout | 37 s | **green** | +1 | 20,290 | 4.93 | 5 (scout not exercised — see below) |
| deepseek#max + hy4 scout | 2 s | red | 0 | 0 | n/a | 0 (instant free-limit) |

All three completing configs produced the exact correct fix (restored the
documented `1.2 * eng` coefficient at Rank.kt line 259; zero test files
touched; net-zero diff). Sub-agent pairing evidence on this task size is
WEAK (the scout was never spawned — the task was small enough to solve
directly); fan-out throughput at session scale remains blocked by the free
tier itself (§3). Honest verdict: **sub-agents are an available tool, not a
proven accelerator on small tasks; their value case is bulk-read/context-
budget savings on large-surface tasks, to be re-measured when quota allows.**

## 3. Session-scale 429 reality on the anonymous free tier **[LIVE — the E4c headline]**

**[LIVE] E4c (2026-12-21, lab repo runs 50749042407 / 50749983207 / 50751551377):**

1. **Trivial single-turn probes are essentially always clean**: E4b 60/60
   (04:20 UTC); mechanics pilots 6/6 (07:11); pool probes 2+2 (07:30, even
   immediately after a session death on the same IP).
2. **Real agentic sessions are another regime entirely.** At 07:29–07:31
   UTC, 14 concurrent fresh sessions (10 E4c sustained + 4 E7) were launched
   from fresh runner IPs: **3 completed (all 3 E7 qualify greens), 11 died
   with `provider.free-limit` at 0–1 s into the session** (1–2 internal
   turns, ≤5k tokens). The same harness at 04:20 (E4b-style) was clean —
   the pool's viability degraded over the morning (04:20 clean → 07:11 mixed
   → 07:18 mixed → 07:29 all-429).
3. The 429 hits the **session** pattern, not the flag: multi-invocation
   `-s` continuation calls 429'd 13/13 across waves 1–2, while the pool
   probes' single-turn calls on the same IPs stayed clean. The free tier
   gates sustained multi-turn tool-calling traffic; `retryAfterMs`
   ~60–72 min on those events.
4. **Pool independence confirmed** (§2): muse clean after deepseek death and
   vice versa on the same IP.

**What this means for the factory [DESIGN]:**
- The free tier's viable real-session concurrency at busy hours is
  **≈1–2 concurrent sessions, not 4–8 lanes**. Gen-3.5 concurrency posture:
  1–2 concurrent OpenCode sessions per repo at a time (SOE unchanged), with
  probes before each session, honest checkpoint-exit on free-limit, and
  next-cycle resumption (the auto-checkpoint continuity already rescues
  committed work).
- The failover between deepseek and muse-ember is a **session-level** move:
  on a free-limited session, the NEXT run starts on the co-primary —
  measured to work (independent pools).
- Heavy sub-agent fan-out is infeasible on the anonymous free tier at busy
  hours (each sub-agent adds session-shaped traffic); scouts are for
  context-budget savings, dispatched sparingly.
- **Laptop/self-hosted lane [unchanged Gen-3 advice, now stronger]:** a
  residential-IP runner remains the only environment measured to sustain
  3–4 h autonomous sessions; if the factory needs session-scale throughput
  beyond ~2 concurrent workers, evaluate ONE self-hosted quota lane before
  anything else. BYOK is the second honest option (paid, keyed quota, no
  datacenter-reputation throttle). Provider pooling across accounts remains
  rejected (AUP evasion).

## 4. Engineering rules that follow from the mechanism **[DESIGN — unchanged where proven]**

1. **Probe before you commit a session budget** (kept; single-turn probes
   are the cheapest always-clean signal — proven again at 07:30).
2. **Honor `retryAfterMs` verbatim, never blind-retry** (kept).
3. **Stagger worker starts** 0–300 s (kept; jitter recorded in telemetry).
4. **Model failover = deepseek ↔ muse-ember ONLY** (replaces the 5-model
   ring; zero-downgrade rule; enforced by `assert_model_allowlisted`).
5. **Never spend a retry on a dead endpoint** (kept): on
   `provider.free-limit` the session ends for that model; the next run
   starts on the co-primary (measured to work).
6. **Serialize real sessions; parallelize deterministic work** (Gen-3.5):
   Gradle gates, wiring scans, telemetry, hygiene, and the corpus/bench
   pipelines scale with jobs — the model sessions do not (on the free tier,
   at busy hours). The merge-train batching design gains NEW weight: one
   model session produces a batch's worth of verified merge value.

## 5. Context & token efficiency — 2–3× more engineering per call **[DESIGN, unchanged]**

Surgical repo map, AST/symbol index, diff-only handoffs, structured
continuity state, byte-stable prompt caching, budget ledger: all Gen-3
design points stand. E7 adds the closing loop: `invariant_delta_per_100k_tokens`
is now a ledger field (telemetry_collect.py), so model choice becomes a
measured, per-model efficiency number rather than vibes.

## 6. BYOK / paid-tier / provider pooling — honest trade-offs **[DESIGN, sharpened by E4c]**

- **Free allowlist + co-primary failover (ships now):** $0, no key
  management; measured reality: trivial probes clean, real sessions limited
  to ≈1–2 concurrent at busy hours, with ~70 min retryAfter windows.
  Throughput is bounded but the quality bar (strict allowlist, zero
  downgrade) is never traded away.
- **BYOK:** removes the datacenter-reputation throttle for keyed quota;
  costs per token; secrets surface. Worth it when release deadlines outrank
  cost — the migration is one config change because the allowlist gate is
  policy, not plumbing.
- **Provider pooling across accounts:** explicitly rejected (AUP evasion).
- **Self-hosted quota lane:** elevated to the primary scaling lever if
  session-scale throughput matters (§3).

## 7. What remains honestly unmeasured

1. Session-scale throughput at off-peak hours (the 04:20-clean → 07:29-dead
   trajectory suggests hour-of-day matters; a nightly E4c re-run would
   measure it — harness ready).
2. Sub-agent fan-out acceleration on large-surface tasks (E7's task was too
   small to trigger delegation; E4c fanout jobs died at the free-limit gate).
3. Long-session minutes-to-429 on a clean window (no clean window survived
   long enough today to run a 45-min session to its natural death; the E4c
   harness measures it automatically whenever a window opens).
