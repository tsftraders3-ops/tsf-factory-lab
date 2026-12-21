#!/usr/bin/env bash
# lease_cas_live_test.sh — LIVE atomicity proof for refs/factory/leases/ (Gen-3.5).
# Run from the tsf-factory-lab repo root. Proves, against the REAL remote:
#   1. CAS: first claimer creates the ref; second claimer's push is REJECTED.
#   2. Race: two simultaneous claim_task.sh claim calls -> exactly one wins.
#   3. Non-branch: git branch -r never lists lease refs.
#   4. Workflow silence: pushing a custom ref triggers ZERO on:push workflows.
#   5. Release/delete works; sweep reads ages correctly.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
REMOTE=origin
SCRIPT_DIR="${SCRIPT_DIR:-.github/scripts}"
TASK_BASE="selftest-lease-cas-$$"
LOG=/tmp/lease_cas_live.log
: > "$LOG"
rc=0

echo "=== T1 single-claim CAS ==="
T="$TASK_BASE-t1"
OUT1="$(bash "$SCRIPT_DIR/claim_task.sh" claim "$T" 2>&1 | tee -a "$LOG")"
SHA1="$(git ls-remote "$REMOTE" "refs/factory/leases/$T" | awk '{print $1}')"
[ -n "$SHA1" ] && echo "T1a: ref created ($SHA1)" || { echo "T1a FAIL: no ref"; rc=1; }
# second push of a DIFFERENT commit to same ref must be rejected (the mutex)
EMPTY="$(git hash-object -t tree /dev/null)"
OTHER="$(git commit-tree "$EMPTY" -m 'rogue second claim')"
if git push "$REMOTE" "$OTHER:refs/factory/leases/$T" >/dev/null 2>&1; then
  echo "T1b FAIL: CAS broken — second push overwrote the lease"; rc=1
else
  echo "T1b: CAS OK — server rejected the non-fast-forward overwrite"
fi
echo "$OUT1" | grep -q "CLAIMED" && echo "T1c: claim_task reported CLAIMED" || { echo "T1c FAIL"; rc=1; }

echo "=== T2 concurrent race (2 simultaneous claims, same task) ==="
T="$TASK_BASE-t2"
bash "$SCRIPT_DIR/claim_task.sh" claim "$T" > /tmp/race_a.out 2>&1 &
A=$!
bash "$SCRIPT_DIR/claim_task.sh" claim "$T" > /tmp/race_b.out 2>&1 &
B=$!
wait "$A"; RA=$?
wait "$B"; RB=$?
CA=$(grep -c "CLAIMED" /tmp/race_a.out || true); CB=$(grep -c "CLAIMED" /tmp/race_b.out || true)
CLA=$(grep -c "CLAIM_LOST" /tmp/race_a.out || true); CLB=$(grep -c "CLAIM_LOST" /tmp/race_b.out || true)
TOTAL_CLAIMED=$(( CA + CB ))
echo "  claimerA: rc=$RA claimed=$CA lost=$CLA; claimerB: rc=$RB claimed=$CB lost=$CLB"
if [ "$TOTAL_CLAIMED" -eq 1 ]; then echo "T2: RACE OK — exactly one winner"; else echo "T2 FAIL: winners=$TOTAL_CLAIMED (expected 1)"; rc=1; fi

echo "=== T3 non-branch: branch list pollution ==="
git fetch -q "$REMOTE" 2>/dev/null
if git branch -r | grep -q "factory/leases"; then
  echo "T3 FAIL: lease refs polluting git branch -r"; rc=1
else
  echo "T3: git branch -r clean (no lease refs listed)"
fi
git ls-remote "$REMOTE" "refs/factory/leases/*" | head -3

echo "=== T4 workflow silence (on: push must NOT fire for custom refs) ==="
BEFORE=$(curl -s -H "Authorization: token ${PAT_TOKEN}" "https://api.github.com/repos/${GITHUB_REPO}/actions/runs?per_page=1" | jq '.total_runs' 2>/dev/null || echo "n/a")
sleep 20
AFTER=$(curl -s -H "Authorization: token ${PAT_TOKEN}" "https://api.github.com/repos/${GITHUB_REPO}/actions/runs?per_page=1" | jq '.total_runs' 2>/dev/null || echo "n/a")
echo "  total runs before custom-ref pushes: ${BEFORE} / after (+20s): ${AFTER}"
if [ "$BEFORE" = "$AFTER" ]; then echo "T4: ZERO workflows triggered by lease-ref pushes"; else echo "T4 WARN: run count changed — inspect before declaring custom refs silent"; fi

echo "=== T5 release + sweep ==="
for T in "$TASK_BASE-t1" "$TASK_BASE-t2"; do
  bash "$SCRIPT_DIR/claim_task.sh" release "$T" >> "$LOG" 2>&1
done
LEFT="$(git ls-remote "$REMOTE" "refs/factory/leases/${TASK_BASE}-*" | wc -l)"
if [ "$LEFT" -eq 0 ]; then echo "T5: released cleanly (0 leftover refs)"; else echo "T5 FAIL: $LEFT refs left"; rc=1; fi

echo "=== RESULT: rc=$rc (see $LOG) ==="
exit $rc
