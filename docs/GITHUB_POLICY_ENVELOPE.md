# GITHUB POLICY ENVELOPE — Verified Limits & Safe Operating Envelope

**Agent 2 — verified against official GitHub documentation on 2026-12-21.**
Every number below was fetched from docs.github.com during this engagement; source
URLs are cited per fact. Where GitHub does not publish a number, that is stated
explicitly rather than guessed.

---

## 1. Hard platform limits (the physics we must design inside)

| # | Limit | Documented value | Source |
|---|---|---|---|
| L1 | Concurrent jobs, standard GitHub-hosted runners | **Free plan: 20 · Pro: 40 · Team: 60 · Enterprise: 500** (one table, no public/private split in current docs; support ticket can raise it) | docs.github.com/en/actions/reference/limits |
| L2 | Job execution time | **6 hours/job** (1-core runners: 15 min) | /actions/reference/limits |
| L3 | Workflow run duration (incl. queue+wait) | **35 days**; environment-approval wait cap 30 days | /actions/reference/limits |
| L4 | Matrix / jobs per workflow run | **256 jobs** per workflow run; 50 re-runs | /actions/reference/limits |
| L5 | Workflow trigger event rate | **1,500 trigger events / 10 s / repository** | /actions/reference/limits |
| L6 | Workflow runs queued rate | **500 runs / 10 s** (excess blocked, not queued) | /actions/reference/limits |
| L7 | Concurrency-group pending queue | **100 runs/group** (`queue: max`; mutually exclusive with `cancel-in-progress`) | /actions/reference/limits + /control-workflow-concurrency |
| L8 | REST primary — classic PAT | **5,000 req/hour** (verified live on our PAT: `x-ratelimit-limit: 5000`) | /rest/using-the-rest-api/rate-limits-for-the-rest-api |
| L9 | REST primary — `GITHUB_TOKEN` in Actions | **1,000 req/hour per repository** | same |
| L10 | REST secondary — content creation | **≤80 content-generating req/min and ≤500/hour** (issues/PRs/comments; includes web UI actions) | same |
| L11 | REST secondary — concurrency | **≤100 concurrent requests** (REST+GraphQL shared) | same |
| L12 | REST secondary — CPU load | ≤900 points/min REST, ≤2,000 points/min GraphQL; POST/PATCH/PUT/DELETE cost 5 points vs GET's 1 | same |
| L13 | Rate-limit response behavior | 403/429; **honor `retry-after`** else wait ≥60 s, then exponential; "continuing to make requests while rate limited may result in the banning of your integration" | same |
| L14 | `workflow_dispatch` specifics | **No dedicated frequency cap documented**; governed by L5/L6 + REST budget; inputs ≤25 properties, ≤65,535 chars; file must exist on default branch | /actions/reference/limits + events doc |
| L15 | Actions cache | **10 GB/repo**, 7-day idle eviction, oldest-access eviction at quota; **200 uploads / 1,500 downloads / 400 deletes per minute per repo** | /actions/reference/workflows-and-actions/dependency-caching |
| L16 | Artifacts | Default retention **90 days** (public repos max 90; private up to 400); Free storage allowance 500 MB (beyond: $0.25/GB-mo) | artifact-retention + billing docs |
| L17 | Scheduled workflows | Min interval **5 min**; UTC; **auto-disabled after 60 days of repo inactivity** (public); high-load minutes (:00) delay/drop jobs | events-that-trigger-a-workflow |
| L18 | Included compute (private repos) | Free ≈ **$12/mo** (~2,000 standard-min equiv), Pro ≈ $18/mo; **standard runners are free for public repos** | /billing/concepts/product-billing/github-actions |
| L19 | Job queue behavior | Over-limit jobs queue (not fail); GitHub-hosted run discarded if not queued ≤30 min / not picked up ≤45 min **during Actions service unavailability**; self-hosted queued jobs auto-cancel after 24 h | runners docs + limits |
| L20 | `GITHUB_TOKEN` lifetime | Expires at job end, **max 24 h** | workflow-syntax docs |

## 2. Acceptable Use Policy boundaries (exact, Actions-specific)

From **GitHub Terms for Additional Products and Features → Actions** (quoted 2026-12-21,
docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features):

Actions must NOT be used for:
- **Cryptomining;**
- **disrupting or gaining unauthorized access** to any service, device, data, account, or network;
- **providing Actions as a stand-alone/integrated offering for commercial purposes;**
- **use as a remote desktop / remote desktop provisioning;**
- **any activity that places a burden on GitHub servers disproportionate to the benefit** (e.g. Actions as a CDN or as part of a serverless application); or
- **(GitHub-hosted runners) any other activity unrelated to the production, testing, deployment, or publication of the software project associated with the repository where Actions are used.**

Plus: monitoring is expected; misuse consequences range from job termination to
**runner-access restriction, repo disabling, or account suspension**. Also: "You may
use GitHub-hosted runners in public repositories, but **excessive usage may result
in the restriction of access to GitHub-hosted runners from your account**" and only
one licensed user per VM at a time.

