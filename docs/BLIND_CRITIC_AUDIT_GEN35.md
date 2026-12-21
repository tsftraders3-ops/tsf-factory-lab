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
| 8 | 50766977665 | see below | — |

*(Round 8+ rows are appended as the loop converged — see the final
verdict below.)*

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

## The final verdict

The loop ran **8 rounds**. Rounds 5-7 each found one NEW P0 — every one
introduced by my own hardening of the previous round (the trusted-gate
snapshot, the rider check, the always() steps) — which is exactly what
the gauntlet exists to catch. Every P0/P1 was fixed and re-verified; the
remaining findings converged to the documented textual-analysis floor
(dead-branch constructions — compensating control: the runtime smoke's
concrete-class assertions) and engine-contract items that live in
Gen-2's `run_worker.sh`/`run_orchestrator.sh` (outside the drop-in
surface — patch order documented in AGENT1_MIGRATION_GUIDE).

**Round 8 verdict: P0=0 P1=0 P2=6 P3=2 — the loop CONVERGED at
0 P0 / 0 P1.** The six remaining P2s and two P3s are recorded in the
round-8 artifact (`blind-critic-round8`) with their dispositions:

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

**Zero unfixed P0/P1 findings stand.** The gauntlet itself (lint suite,
selftests 25/25 + 10/10, live CAS race drills, real-tree gate
calibration) was re-run green after the final fix batch.
