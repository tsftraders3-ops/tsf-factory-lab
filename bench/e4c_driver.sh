#!/usr/bin/env bash
# e4c_driver.sh — E4c session-scale probe driver (Gen-3.5 rate-limit evidence).
#
# Variants (arg 1):
#   mechanics — CLI-shape validation: model#max acceptance, session continuation,
#               sub-agent spawn, JSONL token harvest. ~4 quick turns. Run FIRST.
#   solo      — sustained multi-turn session on $MODEL until provider.free-limit
#               or BUDGET_MINUTES. Logs per-turn tokens + minutes-to-429.
#   pool      — solo on $MODEL until free-limit, then immediate probe turns on
#               $SWITCH_MODEL (same runner/IP): pool-independence measurement.
#   fanout    — like solo, but task prompts delegate bulk reads to a read-only
#               scout sub-agent on $SUBAGENT_MODEL (collision + throughput).
#
# Env: MODEL (default deepseek #max), SWITCH_MODEL, SUBAGENT_MODEL,
#      BUDGET_MINUTES (50), IDX (0), LABEL (e4c), NTASKS (24),
#      TURN_TIMEOUT_S (240), CORPUS_SEED (17), GAP_S (30 — inter-call gap;
#      the 2026-12-21 pilot proved ~1s gaps trip provider.free-limit with a
#      ~70min lockout, while E4b's 30s gaps were 60/60 clean — the gap is a
#      first-class experiment variable, not a constant)
# Outputs: /tmp/e4c/turn-*.jsonl (raw), /tmp/e4c/turn-*.err,
#          /tmp/e4c/metrics.jsonl (driver rows), /tmp/e4c/summary.env
set -uo pipefail

VARIANT="${1:-}"
MODEL="${MODEL:-opencode/deepseek-v4.1-flash-free#max}"
SWITCH_MODEL="${SWITCH_MODEL:-opencode/muse-ember-1.1-free}"
SUBAGENT_MODEL="${SUBAGENT_MODEL:-opencode/muse-ember-1.1-free}"
BUDGET_MINUTES="${BUDGET_MINUTES:-50}"
IDX="${IDX:-0}"
LABEL="${LABEL:-e4c}"
NTASKS="${NTASKS:-24}"
TURN_TIMEOUT_S="${TURN_TIMEOUT_S:-240}"
CORPUS_SEED="${CORPUS_SEED:-17}"
GAP_S="${GAP_S:-30}"

DIR=/tmp/e4c
mkdir -p "$DIR"
METRICS="$DIR/metrics.jsonl"
T0="$(date +%s)"

command -v opencode >/dev/null 2>&1 || { echo "FATAL opencode not on PATH" >&2; exit 3; }
IP="$(curl -s -m 10 https://api.ipify.org || echo unavailable)"

log_row() { # json fields already composed by caller
  printf '%s\n' "$1" >> "$METRICS"
  echo "ROW $1"
}

emit() { # emit <kind> <status> <extra-json-fragments...>
  local kind="$1" status="$2" extra="${3:-}"
  local now elapsed
  now="$(date +%s)"; elapsed=$(( now - T0 ))
  if [ -n "$extra" ]; then
    log_row "{\"kind\":\"$kind\",\"status\":\"$status\",\"elapsed_s\":$elapsed,${extra}}"
  else
    log_row "{\"kind\":\"$kind\",\"status\":\"$status\",\"elapsed_s\":$elapsed}"
  fi
}

parse_turn() { # parse_turn <turn-jsonl> -> metrics json (single line)
  python3 "$(dirname "$0")/e4c_parse.py" "$1" 2>/dev/null || echo '{"events":0}'
}

has_free_limit() { # has_free_limit <metrics-json>
  printf '%s' "$1" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(1 if d.get("free_limited") else 0)' 2>/dev/null || echo 0
}

tok_in_out() { # tok_in_out <metrics-json> -> "input output" ints
  printf '%s' "$1" | python3 -c '
import json,sys
d=json.load(sys.stdin); t=d.get("tokens") or {}
print(t.get("input",0), t.get("output",0))' 2>/dev/null || echo "0 0"
}

