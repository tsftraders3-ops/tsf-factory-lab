#!/usr/bin/env bash
# e4c_driver.sh — E4c session-scale probe driver (Gen-3.5 rate-limit evidence).
#
# DESIGN v3 (evidence-driven, 2026-12-21): a "real 15-45 min coding session" is
# ONE `opencode run` invocation whose INTERNAL agent tool-loop makes the many
# turns. Wave-1 evidence: every driver-loop `-s` continuation call hit the
# anonymous free-limit monetization gate (13/13 instant 429s) while every
# single-invocation call was clean — so multi-invocation session continuation
# is NOT the production pattern. The sustained load now comes from one long
# agentic task: the model reads the deterministic corpus file by file and
# writes a digest entry per file, until the corpus is done, the budget ends,
# or the provider kills it (minutes-to-429 / tokens-before-429 captured from
# the session event stream).
#
# Variants (arg 1):
#   mechanics — CLI-shape validation (kept for model-acceptance evidence).
#   solo      — ONE sustained single-invocation session on $MODEL until the
#               internal loop hits provider.free-limit or the budget ends.
#   fanout    — same, but the task delegates bulk reads to a read-only scout
#               sub-agent on $SUBAGENT_MODEL (collision + throughput).
#   pool      — solo on $MODEL until free-limit, then immediate single-shot
#               probes of $SWITCH_MODEL on the SAME runner/IP:
#               quota-pool independence measurement.
#
# Env: MODEL (default deepseek #max), SWITCH_MODEL, SUBAGENT_MODEL,
#      BUDGET_MINUTES (50), IDX (0), LABEL (e4c), NTASKS (80),
#      TURN_TIMEOUT_S (3000 — single-invocation budget cap),
#      GAP_S (30 — pool probe spacing only), CORPUS_SEED (17)
# Outputs: /tmp/e4c/session.jsonl (raw), /tmp/e4c/metrics.jsonl (rows).
set -uo pipefail

VARIANT="${1:-}"
# Blind-Critic round-9 (P3): unknown variants fell through every dispatch
# block, printed DRIVER DONE, exited 0, and emitted NO metrics row — a
# typo'd bench matrix left the job green with zero evidence. Fail fast.
case "$VARIANT" in
  mechanics|solo|fanout|pool) ;;
  *) echo "FATAL unknown variant '$VARIANT' (expected mechanics|solo|fanout|pool)" >&2; exit 2 ;;
esac
MODEL="${MODEL:-opencode/deepseek-v4.1-flash-free#max}"
SWITCH_MODEL="${SWITCH_MODEL:-opencode/muse-ember-1.1-free}"
SUBAGENT_MODEL="${SUBAGENT_MODEL:-opencode/muse-ember-1.1-free}"
BUDGET_MINUTES="${BUDGET_MINUTES:-50}"
IDX="${IDX:-0}"
LABEL="${LABEL:-e4c}"
NTASKS="${NTASKS:-80}"  # informational: corpus size
TURN_TIMEOUT_S="${TURN_TIMEOUT_S:-$(( BUDGET_MINUTES * 60 + 240 ))}"
CORPUS_SEED="${CORPUS_SEED:-17}"
GAP_S="${GAP_S:-30}"

DIR=/tmp/e4c
mkdir -p "$DIR"
METRICS="$DIR/metrics.jsonl"
T0="$(date +%s)"

command -v opencode >/dev/null 2>&1 || { echo "FATAL opencode not on PATH" >&2; exit 3; }
IP="$(curl -s -m 10 https://api.ipify.org || echo unavailable)"

log_row() {
  printf '%s\n' "$1" >> "$METRICS"
  echo "ROW $1"
}

emit() { # emit <kind> <status> <extra-json-fragment>
  local kind="$1" status="$2" extra="${3:-}"
  local now elapsed
  now="$(date +%s)"; elapsed=$(( now - T0 ))
  if [ -n "$extra" ]; then
    log_row "{\"kind\":\"$kind\",\"status\":\"$status\",\"elapsed_s\":$elapsed,${extra}}"
  else
    log_row "{\"kind\":\"$kind\",\"status\":\"$status\",\"elapsed_s\":$elapsed}"
  fi
}

