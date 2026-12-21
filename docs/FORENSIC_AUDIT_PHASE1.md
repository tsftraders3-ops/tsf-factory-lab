# PHASE 1 — Forensic Architectural Audit of the Gen-2 Factory

**Author:** Agent 2 — Autonomous R&D & Scaling Lab (`tsftraders3-ops`)
**Date:** 2026-12-21 (IST) · **Method:** read-only clone + line-by-line inspection of
`mua47105-hue/TSF-MUSIC@native-kotlin-compose (d66cdb5)` and
`ranigain2-web/experiment-workthrough-kotlinm--tsf-music@main (2feed04)`, plus read-only
Actions telemetry via the REST API. No writes were made to either repository.

---

## 1. Verified System Map (Repo A, `native-kotlin-compose`)

### 1.1 Workflows (7 files)

| Workflow | Role | Trigger | timeout | Concurrency group |
|---|---|---|---|---|
| `opencode-worker.yml` | 3 parallel lane jobs (audio / ui-core / ui-ai) | dispatch + cron `11/31/51 */3` | 165m | one per lane, `cancel-in-progress: false` |
| `opencode-orchestrator.yml` | sole integration writer | dispatch + cron `05 */2` | 165m | `opencode-orchestrator` |
| `opencode-tester.yml` | read-only QA + emulator | dispatch + cron `45 */4`, chained by orchestrator | 75m | `opencode-tester` |
| `opencode-builder.yml` | Gen-1.5 legacy single-lane builder | dispatch | 165m | (retired cron per commit b2537e3) |
| `android-kotlin.yml` | push CI on `native/**` | push + `v6*` tags | 45m | `android-kotlin-${ref}`, `cancel-in-progress: true` |
| `native-android.yml`, `android-e2e.yml` | legacy RN/Exo | — | — | legacy |

### 1.2 Scripts & prompts (verified by direct read)

- `run_worker.sh` (448 lines): lane bootstrap → 2-strike P0 breaker check → lane
  rebase onto integration (conflict ⇒ WIP branch + P0 issue) → model resolve
  (Strike-1 rotation to healing model, catalog fallback) → **pre-flight 90s probe**
  → `run_opencode_live` (budget 110m) → boundary strip → Gradle gate →
  `verify_invariants.py` → checkpoint commit → re-rebase → full re-verify →
  `push --force-with-lease` → red path: WIP branch + P0 issue →
  **quota-aware self-chain** (escalating 180/900/1500/2100s cooldowns, retryAfterMs
  honored, capped by `JOB_BUDGET_MINUTES=150`) via `CHAIN_DISPATCH_TOKEN`.
- `run_orchestrator.sh` (423 lines): merges each lane with **per-lane full Gradle +
  invariant gate** → agent session conditionally → strip workflow edits → final
  gates → dashboard update → publish (rejected push ⇒ rebase + re-verify, 2
  attempts) → APK release `nightly-kotlin-debug` → chain tester → self-chain.
- `run_tester.sh` (147 lines): full gates + factory unit tests → probe → read-only
  model audit in `chmod -R a-w` detached worktree with
  `remote.origin.pushurl=/dev/null` → dirty-check tripwire.
- `verify_invariants.py` (278 lines): anti-cheat scan (NO_TODO_STUB,
  NO_NOT_IMPLEMENTED, NO_FALSE_STUB, NO_SILENT_CATCH incl. comment-only bodies,
  DETERMINISM_NO_RANDOM) + JUnit XML → 220 canonical invariant IDs → dashboard.
- `factory_common.sh`: quota engine (probe, `file_is_rate_limited`,
  `quota_retry_ms_from_file`, `compute_wait_seconds`, `prune_handoff_blocks`,
  `append_continuity_block`, `lane_git_add`, `run_opencode_live`, `prune_artifacts`).
- `enforce_lane_boundary.sh`: strips any out-of-lane path change, restoring from
  integration ref.
- `.github/factory/lanes.json`: 3 lanes with **`allowed_paths`**:
  - `audio` → `native/core/audio/**`
  - `ui-core` → `native/feature/core/**`
  - `ui-ai` → `native/feature/ai/**`
- Prompts: `worker_gauntlet.md` (Step-0 usage discipline, gauntlet loop, WIP
  recovery), `orchestrator.md`, `tester_qa.md`, `wave_builder.md`, `wave_critic.md`.

### 1.3 Verified module inventory (from git tree)

304 main + 124 test Kotlin files; **0 androidTest files** across all 11 modules
(verified: `git ls-tree -r | grep -c androidTest` → 0). `:app` has exactly 10 main
files (`TsfApp`, `TsfContainer`, `TsfAudioGraph`, `TsfPlayerController`, …) and 9
Robolectric integration tests.

---

## 2. Repo A vs Repo B — What We Adopted, Modified, and What Remains Weak