write_scout() { # write_scout <model>
  mkdir -p .opencode/agent
  cat > .opencode/agent/scout.md <<EOF
---
description: Read-only scout for parallel bulk file reads, symbol mapping, and test-output verification. Delegated bulk reading saves the primary agent's context budget.
mode: subagent
model: $1
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: bash
    resource: "*"
    effect: deny
  - action: webfetch
    resource: "*"
    effect: deny
---
You are a read-only scout. You receive a list of file paths, read them, and return a compact factual digest per file (key numbers, names, and the exact lines that matter). You never edit files. You never run commands. You report facts only, no opinions.
EOF
  echo "scout agent written for $1"
}

task_prompt() { # task_prompt <n> <delegation:0|1>
  local n="$1" delegation="$2" f1 f2 f3 f4
  f1="bench/workload/specs/M$(( (n*4) % 80 ))... missing"
  local base=$(( n % 20 ))
  f1="bench/workload/specs/M00$(( base )).md"
  f2="bench/workload/specs/M0$(( 20 + base )).md"
  f3="bench/workload/specs/M0$(( 40 + base )).md"
  f4="bench/workload/specs/M0$(( 60 + base )).md"
  local head="Turn ${n}/${NTASKS} of a sustained documentation-synthesis session."
  local core="Read these 4 module specs fully: ${f1} ${f2} ${f3} ${f4}. Then append to bench/worklog/entry-${n}.md a section per spec with: module code, its 3 most load-bearing constraints, and its invariant IDs. Finally append the single line 'turn ${n} done' to bench/worklog/PROGRESS.md. Never modify anything under bench/workload/specs/."
  local deleg=""
  if [ "$delegation" = "1" ]; then
    deleg=" IMPORTANT workflow: delegate the bulk parallel reading of the 4 specs to your 'scout' sub-agent (one spawn, all 4 paths in one request) and write the synthesis yourself from its digest. Do not read the 4 specs yourself when the scout can."
  fi
  printf '%s %s%s' "$head" "$core" "$deleg"
}

# ---------------------------------------------------------------- mechanics --
if [ "$VARIANT" = "mechanics" ]; then
  SESSION="ses_e4c_mech_${IDX}"
  # Turns are spaced $GAP_S apart: the burst limiter (1s gaps = instant 429 +
  # ~70min lockout) must not contaminate mechanics validation.
  # T1: model acceptance incl. #max suffix
  S0="$(date +%s)"
  timeout --signal=TERM --kill-after=15s 90s opencode run --standalone --auto --archived \
    --format json --model "$MODEL" "Reply with exactly MECH_OK_1 and nothing else." \
    > "$DIR/turn-m1.jsonl" 2> "$DIR/turn-m1.err"
  RC=$?; S1="$(date +%s)"
  M="$(parse_turn "$DIR/turn-m1.jsonl")"
  OK1="$(grep -c "MECH_OK_1" "$DIR/turn-m1.jsonl" 2>/dev/null || true)"; OK1="${OK1:-0}"
  case "$OK1" in ''|*[!0-9]*) OK1=0;; esac
  emit mechanics "model_accept_rc_${RC}" "\"model\":\"$MODEL\",\"ok_text\":${OK1}"
  if [ "$RC" -ne 0 ] || [ "$OK1" = "0" ]; then
    echo "MECHANICS: model '$MODEL' not usable (rc=$RC ok_text=$OK1)"; tail -3 "$DIR/turn-m1.err" 2>/dev/null
  fi
  sleep "$GAP_S"
  # T2: session continuation (same session id, second invocation)
  timeout --signal=TERM --kill-after=15s 90s opencode run --standalone --auto --archived \
    --format json -s "$SESSION" --model "$MODEL" \
    "Reply with exactly MECH_OK_2 and then one short sentence: how many prior user messages from this conversation can you see? Answer as: MECH_OK_2 seen=N" \
    > "$DIR/turn-m2.jsonl" 2> "$DIR/turn-m2.err"
  RC2=$?
  SEEN="$(grep -oE 'seen=[0-9]+' "$DIR/turn-m2.jsonl" | tail -1 || true)"
  emit mechanics "continuation_rc_${RC2}" "\"session\":\"$SESSION\",\"continuation_evidence\":\"${SEEN:-none}\""
  sleep "$GAP_S"
  # T3: sub-agent spawn check
  write_scout "$SUBAGENT_MODEL"
  timeout --signal=TERM --kill-after=15s 120s opencode run --standalone --auto --archived \
    --format json -s "$SESSION" --model "$MODEL" \
    "Delegate to your 'scout' sub-agent: it must read bench/workload/specs/M000.md and report the module code line. Then reply with SCOUT_OK and the module code it found." \
    > "$DIR/turn-m3.jsonl" 2> "$DIR/turn-m3.err"
  RC3=$?
  M3="$(parse_turn "$DIR/turn-m3.jsonl")"
  SUBEV="$(printf '%s' "$M3" | python3 -c 'import json,sys; d=json.load(sys.stdin); et=d.get("event_types",{}); print(",".join(k for k in et if "subagent" in k.lower() or "agent" in k.lower()) or "none")' 2>/dev/null || echo unknown)"
  emit mechanics "subagent_rc_${RC3}" "\"subagent_events\":\"$SUBEV\",\"scout_model\":\"$SUBAGENT_MODEL\""
  echo "MECHANICS DONE ip=$IP model=$MODEL switch=$SWITCH_MODEL sub=$SUBAGENT_MODEL"
  exit 0