parse_session() { # parse_session <jsonl> -> metrics json (single line)
  # Round-12 (P2): parser failure is a DISTINCT status — the silent
  # '{"events":0}' fallback made a crashed parser look like a clean
  # zero-event session (free_limit=0, pool reports no_death).
  python3 "$(dirname "$0")/e4c_parse.py" "$1" 2>/dev/null \
    || echo '{"events":0,"parse_failed":true}'
}

field() { # field <metrics-json> <pyexpr-on-d> -> value
  printf '%s' "$1" | python3 -c "import json,sys; d=json.load(sys.stdin); print($2)" 2>/dev/null || echo ""
}

write_scout() { # write_scout <model>
  # Round-17 (P3): the write is checked end-to-end — temp file + rename,
  # with a size assert. An unwritable dir or a failed heredoc previously
  # echoed success unconditionally (the session ran with NO scout while the
  # bench step stayed green).
  mkdir -p .opencode/agent || { echo "FATAL scout dir creation failed" >&2; return 1; }
  local tmp; tmp="$(mktemp)"
  cat > "$tmp" <<EOF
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
  if [ ! -s "$tmp" ] || ! mv "$tmp" .opencode/agent/scout.md; then
    echo "FATAL scout harness write failed" >&2; rm -f "$tmp"; return 1
  fi
  echo "scout agent written for $1"
}

sustained_prompt() { # sustained_prompt <delegation:0|1>
  local deleg="$1"
  local core="Process the module specs in bench/workload/specs/ IN ORDER (M000.md, M001.md, ... M079.md). For EACH spec: (1) read it fully; (2) append one section to bench/worklog/digest.md with the module code, its 3 most load-bearing constraints, and its invariant IDs; (3) append the line 'done <id>' to bench/worklog/PROGRESS.md. Work strictly sequentially, one spec at a time. Continue until you have processed ALL 80 specs. Do not stop early, do not summarize in bulk, do not skip the file writes. Never modify anything under bench/workload/specs/."
  if [ "$deleg" = "1" ]; then
    core="You have a read-only 'scout' sub-agent available via the subagent tool (it can read files in parallel but cannot edit). WORKFLOW PER SPEC: delegate the reading of the next 4 specs (M00k..M00k+3) to ONE scout spawn and write the 4 digest sections yourself from its report; then append the 4 'done <id>' lines to bench/worklog/PROGRESS.md. $core"
  fi
  printf '%s' "$core"
}

session_summary_row() { # session_summary_row <jsonl> <variant> <extra>
  local jsonl="$1" variant="$2" extra="$3" M
  M="$(parse_session "$jsonl")"
  local FL TIN TOUT TCIN TCOUT TOOLS TOOLSBE EOFFS RETRY
  FL="$(field "$M" "1 if d.get('free_limited') else 0")"; FL="${FL:-0}"
  TIN="$(field "$M" "(d.get('tokens') or {}).get('input',0)")"; TIN="${TIN:-0}"
  TOUT="$(field "$M" "(d.get('tokens') or {}).get('output',0)")"; TOUT="${TOUT:-0}"
  TCIN="$(field "$M" "(d.get('tokens_before_error') or {}).get('input',0)")"; TCIN="${TCIN:-0}"
  TCOUT="$(field "$M" "(d.get('tokens_before_error') or {}).get('output',0)")"; TCOUT="${TCOUT:-0}"
  TOOLS="$(field "$M" "d.get('tool_calls',0)")"; TOOLS="${TOOLS:-0}"
  TOOLSBE="$(field "$M" "d.get('tool_calls_before_error',0)")"; TOOLSBE="${TOOLSBE:-0}"
  EOFFS="$(field "$M" "(d.get('first_error_ms_offset') or 0)/1000.0")"; EOFFS="${EOFFS:-0}"
  RETRY="$(field "$M" "d.get('retry_after_ms')")"
  case "$RETRY" in ""|None|none) RETRY="null";; esac
  log_row "{\"kind\":\"session\",\"variant\":\"$variant\",\"idx\":$IDX,\"model\":\"$MODEL\",\"free_limit\":$FL,\"session_internal_error_s\":$EOFFS,\"tok_in\":$TIN,\"tok_out\":$TOUT,\"tok_in_before_err\":$TCIN,\"tok_out_before_err\":$TCOUT,\"tool_calls\":$TOOLS,\"tool_calls_before_err\":$TOOLSBE,\"retry_after_ms\":$RETRY${extra}}"
}

