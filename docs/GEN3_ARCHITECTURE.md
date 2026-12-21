# GEN-3.5 AUTONOMOUS FACTORY ARCHITECTURE — Specification, Failure Modes, Adversarial Critique

**Agent 2 · 2026-12-21 (Gen-3.5 hardening pass, Phase 7).** This document
specifies the Gen-3.5 factory: what changes from Gen-2 (and from Gen-3 as
originally specified), why each change exists (each traceable to a
Phase-1–7 finding), its failure modes, and an adversarial critique of the
design itself. The drop-in files in `drop-in/` implement this spec.

**Gen-3.5 deltas over Gen-3 (all live-verified 2026-12-21):** strict model
allowlist + zero-downgrade rule (kills the 5-model ring); bidirectional
wiring gate (positive required-bindings + future-placeholder patterns, not
just yesterday's symbol names); non-branch atomic leases
(`refs/factory/leases/` — CAS-verified live, never pollutes `git branch -r`,
never fires `on: push`); sub-agent scout tier available to ALL sessions;
split runtime verification (emulator smoke = only what Robolectric cannot
prove; JVM Compose-Semantics pattern for screen wiring); telemetry gains
`rework_cost_min` + `invariant_delta_per_100k_tokens`; monorepo decoupling
spec (`docs/MONOREPO_DECOUPLING_PLAN.md`, contracts/ui-tokens.json).

---

## 1. Design goals (priority order)

1. **Zero integration drift** — "95% unit green / broken shipped app" becomes
   structurally impossible: the *shipped `:app` assembly* is the verified unit.
2. **Scale real merged throughput** — more parallel lanes only count when the
   work is *integration-verified* (closed-loop metric, not raw commits).
3. **Never reduce model potential — the strict allowlist IS the floor**: the
   routing adds redundancy ONLY inside the deepseek/muse-ember pair (the
   zero-downgrade rule); quality is protected by invariant lock tests as the
   regression detector and by `invariant_delta_per_100k_tokens` as the
   measured efficiency score.
4. **Stay permanently inside the Safe Operating Envelope** (GITHUB_POLICY_ENVELOPE §3).
5. **Self-healing telemetry loop** — every run emits a structured ledger row;
   regressions are detected by trend, not by a human reading logs.

## 2. Topology: from 3 static lanes to a role-based queue with ownership contracts

```
                    ┌──────────────────────────── dispatch/jitter/stagger ──┐
                    ▼                                                    │
 ┌──────────── WORK QUEUE (Issues labeled `factory:task`, one per       │
 │              bounded task, each with allowed_paths contract) ────────┘
 │
 ├─► WORKER-N (N ≤ 8 SOE): atomically CLAIMS one task ──► lane branch
 │        claim/<task-id> (git ref creation = atomic lease, TTL via ref
 │        timestamp + pruner) ──► T2/T3 model ring session ──► Gradle +
 │        invariants ──► push lane/task-<id> with --force-with-lease ──►
 │        releases ref lease ──► appends telemetry row
 │
 ├─► INTEGRATION LANE (owns :app + ALL wiring): merge train — rebase lane
 │        branches in path-disjoint batches, one Gradle gate per batch (not
 │        per lane), wiring contract gate, androidTest smoke on API 36.
 │
 └─► QA LANE (read-only, unchanged from Gen-2's exemplary design) + new
          deterministic androidTest smoke suite (see §4).
```

**Why claims instead of static branches (Phase-1 finding #1+#10):** static lanes
leave `:app` an ownership dead zone and serialize throughput when one lane is
quota-starved while others idle. Atomic work-stealing fixes both: any healthy
worker can pick up any task whose lease expired. The atomic primitive is
**git ref creation** — `git push origin HEAD:refs/heads/lease/<task-id>` fails
if the ref exists, which is a race-free mutex with zero API cost (no secondary
rate-limit exposure). Lease TTL = ref log timestamp; a pruner workflow releases
leases older than 2× the worker budget.

**Why an integration lane (Phase-1 findings #1, #3):** `:app` wiring gets a
full-time owner with its own model budget (T1 tier) and a *contract gate* (§3),
so the #33/#34/#37/#44/#45 class becomes pre-merge failures instead of
QA-discovered P1s.

**Why merge-train batching (Phase-1 finding #2):** Gen-2's orchestrator runs up
to 4 serialized full Gradle gates per cycle (p50 13–22 min each from live
telemetry). Gen-3 merges **path-disjoint** lane branches in one batch and runs
ONE gate on the batch (a superset verification — strictly stronger than
per-lane gates because it catches cross-lane interaction regressions too).
Expected: 3–4 full gates/cycle → 1–2.

## 3. The Integration Contract Gate (the structural fix for integration drift)

A mandatory, deterministic (non-model) gate that runs on every integration
cycle BEFORE publication, enforcing the "shipped app is assembled" contract:

1. **Wiring integrity scan (`verify_wiring.py` — bidirectional in Gen-3.5)**
   — fails the publish if the shipped `:app` release path contains forbidden
   fallbacks: `DemoCatalog`, `FeatureCoreScaffold`, `FeatureAiScaffold`,
   `journeyHost = null`, `playbackHost = null`, `overlayStorage = null`,
   `syncedLyricsByTrack = null`, placeholder `return@remember` demo data
   providers, etc. AND (Gen-3.5) any import/declaration/call of an identifier
   matching `*Demo*`/`*Stub*`/`*Fake*`/`*Scaffold*` — catching placeholders
   invented TOMORROW, not just yesterday's names (calibrated live: zero
   false positives on the real tree; the one hit is the real DemoCatalog
   debt). AND (Gen-3.5, positive direction) every `required_bindings` entry
   must be present: `TsfContainer`/`TsfApplication` must reference the real
   production implementations (`AndroidSqliteDriver`, `AppContentDb`,
   `ContentStoreImpl`, `DownloadManager`, `TsfStore`,
   `PlaybackMindbeatProvider`…) — a hollow app with no blacklist hit but no
   real graphs is ALSO a gate failure. (Config in
   `.github/factory/wiring-contract.json`; grows when QA files a wiring bug.)
2. **Ownership coverage check** — every module in `settings.gradle.kts` must
   appear in some lane/queue-task's `allowed_paths` contract; `:app` must map to
   the integration lane. Catches new modules added with no owner (the dead-zone
   failure mode).
3. **Service manifest check** — `AndroidManifest.xml` in `:app` must reference
   every service the wiring contract requires (`PlaybackService`,
   `MediaSessionService` …). Catches #37-class bugs (service never bound) at
   build time.
4. **Invariant crediting split (the honest scoreboard)** —
   `verify_invariants.py` v2 emits TWO numbers: `module_verified` (old
   semantics) and `app_verified` (IDs credited ONLY by tests in `:app`'s
   integration/Robolectric suite or androidTest smoke). The telemetry dashboard
   shows both. `app_verified ≥ threshold` is required for release; module
   invariants alone can no longer claim the app works.

## 4. Runtime verification lane (kills the 0-androidTest blindness — Gen-3.5: SPLIT verification)

1. **Deterministic androidTest smoke suite — strictly scoped to what Robolectric
   cannot prove** (Gen-3.5 re-tightened: `TsfApplication.onCreate` + DI graph
   resolution + `PlaybackService`/`MediaSessionService` binding on the real
   media framework; every case here must be something ONLY a real runtime can
   prove — see `drop-in/native/app/src/androidTest/.../SmokeStartupTest.kt`).
   This is the minimum that would have caught #33/#34/#37/#44/#45.
2. **Screen-level wiring checks run on the JVM instead** (Gen-3.5): the
   Robolectric + Compose UI-Semantics pattern
   (`drop-in/native/app/src/test/.../ScreenWiringSemanticsPatternTest.kt`)
   composes a real screen with real state and asserts the semantic tree —
   seconds per class, 0% emulator flake (the #36-class wall-clock flakes
   cannot occur: no emulator, no KVM, no wall-clock assertions).
3. **Emulator cost engineering (Phase-5 benchmark targets):** AVD snapshot
   caching in `actions/cache` (boot-from-snapshot ≈ 20–40 s vs 60–120 s cold),
   `EMULATOR_API=36` pinning, `-no-window -gpu swiftshader_indirect
   -no-snapshot-save` flags, and `connectedDebugAndroidTest` scoped to the smoke
   package (`-Pandroid.testInstrumentationRunnerArguments.package=...`) so the
   run stays < 3 min.
4. **Perf-test carve-out (#36 fix):** `C49 SearchPerfTest` and friends run in a
   dedicated Gradle test task (`:app:perfTest`) executed serially with
   `org.gradle.workers.max=1`, never inside the parallel unit-test fan-out; CI
   thresholds scaled by runner-class baseline (measured, not guessed).

## 5. Rate-limit & model-potential architecture (Gen-3.5 summary of Phase 4+7)

- **STRICT MODEL ALLOWLIST (the 5-model ring is retired):**
  T1/T2 primary `deepseek-v4.1-flash-free#max`, co-primary
  `muse-ember-1.1-free` (the ONLY failover — pools measured independent:
  after a deepseek session dies free-limited, muse probes clean on the same
  IP, and vice versa); sub-agent tier `muse-ember-1.1-free` preferred /
  `hy4-flash-free` secondary (read-only scout available to ALL sessions).
  **Zero-downgrade rule:** both T1/T2 models free-limited ⇒ checkpoint,
  honor `retryAfterMs`, exit honestly — never continue on a weaker model
  (enforced by `assert_model_allowlisted` in every factory workflow).
- **Session-scale free-tier reality (E4c live, 2026-12-21):** trivial probes
  clean; real agentic sessions limited to ≈1–2 concurrent at busy hours
  (14 concurrent sessions: 3 completed, 11 instant free-limit). Factory
  posture: serialize real sessions (1–2 per repo), probe-before-session,
  next-run-on-co-primary, merge-train batching so one session's output
  carries a whole path-disjoint batch through the gate. Full evidence:
  RATES_AND_MODEL_ROUTING §3.
- **Launch jitter** 0–300 s on every chain dispatch; cron minutes kept off
  `:00` and off each other.
- **Budget ledger + soft-stop**: token burn > 90% of window with no green slice
  ⇒ end session honestly, checkpoint, hand off (never blind-retry).
- **Context discipline** (surgical repo map, symbol index, diff-only handoffs,
  stable prompt preamble for cacheability) — 2–3× more engineering per call.
- Tiering T1/T2 by *task class*, not by convenience (RATES_AND_MODEL_ROUTING §2).
- **Model qualification is now measured, not vibed:** `invariant_delta_per_100k_tokens`
  per model lands in the ledger (E7 benchmark: deepseek 4.94, muse-ember 5.51,
  both fixing a real injected regression correctly in ≤53 s / ~20k tokens).

## 6. Self-improving telemetry loop

Every workflow run appends one JSON row to `telemetry/ledger.jsonl` on a
dedicated `telemetry` branch (single-writer = the orchestrator's post-step;
workers upload JSON artifacts the orchestrator folds in):

```json
{"run_id": 50725676857, "ts": "2026-12-21T04:06Z", "role": "worker",
 "lane": "audio", "model": "deepseek-v4.1-flash-free#max", "tier": "T2",
 "turns": 214, "tokens_in": 180422, "tokens_out": 51230,
 "token_total": 231652, "rate_limited": 0, "retry_after_ms": 0,
 "model_rotations": 0,
 "gradle_s": 512, "gradle_from_cache_pct": 61, "queue_wait_s": 8,
 "merge_retries": 0, "conflicts": 0, "invariant_delta": +3,
 "invariant_delta_per_100k_tokens": 1.29, "rework_cost_min": 0,
 "module_verified": 209, "app_verified": 118, "qa_bugs_caught": 1,
 "wiring_gate": "pass", "smoke": "pass", "result": "green"}
```

A nightly `telemetry-review` workflow computes 7-day trends and opens a
`factory:regression` issue when any of: queue_wait p50 > 60 s (approaching cap),
429 rate > 25% of sessions, merge-conflict rate > 10%, app_verified delta < 0,
smoke flakes ≥ 2 consecutive, rework_cost p50 > 30 min, or any allowlisted
model's `invariant_delta_per_100k_tokens` dropping below 0.5 with ≥3 runs
(model-health auto-demotion — the qualification signal, not a human's
opinion, triggers the demotion). **This is the self-tuning loop** — the
factory detects its own regressions and files them as work items for the
queue.

## 7. Failure-mode analysis (adversarial self-critique of Gen-3)

| # | Attack / failure mode | Consequence | Mitigation built in |
|---|---|---|---|
| A1 | Two workers claim the same task | duplicate work, divergent branches | git-ref lease is atomic (push fails for loser); lease TTL 2× budget + pruner |
| A2 | Worker dies holding lease | task starves | lease expiry + re-queue; handoff continuity file carries partial state |
| A3 | Queue starvation of :app integration lane | drift returns | integration lane has its own dedicated cron + budget, independent of worker health |
| A4 | Wiring-contract symbol list grows stale (new placeholder names) | gate miss | Gen-3.5: the `*Demo*/*Stub*/*Fake*/*Scaffold*` identifier patterns catch FUTURE inventions, and the positive `required_bindings` list catches hollow apps with zero blacklist hits; QA new-bug → contract update remains the growth path |
| A5 | androidTest smoke flakes block every publish | throughput collapse | smoke suite kept tiny + deterministic; 1-strike re-run policy; flaky test itself becomes a queue task (flakes are bugs, not retry-noise) |
| A6 | Telemetry ledger write races | lost rows | single-writer (orchestrator folds worker artifacts); ledger is append-only jsonl + nightly compaction commit |
| A7 | Merge-train batch grows too large | one red branch blocks the batch | batch splits on failure (bisect fallback to per-lane gates — the Gen-2 path is the fallback, not the default) |
| A8 | Both allowlisted models free-limited simultaneously (measured live: real sessions ≈1–2 concurrent viable at busy hours) | zero sessions | zero-downgrade rule: checkpoint + honor retryAfterMs + honest exit; cron heartbeat retries next window on the co-primary; probes (always cheap) gate the next attempt |
| A9 | Invalid workflow YAML on default branch silently kills triggers (LIVE-observed in this engagement, twice) | factory silent-death | workflow-lint gate (`yamllint` + `actionlint`) on every PR/push touching `.github/workflows/**`; nightly heartbeat workflow asserts all expected workflows are dispatchable and files an issue if not |
| A10 | `wip/*` + issue bloat | repo hygiene rot, breaker noise | pruner workflow deletes merged/stale wip branches and auto-closes their issues |
| A11 | APK asset-name drift (app-debug.apk vs tsf-music-kotlin-debug.apk) | release confusion | single publisher (orchestrator) with a canonical rename step; `android-kotlin.yml` upload disabled in favor of one path |
| A12 | The scoring paradox reappears one level up (workers optimize `app_verified` score, not the product) | gaming | `app_verified` requires androidTest smoke green in the same cycle; QA red-team lane samples diffs adversarially (both roles exist precisely to check each other) |
| A13 | Lease refs themselves pollute branch space or trigger CI | branch-list noise, phantom runs | Gen-3.5: leases live under `refs/factory/leases/` (non-branch namespace) — verified live: `git branch -r` clean, zero `on: push` fires, CAS atomic (concurrent race: exactly 1 winner), clean release |
| A14 | Kotlin lock-tests silently cache stale green when the RN tree changes (the `../../../src/**` reads are invisible to Gradle input tracking) | parity lock lies | Gen-3.5: `docs/MONOREPO_DECOUPLING_PLAN.md` extraction into `contracts/ui-tokens.json`; drift detection becomes an isolated workflow, cache keys become complete |
| A15 | Sub-agent fan-out multiplies session-shaped traffic into the free-limit gate (measured: sustained sessions are the scarce resource) | premature 429s | scouts are read-only, single-spawn-per-batch, and suspended automatically when the primary's pool is degraded (worker prompt: continue solo, note the event) |

**Adversarial critique of this critique (the honest part):** the three weakest
points of Gen-3.5 are (1) the free tier's session-scale viability is
hour-of-day volatile (E4c measured 60/60-clean at 04:20 and all-429 at 07:29
— the serialized-session posture is the measured-safe default, but a nightly
re-run of the E4c harness is needed to size off-peak concurrency); (2) the
merge-train's path-disjointness assumption breaks whenever two tasks legitimately
touch a shared contract — the `lane:contract-request` issue protocol from Gen-2
must be kept and enforced; (3) the telemetry loop's regression thresholds are
initially hand-tuned — the 7-day trend alarms are the correction mechanism, not
the initial values; and (4) the sub-agent tier's throughput value is asserted
by design but not yet measured (E7's task never triggered delegation; E4c
fan-out jobs died at the free-limit gate). These are documented trade-offs,
not hidden assumptions.

## 8. Why every change is traceable (audit spine)

| Gen-3.5 element | Evidence |
|---|---|
| Strict allowlist + zero-downgrade + co-primary failover | E4c pool probes (muse clean after deepseek death, same IP, and vice versa); E7 qualification (both primaries fix a real regression, per-100k efficiency measured) |
| Session serialization posture | E4c wave-2: 14 concurrent sessions → 3 completed, 11 instant free-limit (04:20-clean → 07:29-dead trajectory) |
| Bidirectional wiring gate (patterns + required bindings) | live calibration on the real tree: 18 real-debt hits, 0 false positives, 0 binding problems, ownership gaps 0 |
| Non-branch leases (`refs/factory/leases/`) | live CAS race test: exactly 1/2 winners, branch list clean, zero on:push fires, clean release |
| Split runtime verification | Robolectric+Compose deps verified present in the real tree; pattern calibrated against real screen signatures |
| Monorepo decoupling spec | E3 live finding (lock-tests read `../../../src/**` + `assets/fonts`); Gradle input-tracking hazard documented |
| rework_cost_min + invariant_delta_per_100k_tokens | E7 live numbers (4.94 / 5.51); telemetry selftest 6/6 |
| Integration lane + wiring gate | Phase-1 findings #1/#3 (dead-zone `:app`, module-scoped crediting), issues #33/#34/#37/#44/#45 |
| androidTest smoke | Phase-1 finding #4 (0 androidTest, emulator gated off) |
| Merge batching | Phase-1 finding #2 (4 serialized Gradle gates/cycle, p50 13–22m live) |
| Launch jitter + probe-first | Phase-4 live census (Azure prefix pooling; probes measured always-clean including right after session deaths) |
| Atomic claim leases | Phase-1 finding #10 (chain starvation/storms) |
| Telemetry ledger | Phase-2/3 (queue p50 8s→cap 125s measured; regressions must be trend-detected) |
| Workflow-lint + heartbeat | LIVE failure in this engagement: invalid YAML silently disabled dispatch (422 "no workflow_dispatch trigger") |
| wip pruner + APK rename | Phase-1 findings #6/#7 |
