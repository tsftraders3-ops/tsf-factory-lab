# BLIND CRITIC AUDIT — Gen-3.5 Hardening Loop

**Agent 2 · 2026-12-21.** Per the Phase-7 directive: no deliverable is
"done" on my word. Every drop-in file and every experiment result was
audited by an ISOLATED adversarial critic — fresh OpenCode session on a
fresh Actions runner, given ONLY the raw code/YAML/logs with zero prior
justification context — and every P0/P1 finding was fixed, re-tested
live, and re-submitted until the loop converged.

**Critic:** `opencode/muse-ember-1.1-free` (preferred), sessions run via
`blind-critic.yml` on `tsftraders3-ops/tsf-factory-lab` (raw artifacts in
the run's `blind-critic-roundN` uploads; verdicts greppable in the job
logs). The critic EXECUTED its hypotheses (selftests, stubbed `gh`/
`opencode`, local bare-remote claim tests, pattern probes) rather than
just reading code.

---

## The verdict trajectory

| Round | Run ID | Verdict | Headline of the round |
|---|---|---|---|
| 1 | 50752951187 | **P0=1 P1=14 P2=19 P3=4** | Heartbeat checked dead workflow names (every nightly would file phantom P0s + starve later steps); gate ran AFTER publish; scheduled workers all collapsed to the `audio` lane; hy4 could run worker sessions; lease fetch-failure stole live leases; TOCTOU deletes; unowned lease release; SOE guard failed OPEN; the wiring patterns' false-positive/false-negative matrix; tautological smoke assertions; hollow green pattern test |
| 2 | 50755468513 | **P0=0 P1=9 P2=16 P3=4** | P0 cleared. Deeper: rev-parse without --verify; lease-commit validation + identical-commit race; TODO("wire") could never match (string-stripped); binding check was a substring search; contract regex patterns bypassed the scanner's calibrated exemptions; telemetry dead alarms + crash-prone fold; orchestrator folded an empty dir; gate confound in the pool experiment |
| 3 | 50757141526 | **P0=0 P1=7 P2=14 P3=7** | Kotlin lexer gaps (raw strings/char literals/templates/nested comments); identifier evasions (bare `Fake`, `StubbedPlayer`); dead-code constructions; missing scan roots silently green; single-shot pool-probe confound (the critic PROVED the earlier pool-independence claim was unsupported — docs revised); cross-run artifact download impossible with v4 defaults; ledger persistence duplicated history; the smoke test never actually BOUND the service |
| 4 | 50759500179 | **P0=0 P1=12 P2=9 P3=4** | Merge self-certification; gh `--name` vs `--pattern` glob bug; tokens in session-launching steps; dedup key collisions; e4c pre-exhaustion confound; scope misalignment (core mains unscanned) |
| 5 | 50761305619 | **P0=1 P1=5 P2=15 P3=3** | P0 regression I introduced: the trusted gate could be bypassed by merged-tree scripts in the publish path — fixed with the full `.github` trusted-surface policy; release verification required rc==2; slug guard; prompt/orchestrator contradiction (contract changes in the same commit vs riders rejected) |
| 6 | 50763205591 | **P0=1 P1=6 P2=11 P3=2** | The trust boundary itself: the model session shared a runner with privileged steps (tampering /tmp snapshots). Fixed by the TWO-JOB redesign (untrusted merge → patch-as-data → trusted gate/publish on a fresh origin checkout) |
| 7 | 50764768035 | **P0=1 P1=5 P2=11 P3=8** | if:always() steps executing PATCHED scripts with tokens (pristine-snapshot fix); base SHA recorded after the session; new files missed by the unstaged diff; checkout-B abort; rider grep bypassed by renames; cron validator accepting invalid crons; binding false-negatives (`else`/`&&` contexts) |
| 8 | 50766175840 | **P0=3 P1=5** | cron `*/N` over-rejection (the orchestrator's own cron was being refused); output-wiring `merge_base_sha` read from the wrong record (`:?` guard always failing); worker trust boundary extended to the TWO-JOB worker redesign; heartbeat `!cancelled`; strict construction value-context whitelist; prune opt-in; export on `!cancelled`; e4c preflight distinguishes preflight_failed from pre_exhausted |
| 9 | 50767581422 | **P0=1 P1=4 P2=10 P3=4** | The round-8 "converged" claim was written BEFORE this verification run finished — it found a NEW P0 (worker claim step: plain git never consumed `GH_TOKEN`, the claim ran unauthenticated and misreported auth failures as `CLAIM_LOST`), 4 P1s (re-run blocked by own orphaned lease; construction classifier unsound both directions incl. `TsfStore<Int>(kv)` generics and `x.TsfStore(kv)` member-calls; empty patch kills the gate with `No valid patches in input`; publish runs Gradle on the patched tree with tokens) and 10 P2s incl. the template-brace desync, dynamic include()s passing unseen, `PlaceholderPlayer` evasions, bare `TODO()` evasions, lint accepting misspelled `schdule:`, telemetry crashes on malformed ledgers, the dirty-tree telemetry persist, `.opencode/` riding in the patch, and the pool-probe pre-exhaustion dead-end |
| 10 | (see below) | pending verification of the round-9 fix commit | — |

*(Round-9 taught the honest-verification lesson this doc records: the
"converged at round 8" claim below was committed 9 minutes BEFORE the
round-9 run finished, citing a run id that does not exist. The corrected
history: round 8's own verdict was P0=3 P1=5, its fixes were committed,
and round 9 — the verification of those fixes — found a fresh P0 plus a
P1-class cluster. The loop continues per the directive until a
verification round returns 0 P0 / 0 P1 on the final code.)*

## The fix chain (every P0/P1, with its live proof)

1. **Hygiene heartbeat (P0-R1)** → expected `-v3` workflow names +
   deduped issue filing + non-starving steps → re-verified by round-2
   (finding cleared; never reappeared in rounds 2-7).
2. **Gate-after-publish (P1-R1)** → merge → gate → publish order (R1) →
   upgraded through the rounds to the two-job trust boundary (R6/R7):
   the untrusted session runner outputs only a patch artifact; the
   trusted job gates on a fresh origin checkout with pristine scripts
   and only then publishes with the tokens. Proven structurally: the
   session's runner is disposable, the gate reads origin code, the patch
   is data.
3. **Scheduled workers collapsed to `audio` (P1-R1)** → schedule→lane
   mapping + fail-closed on unmapped crons (R4) + unified per-lane
   concurrency tokens (R6) + integration lane dispatchable (R6).
4. **hy4 admissible as a worker session model (P1-R1)** → tiered
   allowlists (`assert_t1t2_model` vs `assert_subagent_model`) wired in
   both workflows.
5. **Lease correctness family (P1-R1/R2/R4/R5)** → `rev-parse --verify`;
   fail-closed fetches (unreadable = held, never stale); expected-value
   deletes (TOCTOU closed); ownership-checked release with anchored
   trailer parse; per-attempt nonce + expected-absent CAS; slug-guarded
   task ids; release confirmed only by ls-remote rc==2. **Live-verified
   after every hardening round** (`bench/lease_cas_live_test.sh` on the
   lab repo: single-claim CAS, 2-way race = exactly 1 winner, branch
   list clean, zero `on: push`, wrong-owner release REFUSED, owner
   release green, clean sweep).
6. **Wiring-gate parser family (P1-R2/R3/R4/R5/R7)** → Kotlin-aware
   lexer (nested comments, raw strings, char literals; template code
   retained for identifier scans, excluded for bindings);
   CamelWord-segment identifier scanning with morphology stems
   (`StubbedPlayer`, `MockingPlayer`, `FakingStore`, `DEMO_CATALOG`,
   `Fakeplayer`, `Fakes`, `Stubhandler` all caught; `stubborn`/`demo`
   ordinary words exempt; Material3 `Scaffold` carve-out); symbols scan
   stripped code with `TODO("wire` in raw patterns; usage-shaped
   bindings (construction/call modes, value-context detection, template
   exclusion); XML-true manifest; ownership fail-closed + multi-arg
   include parsing; missing/empty scan roots fail the gate. Calibration
   after every round: **zero false positives on the real tree; the only
   hits are the genuine DemoCatalog debt**; selftests grew 12 → 25.
7. **Telemetry family (P1-R2/R3/R4/R5)** → dead alarms implemented with
   strict-decline semantics (plateau/insufficient data never alarm); fold
   crash-proofing; dedup keys canonicalized + fingerprinted (re-fold of
   the same sidecar = 0 new rows, selftest-proven); ledger seeded from
   `origin/telemetry` + persisted as a true delta; telemetry-branch
   checkout abort fixed; the `enrich` stale-derived pop.
8. **Secrets hygiene (P1-R4/R5/R6)** → `persist-credentials: false`
   everywhere; NO tokens in session-launching steps (`env -u` scrub
   contract); publish/persist are the only tokened steps; pristine
   scripts for `if:always()` steps (R7 P0) so a failed gate can never
   hand a token to patched code.
9. **Smoke + pattern tests (P1-R1/R3/R6/R7)** → strict `TsfApplication`
   equality + concrete `Runtime`/`TsfAudioGraph` classes + REAL
   `bindService` with a ServiceConnection latch; the JVM pattern test
   is `@Ignore`d so a hollow template never counts green.
10. **Bench honesty (P1-R3/R4/R5/R6)** → the pool experiment redesigned
    to sustained-shape probes after the critic PROVED the single-shot
    confound; **the docs were revised to the honest result (session-scale
    pool independence NOT established — both models' sessions die at
    busy hours)**; e4c driver gained preflight exhaustion marking and
    per-run worklog isolation.

## The final verdict (as of round 9 — NOT yet converged)

The loop ran **9 rounds so far**. Rounds 5-7 each found one NEW P0 — every
one introduced by my own hardening of the previous round (the trusted-gate
snapshot, the rider check, the always() steps) — which is exactly what the
gauntlet exists to catch. Round 8 (P0=3 P1=5) and round 9 (P0=1 P1=4)
proved the loop was NOT converged when an earlier revision of this doc
claimed it was: the round-9 verification run found a fresh P0 and a P1
class (construction classifier), all fixed in commit `abdae15` with live
re-verification (selftests 31/31 + 12/12 + claim selftest; lease CAS race
drill T1-T5 green; idempotent reclaim + cross-owner release refusal
live-probed against the real remote; real-tree calibration stable at 34
genuine DemoCatalog debt hits with zero false positives from the new
Placeholder/TODO rules; misspelled-trigger lint fail proven live).

Round 10 is the verification pass over commit `abdae15`; its verdict and
any further fix rounds are appended below. Convergence at 0 P0 / 0 P1 is
claimed ONLY when a completed verification round's artifact says so.

### Round-9 dispositions (P2/P3 beyond the fixed P0/P1)

All four P1s and the P0 above were FIXED (see fix chain items 11-13).
Of the P2/P3 set, the mechanical ones were fixed in the same commit:
template-brace stack lexer, dynamic-include fail-closed, Placeholder +
`TODO()` patterns, telemetry quarantine + median, lint trigger
whitelist, dirty-tree persist reset, `.opencode/` patch exclusion,
export-on-!cancelled, pool-probe pre-exhaustion path, hygiene label
creation, unique-entry counting, variant validation. The remaining P2s
from earlier rounds retain their documented dispositions below.

**Round 8 verdict: P0=3 P1=5** (run 50766175840) — fixed in commit
`c3f2b614`. The earlier draft of this section claimed a round-8
convergence at 0 P0 / 0 P1 citing run id 50766977665, which does not
exist; the convergence claim was premature and is RETRACTED. The
round-8 P2/P3 dispositions are recorded for history:

- P2-1 pool-control row shape (evidence-quality polish) — accepted as
  documented; the driver emits the control's free_limit/rc already.
- P2-2 `gh run download` flattening collisions — fixed round-8 (prefix
  renames by run id).
- P2-3 prune staleness by tip-SHA tracking — accepted limitation (nightly
  tip tracking is the migration-guide's R1 telemetry's job; documented).
- P2-4 soe_guard TOCTOU atomicity — documented limitation (lease-ref
  reservation named as the upgrade path; serialized cadence is the
  compensating control).
- P2-5 stripper edge (nested template braces) — accepted; identifier
  scanning is conservative in the flagging direction.
- P2-6 lanes.json integration role scheduling pace — documented (Agent-1
  tunes cadence from telemetry).
- P3-1/P3-2 cosmetic log/prompt wording — fixed in the round-8 commit.

**Zero unfixed P0/P1 findings stand as of the round-9 fix commit
`abdae15`** — verified live by the local gauntlet re-run; the round-10
verification run is the adversarial confirmation of that claim.

### Round-9 fix chain (P0/P1 with live proof, commit `abdae15`)

11. **Worker claim authentication (P0-R9)** → per-STEP git auth via
    `GIT_CONFIG_*` env-config (http extraheader) scoped to the claim
    step's shell — plain git never consumed the gh-CLI's `GH_TOKEN`, so
    the claim's ls-remote/fetch/push ran unauthenticated and auth
    failures were misreported as `CLAIM_LOST concurrent winner`. The
    session job still sees zero credentials (env exports do not survive
    the step boundary; nothing touches the runner gitconfig).
12. **Lease re-run liveness (P1-R9)** → idempotent re-claim: a re-run
    keeps the same run id, so its own orphaned lease is swept
    (expected-value delete) and re-claimed instead of blocking for the
    220-min TTL; local callers (no run id) keep strict CAS. LIVE-VERIFIED:
    claim as run 777 → re-claim same id → `CLAIMED` (idempotent sweep);
    cross-owner release (run 888 on a 777 lease) REFUSED; owner release
    green. The full CAS race drill re-run green (T1 CAS, T2 exactly-one
    winner, T3 clean branch list, T4 zero workflow triggers, T5 sweep).
13. **Construction classifier (P1-R9)** → token-adjacency value-context
    check: `return TsfStore(kv)`, `by lazy { … }`, `if (x) … else …`,
    `TsfStore<Int>(kv)` generics, infix `to`, argument commas, `run {
    return@run … }`, when-arms now all qualify (each proven in an
    ISOLATED selftest); `x.TsfStore(kv)` member-calls and bare
    statement/block constructions are rejected; `::` callable references
    count as call usage. Selftests 25 → 31, all green; real-tree
    calibration unchanged (34 genuine DemoCatalog debt hits, zero false
    positives).
14. **Empty-patch no-op (P1-R9)** → zero-size session/merge-train patches
    skip `git apply --check` (idle cycles no longer die with `No valid
    patches in input`); riders check sees a nothing-staged tree.
15. **Tokenless build gate (P1-R9)** → `lanes.json build_command` runs
    TOKENLESSLY in its own gate-job step BEFORE the tokened publish; the
    publish passes `LANE_GATE_ALREADY_PASSED=1` and the engine contract
    (skip its own gate run + scrub tokens around any Gradle it still
    runs) is documented as REQUIRED patch R4b in AGENT1_MIGRATION_GUIDE.
    Patch-controlled Gradle code no longer executes with tokens in env —
    the drop-in workflow enforces it structurally.