# ---------------------------------------------------------------- mechanics --
if [ "$VARIANT" = "mechanics" ]; then
  SESSION="ses_e4c_mech_${IDX}"
  timeout --signal=TERM --kill-after=15s 90s opencode run --standalone --auto --archived \
    --format json --model "$MODEL" "Reply with exactly MECH_OK_1 and nothing else." \
    > "$DIR/turn-m1.jsonl" 2> "$DIR/turn-m1.err"
  RC=$?
  # Round-22 (P2): the token is counted from ASSISTANT text only (the raw
  # stream echoes the user prompt as a text part — a crashed turn that
  # merely contains the prompt then passed as usable).
  OK1="$(python3 "$(dirname "$0")/e4c_parse.py" "$DIR/turn-m1.jsonl" 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(1 if "MECH_OK_1" in (d.get("assistant_text_tail") or "") else 0)' || true)"; OK1="${OK1:-0}"
  case "$OK1" in ''|*[!0-9]*) OK1=0;; esac
  emit mechanics "model_accept_rc_${RC}" "\"model\":\"$MODEL\",\"ok_text\":${OK1}"
  if [ "$RC" -ne 0 ] || [ "$OK1" = "0" ]; then
    echo "MECHANICS: model '$MODEL' not usable (rc=$RC ok_text=$OK1)"; tail -3 "$DIR/turn-m1.err" 2>/dev/null
    # Round-11 (P3): the evidence row is emitted above; the JOB must go red
    # so a zero-evidence-green bench leg is impossible.
    exit 1
  fi
  echo "MECHANICS DONE ip=$IP model=$MODEL"
  exit 0
fi

# ------------------------------------------------- solo / fanout / pool core --
# All three are single-invocation sustained sessions now.
DELEG=0
if [ "$VARIANT" = "fanout" ]; then
  DELEG=1
  # Round-18 (P3): a failed scout-harness write fails the leg — the session
  # previously proceeded (no set -e in the caller), prompting delegation to
  # a missing/stale scout while the fanout evidence stayed green.
  write_scout "$SUBAGENT_MODEL" || exit 1
