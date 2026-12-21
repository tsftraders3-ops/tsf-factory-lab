#!/usr/bin/env bash
# blind_critic.sh — isolated adversarial critic pass (Gen-3.5 gauntlet).
#
# DESIGN (Phase-7 directive): the critic gets ONLY the raw code/YAML/logs —
# zero prior justification context, no conversation history, no claims about
# what the files are supposed to achieve. It reads the files itself in a
# fresh session on an isolated runner. Its job is to hunt for real defects;
# its final message must end with a machine-parseable VERDICT line.
#
# Model policy: muse-ember-1.1-free first (preferred), deepseek#max as the
# session-death fallback (the E4c evidence: session admission is lottery-like
# at busy hours). Both are strict-allowlist.
set -uo pipefail
OUT=/tmp/blind-critic
mkdir -p "$OUT"
CRITIC_FILES=(
  drop-in/.github/scripts/claim_task.sh
  drop-in/.github/scripts/verify_wiring.py
  drop-in/.github/scripts/telemetry_collect.py
  drop-in/.github/scripts/factory_common_v3_additions.sh
  drop-in/.github/scripts/prune_wip.sh
  drop-in/.github/scripts/workflow_lint.sh
  drop-in/.github/workflows/opencode-worker-v3.yml
  drop-in/.github/workflows/opencode-orchestrator-v3.yml
  drop-in/.github/workflows/factory-hygiene.yml
  drop-in/.github/factory/lanes.json
  drop-in/.github/factory/wiring-contract.json
  drop-in/.github/prompts/worker_gauntlet_v3.md
  drop-in/.github/prompts/integration_lane.md
  drop-in/.github/prompts/tester_qa_v3.md
  drop-in/native/app/src/androidTest/kotlin/com/tsf/music/smoke/SmokeStartupTest.kt
  drop-in/native/app/src/test/kotlin/com/tsf/music/ScreenWiringSemanticsPatternTest.kt
  bench/e4c_driver.sh
  bench/e4c_parse.py
)
RAW_LOGS=(
  bench/raw/e4c_wave2_metrics.jsonl
  bench/raw/lease_cas_live.log
)

cat > "$OUT/prompt.md" <<'EOF'
You are an adversarial code auditor. You have read access to this repository
checkout and nothing else. Audit the following files for real defects:

EOF
for f in "${CRITIC_FILES[@]}"; do echo "- $f" >> "$OUT/prompt.md"; done
cat >> "$OUT/prompt.md" <<'EOF'

You may also inspect these raw execution logs as evidence:
EOF
for f in "${RAW_LOGS[@]}"; do echo "- $f" >> "$OUT/prompt.md"; done
cat >> "$OUT/prompt.md" <<'EOF'

Hunt specifically for:
- race conditions
- bash quoting and exit-code bugs (set -euo pipefail traps, unquoted
  expansions, masked failures, pipeline exit codes, subshell state loss)
- YAML syntax that would break GitHub Actions workflow dispatch or silently
  kill triggers
- false positives / false negatives in the Python verification logic
  (patterns that cannot match what they claim to match, checks that pass
  when they should fail)
- hidden rate-limit or concurrency leaks (anything that would burst past a
  shared quota, or leak secrets, or violate a safe-operating envelope)

Rules:
- Report ONLY real defects you can argue from the code itself; no style
  lectures, no praise.
- Each finding: severity P0 (breaks the system) / P1 (wrong behavior in a
  realistic scenario) / P2 (fragile under plausible conditions) / P3
  (minor), the file:line, a one-paragraph argument, and a minimal fix.
- If a finding depends on an assumption about the environment, state the
  assumption explicitly.
- Do not modify anything; this is a read-only audit. Do not run destructive
  commands.
- End your final message with exactly one line in this format:
  VERDICT: P0=<n> P1=<n> P2=<n> P3=<n>
EOF

run_critic() { # run_critic <model> <suffix>
  local model="$1" suffix="$2"
  timeout --signal=TERM --kill-after=30s 900s \
    opencode run --standalone --auto --archived --format json \
    --model "$model" "$(cat "$OUT/prompt.md")" \
    > "$OUT/critic-$suffix.jsonl" 2> "$OUT/critic-$suffix.err"
  return $?
}

parse_critic() { # parse_critic <suffix> -> 0 if verdict line found
  python3 bench/e4c_parse.py "$OUT/critic-$1.jsonl" > "$OUT/critic-$1.metrics" 2>/dev/null || true
  grep -o 'VERDICT: P0=[0-9]* P1=[0-9]* P2=[0-9]* P3=[0-9]*' "$OUT/critic-$1.jsonl" | tail -1 || true
}

# Attempt 1: muse-ember (preferred critic)
echo "=== BLIND CRITIC attempt 1: opencode/muse-ember-1.1-free"
run_critic "opencode/muse-ember-1.1-free" muse
RC1=$?
V1="$(parse_critic muse)"
FL1="$(python3 -c "import json; d=json.load(open('$OUT/critic-muse.metrics')); print(1 if d.get('free_limited') else 0)" 2>/dev/null || echo 1)"
echo "attempt1 rc=$RC1 verdict='$V1' free_limited=$FL1"
if [ -n "$V1" ] && [ "$FL1" = "0" ]; then
  echo "$V1" > "$OUT/verdict.txt"
  exit 0
fi

# Attempt 2: deepseek#max (session-death fallback)
echo "=== BLIND CRITIC attempt 2: opencode/deepseek-v4.1-flash-free#max"
run_critic "opencode/deepseek-v4.1-flash-free#max" deepseek
RC2=$?
V2="$(parse_critic deepseek)"
FL2="$(python3 -c "import json; d=json.load(open('$OUT/critic-deepseek.metrics')); print(1 if d.get('free_limited') else 0)" 2>/dev/null || echo 1)"
echo "attempt2 rc=$RC2 verdict='$V2' free_limited=$FL2"
if [ -n "$V2" ] && [ "$FL2" = "0" ]; then
  echo "$V2" > "$OUT/verdict.txt"
  exit 0
fi

echo "NO_VERDICT (both critic attempts died or produced no verdict line)" > "$OUT/verdict.txt"
exit 1
