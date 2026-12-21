# factory_common_v3_additions.sh — append to Gen-2 factory_common.sh.
# Gen-3.5 primitives: STRICT-ALLOWLIST model failover (zero-downgrade rule),
# sub-agent scout harness, dispatch jitter, telemetry sidecar, SOE guard.
# Everything else from the Gen-2 quota engine (probe, retryAfterMs honoring,
# job-budget-capped backoff) is kept verbatim — see FORENSIC_AUDIT_PHASE1 §6.

# ---------------------------------------------------------------------------
# STRICT MODEL ALLOWLIST (Gen-3.5, Phase-7 directive).
#
# The 5-model failover ring is RETIRED. Weak models corrupt the codebase and
# create rework debt; building on broken code is unacceptable. Allowed models:
#   T1/T2 primary   : opencode/deepseek-v4.1-flash-free#max
#   T1/T2 co-primary: opencode/muse-ember-1.1-free        (the ONLY failover)
#   sub-agent tier  : opencode/muse-ember-1.1-free (preferred),
#                     opencode/hy4-flash-free        (secondary fallback)
# Any other free model (flint/iceman/mimo/nemotron/big-pickle/...) is FORBIDDEN
# everywhere. ZERO-DOWNGRADE RULE: if both T1/T2 models hit provider.free-limit,
# checkpoint cleanly, honor retryAfterMs, exit honestly — never degrade
# intelligence to keep calls flowing.
# ---------------------------------------------------------------------------
MODEL_PRIMARY="opencode/deepseek-v4.1-flash-free#max"
MODEL_CO_PRIMARY="opencode/muse-ember-1.1-free"
MODEL_SUBAGENT_PREFERRED="opencode/muse-ember-1.1-free"
MODEL_SUBAGENT_FALLBACK="opencode/hy4-flash-free"

assert_model_allowlisted() {
  # Args: model — exits 2 (hard) if not on ANY tier of the strict allowlist.
  local m="${1:-}"
  case "$m" in
    "$MODEL_PRIMARY"|"$MODEL_CO_PRIMARY"|"$MODEL_SUBAGENT_PREFERRED"|"$MODEL_SUBAGENT_FALLBACK")
      return 0 ;;
    *)
      echo "::error::MODEL POLICY VIOLATION: '$m' is not on the Gen-3.5 strict allowlist" >&2
      return 2 ;;
  esac
}

assert_t1t2_model() {
  # Args: model — the T1/T2 PRIMARY tier ONLY (deepseek#max | muse-ember).
  # Blind-Critic round-1 fix: the worker/orchestrator session gate must NOT
  # admit the sub-agent fallback (hy4) as a primary — a weaker model must
  # never run a worker session (the zero-downgrade rule's teeth).
  local m="${1:-}"
  case "$m" in
    "$MODEL_PRIMARY"|"$MODEL_CO_PRIMARY") return 0 ;;
    *)
      echo "::error::T1/T2 MODEL POLICY VIOLATION: '$m' is not a primary-tier model" \
           "(allowed: $MODEL_PRIMARY | $MODEL_CO_PRIMARY; the sub-agent tier" \
           "$MODEL_SUBAGENT_PREFERRED/$MODEL_SUBAGENT_FALLBACK is read-only scout" \
           "material, never primary session material)" >&2
      return 2 ;;
  esac
}

assert_subagent_model() {
  # Args: model — the delegated read-only tier ONLY (muse preferred | hy4).
  local m="${1:-}"
  case "$m" in
    "$MODEL_SUBAGENT_PREFERRED"|"$MODEL_SUBAGENT_FALLBACK") return 0 ;;
    *)
      echo "::error::SUB-AGENT MODEL POLICY VIOLATION: '$m' is not a delegated-tier model" \
           "(allowed: $MODEL_SUBAGENT_PREFERRED | $MODEL_SUBAGENT_FALLBACK)" >&2
      return 2 ;;
  esac
}

strict_failover() {
  # Args: current_model — echoes the co-primary exactly once, or STOP.
  # deepseek -> muse-ember. muse-ember -> STOP (both allowlist T1/T2 heads
  # exhausted => checkpoint + honor retryAfterMs + exit honestly).
  # Any other input echoes STOP as well (it should never have been used).
  local current="${1:-}"
  case "$current" in
    "$MODEL_PRIMARY") echo "$MODEL_CO_PRIMARY" ;;
    *) echo "STOP" ;;
  esac
}

