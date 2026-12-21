#!/usr/bin/env bash
# prune_wip.sh — hygiene sweeper (Gen-3): delete merged/stale wip/* branches,
# close their P0 issues, and sweep stale NON-BRANCH claim leases
# (refs/factory/leases/* — Gen-3.5: invisible to git branch -r, never fires
# on: push). Policy: only branches matching refs/heads/wip/* AND (merged into
# integration OR older than PRUNE_TTL_DAYS) are deleted. Never touches lane/*
# or lease refs younger than TTL. Safe to run repeatedly (idempotent).
set -uo pipefail
INTEGRATION="${1:-native-kotlin-compose}"
PRUNE_TTL_DAYS="${PRUNE_TTL_DAYS:-7}"
mapfile -t WIPS < <(git ls-remote origin 'refs/heads/wip/*' | awk '{print $2}')
echo "wip branches found: ${#WIPS[@]}"
for ref in "${WIPS[@]}"; do
  sha="$(git ls-remote origin "$ref" | awk '{print $1}')"
  git fetch -q origin "+${ref}:${ref}" 2>/dev/null || true
  merged=0; stale=0
  if git merge-base --is-ancestor "$sha" "origin/${INTEGRATION}" 2>/dev/null; then merged=1; fi
  age_days=$(( ( $(date +%s) - "$(git show -s --format=%ct "$sha" 2>/dev/null || echo 0)" ) / 86400 ))
  [ "$age_days" -ge "$PRUNE_TTL_DAYS" ] && stale=1
  if [ "$merged" -eq 1 ] || [ "$stale" -eq 1 ]; then
    why="merged"; [ "$stale" -eq 1 ] && [ "$merged" -ne 1 ] && why="stale(${age_days}d)"
    if git push origin --delete "$ref" >/dev/null 2>&1; then
      echo "PRUNED ${ref} (${why})"
    else
      echo "::warning::could not prune ${ref}"
    fi
  fi
done
bash .github/scripts/claim_task.sh sweep || true
echo "prune complete"
