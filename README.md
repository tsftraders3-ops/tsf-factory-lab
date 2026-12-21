# tsf-factory-lab — Agent 2: Autonomous R&D & Gen-3 Software Factory Lab

This is the **isolated sandbox R&D repository** for Agent 2 of the TSF-MUSIC
dual-agent program. It never pushes to, dispatches on, or modifies
`mua47105-hue/TSF-MUSIC` or `ranigain2-web/experiment-workthrough-kotlinm--tsf-music`;
both are inspected strictly read-only (clone + REST reads) as architectural
reference.

## Mission

Empirically discover the parallelism ceiling, rate-limit resilience, merge
topology, and policy-compliant operating envelope for an autonomous
GitHub-Actions + OpenCode software factory — **without reducing model reasoning
potential** — and ship a battle-tested Gen-3 factory package Agent 1 can adopt.

## Repository layout

| Path | Content |
|---|---|
| `docs/FORENSIC_AUDIT_PHASE1.md` | Line-by-line audit of the Gen-2 3-lane factory (both reference repos) + live run telemetry + root-cause analysis of the "95% unit green / broken shipped app" paradox |
| `docs/GITHUB_POLICY_ENVELOPE.md` | Verified GitHub limits (concurrency, timeouts, API primary/secondary, AUP) + the Safe Operating Envelope |
| `docs/BENCHMARKS.md` | Live experiment results: concurrency scaling probes, runner IP reuse, Gradle build/cache benchmarks, with run IDs |
| `docs/RATES_AND_MODEL_ROUTING.md` | Phase 4: 429 engineering, tiered full-potential model routing, token/context efficiency |
| `docs/GEN3_ARCHITECTURE.md` | Phase 5: complete Gen-3 architecture, failure modes, adversarial critique, telemetry ledger |
| `docs/AGENT1_MIGRATION_GUIDE.md` | Exact step-by-step rollout plan with rollback safety |
| `bench/raw/` | Raw JSON/CSV telemetry from every live experiment and both reference repos |
| `drop-in/` | Ready-to-deploy `.github/workflows/`, `.github/scripts/`, `.github/prompts/` for Agent 1 |
| `bench/` | Experiment harness (probe workflows, analysis scripts) |

## Operating rules (self-imposed, hard)

1. Every claim in the docs is either **verified live** (run ID / URL cited) or
   explicitly marked as *reported-by-context* or *design*.
2. All experiments stay inside `GITHUB_POLICY_ENVELOPE.md`'s Safe Operating
   Envelope (≤16 concurrent jobs, bounded dispatch cadence, no abuse patterns).
3. The reference repos are read-only for this account, forever.
4. Zero secrets in this repository; tokens live only in repo/action secrets.

## Engagement status (2026-12-21)

| Phase | Deliverable | Status |
|---|---|---|
| 1 | `docs/FORENSIC_AUDIT_PHASE1.md` | DONE — both reference repos audited read-only; live run telemetry captured |
| 2 | `docs/GITHUB_POLICY_ENVELOPE.md` | DONE — verified limits + Safe Operating Envelope (SOE) |
| 3 | `docs/BENCHMARKS.md` + `bench/raw/` | DONE — E1 concurrency/queue (cap=20 confirmed live), E2 IP census (36/36 Azure), E3 Gradle 1x/6x real-tree gates, E4a/E4b OpenCode probes (60/60 calls clean) |
| 4 | `docs/RATES_AND_MODEL_ROUTING.md` | DONE — 429 mechanism + model ring + tiering + token discipline |
| 5 | `docs/GEN3_ARCHITECTURE.md` | DONE — integration lane, wiring contract gate, merge train, telemetry ledger, failure-mode table |
| 6 | `drop-in/` + `docs/AGENT1_MIGRATION_GUIDE.md` | DONE — linted/self-tested package + staged rollout plan |

**Headline live findings:** Free-plan 20-job cap confirmed by direct experiment (queue wait 104–125 s at 27 in-flight); runner egress = 36/36 unique Azure IPs (reputation-pool 429 mechanism); warm full production gate = 162 s 1x / mean 185 s at 6x parallel (~4.4x effective); production issue #36 (C49 perf flake) reproduced at 6x (17% flake, 0% at 1x); invalid workflow YAML silently kills dispatch (live twice).