# ---------------------------------------------------------------------------
# Sub-agent scout harness (Gen-3.5): any session — orchestrator OR a normal
# worker — can delegate parallel file reads, symbol mapping, and test-output
# verification to a read-only scout sub-agent on the delegated tier, keeping
# the primary's context budget for actual engineering. The scout file is
# generated from lanes.json:scout_agent so the model policy lives in ONE place.
# ---------------------------------------------------------------------------
write_scout_agent() {
  # Args: [model] (default: preferred sub-agent model from lanes.json)
  local model="${1:-}"
  if [ -z "$model" ]; then
    model="$(python3 - <<'PY'
import json
lanes = json.load(open('.github/factory/lanes.json'))
print(lanes.get('scout_agent', {}).get('preferred_model',
      'opencode/muse-ember-1.1-free'))
PY
)"
  fi
  assert_model_allowlisted "$model" || return 2
  local scout_dir=".opencode/agent"
  mkdir -p "$scout_dir"
  cat > "$scout_dir/scout.md" <<EOF
---
description: Read-only scout for parallel bulk file reads, symbol mapping, and test-output verification. Delegated bulk reading saves the primary agent's context budget for real engineering.
mode: subagent
model: $model
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: bash
    resource: "*"
    effect: deny
  - action: webfetch
    resource: "*"
    effect: deny
---
You are a read-only scout. You receive a list of file paths, read them, and
return a compact factual digest per file (key numbers, names, and the exact
lines that matter). You never edit files. You never run commands. You report
facts only, no opinions.
EOF
  echo "scout sub-agent harness written: $scout_dir/scout.md (model=$model)"
}

# ---------------------------------------------------------------------------
# Dispatch jitter: stagger chained dispatches so N workers never hit the
# provider's rolling window at a synchronized t=0.
# ---------------------------------------------------------------------------
jitter_sleep() {
  # Args: max_seconds (default 300). Echoes slept seconds; caller records it.
  # Blind-Critic round-1 fix: a non-numeric or <1 max is a NO-OP (division by
  # zero previously killed the calling shell), never an error.
  local max="${1:-300}"
  case "$max" in ''|*[!0-9]*|0|0*) echo "JITTER disabled (invalid max '$max')" >&2; echo 0; return 0;; esac
  # canonical decimal only (Blind-Critic round-3: leading zeros made bash
  # parse octal — 08/09 errored, 060 silently meant 48); base-10 arithmetic.
  local slept=$(( (RANDOM % 10#$max) + 1 ))
  echo "JITTER sleeping ${slept}s before dispatch (0..${max}s)" >&2
  sleep "$slept"
  echo "$slept"
}

# ---------------------------------------------------------------------------
# Telemetry sidecar: one JSON row per run, uploaded as an artifact the
# orchestrator folds into telemetry/ledger.jsonl (single-writer model).
# ---------------------------------------------------------------------------
write_telemetry_sidecar() {
  # Args: path json_row
  local path="$1" row="$2"
  mkdir -p "$(dirname "$path")"
  printf '%s\n' "$row" > "$path"
  echo "telemetry sidecar written: $path"
}

# ---------------------------------------------------------------------------
# SOE guard: count in-flight jobs for this repo; defer (exit 0) when the
# factory's safe-operating concurrency is already saturated.
# ---------------------------------------------------------------------------
soe_guard() {
  # Args: max_inflight (default 16)
  # Blind-Critic round-1 fix: FAIL-CLOSED. An unreadable API (gh failure,
  # non-numeric count) is treated as SATURATED — defer this cycle — because
  # the safe operating envelope is the constraint that matters, not the
  # appearance of throughput. (Check-then-dispatch is still not atomic; the
  # reservation primitive for true atomicity is the lease ref itself —
  # documented limitation, mitigated by the serialized dispatch cadence.)
  local max="${1:-16}" repo="${GITHUB_REPOSITORY:-}" inflight
  [ -n "$repo" ] || return 0
  inflight="$(gh api "repos/${repo}/actions/runs?per_page=100" --jq '[.workflow_runs[] | select(.status == "in_progress" or .status == "queued" or .status == "waiting" or .status == "pending" or .status == "requested")] | length' 2>/dev/null || echo NA)"
  case "$inflight" in
    ''|*[!0-9]*)
      echo "::notice::SOE guard: in-flight count unreadable ('${inflight:-empty}') — FAIL-CLOSED: deferring this cycle to the next cron heartbeat."
      exit 0 ;;
  esac
  if [ "$inflight" -ge "$max" ]; then
    echo "::notice::SOE guard: ${inflight} in-flight runs >= ${max}; deferring this cycle to the next cron heartbeat."
    exit 0
  fi
  echo "SOE guard: ${inflight} in-flight (< ${max}); proceeding."
}
