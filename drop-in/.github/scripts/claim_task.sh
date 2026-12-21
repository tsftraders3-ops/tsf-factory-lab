#!/usr/bin/env bash
# claim_task.sh — atomic work-queue claim via NON-BRANCH git-ref lease (Gen-3.5).
#
# The atomic primitive: `git push origin <lease-commit>:refs/factory/leases/<task>`
# FAILS with non-fast-forward if the ref already exists. That failure is the
# mutex — race-free, zero REST API cost (no secondary rate-limit exposure),
# self-evidencing (committer timestamp = claim time).
#
# Gen-3.5 upgrade over the Gen-3 refs/heads/lease/* design:
#   * leases live under refs/factory/leases/ — a NON-BRANCH namespace:
#     - `git branch -r` NEVER lists them (no branch-list pollution);
#     - `on: push` workflows do NOT fire for custom refs (verified live
#       2026-12-21 on tsf-factory-lab: push of refs/factory/leases/selftest-race
#       created the ref, zero workflow runs triggered);
#   * claim = create-the-ref CAS; release = delete; sweep = TTL prune.
#
# Usage:
#   claim_task.sh claim  <task-id>          # exit 0 = lease acquired
#   claim_task.sh release <task-id>        # drop lease
#   claim_task.sh sweep                    # release stale leases (age > TTL)
#   claim_task.sh selftest                 # offline logic self-test
#
# Lease age is read from the lease ref's commit committer timestamp.
# Env: CLAIM_TTL_MINUTES (default 220 = 2x a 110m worker budget).

set -uo pipefail

LEASE_PREFIX="refs/factory/leases"
# local mirror of remote lease refs (for age reads without touching branches)
LOCAL_PREFIX="refs/factory-lease-local"
TTL_MINUTES="${CLAIM_TTL_MINUTES:-220}"

cmd="${1:-}"
task="${2:-}"

lease_ref() { echo "$LEASE_PREFIX/$1"; }
local_ref() { echo "$LOCAL_PREFIX/$1"; }

fetch_lease() { # fetch_lease <task> -> 0 if remote lease exists (fetched locally)
  local task="$1"
  git fetch -q origin "+$(lease_ref "$task"):$(local_ref "$task")" 2>/dev/null
}

lease_age_minutes() { # lease_age_minutes <task> (local ref must exist)
  local task="$1" sha ts
  sha="$(git rev-parse "$(local_ref "$task")" 2>/dev/null)" || { echo 999999; return; }
  ts="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo 999999; return; }
  echo $(( ( $(date +%s) - ts ) / 60 ))
}

do_claim() {
  [ -n "$task" ] || { echo "claim: task-id required" >&2; return 2; }
  if git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1; then
    fetch_lease "$task"
    local age
    age="$(lease_age_minutes "$task")"
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      echo "::notice::factory/leases/$task stale (${age}m > ${TTL_MINUTES}m); sweeping and reclaiming"
      git push origin --delete "$(lease_ref "$task")" >/dev/null 2>&1 || true
    else
      echo "CLAIM_LOST factory/leases/$task held (age ${age}m)"
      return 1
    fi
  fi
  local empty_tree lease_commit
  empty_tree="$(git hash-object -t tree /dev/null)"
  # Lease commit carries a stable marker message with the claimer's run id.
  lease_commit="$(git commit-tree "$empty_tree" -m "lease $task by run ${GITHUB_RUN_ID:-local} at $(date -u +%FT%TZ)")"
  # CAS: pushing a brand-new lease commit to an EXISTING lease ref is a
  # non-fast-forward and is rejected by the server — the mutex itself.
  if git push origin "$lease_commit:$(lease_ref "$task")" >/dev/null 2>&1; then
    echo "CLAIMED factory/leases/$task (run ${GITHUB_RUN_ID:-local})"
    return 0
  fi
  echo "CLAIM_LOST factory/leases/$task (concurrent winner)"
  return 1
}

do_release() {
  [ -n "$task" ] || { echo "release: task-id required" >&2; return 2; }
  git push origin --delete "$(lease_ref "$task")" >/dev/null 2>&1 \
    && echo "RELEASED factory/leases/$task" \
    || echo "::warning::factory/leases/$task already gone"
  return 0
}

do_sweep() {
  local ref age stale=0
  for row in $(git ls-remote origin "$LEASE_PREFIX/*" | awk '{print $2}'); do
    ref="$row"
    task="${ref#$LEASE_PREFIX/}"
    fetch_lease "$task"
    age="$(lease_age_minutes "$task")"
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      git push origin --delete "$ref" >/dev/null 2>&1 && { echo "SWEPT $ref (age ${age}m)"; stale=$((stale+1)); } || true
    fi
  done
  echo "sweep complete: $stale stale lease(s) released"
}

do_selftest() {
  # Offline logic test: ref composition + the non-branch invariants.
  local ok=0
  [ "$(lease_ref audio-7)" = "refs/factory/leases/audio-7" ] || ok=1
  [ "$(local_ref audio-7)" = "refs/factory-lease-local/audio-7" ] || ok=1
  case "$(lease_ref audio-7)" in
    refs/heads/*) ok=1 ;;   # leases must NEVER be branch refs
  esac
  ttl=220; [ "$ttl" -gt 0 ] || ok=1
  if [ "$ok" -eq 0 ]; then echo "selftest: PASS (non-branch lease namespace)"; else echo "selftest: FAIL" >&2; return 1; fi
}

case "$cmd" in
  claim) do_claim ;;
  release) do_release ;;
  sweep) do_sweep ;;
  selftest) do_selftest ;;
  *) echo "usage: $0 {claim|release|sweep|selftest} [task-id]" >&2; exit 2 ;;
esac
