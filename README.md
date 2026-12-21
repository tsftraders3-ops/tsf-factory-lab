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
