# AGENT-1 MIGRATION GUIDE — Gen-2 → Gen-3 Rollout

**For the production repo `mua47105-hue/TSF-MUSIC` (`native-kotlin-compose`).**
Every step is independently revertible; no step requires trusting two things at
once. Read `GEN3_ARCHITECTURE.md` first — this guide only sequences it.

---

## Phase R0 — Preconditions (1 hour, zero risk)

1. Create repo secret `CHAIN_DISPATCH_TOKEN` (fine-grained PAT,
   Actions: read+write on TSF-MUSIC) if not already present. (Gen-2 already
   requires it — verify it exists.)
2. Create repo variables: `MAX_CHAIN=8` (unchanged), `BUILDER_PAUSED=false`.
3. Add `workflow_lint.sh` (from `drop-in/.github/scripts/`) and wire it as a
   required step at the TOP of every existing factory workflow run step
   (`bash .github/scripts/workflow_lint.sh`), plus to `android-kotlin.yml` on
   push. **Revert: delete the step.** This alone kills the silent-trigger
   failure class (live-observed twice in the lab: invalid YAML disables
   dispatch with a misleading 422).

## Phase R1 — Hygiene + telemetry (evening, zero behavior change)

1. Add `factory-hygiene.yml` (from drop-in) → nightly: wip-branch pruning,
   lease sweep (harmless without claims yet), dispatchability heartbeat,
   release-asset canonicalization (`tsf-music-kotlin-debug.apk` only —
   closes the duplicate-APK hygiene bug).
2. Add `telemetry_collect.py` + append ledger rows from orchestrator/tester
   post-steps (orchestrator commit of `telemetry/ledger.jsonl` on
   `native-kotlin-compose`). No gating yet — pure observability.
3. Run one week. Read `telemetry_collect.py report --days 7` output in the
   hygiene logs. **Rollback: delete the two workflows; no data loss possible.**

## Phase R2 — Integration Contract Gate (the drift killer, 1 day)

1. Add `.github/factory/wiring-contract.json` (drop-in) seeded with the
   current known-placeholder list (`DemoCatalog`, `FeatureCoreScaffold`,
   `FeatureAiScaffold`, null-host patterns). Expect it to FAIL immediately —
   that is the point: it is measuring the existing #33/#34/#44 debt.
2. Add `verify_wiring.py` and run it in the orchestrator as a
   **non-blocking** step first (log-only) for 3 days to calibrate false
   positives; then flip to blocking for publication. **Rollback: flip the
   step back to non-blocking (one line).**
3. Ship the androidTest smoke suite seed
   (`drop-in/native/app/src/androidTest/.../SmokeStartupTest.kt`) — with ONE
   test present, the tester's emulator step un-gates
   (`hashFiles('native/**/src/androidTest/**')` becomes non-empty) and the
   APK finally boots in CI. Grow it per wiring swap.

## Phase R3 — Integration lane (the :app owner, 1 day)

1. Add the `integration` role to `.github/factory/lanes.json` (drop-in) —
   `allowed_paths: ["native/app/", HANDOFF_LANE_INTEGRATION.md]`, T1 tier.
2. Create branch `lane/integration` from `native-kotlin-compose` + empty
   `HANDOFF_LANE_INTEGRATION.md`.
3. Add `opencode-worker-v3.yml` dispatch option `integration` (or run it
   through the existing worker workflow by adding the role). The integration
   agent now works the #33/#34/#37/#44/#45 issue queue as pre-merge work
   instead of QA-discovered P1s.
4. **Rollback: remove the role from lanes.json; the lane branch can stay.**

## Phase R4 — Merge-train batching + crediting split (orchestrator, 1 day)

1. Patch `run_orchestrator.sh`: merge all path-disjoint green lanes first,
   run ONE combined Gradle+invariant gate, and only fall back to per-lane
   gates when the batch gate fails (bisect). Expected effect (measured):
   up to 4 gates/cycle → 1–2; saves 15–40 runner-minutes per cycle.
2. Patch `verify_invariants.py`: emit `module_verified` (current semantics)
   and `app_verified` (IDs credited only by `:app` tests / androidTest) as
   separate telemetry; do NOT change gate semantics yet.
3. After one week of dual telemetry, make `app_verified` part of the release
   criteria (threshold you choose; it starts equal to current invariants and
   climbs).
   **Rollback: revert the single orchestrator commit; batching is internal.**

## Phase R5 — Scale-out + model ring (when telemetry says so)

Preconditions: R1's ledger shows worker-queue utilization > 70% sustained
(i.e., the 3–4 workers are actually quota-fed, not starved) AND E4b-style
session-scale 429 curve has been sampled in production telemetry.

1. Add the `db-search` worker role (4th lane) — allowed_paths
   `native/core/database/` + `native/core/search/`.
2. Append `factory_common_v3_additions.sh` to `factory_common.sh`: model ring
   (5 models), jitter (0–300 s before chain dispatch), telemetry sidecars.
3. Add `claim_task.sh` claims ONLY after observing two workers colliding on
   one lane's queue (the lease ref is the mutex; sweep via hygiene).
4. Stay at 4 workers + integration + QA + orchestrator = ≤ 7 concurrent
   factory jobs; SOE cap 16 stays enforced by `soe_guard`.
   **Rollback: drop the extra role; nothing else depends on it.**

## Never do these (hard rules from the policy audit)

- Do not exceed 16 concurrent jobs or dispatch faster than 1/30 s sustained.
- Do not create issues/PRs beyond ≤ 30/hour (secondary content-creation limit
  80/min, 500/h — margin required).
- Do not merge any change that weakens verification (anti-cheat, invariant
  crediting, wiring gate) to "speed things up" — throughput is bought with
  batching/ring/jitter, never with weaker gates.
- Do not edit the reference repos (`ranigain2-web/...`) — read-only forever.

## Verification checklist (post-migration day 7)

- [ ] `workflow_lint.sh` green on all workflows; heartbeat zero misses.
- [ ] `verify_wiring.py --selftest` green; gate blocking; `WIRING GATE: PASS`
      on the next orchestrator publish.
- [ ] androidTest smoke suite green on API 36 headless emulator in tester run.
- [ ] Ledger rows present for ≥ 7 days; regression report clean.
- [ ] One wiring bug (#33/#34/#44/#45 class) closed pre-merge by the gate.
- [ ] Orchestrator cycle wall-clock reduced (expect p50 17.6m → ≤ 12m with
      batching; telemetry proves it or reverts it).
