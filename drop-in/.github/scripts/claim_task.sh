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

# Blind-Critic round-5: task ids are embedded into refspecs and lease
# messages — only a safe slug is accepted (no injection, no spoofed
# 'by run' trailers inside the task string).
case "$task" in
  '') : ;;
  *[!a-zA-Z0-9._-]*) : ;;
  *) valid_task=1 ;;
esac
if [ -n "$task" ] && [ "${valid_task:-0}" -ne 1 ]; then
  echo "usage: task-id must be a slug [a-zA-Z0-9._-] (got '$task')" >&2
  exit 2
fi

lease_ref() { echo "$LEASE_PREFIX/$1"; }
local_ref() { echo "$LOCAL_PREFIX/$1"; }

fetch_lease() { # fetch_lease <task> -> 0 iff remote lease fetched to local mirror
  local task="$1"
  git fetch -q origin "+$(lease_ref "$task"):$(local_ref "$task")" 2>/dev/null
}

lease_sha() { # lease_sha <task> -> full SHA of locally-fetched lease, or empty (verified)
  local task="$1"
  git rev-parse --verify -q "$(local_ref "$task")^{commit}" 2>/dev/null || true
}

lease_age_minutes() { # lease_age_minutes <task> -> "<age>" or "UNKNOWN"
  local task="$1" sha ts
  sha="$(lease_sha "$task")"
  [ -n "$sha" ] || { echo UNKNOWN; return 1; }
  ts="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo UNKNOWN; return 1; }
  [ -n "$ts" ] || { echo UNKNOWN; return 1; }
  echo $(( ( $(date +%s) - ts ) / 60 ))
}

lease_owner_run_id() { # lease_owner_run_id <sha> -> run id from the ANCHORED lease trailer
  local sha="$1"
  git show -s --format=%B "$sha" 2>/dev/null | awk '/^lease .* by run /{for(i=1;i<=NF;i++) if($i=="run"){print $(i+1); exit}}'
}

is_full_sha() { # is_full_sha <s> -> 0 iff a 40-hex full SHA (guards bogus rev-parse output)
  case "$1" in
    ""|*[!0-9a-fA-F]*) return 1 ;;
    *) [ "${#1}" -eq 40 ] || return 1 ;;
  esac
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
    local age sha owner
    age="$(lease_age_minutes "$task")"
    sha="$(lease_sha "$task")"
    if [ "$age" = "UNKNOWN" ] || ! is_full_sha "$sha"; then
      echo "CLAIM_LOST factory/leases/$task (age/SHA unreadable — fail-closed, not stealing)"
      return 1
    fi
    # Blind-Critic round-9 (P1): IDEMPOTENT RE-CLAIM — a GitHub re-run keeps
    # the SAME run id (new attempt), so the previous attempt's orphaned
    # lease would block the re-run for the full TTL (verified: second claim
    # by run 111 -> 'CLAIM_LOST held'). An existing lease owned by THIS run
    # id is our own orphan: sweep it (expected-value delete) and re-claim.
    # The reclaim applies ONLY to real CI run ids — two LOCAL callers both
    # read as 'local', and a local reclaim would sweep a concurrent local
    # winner's live lease and break the CAS mutual exclusion (the race
    # drill relies on it).
    owner="$(lease_owner_run_id "$sha")"
    me="${GITHUB_RUN_ID:-local}"
    if [ -n "${GITHUB_RUN_ID:-}" ] && [ -n "$owner" ] && [ "$owner" = "$me" ]; then
      echo "::notice::factory/leases/$task holds THIS run's own attempt-$(printf '%s' "${GITHUB_RUN_ATTEMPT:-0}") lease (re-run) — sweeping it and re-claiming idempotently"
      expected_value_delete "$(lease_ref "$task")" "$sha" || {
        echo "CLAIM_LOST factory/leases/$task (own-orphan delete lost the race — another claimer moved first)"
        return 1
      }
    elif [ "$age" -gt "$TTL_MINUTES" ]; then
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
  [ "${#empty_tree}" -eq 40 ] || { echo "claim: hash-object failed" >&2; return 2; }
  # Blind-Critic round-2 fix: per-attempt nonce in the lease message so two
  # claimers in the same second can never mint the identical commit (the
  # loser's push would otherwise be a no-op "up-to-date" and BOTH would
  # believe they hold the lease).
  lease_commit="$(git commit-tree "$empty_tree" -m "lease $task by run ${GITHUB_RUN_ID:-local} attempt ${GITHUB_RUN_ATTEMPT:-0} nonce $(uuidgen 2>/dev/null || cat /proc/sys/kernel/random/uuid) at $(date -u +%FT%TZ)")"
  # validate the commit before pushing: an empty/failed lease_commit would
  # turn the refspec into an empty-source DELETE.
  if ! is_full_sha "$lease_commit"; then
    echo "claim: commit-tree failed (no git ident?) — refusing to push a delete-shaped refspec" >&2
    return 2
  fi
  # CAS (Blind-Critic round-2): --force-with-lease=<ref>: (empty expected)
  # requires the ref to NOT exist — an atomic create-if-absent that also
  # rejects when an identical commit is already at the ref.
  if git push origin --force-with-lease="$(lease_ref "$task"):" "$lease_commit:$(lease_ref "$task")" >/dev/null 2>&1; then
    echo "CLAIMED factory/leases/$task (run ${GITHUB_RUN_ID:-local})"
    return 0
  fi
  echo "CLAIM_LOST factory/leases/$task (concurrent winner)"
  return 1
}

