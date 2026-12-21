# AGENT-1 MIGRATION GUIDE — Gen-2 → Gen-3.5 Rollout

**For the production repo `mua47105-hue/TSF-MUSIC` (`native-kotlin-compose`).**
Every step is independently revertible; no step requires trusting two things at
once. Read `GEN3_ARCHITECTURE.md` first — this guide only sequences it.

**Gen-3.5 changes vs the Gen-3 guide (2026-12-21 hardening pass):** strict
model allowlist (deepseek#max primary / muse-ember co-primary ONLY — the
5-model ring is retired, zero-downgrade rule enforced by
`assert_t1t2_model` in every session workflow); leases are NON-BRANCH refs
(`refs/factory/leases/`) with ownership-checked release + expected-value
deletes; the wiring gate is bidirectional (positive `required_bindings` +
future-placeholder identifier tokens, comments/strings stripped, XML-true
manifest) and runs BEFORE publication; the orchestrator engine gains a
MERGE_PHASE/PUBLISH_PHASE split; workers map schedule→lane explicitly;
scout sub-agents (read-only muse/hy4) are available to every session;
telemetry gains `rework_cost_min` + `invariant_delta_per_100k_tokens`.

---

## Phase R0 — Preconditions (1 hour, zero risk)

1. Create repo secret `CHAIN_DISPATCH_TOKEN` (fine-grained PAT,
   Actions: read+write on TSF-MUSIC) if not already present. (Gen-2 already
   requires it — verify it exists.)
2. Create repo variables: `MAX_CHAIN=8` (unchanged), `BUILDER_PAUSED=false`.
3. **Round-16 (P1): the scheduled workflows must LIVE ON THE DEFAULT
   BRANCH.** GitHub fires `schedule:` triggers (and offers
   `workflow_dispatch` in the UI/API) ONLY from the repository's DEFAULT
   branch. The factory's workflows are added on `native-kotlin-compose` —
   if that is NOT the default branch, the nightly factory silently NEVER
   RUNS (registered-but-dead workflows; the dispatchability heartbeat
   alone would catch it, but only after a night of silence). Two options,
   verified with a scheduled test firing within the FIRST day:
   - (a) make `native-kotlin-compose` the default branch (repo Settings →
     Branches), or
   - (b) keep the current default and ALSO land the byte-identical
     `.github/workflows/*.yml` files on it (a dedicated sync step in the
     publish job, or a fast-forward mirror) — the heartbeat's expected
     list then covers both spellings.
   Either way: after rollout, force-verify one scheduled firing per
   workflow (a temporary 5-min-cron test trigger) BEFORE trusting the
   nightly cadence.
4. Add `workflow_lint.sh` (from `drop-in/.github/scripts/`) and wire it as a
   required step at the TOP of every existing factory workflow run step
   (`bash .github/scripts/workflow_lint.sh`), plus to `android-kotlin.yml` on
   push. Gen-3.5: the linter now checks structure (jobs/runs-on/steps), cron
   field sanity, duplicate keys, KNOWN trigger keys (a misspelled `schdule:`
   silently kills ALL triggers), and the REQUIRED-workflow list — set
   `REQUIRED_WORKFLOWS` to the post-migration workflow paths.
   **Revert: delete the step.** This alone kills the silent-trigger
   failure class (live-observed twice in the lab: invalid YAML disables
   dispatch with a misleading 422).

## Phase R1 — Hygiene + telemetry (evening, zero behavior change)

1. Add `factory-hygiene.yml` (from drop-in) → nightly: wip-branch pruning,
   lease sweep (harmless without claims yet), dispatchability heartbeat,
   release-asset canonicalization (`tsf-music-kotlin-debug.apk` only —
   closes the duplicate-APK hygiene bug).
2. Add `telemetry_collect.py` + append ledger rows from orchestrator/tester
   post-steps. **Round-16 (P2) desync fix:** the ledger does NOT live on
   `native-kotlin-compose` — the Gen-3.5 workflows persist it to the
   DEDICATED `telemetry` BRANCH (`refs/heads/telemetry`, append-only JSONL,
   single-writer = the orchestrator's telemetry job; workers upload JSON
   sidecar artifacts that the orchestrator folds). Do not commit
   `telemetry/ledger.jsonl` on the integration branch. No gating yet in R1 —
   pure observability.
3. Run one week. Read `telemetry_collect.py report --days 7` output in the
   hygiene logs. **Rollback: delete the two workflows; no data loss possible.**

## Phase R2 — Integration Contract Gate (the drift killer, 1 day)

1. Add `.github/factory/wiring-contract.json` (drop-in) seeded with the
   current known-placeholder list (`DemoCatalog`, `FeatureCoreScaffold`,
   `FeatureAiScaffold`, null-host patterns) AND the positive
   `required_bindings` (real production impls that must appear in
   `TsfContainer`/`TsfApplication`). Expect it to FAIL immediately —
   that is the point: it is measuring the existing #33/#34/#44 debt
   (17 symbol hits + 3 identifier hits on the real tree, live-measured).