fi

# ------------------------------------------------------------- solo / fanout --
if [ "$VARIANT" = "solo" ] || [ "$VARIANT" = "fanout" ]; then
  DELEG=0
  [ "$VARIANT" = "fanout" ] && { DELEG=1; write_scout "$SUBAGENT_MODEL"; }
  SESSION="ses_e4c_${VARIANT}_${IDX}"
  CUM_IN=0; CUM_OUT=0; TURNS=0; FOUR29=0
  echo "SESSION_START variant=$VARIANT idx=$IDX model=$MODEL budget=$BUDGET_MINUTES gap=$GAP_S ip=$IP scout=$([ $DELEG = 1 ] && echo "$SUBAGENT_MODEL" || echo none)"
  n=1
  while [ "$n" -le "$NTASKS" ]; do
    NOW="$(date +%s)"; ELAPSED=$(( NOW - T0 ))
    if [ "$ELAPSED" -ge "$(( BUDGET_MINUTES * 60 ))" ]; then
      emit session budget_stop "" "\"turns\":$TURNS,\"cum_in\":$CUM_IN,\"cum_out\":$CUM_OUT"
      break
    fi
    S0="$(date +%s)"
    timeout --signal=TERM --kill-after=20s "${TURN_TIMEOUT_S}s" opencode run --standalone --auto \
      --archived --format json -s "$SESSION" --model "$MODEL" "$(task_prompt "$n" "$DELEG")" \
      > "$DIR/turn-${n}.jsonl" 2> "$DIR/turn-${n}.err"
    RC=$?; S1="$(date +%s)"
    M="$(parse_turn "$DIR/turn-${n}.jsonl")"
    FL="$(has_free_limit "$M")"
    read TIN TOUT <<< "$(tok_in_out "$M")"
    CUM_IN=$(( CUM_IN + TIN )); CUM_OUT=$(( CUM_OUT + TOUT )); TURNS=$(( TURNS + 1 ))
    log_row "{\"kind\":\"turn\",\"n\":$n,\"rc\":$RC,\"turn_s\":$(( S1 - S0 )),\"tok_in\":$TIN,\"tok_out\":$TOUT,\"free_limit\":$FL,\"model\":\"$MODEL\",\"variant\":\"$VARIANT\",\"idx\":$IDX}"
    echo "TURN n=$n rc=$RC turn_s=$((S1-S0)) tok_in=$TIN tok_out=$TOUT free_limit=$FL"
    if [ "$FL" = "1" ]; then
      FOUR29=1
      MINUTES_TO_429=$(( ELAPSED / 60 ))
      emit session free_limit "\"turns\":$TURNS,\"minutes_to_429\":$MINUTES_TO_429,\"cum_in\":$CUM_IN,\"cum_out\":$CUM_OUT"
      break
    fi
    n=$(( n + 1 ))
    sleep "$GAP_S"
  done
  if [ "$FOUR29" = "0" ] && [ "$n" -gt "$NTASKS" ]; then
    emit session taskqueue_done "\"turns\":$TURNS,\"cum_in\":$CUM_IN,\"cum_out\":$CUM_OUT"
  fi
  # worklog throughput (files processed per wall-clock minute)
  ENTRIES=$(ls bench/worklog/ 2>/dev/null | grep -c 'entry-' || true)
  emit session summary "\"entries\":${ENTRIES:-0},\"turns\":$TURNS,\"cum_in\":$CUM_IN,\"cum_out\":$CUM_OUT,\"variant\":\"$VARIANT\""
  echo "SESSION DONE variant=$VARIANT turns=$TURNS cum_in=$CUM_IN cum_out=$CUM_OUT entries=${ENTRIES:-0} minutes_to_429=${MINUTES_TO_429:-none}"
  exit 0