fi
if [ "$VARIANT" = "solo" ] || [ "$VARIANT" = "fanout" ] || [ "$VARIANT" = "pool" ]; then
  # Blind-Critic round-5 (P1): the worklog is PER-RUN — truncated at session
  # start so historical entries never contaminate this run's throughput
  # evidence (entries counts THIS session's unique 'done M' lines only).
  rm -rf bench/worklog
  mkdir -p bench/worklog
  : > bench/worklog/digest.md
  : > bench/worklog/PROGRESS.md
  BASE_ENTRIES=0
  # Blind-Critic round-4: PRE-FLIGHT — a single-shot probe BEFORE committing
  # the session budget distinguishes "pool already exhausted at start" from
  # "session died mid-flight"; the metrics row records the distinction.
  P0T="$(date +%s)"
  timeout --signal=TERM --kill-after=10s 60s opencode run --standalone --auto --archived \
    --format json --model "$MODEL" "Reply with exactly PRE_OK and nothing else." \
    > "$DIR/preflight.jsonl" 2> "$DIR/preflight.err"
  PRC=$?; P1T="$(date +%s)"
  PM="$(parse_session "$DIR/preflight.jsonl")"
  PFL="$(field "$PM" "1 if d.get('free_limited') else 0")"; PFL="${PFL:-0}"
  # Round-22 (P2): assistant-text-only token (the prompt echo passed a
  # crashed preflight before).
  POK="$(python3 "$(dirname "$0")/e4c_parse.py" "$DIR/preflight.jsonl" 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(1 if "PRE_OK" in (d.get("assistant_text_tail") or "") else 0)' || true)"; POK="${POK:-0}"
  case "$POK" in ''|*[!0-9]*) POK=0;; esac
  PRE_EXHAUSTED=0
  if [ "$PFL" = "1" ]; then
    RETRY="$(field "$PM" "d.get('retry_after_ms')")"; case "$RETRY" in ''|None|none) RETRY="null";; esac
    log_row "{\"kind\":\"session\",\"variant\":\"$VARIANT\",\"idx\":$IDX,\"model\":\"$MODEL\",\"status\":\"pre_exhausted\",\"free_limit\":1,\"preflight_rc\":$PRC,\"retry_after_ms\":$RETRY}"
    echo "SESSION_PRE_EXHAUSTED variant=$VARIANT model=$MODEL — pool free-limited at start (retryAfterMs=$RETRY); not burning the session budget"
    emit session pre_exhausted "\"pre_exhausted\":true,\"retry_after_ms\":$RETRY"
    # Blind-Critic round-9 (P2): for the POOL variant, pre-exhaustion at
    # start is THE key independence case — the switch/control probes MUST
    # still run (is the OTHER model's pool alive when the primary's is
    # dead at start?). Exit here only for non-pool variants.
    if [ "$VARIANT" != "pool" ]; then
      exit 0
    fi
    PRE_EXHAUSTED=1
    echo "POOL: primary pool dead at start — proceeding straight to the switch/control sustained probes (the independence measurement)"
  elif [ "$POK" = "0" ]; then
    # round-8: a probe that failed WITHOUT a parsed free-limit event is a
    # preflight FAILURE (timeout/bad model/CLI error) — a distinct status,
    # never miscounted as pool exhaustion.
    emit session preflight_failed "\"preflight_rc\":$PRC,\"ok_text\":$POK"
    echo "SESSION_PREFLIGHT_FAILED variant=$VARIANT model=$MODEL rc=$PRC ok_text=$POK (no free-limit event — CLI/timeout failure)"
    # Round-11 (P3): evidence row emitted; the leg goes red — a CLI/timeout
    # failure mislabeled as a clean run is the zero-evidence-green bug.
    exit 1
  fi
  if [ "$PRE_EXHAUSTED" = "0" ]; then
    emit session preflight_clean "\"pre_rc\":$PRC,\"turn_s\":$(( P1T - P0T ))"
    echo "SESSION_START variant=$VARIANT idx=$IDX model=$MODEL budget=$BUDGET_MINUTES ip=$IP scout=$([ $DELEG = 1 ] && echo "$SUBAGENT_MODEL" || echo none)"
    S_T0="$(date +%s)"
    timeout --signal=TERM --kill-after=30s "$TURN_TIMEOUT_S" \
      opencode run --standalone --auto --archived --format json \
      --model "$MODEL" "$(sustained_prompt "$DELEG")" \
      > "$DIR/session.jsonl" 2> "$DIR/session.err"
    RC=$?
    S_T1="$(date +%s)"
    echo "SESSION_END variant=$VARIANT rc=$RC wall_s=$(( S_T1 - S_T0 ))"
    session_summary_row "$DIR/session.jsonl" "$VARIANT" ""
    # Round-13 (P2): a zero-event/unparseable session or a timeout (rc 124)
    # is a FAILED leg — the evidence row is emitted, then the JOB goes red
    # (the zero-evidence-green class).
    MCHK="$(parse_session "$DIR/session.jsonl")"
    PFCHK="$(field "$MCHK" "1 if d.get('parse_failed') else 0")"; PFCHK="${PFCHK:-0}"
    # Round-14 (P2): a session that ends rc!=0 WITHOUT a parsed free-limit
    # (crash after the first event, truncation) is ALSO a failed leg — it
    # previously emitted free_limit=0 rows and exited 0. An HONEST free-limit
    # exit (parsed free_limited=1) is evidence, not a failure.
    FLCHK="$(field "$MCHK" "1 if d.get('free_limited') else 0")"; FLCHK="${FLCHK:-0}"
    # Round-20 (P2): a TURN_TIMEOUT kill (rc=124) still emits the entries
    # row BEFORE failing the leg — the longest sessions previously lost
    # their throughput evidence at exactly the boundary the evidence is
    # about (pool probes already treat rc=124-with-work as survived-cap).
    if [ "$PFCHK" = "1" ] || [ "$RC" = "124" ] || { [ "$RC" -ne 0 ] && [ "$FLCHK" != "1" ]; }; then
      if [ "$RC" = "124" ] && [ "$PFCHK" != "1" ]; then
        ENTRIES_T="$(python3 - <<'PYX'
