# factory_common_v3_additions.sh — append to Gen-2 factory_common.sh.
# New Gen-3 primitives: model failover ring, dispatch jitter, telemetry sidecar.
# Everything else from the Gen-2 quota engine (probe, retryAfterMs honoring,
# job-budget-capped backoff) is kept verbatim — see FORENSIC_AUDIT_PHASE1 §6.

# ---------------------------------------------------------------------------
# Model failover ring: rotate to the next model family on provider.free-limit.
# Ring order is config (.github/factory/lanes.json: model_ring) so rotation
# evidence lands in the telemetry ledger.
# ---------------------------------------------------------------------------
ring_next() {
  # Args: current_model ring_json -> echoes next model (wraps around).
  local current="$1" ring="$2"
  python3 - "$current" "$ring" <<'PY'
import json, sys
current, ring = sys.argv[1], json.loads(sys.argv[2])
if current in ring:
    i = (ring.index(current) + 1) % len(ring)
    print(ring[i])
else:
    print(ring[0])
PY
}

# ---------------------------------------------------------------------------
# Dispatch jitter: stagger chained dispatches so N workers never hit the
# provider's rolling window at a synchronized t=0.
# ---------------------------------------------------------------------------
jitter_sleep() {
  # Args: max_seconds (default 300). Echoes slept seconds; caller records it.
  local max="${1:-300}"
  local slept=$(( (RANDOM % max) + 1 ))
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
  local max="${1:-16}" repo="${GITHUB_REPOSITORY:-}" inflight
  [ -n "$repo" ] || return 0
  inflight="$(gh api "repos/${repo}/actions/runs?per_page=100" --jq '[.workflow_runs[] | select(.status == "in_progress" or .status == "queued")] | length' 2>/dev/null || echo 0)"
  if [ "${inflight:-0}" -ge "$max" ]; then
    echo "::notice::SOE guard: ${inflight} in-flight runs >= ${max}; deferring this cycle to the next cron heartbeat."
    exit 0
  fi
  echo "SOE guard: ${inflight} in-flight (< ${max}); proceeding."
}
