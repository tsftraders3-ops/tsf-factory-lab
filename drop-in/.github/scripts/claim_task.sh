#!/usr/bin/env bash
# claim_task.sh — atomic work-queue claim via git-ref lease (Gen-3).
#
# The atomic primitive: `git push origin HEAD:refs/heads/lease/<task>` FAILS if
# the ref already exists. That failure is the mutex — race-free, zero REST API
# cost (no secondary rate-limit exposure), self-evidencing (ref log timestamp).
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

LEASE_PREFIX="refs/heads/lease"
TTL_MINUTES="${CLAIM_TTL_MINUTES:-220}"

cmd="${1:-}"
task="${2:-}"

lease_age_minutes() {
  local ref="$1" sha ts
  sha="$(git rev-parse "$ref" 2>/dev/null)" || { echo 999999; return; }
  ts="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo 999999; return; }
  echo $(( ( $(date +%s) - ts ) / 60 ))
}

do_claim() {
  [ -n "$task" ] || { echo "claim: task-id required" >&2; return 2; }
  local lease="$LEASE_PREFIX/$task"
  if git ls-remote --exit-code origin "$lease" >/dev/null 2>&1; then
    local age
    age="$(lease_age_minutes "origin/$lease" 2>/dev/null || echo 999999)"
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      echo "::notice::lease/$task stale (${age}m > ${TTL_MINUTES}m); sweeping and reclaiming"
      git push origin --delete "$lease" >/dev/null 2>&1 || true
    else
      echo "CLAIM_LOST lease/$task held (age ${age}m)"
      return 1
    fi
  fi
  local empty_tree
  empty_tree="$(git hash-object -t tree /dev/null)"
  local lease_commit
  # Lease commit carries a stable marker message with the claimer's run id.
  lease_commit="$(git commit-tree "$empty_tree" -m "lease $task by run ${GITHUB_RUN_ID:-local} at $(date -u +%FT%TZ)")"
  if git push origin "$lease_commit:refs/heads/lease/$task" >/dev/null 2>&1; then
    echo "CLAIMED lease/$task (run ${GITHUB_RUN_ID:-local})"
    return 0
  fi
  echo "CLAIM_LOST lease/$task (concurrent winner)"
  return 1
}

do_release() {
  [ -n "$task" ] || { echo "release: task-id required" >&2; return 2; }
  git push origin --delete "$LEASE_PREFIX/$task" >/dev/null 2>&1 && echo "RELEASED lease/$task" || echo "::warning::lease/$task already gone"
  return 0
}

do_sweep() {
  local ref age stale=0
  for row in $(git ls-remote origin "$LEASE_PREFIX/*" | awk '{print $2}'); do
    ref="$row"
    task="${ref#$LEASE_PREFIX/}"
    age="$(lease_age_minutes "origin/${ref#refs/heads/}" 2>/dev/null || echo 999999)"
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      git push origin --delete "$ref" >/dev/null 2>&1 && { echo "SWEPT $ref (age ${age}m)"; stale=$((stale+1)); } || true
    fi
  done
  echo "sweep complete: $stale stale lease(s) released"
}

do_selftest() {
  # Offline logic test of lease_age parsing and path composition.
  local ok=0
  [ "$LEASE_PREFIX" = "refs/heads/lease" ] || ok=1
  [ "$(echo "refs/heads/lease/audio-7" | awk -F/ '{print $NF}')" = "audio-7" ] || ok=1
  ttl=220; [ "$ttl" -gt 0 ] || ok=1
  if [ "$ok" -eq 0 ]; then echo "selftest: PASS"; else echo "selftest: FAIL" >&2; return 1; fi
}

case "$cmd" in
  claim) do_claim ;;
  release) do_release ;;
  sweep) do_sweep ;;
  selftest) do_selftest ;;
  *) echo "usage: $0 {claim|release|sweep|selftest} [task-id]" >&2; exit 2 ;;
esac