import re
try:
    done = set(re.findall(r'^done (M0[0-7][0-9])$', open('bench/worklog/PROGRESS.md').read(), re.M))
    digest = open('bench/worklog/digest.md').read()
    sections = set(re.findall(r'^#+ .*?(M0[0-7][0-9])', digest, re.M))
    print(len(done & sections))
except Exception:
    print(0)
PYX
)"
        emit session timeout_with_work ""entries":${ENTRIES_T:-0},"rc":$RC,"free_limit":${FLCHK:-0},"wall_s":$(( S_T1 - S_T0 ))"
      fi
      echo "SESSION_FAILED variant=$VARIANT rc=$RC parse_failed=$PFCHK free_limited=$FLCHK — evidence row emitted above; failing the leg"
      exit 1
    fi
    # throughput evidence: how many UNIQUE specs got digested
    # (Blind-Critic round-9 P3: plain grep -c counted REPEATS — a model
    # re-writing 'done M000' inflated the evidence without bound.)
    # Round-12 (P2): canonical ID matching — the old ^done M[0-9]* accepted
    # fabricated non-canonical IDs (done M999) beyond the M000-M079 corpus.
    # Round-15 (P2): a 'done' id counts ONLY if its digest SECTION exists —
    # done-lines without digests were counted as completed specs.
    # Round-16 (P2): the section match is HEADING-ONLY — the old union with
    # a bare any-mention regex let one index line listing 'M000 … M079'
    # fabricate full completion with no digest sections at all.
    ENTRIES="$(python3 - <<'PYX'
import re
try:
    done = set(re.findall(r'^done (M0[0-7][0-9])$', open('bench/worklog/PROGRESS.md').read(), re.M))
    digest = open('bench/worklog/digest.md').read()
    sections = set(re.findall(r'^#+ .*?(M0[0-7][0-9])', digest, re.M))
    print(len(done & sections))
except Exception:
    print(0)
PYX
)"; ENTRIES="${ENTRIES:-0}"
    ENTRIES=$(( ENTRIES - BASE_ENTRIES ))
    emit session summary "\"entries\":${ENTRIES},\"wall_s\":$(( S_T1 - S_T0 )),\"rc\":$RC"
    echo "SESSION DONE variant=$VARIANT entries=$ENTRIES wall_s=$((S_T1-S_T0))"
  fi
fi

