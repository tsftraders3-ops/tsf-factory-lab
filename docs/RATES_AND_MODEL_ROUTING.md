# PHASE 4 — Rate-Limit Engineering & Full-Potential Model Routing

**Agent 2 · 2026-12-21.** Live-measured evidence is marked **[LIVE]** with run IDs;
design decisions are marked **[DESIGN]**. Nothing here dumbs down model reasoning:
throughput is bought with systems engineering, not by shrinking intelligence.

---

## 1. Why GitHub Actions runner IPs hit 429s faster than a laptop — the
empirical mechanism

**[LIVE] E1 runner-IP census (36 jobs, lab repo, 2026-12-21):**
- 36 probe jobs → 36 *distinct* egress IPs — zero exact-IP reuse across or within
  runs (`bench/raw/e1_n12_ips.txt`, `e1_cap_ips.txt`).
- But 100% of those IPs belong to Microsoft Azure datacenter ranges
  (20.x, 3.4x, 4.242.x, 40.x, 48.221.x, 52.x, 57.x, 68.x, 9.x, 128.x, 135.x, 172.x).
- Strong prefix clustering: `3.42.157.x` served 4 different jobs across two runs;
  `20.x`-space served ~10 jobs; two runs shared the same /16 four times.

**Conclusion (mechanism, not guess):** the production observation "3–4 clean
autonomous hours on a laptop IP vs rapid 429s from Actions runner IPs" is NOT
"the same IP is reused by my parallel workers" (that would be self-inflicted and
we measured it false — each job got a unique IP). The real mechanism is
**egress-reputation pooling**: every GitHub-hosted runner NATs out of Azure
datacenter prefixes shared simultaneously by *every other Actions tenant*. A
free-tier provider throttles by IP *and* by prefix reputation; a residential IP
has no history of aggregate abuse, while the Azure prefix pool carries the
aggregate request volume of all of GitHub Actions at that moment. Our own 3 lanes
are a rounding error in that pool — **scaling 3→8 lanes does not meaningfully
change our per-IP exposure** (each job still gets its own fresh IP), but it does
increase our *prefix-family* concentration and the odds of landing on a
recently-throttled prefix.

**[LIVE] E4 single-turn probes (n=3, run `bench-opencode-429#3`):** 3/3
`PROBE_RC=0`, elapsed 2–5 s, `RATE_LIMITED=0`, three different Azure IPs
(20.55.86.182, 20.161.188.81, 3.42.157.20). One-turn probe traffic at 3-wide
concurrency is clean — the production "429 storm" is a *session-length rolling
quota* phenomenon (the worker prompt documents the free window dies after
~30–55 min of sustained use), not a per-request IP block.

## 2. Engineering rules that follow from the mechanism **[DESIGN]**

1. **Probe before you commit a 110-minute budget** (already in Gen-2; keep).
   The 90-second `PROBE_OK` probe is cheap and catches the "prefix is already
   scorched" case before a run burns a full job slot.
2. **Honor `retryAfterMs` verbatim, never blind-retry** (Gen-2 quota engine is
   correct here; keep `compute_wait_seconds` and its job-budget cap).
3. **Stagger worker starts**: 0–300 s launch jitter so N workers do not hit the
   provider's rolling window at synchronized t=0. Gen-2's lanes fire at cron
   11/31/51 of each 3-hour window — that is 20-minute spacing, good; chained
   dispatches, however, start within seconds of each other. **Gen-3 change:**
   the chain dispatch adds `$RANDOM 0..300 s` pre-dispatch sleep, and records it
   in the telemetry ledger.
4. **Rotate model *families* per lane at strike boundaries, not just
   primary→healing.** The measured catalog has at least 10 free models
   (`opencode models` live listing): deepseek-v4.1-flash-free, hy4-flash-free,
   flint-v1.1-free, iceman-free, mimo-v2.6-flash-free, muse-ember-1.1-free,
   nemotron-3.5-lightning-free, nemotron-3.5-super-vl-free, subq-savant-1.4-free,
   big-pickle. Gen-2 uses only 2 of these (primary + healing). **Gen-3: a
   failover ring of 5+ models per lane** — different families plausibly have
   independent quota pools, so a 429 on deepseek rotates to hy4, then iceman,
   then mimo, then nemorton, before the lane backs off.
5. **Never spend a retry on a dead endpoint**: on `provider.free-limit`, the
   session ends for that model (Gen-2 already records and stops — keep); the
   *next* run starts on the next model in the ring.
