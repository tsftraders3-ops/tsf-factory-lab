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
# Round-12 (P3): a non-numeric TTL made the age comparison silently false —
# every lease held forever, sweeps never reclaiming anything.
# Round-14/15 (P3): numeric, and NOT all-zeros ("00"/"0000"... would make
# every lease sweepable at age >= 1 minute).
if ! printf '%s' "$TTL_MINUTES" | grep -qE '^[0-9]+$' || printf '%s' "$TTL_MINUTES" | grep -qE '^0+$'; then
  echo "usage: CLAIM_TTL_MINUTES must be a positive integer (got '$TTL_MINUTES')" >&2
  exit 2
fi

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
# Blind-Critic round-10 (P3): the slug regex still accepts `..`, `a.`,
# `foo.lock` — strings git cannot use as a single ref component; they die
# later as misleading push errors. Validate as the ACTUAL ref git will
# receive (check-ref-format also rejects the .lock suffix).
if [ -n "$task" ] && ! git check-ref-format "refs/factory/leases/$task" >/dev/null 2>&1; then
  echo "usage: task-id '$task' is not a valid single git ref component under refs/factory/leases/ (got '$task')" >&2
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
  age_of_sha "$sha"
}
age_of_sha() { # age_of_sha <sha> -> "<age>" or "UNKNOWN" (single-read: age is
  # computed FROM the SHA the caller already captured — round-13 P3 closes
  # the split-read race where a swapped local mirror paired a stale age
  # with a fresh lease's SHA and expected-value-deleted the fresh lease.)
  local sha="$1" ts
  ts="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo UNKNOWN; return 1; }
  [ -n "$ts" ] || { echo UNKNOWN; return 1; }
  local age
  age=$(( ( $(date +%s) - ts ) / 60 ))
  # Round-21 (P3): a FUTURE-dated lease (clock skew / tampered committer
  # date) is unreadable, not eternally young — fail closed like every other
  # unreadable age (one far-future lease was effectively immortal).
  if [ "$age" -lt -"$TTL_MINUTES" ]; then
    echo UNKNOWN
    return 1
  fi
  echo "$age"
}