Line-diff of the 3 shared workflows (`diff -u` verified):

| Change in A vs B | Class | Verdict |
|---|---|---|
| Model effort `#high` → `#max` | reasoning depth | correct per "never reduce model potential", but increases token burn per request window |
| budget 105 → 110m, timeout 130 → 165m | headroom | fine |
| `zero_streak` input + quota-aware escalating backoff | rate engineering | adopted |
| Factory unit-test harness (4 test files) wired into tester | harness QA | adopted |
| Documentation comments only (A adds extensive design notes) | docs | no behavioral delta |
| B lacks: probe engine, lane boundary guard, WIP-recovery prompt, 2-strike breaker | B is simpler | B's simpler worker relies on A's scripts, which B does NOT ship (B's tree has no `.github/scripts/`) |

**Critical discovery:** Repo B's `.github/workflows/*` call
`.github/scripts/run_worker.sh` etc., but **Repo B contains no `.github/scripts/`
directory at all** — B's factory jobs check out `native-kotlin-compose` explicitly
(B does have a `native-kotlin-compose` branch, which presumably carries the scripts).
Repo B is therefore a *thin dispatch shell* over a branch-fetched engine. This is
the "workflow-sync trap" in its rawest form: the engine and the trigger live on
different branches of the same repo, and B's `main` triggers only fire if the
default-branch workflow file matches byte-identically.

---

## 3. Bottleneck, Race, and Waste Map (hidden failure modes)

Ranked by empirical damage observed in git history + run telemetry:

1. **`:app` is an ownership dead zone.** No lane's `allowed_paths` include
   `native/app/**`. The three lanes manufacture *feature modules*; the module that
   composes them into the shipped app (`TsfApp.kt`, graphs, controller) is writable
   only by the orchestrator's occasional agent session. Every integration bug filed
   by Read-Only QA (#33 Taste stuck, #34 DemoCatalog active in shipped `PulseApp`,
   #37 `PlaybackService`/`MediaSessionService` never bound, #44 `journeyHost`/
   `playbackHost` placeholders, #45 `overlayStorage`/`syncedLyricsByTrack` unwired)
   lives in `:app`/cross-module wiring, i.e. exactly in the dead zone.
2. **Serial per-lane Gradle in orchestrator.** Each lane merge re-runs full
   `testDebugUnitTest assembleDebug` (p50 full-gate run = 13–22m from telemetry
   below). 3 lanes + final gate = up to 4 full builds per orchestrator cycle,
   serialized inside one 165m job.
3. **Unit-invariant crediting is module-scoped, not app-scoped.** `verify_invariants.py`
   credits an ID when a *named JUnit test passes anywhere* (e.g. in the feature
   module). Nothing requires the *shipped `:app` assembly* to exercise the
   behavior. This is the structural heart of the "95% unit green / broken shipped
   app" paradox: F27 parallax can be `verified` by a `:feature:core` Compose test
   while the shipped `PulseApp` still renders `DemoCatalog` data because `:app`
   never swapped the real providers in.
4. **Zero androidTest.** `opencode-tester.yml` gates the emulator step on
   `hashFiles('native/**/src/androidTest/**')` — with 0 androidTest files the
   emulator never boots; the shipped APK is never executed on Android in CI.
   Runtime-only failure classes (service binding, DI graph explosion at boot,
   missing manifest entries) are therefore invisible until QA-agent source reading
   catches them — which is exactly issues #33/#34/#37/#44/#45.
5. **429-storm amplification by design.** Workers at 3-wide parallel + orchestrator
   + tester chaining all launch OpenCode sessions from the same repo within a shared
   runner IP pool, each with a 90s probe. Free-endpoint throttling (documented in
   prompt: "quota dies after ~30–55 minutes") mid-runs burns the remaining job
   budget on blind retries (fixed partially by probe + retryAfterMs engine, but the
   *failure* path still costs a full job slot).
6. **wip/* branch + P0 issue accumulation.** Every red gate publishes
   `wip/lane-<id>-<run>` + issue; stale `wip/lane-audio-50682386101` (already
   merged at `ccf8a50`, verified via `git ls-remote`) still exists on origin —
   nothing prunes merged WIP branches automatically.
7. **APK asset name drift.** `android-kotlin.yml` uploads
   `tsf-music-kotlin-debug.apk` (renamed); `run_orchestrator.sh` uploads the raw
   `find …app/build/outputs/apk/debug -name '*.apk'` (i.e. `app-debug.apk`) with
   `--clobber`. Both publish to tag `nightly-kotlin-debug` ⇒ two differently
   named assets for the same release (the #36-adjacent hygiene bug in the master
   context).
8. **`C49 SearchPerfTest` flake (#36).** Full `testDebugUnitTest` runs while
   another lane's Gradle runs in parallel on separate runners is fine, but the
   wall-clock assertions are contention-sensitive *inside* the runner
   (2 vCPU shared) — flaky under parallel load; needs a perf-test CPU carve-out
   or relaxed thresholds in CI profile.
9. **Workflow-sync trap (residual).** Worker/orchestrator/tester must stay
   byte-identical on `main` and `native-kotlin-compose` for cron to behave; drift
   silently disables scheduled triggering (documented Gen-1 failure; the current
   design comments this constraint but nothing *verifies* byte-identity).
10. **Chain starvation vs. chain storms.** Without `CHAIN_DISPATCH_TOKEN`, lanes
    fall back to 3h crons (idle gaps); with it, each run chains `MAX_CHAIN=8`
    deep runs. Both extremes occur: 82m max lane run (budget fully burned) vs
    13m p50 (early exit). There is no global coordination of *when* workers fire
    relative to each other — dispatch bursts are possible.

## 4. Live production telemetry snapshot (read-only API, 2026-12-21)

`GET /repos/{repo}/actions/runs?per_page=60` — latest 60 runs per repo:

**TSF-MUSIC (production, 327 total runs):**

| Workflow | n | queue p50 | duration p50 | duration max | non-success |
|---|---|---|---|---|---|
| Lane Workers | 37 | ~0s | 13.1m | 82.0m | 3 |
| Orchestrator | 12 | ~0s | 17.6m | 150.0m | 1 |
| Read-Only QA | 11 | ~0s | 22.4m | 51.0m | 3 |

**Repo B (123 total runs):** workers p50 21.6m/max 39.3m; orchestrator p50
41.9m/max 105.3m; QA n=13 with **7 non-success** (54% failure rate — B's QA lane
is far less healthy than A's).

Raw CSVs: `bench/raw/gen2_runs_tsf.csv`, `bench/raw/gen2_runs_repoB.csv` in this
repo.

**Interpretation:** at 3-lane concurrency on a public repo there is **zero
observable runner queueing** (dispatch → run start within the same second). The
20-concurrent-job ceiling is nowhere near saturated by Gen-2; the ceiling is
rate-limit / coordination-bound, not runner-bound. This directly motivates the
Phase-3 scaling experiment (where does queueing actually begin?).

## 5. Root-cause chain: 209/220 invariants, 6 shipped-app integration bugs, 0 androidTest

```
lanes produce module code + module tests        (module scope: audio/core, feature/core, feature/ai)
        │
verify_invariants.py credits IDs from ANY        (crediting scope: per-module JUnit XML)
passing module-level JUnit test                    (NOT the shipped :app assembly)
        │                                          (ownership gap: :app in NO lane's allowed_paths)
209/220 unit-green ──────────────────────────► :app wiring (TsfApp, graphs, services)
                                                   drifts with no owner and no runtime proof
        │
0 androidTest files ──► emulator step gated off ──► shipped APK never booted in CI
        │
Read-Only QA agent reads source late ──► files #33/#34/#36/#37/#44/#45 as issues
                                             (post-hoc discovery, not pre-merge prevention)
```

The Gen-2 factory verifies **"each module is green"** with extreme rigor
(695/695 tests, anti-cheat, boundary guards) but verifies **"the product is
assembled"** with nothing. That is the exact gap Gen-3 must close: an integration
contract gate + a runtime smoke lane that treats the *shipped APK* as the unit of
verification.

## 6. What Gen-2 got right (must not regress in Gen-3)

1. Read-only QA in a write-protected worktree (defense in depth: `chmod -R a-w`,
   pushurl=/dev/null, dirty tripwires) — keep verbatim.
2. `push --force-with-lease` for lane publication; never force-push integration.
3. Lane boundary guard + workflow-file strip guard (anti-tamper).
4. Quota-aware chain engine with retryAfterMs honoring and job-budget caps.
5. WIP-branch + P0-issue lossless recovery path for red gates.
6. Honest skip reporting (probe-dead runs are labeled, not silently green).
7. Continuity handoffs with bounded auto-checkpoint pruning.

## 7. Audit conclusion for experiment design

The three empirically justified Gen-3 bets, in priority order:

1. **Integration lane (`:app` ownership + wiring contract gate)** — closes the
   #33/#34/#37/#44/#45 class; expected to convert QA-discovered P1s into
   pre-merge failures.
2. **Runtime verification lane (androidTest smoke on API 36 headless emulator)** —
   closes the boot/service-binding failure class; the tester already has the
   emulator machinery, it is simply starved of androidTest sources.
3. **Scale-out workers 3→6–8 with atomic claim leases + tiered model routing** —
   only worth it after 1+2, because more lanes with the same crediting scope
   would produce *more* integration drift, faster. This is the sequencing insight
   the Phase-3 benchmark must encode: throughput gains are only real if the
   merged-work metric is *integration-verified merged tasks/hr*, not raw commits.