2. Add `verify_wiring.py` and run it in the orchestrator as a
   **non-blocking** step first (log-only) for 3 days to calibrate false
   positives; then flip to blocking — BEFORE the publish step (Gen-3.5
   order: merge → gate → publish; see R4). **Rollback: flip the
   step back to non-blocking (one line).**
### The Compose Semantics wiring-check pattern (moved out of the shipped test tree — round-13)

Round-1 shipped this as an @Ignore'd template .kt — a permanently-skipped
hollow "pattern" in the unit-test scoreboard (round-13 P3: it asserts
nothing and can never fail). The PATTERN itself is documentation; each
module copies it with REAL screen + state + assertions:

```kotlin
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
class ScreenWiringSemanticsTest {

    @get:Rule
    val compose = createComposeRule()

    @Test
    fun screenRendersRealWiredContent() {
        compose.setContent {
            HomeScreen(
                state = HomeUi(data = realHomeDataFromTheProductionPath),
                onOpenCollection = { },
                onPlay = { },
            )
        }
        // wiring proof: nodes that exist ONLY when the real provider graph
        // is connected (library rows with real track ids, REASON_LINES
        // nodes, real collection titles).
        compose.onNodeWithText(realCollectionTitle).assertExists()
        compose.onNodeWithTag("library_row_${'$'}realTrackId").assertExists()
        // anti-wiring: forbidden placeholders produce distinguishable
        // semantic trees — assert their nodes are ABSENT.
        compose.onNodeWithText("Demo").assertDoesNotExist()
    }
}
```