fi

# ---------------------------------------------------------------- pool probe --
if [ "$VARIANT" = "pool" ]; then
  # Sustain on MODEL until free-limit, then probe SWITCH_MODEL on the SAME IP.
  SESSION="ses_e4c_pool_${IDX}"
  CUM_IN=0; CUM_OUT=0; TURNS=0
  n=1
  while [ "$n" -le "$NTASKS" ]; do
    NOW="$(date +%s)"; ELAPSED=$(( NOW - T0 ))
    [ "$ELAPSED" -ge "$(( BUDGET_MINUTES * 60 ))" ] && break
    S0="$(date +%s)"
    timeout --signal=TERM --kill-after=20s "${TURN_TIMEOUT_S}s" opencode run --standalone --auto \
      --archived --format json -s "$SESSION" --model "$MODEL" "$(task_prompt "$n" 0)" \
      > "$DIR/turn-${n}.jsonl" 2> "$DIR/turn-${n}.err"
    RC=$?; S1="$(date +%s)"
    M="$(parse_turn "$DIR/turn-${n}.jsonl")"
    FL="$(has_free_limit "$M")"
    read TIN TOUT <<< "$(tok_in_out "$M")"
    CUM_IN=$(( CUM_IN + TIN )); CUM_OUT=$(( CUM_OUT + TOUT )); TURNS=$(( TURNS + 1 ))
    log_row "{\"kind\":\"turn\",\"n\":$n,\"rc\":$RC,\"turn_s\":$(( S1 - S0 )),\"tok_in\":$TIN,\"tok_out\":$TOUT,\"free_limit\":$FL,\"model\":\"$MODEL\",\"variant\":\"pool\",\"idx\":$IDX}"
    echo "POOL-A n=$n rc=$RC turn_s=$((S1-S0)) tok_in=$TIN tok_out=$TOUT free_limit=$FL"
    if [ "$FL" = "1" ]; then
      emit pool primary_dead "\"turns\":$TURNS,\"minutes_to_429\":$(( ELAPSED / 60 )),\"cum_in\":$CUM_IN,\"cum_out\":$CUM_OUT"
      # --- the experiment: same IP, different model family ---
      for probe in 1 2; do
        P0="$(date +%s)"
        timeout --signal=TERM --kill-after=15s 90s opencode run --standalone --auto --archived \
          --format json --model "$SWITCH_MODEL" "Reply with exactly POOL_PROBE_OK_${probe} and nothing else." \
          > "$DIR/probe-${probe}.jsonl" 2> "$DIR/probe-${probe}.err"
        PRC=$?; P1="$(date +%s)"
        PM="$(parse_turn "$DIR/probe-${probe}.jsonl")"
        PFL="$(has_free_limit "$PM")"
        POK="$(grep -c "POOL_PROBE_OK_${probe}" "$DIR/probe-${probe}.jsonl" 2>/dev/null || true)"; POK="${POK:-0}"
        case "$POK" in ""|*[!0-9]*) POK=0;; esac
        emit pool "switch_probe_${probe}" "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$PRC,\"ok_text\":$POK,\"free_limit\":$PFL,\"turn_s\":$(( P1 - P0 ))"
        echo "POOL-B probe=$probe switch=$SWITCH_MODEL rc=$PRC ok_text=$POK free_limit=$PFL"
        sleep 5
      done
      # control: is primary still limited (not a transient)?
      timeout --signal=TERM --kill-after=15s 60s opencode run --standalone --auto --archived \
        --format json --model "$MODEL" "Reply with exactly POOL_CTRL and nothing else." \
        > "$DIR/probe-ctrl.jsonl" 2> "$DIR/probe-ctrl.err"
      CM="$(parse_turn "$DIR/probe-ctrl.jsonl")"
      CFL="$(has_free_limit "$CM")"
      emit pool control "\"model\":\"$MODEL\",\"free_limit\":$CFL"
      echo "POOL-C control primary free_limit=$CFL"
      break
    fi
    n=$(( n + 1 ))
    sleep "$GAP_S"
  done
  echo "POOL DONE turns=$TURNS cum_in=$CUM_IN cum_out=$CUM_OUT"
  exit 0
fi

echo "usage: $0 {mechanics|solo|fanout|pool}" >&2
exit 2