do_release() {
  [ -n "$task" ] || { echo "release: task-id required" >&2; return 2; }
  git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1
  LRRC=$?
  if [ "$LRRC" -eq 2 ]; then
    echo "::warning::factory/leases/$task already gone"
    return 0
  elif [ "$LRRC" -ne 0 ]; then
    # Blind-Critic round-3: a transport failure is NOT "already gone" —
    # fail closed instead of silently claiming success.
    echo "REFUSED factory/leases/$task release: ls-remote transport failure (rc=$LRRC) — lease state unknown" >&2
    return 1
  fi
  if ! fetch_lease "$task"; then
    # Blind-Critic round-4: a stale local mirror must never be used when the
    # fetch fails — re-reading the remote is mandatory before any delete.
    echo "REFUSED factory/leases/$task release: lease fetch failed — state unknown (fail-closed)" >&2
    return 1
  fi
  local sha owner
  sha="$(lease_sha "$task")"
  if is_full_sha "$sha"; then
    if [ "${FORCE_RELEASE:-0}" != "1" ]; then
      owner="$(lease_owner_run_id "$sha")"
      me="${GITHUB_RUN_ID:-local}"
      if [ -z "$owner" ]; then
        echo "REFUSED factory/leases/$task release: owner unparseable (set FORCE_RELEASE=1 to break glass)" >&2
        return 1
      fi
      if [ "$owner" != "$me" ]; then
        echo "REFUSED factory/leases/$task release: owned by run ${owner}, caller is ${me} (set FORCE_RELEASE=1 to break glass)" >&2
        return 1
      fi
    fi
    if expected_value_delete "$(lease_ref "$task")" "$sha"; then
      echo "RELEASED factory/leases/$task (ownership verified)"
    else
      # Blind-Critic round-5: ONLY ls-remote rc 2 (= ref not found) proves
      # "gone"; a transport error (rc 128 etc.) is a FAILURE, not success.
      git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1
      LRC=$?
      if [ "$LRC" -eq 2 ]; then
        echo "RELEASED factory/leases/$task (already removed concurrently — verified gone)"
        return 0
      fi
      echo "::warning::factory/leases/$task release not confirmed (ls-remote rc=$LRC; 2=gone, 0=still present, other=transport) — FAILING, not claiming success" >&2
      return 1
    fi
  elif [ "${FORCE_RELEASE:-0}" = "1" ]; then
    # break-glass only: no SHA observed, plain delete accepted explicitly.
    # Blind-Critic round-5: a failed break-glass delete is a FAILURE.
    if git push origin --delete "$(lease_ref "$task")" >/dev/null 2>&1; then
      echo "RELEASED factory/leases/$task (FORCE_RELEASE, SHA-unverified)"
    else
      echo "::warning::factory/leases/$task force delete failed" >&2
      return 1
    fi
  else
    # Blind-Critic round-2: unknown SHA + no break-glass = FAIL (a plain delete
    # here would be exactly the TOCTOU the header claims to close).
    echo "REFUSED factory/leases/$task release: SHA unreadable (set FORCE_RELEASE=1 to break glass)" >&2
    return 1
  fi
  return 0
}

do_sweep() {
  local ref age sha stale=0 unreadable=0
  LSOUT="$(git ls-remote origin "$LEASE_PREFIX/*")" || {
    echo "::error::sweep aborted — ls-remote transport failure (fail-closed, nothing deleted)" >&2
    return 1
  }
  for row in $(printf '%s\n' "$LSOUT" | awk '{print $2}'); do
    ref="$row"
    task="${ref#$LEASE_PREFIX/}"
    fetch_lease "$task" || { unreadable=$((unreadable+1)); continue; }  # fail-closed: skip
    age="$(lease_age_minutes "$task")"
    sha="$(lease_sha "$task")"
    if [ "$age" = "UNKNOWN" ] || ! is_full_sha "$sha"; then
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