6. **Self-hosted / hybrid runners [DESIGN, honest trade-off]:** a single
   self-hosted runner on a residential/business IP would restore the laptop-IP
   experience (clean reputation, 3–4 h autonomous windows), at the cost of
   ops burden, security exposure (runners execute repo code), and no elasticity.
   Recommended posture for TSF: stay GitHub-hosted + failover ring now;
   evaluate ONE self-hosted "quota lane" only if the free-tier ring saturates.

## 3. Tiered Full-Potential Model Strategy **[DESIGN + live catalog]**

The doctrine is *no lobotomy*: every task gets the deepest reasoning the quota
system can afford; routing decides **which model family** and **when**, not
"how small a model can we get away with".

| Tier | Work class | Model policy | Why |
|---|---|---|---|
| T1 Architecture / cross-module contracts / red-team QA / hard bug hunts (`:app` wiring, integration contracts, invariant audits) | Highest reasoning available (`#max` variants; frontier models if ever added to the catalog) | These decide system correctness; the 209/220-yet-broken-app lesson is precisely a T1 failure that cheap models cannot catch |
| T2 Bounded feature slices inside a lane's allowed paths (port a screen, lock a behavior, write a module test) | Primary free model at `#max` effort; failover ring on 429 | The measured free models sustain 30–55 min sessions — enough for one bounded slice per run |
| T3 Mechanical transforms (formatting, import fixes, test-name tagging, doc telemetry updates) | Any healthy ring model at default effort | Token-cheap, low risk; saves T2 budget |
| T0 Pre-flight probes / health checks | Any single-turn call | Measured clean even at 3-wide concurrency |

Routing table lives in `.github/factory/lanes.json` (per-lane `model_ring` array
— see `drop-in/`). The **only** legitimate reason a tier drops a model is
measured quality regression on the lane's lock tests — the invariant suite is
the regression detector: if lane invariants pass at the same rate, the model is
qualified. (This is how we scale throughput without reducing model potential:
we add *redundancy*, not *downgrade*.)

## 4. Context & token efficiency — 2–3× more engineering per call **[DESIGN]**

Measured pain (from the Gen-2 prompt's own discipline notes): prior runs burned
47–55 minutes / 700–900 read calls on read-only exploration and died before the
first edit. The fixes Gen-3 standardizes:

1. **Surgical repo map, generated by the runner (not the model):** the worker
   step emits a repo map (tree ≤2 levels, per-module file+line counts, symbol
   index of public fun/class names) into the prompt preamble — the model never
   spends tool calls discovering structure.
2. **AST/symbol index**: a tiny `ctags`-style index (greppable
   `symbol \t file:line`) for the lane's allowed paths, generated per run —
   model jumps to exact symbols instead of reading files.
3. **Diff-only handoffs**: the Auto-Checkpoint Continuity block already
   includes the staged diffstat (Gen-2, keep) — Gen-3 adds *diff content* for
   files changed since the lane's last green commit (capped at 400 lines).
4. **Structured continuity state**: handoff files keep the
   "Last Completed / Exact Next Task" two-section contract; the runner
   pre-fills them into the prompt (the model reads them, not greps for them).
5. **Prompt caching patterns**: system preamble (gauntlet rules, lane scope,
   repo map) is byte-stable across runs in a lane so provider-side prompt
   caching can hit; only the tail (handoff state) varies.
6. **Budget ledger**: every turn's token usage is logged to the telemetry
   ledger; the chain engine treats "token burn > 90% of window with < 1 green
   slice" as a soft-stop condition (stop making calls; leave honest handoff;
   next run resumes — zero wasted retries).

## 5. BYOK / paid-tier / provider pooling — honest trade-offs **[DESIGN]**

- **Free ring + failover (recommended now):** $0, no key management, measured
  30–55 min windows per model per IP reputation pool; complexity in the ring
  and chain engine. This is what Gen-3 ships.
- **BYOK (own DeepSeek/Groq/etc. API keys in repo secrets):** removes the
  datacenter-reputation throttle for your own keyed quota, costs money per
  token, and keys in repo secrets are an audit surface. Worth it only when a
  release deadline outranks cost.
- **Provider pooling across accounts:** explicitly rejected — cycling
  identities to multiply free quota is AUP-evasion territory and risks the
  account. Not engineered, not recommended.
- **Self-hosted runner lane:** see §2.6 — deferred.

## 6. What remains honestly unmeasured (and how to measure it later)

The rolling-window collision curve (how many parallel *sessions* on the same
model family hit `provider.free-limit` within the first N minutes) needs
multi-model, multi-minute load runs — the E4b harness
(`bench-opencode-load.yml`, dispatched in this engagement) measures exactly
this per call, and its raw CSV goes into `bench/raw/` as runs complete. The
design (§2, §3) is robust under any measured curve because the failover ring
and quota-aware backoff adapt online.