Dependencies (already in :app / :feature:core build.gradle.kts):
`testImplementation("androidx.compose.ui:ui-test-junit4")`,
`debugImplementation("androidx.compose.ui:ui-test-manifest")`,
`testImplementation(libs.robolectric)`. Seconds per class, 0% emulator
flake (the #36-class wall-clock flakes cannot occur — no emulator, no KVM).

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

## Phase R4 — Merge-train batching + gate-before-publish (orchestrator, 1 day)

1. Patch `run_orchestrator.sh` into TWO phases (Gen-3.5 engine contract):
   - `MERGE_PHASE=1`: merge all path-disjoint green lanes, run ONE combined
     Gradle+invariant gate, and LEAVE the merged tree unpublished. **Round-16
     (P2) desync fix:** the merged SHA crosses to the gate/publish jobs as a
     JOB OUTPUT (`steps.base.outputs.base_sha` → `needs.merge.outputs...`),
     NOT via `GITHUB_ENV` — env never crosses job boundaries; the Gen-3.5
     workflows already do it this way.
   - `PUBLISH_PHASE=1` (`--publish-only`): the push/tag/release/ledger side —
     only invoked by the workflow AFTER the Integration Contract Gate passed
     on the merged tree. Fall back to per-lane gates when the batch gate
     fails (bisect).
   Expected effect (measured): up to 4 gates/cycle → 1–2; saves 15–40
   runner-minutes per cycle; and the wiring gate is now a real pre-publish
   blocker instead of post-hoc decoration.
2. Patch `verify_invariants.py`: emit `module_verified` (current semantics)
   and `app_verified` (IDs credited only by `:app` tests / androidTest) as
   separate telemetry; do NOT change gate semantics yet.
3. After one week of dual telemetry, make `app_verified` part of the release
   criteria (threshold you choose; it starts equal to current invariants and
   climbs).
   **Rollback: revert the single orchestrator commit; batching is internal.**

## Phase R4b — REQUIRED engine patch: tokenless lane gate (round-9 P1)

`run_worker.sh --publish-only` currently runs the lane Gradle gate on the
patched tree WHILE `GH_TOKEN`/`CHAIN_DISPATCH_TOKEN` sit in its process env —
patch-controlled `build.gradle.kts`/unit-test code executes with the tokens
readable (exfiltration or a daemon left for later steps in the same job).
The Gen-3.5 drop-in workflow now runs the build gate TOKENLESSLY (driven by
`lanes.json build_command`) in a separate step BEFORE the tokened publish,
and hands the engine:

- `LANE_GATE_ALREADY_PASSED=1` — the engine MUST skip its own internal
  Gradle run when this is set (the trusted workflow already gated the exact
  same tree). Push/tag/dispatch/telemetry/lease-release proceed unchanged.
- Independently, the engine must scrub `GH_TOKEN`/`GITHUB_TOKEN`/
  `CHAIN_DISPATCH_TOKEN` from the environment of ANY Gradle subprocess it
  still executes itself (defense in depth for unpatched code paths).

Apply together with R4 (same engine commit is fine). **Rollback: unset the
env in the workflow — the engine falls back to its own (tokened) gate run,
which is the pre-patch behavior, not a broken one.**

## Phase R5 — Scale-out + strict allowlist (when telemetry says so)

Preconditions: R1's ledger shows worker-queue utilization > 70% sustained
(i.e., the 3–4 workers are actually quota-fed, not starved) AND the E4c-style
session-scale reality has been sampled in production telemetry.

**Gen-3.5 reality check (E4c live evidence, 2026-12-21):** the anonymous free
tier on Actions runner IPs sustained only ≈1–2 concurrent REAL sessions at
busy hours (14 concurrent session attempts: 3 green, 11 instant
free-limits). The scale-out posture is therefore: keep ≤2 concurrent model
sessions per repo until nightly telemetry says otherwise, and treat
additional lanes as QUEUE depth, not as concurrent session count.

1. Add the `db-search` worker role (4th lane) — allowed_paths
   `native/core/database/` + `native/core/search/`.
2. Append `factory_common_v3_additions.sh` to `factory_common.sh`:
   **strict allowlist + zero-downgrade rule** (`assert_t1t2_model` for every
   session; `strict_failover` deepseek→muse-ember exactly once, then STOP),
   jitter (0–300 s before chain dispatch), telemetry sidecars,
   fail-closed `soe_guard`, and `write_scout_agent` for read-only sub-agent
   delegation (muse preferred / hy4 secondary).
3. Add `claim_task.sh` claims when two workers collide on one lane's queue —
   Gen-3.5 leases are NON-BRANCH refs (`refs/factory/leases/<task>`):
   atomic CAS (push-rejection), ownership-checked release, expected-value
   sweep deletes, invisible to `git branch -r`, never fire `on: push`
   (all live-verified in the lab). Sweep via hygiene.
4. Stay at 4 workers + integration + QA + orchestrator = ≤ 7 concurrent
   factory jobs; SOE cap 16 stays enforced by the fail-closed `soe_guard`.
   **Rollback: drop the extra role; nothing else depends on it.**

## Never do these (hard rules from the policy audit)

- Do not exceed 16 concurrent jobs or dispatch faster than 1/30 s sustained.
- Do not exceed the model-SESSION concurrency envelope: the Gen-3.5
  workflows cap concurrent cross-workflow sessions via TWO SLOT LEASES
  (`refs/factory/leases/model-session-A`/`-B`, claimed before the session
  step and released by publish/cleanup/telemetry — round-17/18; a shared
  job-level concurrency group was tried in round-16 and REMOVED: it starved
  pending jobs). Keep additional lanes as QUEUE depth, never as concurrent
  sessions.
- Round-20 boundary note: `env -i`/`env -u` scrubbing CANNOT hide
  `ACTIONS_RUNTIME_TOKEN` from same-uid child processes that read the step
  shell's `/proc/<pid>/environ` — the drop-in unsets it in the session env
  list as defense-in-depth, and the ENGINE should run untrusted
  Gradle/model code under a DIFFERENT uid (or container) for a true
  boundary; pin the OpenCode installer with the repo vars
  `OPENCODE_VERSION` + `OPENCODE_INSTALL_SHA256` (the install fails closed
  on a checksum mismatch, warns loudly while unpinned).
- Do not create issues/PRs beyond ≤ 30/hour (secondary content-creation limit
  80/min, 500/h — margin required).
- Do not merge any change that weakens verification (anti-cheat, invariant
  crediting, wiring gate) to "speed things up" — throughput is bought with
  batching/allowlist-failover/jitter, never with weaker gates.
- Do not route a session to any model outside the strict allowlist
  (deepseek#max | muse-ember primaries; muse/hy4 read-only scouts) —
  `assert_t1t2_model` exists to make this mechanically impossible.
- Do not edit the reference repos (`ranigain2-web/...`) — read-only forever.

## Verification checklist (post-migration day 7)

- [ ] `workflow_lint.sh` green on all workflows (structure + KNOWN trigger
      keys + REQUIRED list); heartbeat zero misses, zero duplicate P0s; every
      scheduled workflow VERIFIED to fire from the DEFAULT branch (R0.3).
- [ ] `verify_wiring.py --selftest` green (50 tests, round-18 state); gate
      blocking BEFORE publish; `WIRING GATE: PASS` on the next orchestrator
      publish.
- [ ] androidTest smoke suite green on API 36 headless emulator in tester run;
      the JVM Compose-Semantics screen-wiring pattern copied per screen with
      REAL assertions (round-13: the shipped-template version was REMOVED
      from the test tree — each module writes its own real test).
- [ ] Ledger rows present for ≥ 7 days; regression report clean;
      `rework_cost_min` and `invariant_delta_per_100k_tokens` populated.
- [ ] One wiring bug (#33/#34/#44/#45 class) closed pre-merge by the gate.
- [ ] Orchestrator cycle wall-clock reduced (expect p50 17.6m → ≤ 12m with
      batching; telemetry proves it or reverts it).
- [ ] Lease race drill: two concurrent `claim_task.sh claim` on one task →
      exactly one CLAIMED (run in a scratch repo first).