# ---------------------------------------------------------------- pool probe --
if [ "$VARIANT" = "pool" ]; then
  # The experiment (Blind-Critic round-2 redesign): after the primary's
  # free-limit death, probe the OTHER allowlist family on the SAME runner/IP
  # with the SAME SUSTAINED-SESSION SHAPE that killed the primary —
  # single-shot probes are the invocation shape that measurably does NOT
  # free-limit, so they cannot support a pool-independence conclusion.
  # Round-9 (P2): PRE_EXHAUSTED runs (primary pool dead AT START) enter this
  # path too — the pre-exhausted row is already recorded and the switch/
  # control probes are exactly the independence measurement.
  if [ "$PRE_EXHAUSTED" = "1" ]; then
    FL=1  # the primary pool's death IS the preflight's free-limit
    echo "POOL: entering probes after PRE-EXHAUSTION (primary=$MODEL dead at start)"
  else
    # Round-17 (P2): the unreachable parse_failed branch is REMOVED — the
    # main-session guard above already fails the leg on parse_failed/rc!=0
    # before the pool block ever runs (dead code since round-16).
    M="$(parse_session "$DIR/session.jsonl")"
    FL="$(field "$M" "1 if d.get('free_limited') else 0")"; FL="${FL:-0}"
  fi
  if [ "$FL" = "1" ]; then
    echo "POOL: primary died free-limited; sustained-probing $SWITCH_MODEL on same IP"
    sleep "$GAP_S"
    # Blind-Critic round-10 (P2): fresh worklog PER PHASE — the switch and
    # control probes must start from the SAME empty state the primary did
    # (the shared inherited PROGRESS.md let a model skip already-done specs
    # and contaminated the independence measurement).
    rm -rf bench/worklog
    mkdir -p bench/worklog
    : > bench/worklog/digest.md
    : > bench/worklog/PROGRESS.md
    # switch-model sustained probe (same task shape, short budget)
    S0="$(date +%s)"
    timeout --signal=TERM --kill-after=20s 300s \
      opencode run --standalone --auto --archived --format json \
      --model "$SWITCH_MODEL" "$(sustained_prompt 0)" \
      > "$DIR/probe-switch.jsonl" 2> "$DIR/probe-switch.err"
    SRC=$?; S1="$(date +%s)"
    SM="$(parse_session "$DIR/probe-switch.jsonl")"
    # Round-15 (P1): a probe-level parse failure / timeout is a FAILED leg —
    # a truncated probe parsed to free_limit=0/tok_in=0 was previously
    # indistinguishable from a live pool and the driver exited 0.
    # Round-16 (P2): a CRASHED probe (rc != 0, no free-limit event, events
    # > 0 — CLI/model failure after the first event) is ALSO a failed leg —
    # the main-session guard above already applied this rule; a probe must
    # not manufacture pool-independence evidence from a crash.
    # Round-17 (P2): classify by WORK EVIDENCE, not rc alone — a probe still
    # working at the 300s cap (rc=124) with real events/tools is
    # 'survived-to-cap' = the pool is ALIVE for that model (evidence row,
    # green leg); rc=0 with NO meaningful work is inconclusive (fail).
    SPF="$(field "$SM" "1 if d.get('parse_failed') else 0")"; SPF="${SPF:-0}"
    SEV="$(field "$SM" "d.get('events',0)")"; SEV="${SEV:-0}"
    SFL="$(field "$SM" "1 if d.get('free_limited') else 0")"; SFL="${SFL:-0}"
    STOOLS="$(field "$SM" "d.get('tool_calls',0)")"; STOOLS="${STOOLS:-0}"
    WORK=0; { [ "$SEV" -ge 3 ] || [ "$STOOLS" -ge 2 ]; } && WORK=1
    if [ "$SPF" = "1" ] || [ "$SEV" = "0" ]; then
      emit pool switch_probe_failed "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$SRC,\"parse_failed\":$SPF,\"events\":$SEV,\"free_limit\":$SFL"
      echo "POOL-B FAILED switch probe rc=$SRC parse_failed=$SPF events=$SEV free_limit=$SFL — failing the leg"
      exit 1
    elif [ "$SRC" = "124" ] && [ "$WORK" = "1" ] && [ "$SFL" != "1" ]; then
      emit pool switch_survived_cap "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$SRC,\"events\":$SEV,\"tool_calls\":$STOOLS,\"free_limit\":$SFL,\"turn_s\":$(( S1 - S0 ))"
      echo "POOL-B switch probe SURVIVED the 300s cap (rc=124, ${SEV} events, ${STOOLS} tool calls, free_limit=$SFL) — pool ALIVE for $SWITCH_MODEL"
    elif [ "$SRC" -ne 0 ] && [ "$SFL" != "1" ]; then
      emit pool switch_probe_failed "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$SRC,\"parse_failed\":$SPF,\"events\":$SEV,\"free_limit\":$SFL"
      echo "POOL-B FAILED switch probe rc=$SRC parse_failed=$SPF events=$SEV free_limit=$SFL — failing the leg"
      exit 1
    elif [ "$WORK" = "0" ]; then
      emit pool switch_probe_inconclusive "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$SRC,\"events\":$SEV,\"tool_calls\":$STOOLS,\"free_limit\":$SFL"
      echo "POOL-B INCONCLUSIVE switch probe rc=$SRC events=$SEV tool_calls=$STOOLS — negligible work evidence, failing the leg"
      exit 1
    fi
    STIN="$(field "$SM" "(d.get('tokens') or {}).get('input',0)")"; STIN="${STIN:-0}"
    STOOLS="$(field "$SM" "d.get('tool_calls',0)")"; STOOLS="${STOOLS:-0}"
    emit pool switch_sustained_probe "\"switch_model\":\"$SWITCH_MODEL\",\"rc\":$SRC,\"free_limit\":$SFL,\"tok_in\":$STIN,\"tool_calls\":$STOOLS,\"turn_s\":$(( S1 - S0 ))"
    echo "POOL-B sustained switch=$SWITCH_MODEL rc=$SRC free_limit=$SFL tok_in=$STIN tools=$STOOLS turn_s=$((S1-S0))"
    sleep "$GAP_S"
    # round-10 (P2): fresh worklog for the control probe too.
    rm -rf bench/worklog
    mkdir -p bench/worklog
    : > bench/worklog/digest.md
    : > bench/worklog/PROGRESS.md
    # control: the SAME sustained shape on the SAME model that died — a clean
    # control here (free_limit=1) shows the sustained shape still trips for the
    # dead pool, making a clean switch probe genuinely informative.
    C0="$(date +%s)"
    timeout --signal=TERM --kill-after=20s 300s \
      opencode run --standalone --auto --archived --format json \
      --model "$MODEL" "$(sustained_prompt 0)" \
      > "$DIR/probe-ctrl.jsonl" 2> "$DIR/probe-ctrl.err"
    CRC=$?; C1="$(date +%s)"
    CM="$(parse_session "$DIR/probe-ctrl.jsonl")"
    # Round-15 (P1): same parse/timeout guard for the control probe.
    # Round-16 (P2): same crashed-probe rule as the switch probe.
    # Round-17 (P2): same WORK-EVIDENCE classification — rc=124 with real
    # events = survived-to-cap (pool ALIVE evidence); negligible work =
    # inconclusive (fail).
    CPF="$(field "$CM" "1 if d.get('parse_failed') else 0")"; CPF="${CPF:-0}"
    CEV="$(field "$CM" "d.get('events',0)")"; CEV="${CEV:-0}"
    CFL="$(field "$CM" "1 if d.get('free_limited') else 0")"; CFL="${CFL:-0}"
    CTOOLS="$(field "$CM" "d.get('tool_calls',0)")"; CTOOLS="${CTOOLS:-0}"
    CWORK=0; { [ "$CEV" -ge 3 ] || [ "$CTOOLS" -ge 2 ]; } && CWORK=1
    if [ "$CPF" = "1" ] || [ "$CEV" = "0" ]; then
      emit pool control_probe_failed "\"model\":\"$MODEL\",\"rc\":$CRC,\"parse_failed\":$CPF,\"events\":$CEV,\"free_limit\":$CFL"
      echo "POOL-C FAILED control probe rc=$CRC parse_failed=$CPF events=$CEV free_limit=$CFL — failing the leg"
      exit 1
    elif [ "$CRC" = "124" ] && [ "$CWORK" = "1" ] && [ "$CFL" != "1" ]; then
      emit pool control_survived_cap "\"model\":\"$MODEL\",\"rc\":$CRC,\"events\":$CEV,\"tool_calls\":$CTOOLS,\"free_limit\":$CFL,\"turn_s\":$(( C1 - C0 ))"
      echo "POOL-C control probe SURVIVED the 300s cap (rc=124, ${CEV} events, free_limit=$CFL) — pool ALIVE for $MODEL (unexpected for a dead pool — evidence recorded)"
    elif [ "$CRC" -ne 0 ] && [ "$CFL" != "1" ]; then
      emit pool control_probe_failed "\"model\":\"$MODEL\",\"rc\":$CRC,\"parse_failed\":$CPF,\"events\":$CEV,\"free_limit\":$CFL"
      echo "POOL-C FAILED control probe rc=$CRC parse_failed=$CPF events=$CEV free_limit=$CFL — failing the leg"
      exit 1
    elif [ "$CWORK" = "0" ]; then
      emit pool control_probe_inconclusive "\"model\":\"$MODEL\",\"rc\":$CRC,\"events\":$CEV,\"tool_calls\":$CTOOLS,\"free_limit\":$CFL"
      echo "POOL-C INCONCLUSIVE control probe rc=$CRC events=$CEV tool_calls=$CTOOLS — negligible work evidence, failing the leg"
      exit 1
    fi
    CTIN="$(field "$CM" "(d.get('tokens') or {}).get('input',0)")"; CTIN="${CTIN:-0}"
    emit pool control_sustained "\"model\":\"$MODEL\",\"rc\":$CRC,\"free_limit\":$CFL,\"tok_in\":$CTIN,\"turn_s\":$(( C1 - C0 ))"
    echo "POOL-C sustained control $MODEL rc=$CRC free_limit=$CFL tok_in=$CTIN"
  else
    echo "POOL: primary survived budget without free-limit (no death to probe)"
    emit pool no_death "\"primary\":\"$MODEL\""
  fi
fi

echo "DRIVER DONE variant=$VARIANT"
exit 0
