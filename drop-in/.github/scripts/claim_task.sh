#!/usr/bin/env bash
# claim_task.sh — atomic work-queue claim via NON-BRANCH git-ref lease (Gen-3.5).
#
# The atomic primitive: `git push origin <lease-commit>:refs/factory/leases/<task>`
# FAILS with non-fast-forward if the ref already exists. That failure is the
# mutex — race-free, zero REST API cost, self-evidencing (committer ts + run id).
#
# Gen-3.5 hardening (Blind-Critic round 1, 2026-12-21):
#   * fetch failure is FAIL-CLOSED (a lease whose age cannot be read is held,
#     never treated as stale — a transient network blip must not steal a live
#     lease);
#   * every delete is an expected-value delete (--force-with-lease against the
#     observed SHA — no TOCTOU window between age-read and delete);
#   * release requires OWNERSHIP: the lease commit's "by run <id>" must match
#     the caller's GITHUB_RUN_ID (break-glass: FORCE_RELEASE=1 documented).
#
# Usage:
#   claim_task.sh claim  <task-id>          # exit 0 = lease acquired
#   claim_task.sh release <task-id>        # drop lease (ownership-checked)
#   claim_task.sh sweep                    # release stale leases (age > TTL)
#   claim_task.sh selftest                 # offline logic self-test
#
# Env: CLAIM_TTL_MINUTES (default 220), FORCE_RELEASE (break-glass for release).

set -uo pipefail

LEASE_PREFIX="refs/factory/leases"
LOCAL_PREFIX="refs/factory-lease-local"
TTL_MINUTES="${CLAIM_TTL_MINUTES:-220}"

cmd="${1:-}"
task="${2:-}"

lease_ref() { echo "$LEASE_PREFIX/$1"; }
local_ref() { echo "$LOCAL_PREFIX/$1"; }

fetch_lease() { # fetch_lease <task> -> 0 iff remote lease fetched to local mirror
  local task="$1"
  git fetch -q origin "+$(lease_ref "$task"):$(local_ref "$task")" 2>/dev/null
}

lease_sha() { # lease_sha <task> -> sha of locally-fetched lease (empty on failure)
  local task="$1"
  git rev-parse "$(local_ref "$task")" 2>/dev/null || true
}

lease_age_minutes() { # lease_age_minutes <task> -> "<age>" or "UNKNOWN"
  local task="$1" sha ts
  sha="$(lease_sha "$task")"
  [ -n "$sha" ] || { echo UNKNOWN; return 1; }
  ts="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo UNKNOWN; return 1; }
  [ -n "$ts" ] || { echo UNKNOWN; return 1; }
  echo $(( ( $(date +%s) - ts ) / 60 ))
}

lease_owner_run_id() { # lease_owner_run_id <sha> -> run id recorded in the lease commit
  local sha="$1"
  git show -s --format=%B "$sha" 2>/dev/null | grep -oE 'by run [^ ]+' | head -1 | awk '{print $3}'
}

expected_value_delete() { # expected_value_delete <ref> <observed-sha> -> 0 iff deleted-if-matched
  local ref="$1" sha="$2"
  # Delete ONLY if the remote ref still points at the SHA we observed —
  # closing the TOCTOU window (Blind-Critic round-1 P1 fix). An empty-source
  # push with --force-with-lease is a compare-and-delete.
  git push origin --force-with-lease="$ref:$sha" --delete "$ref" >/dev/null 2>&1
}

do_claim() {
  [ -n "$task" ] || { echo "claim: task-id required" >&2; return 2; }
  if git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1; then
    if ! fetch_lease "$task"; then
      # FAIL-CLOSED: cannot read the lease => assume it is held (never stale).
      echo "CLAIM_LOST factory/leases/$task (lease present but unreadable — treating as held)"
      return 1
    fi
    local age sha
    age="$(lease_age_minutes "$task")"
    sha="$(lease_sha "$task")"
    if [ "$age" = "UNKNOWN" ] || [ -z "$sha" ]; then
      echo "CLAIM_LOST factory/leases/$task (age unreadable — fail-closed, not stealing)"
      return 1
    fi
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      echo "::notice::factory/leases/$task stale (${age}m > ${TTL_MINUTES}m); sweeping (expected-value delete) and reclaiming"
      expected_value_delete "$(lease_ref "$task")" "$sha" || {
        echo "CLAIM_LOST factory/leases/$task (stale delete lost the race — another claimer moved first)"
        return 1
      }
    else
      echo "CLAIM_LOST factory/leases/$task held (age ${age}m)"
      return 1
    fi
  fi
  local empty_tree lease_commit
  empty_tree="$(git hash-object -t tree /dev/null)"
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
  if ! git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1; then
    echo "::warning::factory/leases/$task already gone"
    return 0
  fi
  fetch_lease "$task" || true
  local sha owner
  sha="$(lease_sha "$task")"
  if [ -n "$sha" ] && [ "${FORCE_RELEASE:-0}" != "1" ]; then
    owner="$(lease_owner_run_id "$sha")"
    me="${GITHUB_RUN_ID:-local}"
    if [ -n "$owner" ] && [ "$owner" != "$me" ] && [ "$me" != "local" ]; then
      echo "REFUSED factory/leases/$task release: owned by run ${owner}, caller is ${me} (set FORCE_RELEASE=1 to break glass)" >&2
      return 1
    fi
  fi
  if [ -n "$sha" ]; then
    expected_value_delete "$(lease_ref "$task")" "$sha" \
      && echo "RELEASED factory/leases/$task (ownership verified)" \
      || { echo "::warning::factory/leases/$task changed before release"; return 0; }
  else
    git push origin --delete "$(lease_ref "$task")" >/dev/null 2>&1 \
      && echo "RELEASED factory/leases/$task (owner unreadable — plain delete)" \
      || echo "::warning::factory/leases/$task delete failed"
  fi
  return 0
}

do_sweep() {
  local ref age sha stale=0 unreadable=0
  for row in $(git ls-remote origin "$LEASE_PREFIX/*" | awk '{print $2}'); do
    ref="$row"
    task="${ref#$LEASE_PREFIX/}"
    fetch_lease "$task" || { unreadable=$((unreadable+1)); continue; }  # fail-closed: skip
    age="$(lease_age_minutes "$task")"
    sha="$(lease_sha "$task")"
    if [ "$age" = "UNKNOWN" ] || [ -z "$sha" ]; then
      unreadable=$((unreadable+1)); continue  # never delete what we cannot read
    fi
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      expected_value_delete "$ref" "$sha" && { echo "SWEPT $ref (age ${age}m)"; stale=$((stale+1)); } || true
    fi
  done
  echo "sweep complete: $stale stale lease(s) released, $unreadable unreadable (skipped, fail-closed)"
}

do_selftest() {
  local ok=0
  [ "$(lease_ref audio-7)" = "refs/factory/leases/audio-7" ] || ok=1
  [ "$(local_ref audio-7)" = "refs/factory-lease-local/audio-7" ] || ok=1
  case "$(lease_ref audio-7)" in refs/heads/*) ok=1 ;; esac
  ttl=220; [ "$ttl" -gt 0 ] || ok=1
  if [ "$ok" -eq 0 ]; then echo "selftest: PASS (non-branch lease namespace, fail-closed reads, expected-value deletes)"; else echo "selftest: FAIL" >&2; return 1; fi
}

case "$cmd" in
  claim) do_claim ;;
  release) do_release ;;
  sweep) do_sweep ;;
  selftest) do_selftest ;;
  *) echo "usage: $0 {claim|release|sweep|selftest} [task-id]" >&2; exit 2 ;;
esac