### 2.1 Compliance ruling for our factory (Agent 2's determination)

1. **Legitimate use basis.** Every factory job exists to *produce, test, and publish
   the TSF-MUSIC software project* — build, unit-test, invariant-verify, APK
   publish, QA audit. This squarely satisfies the AUP's purpose test. We will
   keep it that way by never running compute that is not building/testing/publishing
   repo software (no content serving, no data scraping unrelated to the repo, no
   synthetic benchmark loops whose jobs do not produce repo artifacts or evidence).
2. **What makes usage "excessive":** disproportionate server burden. Concretely:
   sustained saturation of the concurrent-job ceiling with jobs that produce no
   repo output. Our envelope (§3) caps concurrency at 16 (80% of the Free 20) and
   requires every job to emit a committed artifact, log, or run telemetry.
3. **What is *not* allowed, ever:** secondary-limit evasion (bursting through
   429s without honoring `retry-after`), credential/quota circumvention tricks
   (e.g. cycling accounts to multiply free OpenCode quota), spammy triggers with
   no work payload, or "AI compute for its own sake" loops.

## 3. Safe Operating Envelope (SOE) — the design contract

Synthesized from L1–L20 + AUP for a **Free-plan public repo** (both production and
sandbox accounts):

| Dimension | Hard limit (docs) | SOE (we enforce) | Rationale |
|---|---|---|---|
| Concurrent jobs per repo | 20 (Free) | **≤ 16** (all factory workflows combined) | 80% ceiling; leaves headroom for push-CI and manual runs |
| Matrix fan-out per run | 256 | **≤ 12** | worker lanes are limited by coordination value, not matrix cap |
| Workflow dispatch cadence | 1,500 events/10s (theoretical) | **≤ 1 dispatch / 30 s sustained**; bursts ≤ 4 | deep inside L5/L6; avoids secondary abuse detection heuristics |
| REST (PAT) budget | 5,000/h | **≤ 2,000/h (40%)**, alerts at 50% | margin for issue-filing + telemetry |
| REST (`GITHUB_TOKEN`) per repo | 1,000/h | **≤ 400/h** | orchestrator polling + releases + issues fit easily |
| Content creation (issues/comments) | 80/min, 500/h | **≤ 30/h**, dedup before create | L10 is the fastest way to a 429-with-freeze |
| Job duration | 6 h/job | **≤ 2.75 h** (current 165m design) | already compliant |
| Artifacts | 90 d default, 500 MB Free | **retention ≤ 14 d** + prune to newest 2 per prefix (already done in Gen-2) | keeps public-repo storage hygiene |
| Cache | 10 GB, 7-day idle | Gradle cache read-only on workers, write on one lane | avoids eviction thrash |
| Backoff discipline | retry-after honored | mandatory: `retry-after` → else 60 s → exponential | L13; also required inside OpenCode provider handling |
| Auto-cancellation | concurrency groups | `cancel-in-progress: true` on push-CI; `false` on factory lanes (work must not be killed mid-run) | kills redundant CI load |
| Scheduled heartbeats | 5-min min interval | ≥ 2 h spacing, **jittered ±11 min off :00** (high-load minute) | L17 |
| Self-chain depth | — | `MAX_CHAIN ≤ 8` per workflow (current), total in-flight factory jobs ≤ 16 | keeps L1 + purpose-test satisfied |

**Enforcement mechanism (Gen-3):** every workflow ships with (a) a
`concurrency` group, (b) a pre-flight SOE guard script that counts in-flight jobs
in this repo via the Actions API and exits gracefully (`exit 0`, "deferred") when
≥16 are running, and (c) jittered cron/dispatch offsets. See
`drop-in/.github/scripts/soe_guard.sh`.

## 4. Account-safety checklist (pre-flight before ANY high-concurrency experiment)

- [x] Public repo (unlimited standard-runner compute for legitimate CI; no minutes
      burn) — both the lab and the production repo are public.
- [x] No token in any file pushed (grep `ghp_`/`github_pat_` before every push).
- [x] Secondary-limit budget computed (issue creation rate ≤ 30/h incl. QA filing).
- [x] Every dispatched run does real repo work (build/test/verify/publish evidence).
- [x] `cancel-in-progress` on all redundant-run classes.
- [x] Queued-run discard risk ≤ 0: we never exceed 16 concurrent jobs, so L19's
      30/45-min discard rules during outages are the only queue risk (accepted).
- [ ] Rotate the sandbox PAT after the engagement (user action; token was shared
      in plaintext chat).

## 5. Non-verifiable / unknown (do not design against guesses)

GitHub does **not** publish: per-account secondary-limit thresholds for dispatches;
secondary-limit freeze durations; per-artifact size caps; a public/private split
for the concurrency table (removed in current docs); fixed Free/Pro minutes
figures (replaced by USD included-compute). Where our design touches these, we use
measured behavior from Phase-3 experiments instead of assumed numbers, and the
SOE margins above exist precisely to make these unknowns irrelevant.
