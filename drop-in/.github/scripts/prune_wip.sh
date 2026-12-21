#!/usr/bin/env bash
# prune_wip.sh — hygiene sweeper (Gen-3.5): delete merged/stale wip/* branches
# and sweep stale NON-BRANCH claim leases
# (refs/factory/leases/* — invisible to git branch -r, never fires on: push).
#
# Gen-3.5 hardening (Blind-Critic round 1): fail-closed semantics —
#   * unknown branch age (failed git show) => SKIP, never delete;
#   * every delete is an expected-value delete against the observed SHA
#     (no TOCTOU: force-pushed-new-work between read and delete is safe);
#   * ls-remote failures abort the sweep instead of silently pruning nothing.
# Policy: only branches matching refs/heads/wip/* AND (merged into integration
# OR older than PRUNE_TTL_DAYS) are deleted. Never touches lane/* or lease refs
# younger than TTL. Idempotent.
set -uo pipefail
INTEGRATION="${1:-native-kotlin-compose}"
PRUNE_TTL_DAYS="${PRUNE_TTL_DAYS:-7}"
# Round-14 (P3): an unset/zero/negative/non-numeric TTL made every branch
# "stale" (dangerous with PRUNE_STALE_UNMERGED=1 — open P0s reference wip/*
# branches as recovery paths) or silently never-stale.
# Round-16 (P2): ALL-ZERO spellings (0000…) are zero too — the old
# 0|00|000 enumeration let PRUNE_TTL_DAYS=0000 pass as numeric, and every
# branch then tested age >= 0 (all deletable under PRUNE_STALE_UNMERGED=1).
# Positive validation (nonzero-leading integer) closes every zero spelling.
if ! printf '%s' "$PRUNE_TTL_DAYS" | grep -qE '^[1-9][0-9]*$'; then
  echo "usage: PRUNE_TTL_DAYS must be a positive integer without leading zeros (got '$PRUNE_TTL_DAYS')" >&2
  exit 2
fi

rc=0
WIP_LIST="$(git ls-remote origin 'refs/heads/wip/*')" || { echo "::error::ls-remote failed — aborting prune (fail-closed)" >&2; exit 2; }
# Round-12 (P3): fetch the integration ref FIRST — merged-detection
# previously judged against a possibly-stale origin/$INTEGRATION carried by
# whatever clone invoked the script.
STALE_INTEGRATION=0
if git fetch -q origin "+refs/heads/${INTEGRATION}:refs/remotes/origin/${INTEGRATION}" 2>/dev/null; then
  :
else
  # Round-18 (P3): a failed refresh means the tracking ref may be AHEAD of
  # the real remote (rewound/rolled back) — merged-based deletion against a
  # stale ref could delete an unmerged wip RECOVERY branch. Fail closed:
  # merged-detection is disabled for this run and the job flags rc=1; the
  # opt-in stale path still works (the expected-value delete pins the wip
  # tip either way).
  STALE_INTEGRATION=1
  echo "::warning::cannot refresh origin/${INTEGRATION} — merged-detection DISABLED this run (stale tracking ref risks deleting unmerged recovery branches); rc=1" >&2
fi
mapfile -t WIPS < <(printf '%s\n' "$WIP_LIST" | awk '{print $2}')
[ ${#WIPS[@]} -eq 0 ] && WIPS=()
echo "wip branches found: ${#WIPS[@]}"
for ref in "${WIPS[@]}"; do
  [ -n "$ref" ] || continue
  sha="$(git ls-remote origin "$ref" | awk '{print $1}')"
  [ -n "$sha" ] || { echo "::warning::cannot read tip of $ref — skipping (fail-closed)" >&2; rc=1; continue; }
  git fetch -q origin "+${ref}:${ref#refs/heads/}" 2>/dev/null || true
  merged=0; stale=0; age_days="UNKNOWN"
  if [ "$STALE_INTEGRATION" = "0" ] && git merge-base --is-ancestor "$sha" "origin/${INTEGRATION}" 2>/dev/null; then merged=1; fi
  ct="$(git show -s --format=%ct "$sha" 2>/dev/null)" || { echo "::warning::age unreadable for $ref — skipping (fail-closed)" >&2; rc=1; continue; }
  if [ -n "$ct" ] && [ "$ct" -gt 0 ] 2>/dev/null; then
    age_days=$(( ( $(date +%s) - ct ) / 86400 ))
    [ "$age_days" -ge "$PRUNE_TTL_DAYS" ] && stale=1
  else
    echo "::warning::age unreadable for $ref — skipping (fail-closed)" >&2; rc=1; continue
  fi
  # Round-8: unmerged-but-stale branches are deleted ONLY with the explicit
  # PRUNE_STALE_UNMERGED=1 opt-in — age alone does not prove abandonment
  # (open P0 issues reference wip branches as the recovery path).
  if [ "$merged" -eq 1 ] || { [ "$stale" -eq 1 ] && [ "${PRUNE_STALE_UNMERGED:-0}" = "1" ]; }; then
    why="merged"; [ "$stale" -eq 1 ] && [ "$merged" -ne 1 ] && why="stale(${age_days}d,opt-in)"
    # expected-value delete: only if the remote tip is still the SHA we judged.
    if git push origin --force-with-lease="refs/heads/${ref#refs/heads/}:$sha" --delete "$ref" >/dev/null 2>&1; then
      echo "PRUNED ${ref} (${why}, tip $sha)"
    else
      echo "::warning::could not prune ${ref} (tip moved or delete rejected — safe: nothing destroyed)"
      rc=1
    fi
  fi
done
bash "$(dirname "$0")/claim_task.sh" sweep || rc=1
[ "$STALE_INTEGRATION" = "1" ] && rc=1
SUFFIX=""
# Round-20 (P3): the old ${STALE_INTEGRATION:+...} expanded for "0" AND "1"
# (both non-empty) — every successful run logged the stale warning. The
# value is tested explicitly now.
[ "${STALE_INTEGRATION:-0}" = "1" ] && SUFFIX=", stale-integration=merged-detection-disabled"
echo "prune complete (rc=$rc${SUFFIX})"
exit $rc