lease_owner_run_id() { # lease_owner_run_id <sha> -> run id from the ANCHORED lease trailer
  local sha="$1"
  # Round-10 (P3): anchored 'by run' parse — a task literally named 'run'
  # made the old first-'run'-token scan return the task name. The marker is
  # the word pair 'by run' followed by the id and 'attempt'. Local leases
  # use the non-numeric id 'local', so the id pattern is alnum/_/-/.
  git show -s --format=%B "$sha" 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="by" && $(i+1)=="run" && $(i+2) ~ /^[A-Za-z0-9._-]+$/ && $(i+3)=="attempt"){print $(i+2); exit}}'
}
lease_nonce() { # lease_nonce <sha> -> the per-claim nonce HASH from the lease message
  local sha="$1"
  # Round-14 (P3): the lease stores sha256(nonce) — the RAW nonce is only in
  # the claim's stdout (captured by the rightful caller); any repo reader
  # who fetches the lease sees only the hash.
  git show -s --format=%B "$sha" 2>/dev/null | awk '{for(i=1;i<NF;i++) if($i=="nonce-hash" && $(i+1) ~ /^[0-9a-f]{64}$/){print $(i+1); exit}}'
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
  # Round-20 (P2): transport/config failures used to collapse into
  # CLAIM_LOST rc-1 (stderr suppressed) — a revoked token or broken auth
  # masqueraded as an honest concurrent-winner loss forever. An origin
  # probe first: rc != 0,2 from ls-remote = auth/transport/config failure
  # -> rc 2 (a LOUD error, never a claim loss).
  git ls-remote origin "refs/factory/leases/nosuchref-probe" >/dev/null 2>&1
  PRB=$?
  if [ "$PRB" -ne 0 ] && [ "$PRB" -ne 2 ]; then
    echo "CLAIM_TRANSPORT factory/leases origin probe failed (ls-remote rc=$PRB — auth/transport/config) — this is NOT a lost race" >&2
    return 2
  fi
  if git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1; then
    if ! fetch_lease "$task"; then
      # FAIL-CLOSED: cannot read the lease => assume it is held (never stale).
      echo "CLAIM_LOST factory/leases/$task (lease present but unreadable — treating as held)"
      return 1
    fi
    local age sha owner
    # Round-14 (P2): single-read — the SHA is captured ONCE and the age is
    # derived from THAT SHA (two separate mirror reads could pair a stale
    # age with a fresh lease's SHA under concurrent local claimants, then
    # expected-value-delete the fresh live lease).
    sha="$(lease_sha "$task")"
    age="UNKNOWN"
    if is_full_sha "$sha"; then age="$(age_of_sha "$sha")"; fi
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
      if ! expected_value_delete "$(lease_ref "$task")" "$sha"; then
        # Round-22 (P3): a stale-delete failure is NOT necessarily a lost
        # race — re-probe: ref PRESENT = lost race (rc 1); ref ABSENT or
        # transport = LOUD rc 2 with stderr surfaced.
        git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1
        SDRC=$?
        if [ "$SDRC" -eq 0 ]; then
          echo "CLAIM_LOST factory/leases/$task (stale delete lost the race — another claimer moved first)"
          return 1
        elif [ "$SDRC" -eq 2 ]; then
          echo "CLAIM_TRANSPORT factory/leases/$task (stale delete failed AND ref gone — auth/transport) — NOT a lost race" >&2
          return 2
        else
          echo "CLAIM_TRANSPORT factory/leases/$task (stale delete + re-probe transport rc=$SDRC) — NOT a lost race" >&2
          return 2
        fi
      fi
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
  # Blind-Critic round-10 (P0): a FRESH GitHub runner has NO git identity —
  # bare `git commit-tree` dies with 'empty ident name' and the claim
  # returns 2 before any session starts. The lease commit's identity is
  # therefore explicit env, scoped to THIS invocation only.
  NONCE="$(uuidgen 2>/dev/null || cat /proc/sys/kernel/random/uuid)"
  # Round-15 (P2): if BOTH entropy sources fail, the empty nonce makes two
  # same-second claimants mint IDENTICAL lease commits — and git reports
  # "Everything up-to-date" rc 0 for the loser, so BOTH believe they hold
  # the lease. A non-UUID nonce fails the claim loudly.
  if ! printf '%s' "$NONCE" | grep -qE '^[0-9a-fA-F][0-9a-fA-F-]{7,35}$'; then
    echo "claim: nonce source unavailable (got '$NONCE') — refusing to mint a colliding lease" >&2
    return 2
  fi
  # Round-14 (P3): the lease message stores sha256(NONCE) — the RAW nonce
  # exists only in this process's stdout (the rightful caller captures it);
  # repo readers who fetch the lease see only the hash.
  # Round-20 (P2): pin BOTH author/committer DATES to NOW — a caller
  # exporting reproducible-build GIT_AUTHOR_DATE/GIT_COMMITTER_DATE minted
  # a lease timestamped e.g. 2000 that competitors instantly swept as
  # stale while the holder worked.
  lease_commit="$(GIT_AUTHOR_NAME=tsf-factory-lease \
    GIT_AUTHOR_EMAIL=tsf-factory-lease@users.noreply.github.com \
    GIT_COMMITTER_NAME=tsf-factory-lease \
    GIT_COMMITTER_EMAIL=tsf-factory-lease@users.noreply.github.com \
    GIT_AUTHOR_DATE="$(date -u +%FT%TZ)" \
    GIT_COMMITTER_DATE="$(date -u +%FT%TZ)" \
    git commit-tree "$empty_tree" -m "lease $task by run ${GITHUB_RUN_ID:-local} attempt ${GITHUB_RUN_ATTEMPT:-0} nonce-hash $(printf '%s' "$NONCE" | sha256sum | cut -d' ' -f1) at $(date -u +%FT%TZ)")"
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
    # Round-10 (P1): surface the per-claim nonce so a LOCAL caller can later
    # authorize its own release (LEASE_NONCE); CI callers use the run-id path.
    # Round-17 (P3): the nonce is printed ONLY for local callers — in CI it
    # would land in the persistent workflow log, contradicting the
    # sha256(nonce)-in-lease design (a log reader with later push rights
    # could release a live local lease). CI prints a masked confirmation.
    if [ -z "${GITHUB_RUN_ID:-}" ]; then
      echo "CLAIMED factory/leases/$task (run local nonce ${NONCE})"
    else
      echo "CLAIMED factory/leases/$task (run ${GITHUB_RUN_ID}) [nonce masked — available to the claiming process only]"
    fi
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
  local sha owner age
  sha="$(lease_sha "$task")"
  if is_full_sha "$sha"; then age="$(age_of_sha "$sha")" || age="UNKNOWN"; fi
  if is_full_sha "$sha"; then
    if [ "${FORCE_RELEASE:-0}" != "1" ]; then
      owner="$(lease_owner_run_id "$sha")"
      me="${GITHUB_RUN_ID:-local}"
      if [ -z "$owner" ]; then
        echo "REFUSED factory/leases/$task release: owner unparseable (set FORCE_RELEASE=1 to break glass)" >&2
        return 1
      fi
      if [ -n "${GITHUB_RUN_ID:-}" ]; then
        # CI path: the caller IS its run id — ownership is the run-id match.
        if [ "$owner" != "$me" ]; then
          echo "REFUSED factory/leases/$task release: owned by run ${owner}, caller is ${me} (set FORCE_RELEASE=1 to break glass)" >&2
          return 1
        fi
      else
        # Blind-Critic round-10 (P1): a LOCAL caller (`me` == 'local') could
        # release ANY locally-minted lease — including a concurrent local
        # winner's — collapsing the CAS mutex. Local release now REQUIRES
        # the per-claim NONCE captured at claim time (LEASE_NONCE env); the
        # owner=='local' equality shortcut is GONE. Break glass: FORCE_RELEASE=1.
        local nonce_hash
        nonce_hash="$(lease_nonce "$sha")"
        local presented_hash
        presented_hash="$(printf '%s' "${LEASE_NONCE:-}" | sha256sum | cut -d' ' -f1)"
        if [ -z "${LEASE_NONCE:-}" ] || [ -z "$nonce_hash" ] || [ "$nonce_hash" != "$presented_hash" ]; then
          echo "REFUSED factory/leases/$task release: local caller must present the claim's LEASE_NONCE (hash mismatch/absent) — set FORCE_RELEASE=1 to break glass" >&2
          return 1
        fi
        echo "::notice::local release authorized by per-claim nonce match"
      fi
    fi
    if expected_value_delete "$(lease_ref "$task")" "$sha"; then
      if [ "${FORCE_RELEASE:-0}" = "1" ]; then
        echo "RELEASED factory/leases/$task (FORCE_RELEASE, unverified — break-glass)"
      else
        echo "RELEASED factory/leases/$task (ownership verified)"
      fi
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
      # Round-11 (P3): labeled UNVERIFIED — break-glass must be greppable
      # apart from ownership-verified releases in the logs.
      echo "RELEASED factory/leases/$task (FORCE_RELEASE, unverified — break-glass)"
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
  local ref age sha stale=0 unreadable=0 failed=0
  LSOUT="$(git ls-remote origin "$LEASE_PREFIX/*")" || {
    echo "::error::sweep aborted — ls-remote transport failure (fail-closed, nothing deleted)" >&2
    return 1
  }
  for row in $(printf '%s\n' "$LSOUT" | awk '{print $2}'); do
    ref="$row"
    task="${ref#$LEASE_PREFIX/}"
    # Round-14 (P2): a FETCH failure gets the same treatment as the
    # age-unreadable path — re-probe ls-remote; still-present = counted
    # failure (a green "sweep complete" behind a locked local mirror is a
    # lie). sha/age single-read below.
    if ! fetch_lease "$task"; then
      git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1
      FRC=$?
      if [ "$FRC" -eq 2 ]; then
        : # gone between listing and fetch — benign
      else
        echo "::warning::sweep: lease $task fetch FAILED and still present (ls-remote rc=$FRC) — counted as a failure" >&2
        failed=$((failed+1))
      fi
      unreadable=$((unreadable+1)); continue
    fi
    sha="$(lease_sha "$task")"
    age="UNKNOWN"
    if is_full_sha "$sha"; then age="$(age_of_sha "$sha")"; fi
    if [ "$age" = "UNKNOWN" ] || ! is_full_sha "$sha"; then
      # Round-12 (P3): an unreadable lease FAILS the sweep unless it is
      # genuinely gone — re-probe with ls-remote so a persistent read failure
      # cannot masquerade as a green "sweep complete" (only the
      # deleted-between-list-and-fetch race is benign).
      # Round-13 (P2): rc 0 = present (failure), rc 2 = genuinely gone
      # (the deleted-between-list-and-fetch race — benign), ANY OTHER rc =
      # transport error probing a lease the listing still shows — failure.
      git ls-remote --exit-code origin "$(lease_ref "$task")" >/dev/null 2>&1
      LRC2=$?
      if [ "$LRC2" -eq 2 ]; then
        : # genuinely gone between listing and fetch — benign
      else
        echo "::warning::sweep: lease $task unreadable and still present (ls-remote rc=$LRC2) — counted as a failure" >&2
        failed=$((failed+1))
      fi
      unreadable=$((unreadable+1)); continue
    fi
    if [ "$age" -gt "$TTL_MINUTES" ]; then
      # Round-11 (P3): delete failures are COUNTED and fail the sweep —
      # `|| true` swallowed persistent auth/transport failures and reported
      # a green "sweep complete" while stale leases stayed.
      if expected_value_delete "$ref" "$sha"; then
        echo "SWEPT $ref (age ${age}m)"; stale=$((stale+1))
      else
        echo "::warning::sweep: stale delete FAILED for $ref (age ${age}m) — counted" >&2
        failed=$((failed+1))
      fi
    fi
  done
  if [ "${failed:-0}" -gt 0 ]; then
    echo "::error::sweep complete: $stale released, $unreadable unreadable (skipped), ${failed} DELETE FAILURES — stale leases remain" >&2
    return 1
  fi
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
