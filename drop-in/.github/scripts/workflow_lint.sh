#!/usr/bin/env bash
# workflow_lint.sh — the silent-trigger killer (Gen-3.5, Blind-Critic-hardened).
#
# LIVE POST-MORTEM (this engagement, 2026-12-21): a workflow file containing an
# embedded heredoc at column 0 became invalid YAML on the default branch. GitHub
# silently dropped its triggers; dispatch returned a misleading
# 422 "Workflow does not have 'workflow_dispatch' trigger" while the registered
# workflow list still showed it "active". The factory looked alive and was dead.
#
# Blind-Critic round-1 fix: "mapping + some trigger" is NOT enough. This gate
# now checks structure, not just existence:
#   1. every .github/workflows/*.yml parses as YAML (duplicate-key detection on)
#   2. declares at least one trigger under `on:`/`true`
#   3. `jobs` is a mapping of jobs each with runs-on and steps (or uses)
#   4. every cron expression has 5-6 fields with sane-ish fields
#   5. REQUIRED workflows (the factory's critical files) exist and keep their
#      workflow_dispatch trigger
#   6. actionlint (if installed) for deeper static checks
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
rc=0
for f in .github/workflows/*.yml .github/workflows/*.yaml; do
  [ -f "$f" ] || continue
  python3 - "$f" <<'PY' || rc=1
import re, sys
import yaml

path = sys.argv[1]

class NoDuplicateKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark)
            seen.add(key)
        return super().construct_mapping(node, deep=deep)

try:
    doc = yaml.load(open(path, encoding="utf-8"), Loader=NoDuplicateKeyLoader)
except Exception as e:
    print(f"LINT-FAIL {path}: invalid YAML: {e}")
    sys.exit(1)
if not isinstance(doc, dict):
    print(f"LINT-FAIL {path}: not a mapping")
    sys.exit(1)
triggers = doc.get("on") or doc.get(True) or doc.get("true")
if not triggers:
    print(f"LINT-FAIL {path}: no triggers under 'on:'")
    sys.exit(1)
jobs = doc.get("jobs")
if not isinstance(jobs, dict) or not jobs:
    print(f"LINT-FAIL {path}: jobs must be a non-empty mapping")
    sys.exit(1)
for name, job in jobs.items():
    if not isinstance(job, dict):
        print(f"LINT-FAIL {path}: job '{name}' is not a mapping")
        sys.exit(1)
    if "uses" not in job and "runs-on" not in job:
        print(f"LINT-FAIL {path}: job '{name}' has neither 'runs-on' nor 'uses'")
        sys.exit(1)
    steps = job.get("steps")
    if "uses" not in job:
        # Blind-Critic round-4: a runs-on job with NO steps is a silently
        # dead no-op workflow — required, not optional.
        if not isinstance(steps, list) or not steps:
            print(f"LINT-FAIL {path}: job '{name}' has no steps (dead/no-op job)")
            sys.exit(1)
    if steps is not None and not isinstance(steps, list):
        print(f"LINT-FAIL {path}: job '{name}' steps must be a list")
        sys.exit(1)
# cron validation (Blind-Critic round-5): GitHub schedules are FIVE fields
# with range checks; * / , - and numeric values only.
schedules = []
if isinstance(triggers, dict) and isinstance(triggers.get("schedule"), list):
    for s in triggers["schedule"]:
        if not isinstance(s, dict) or "cron" not in s:
            print(f"LINT-FAIL {path}: schedule entry is not a mapping with a 'cron' key: {s!r}")
            sys.exit(1)
        schedules.append(s.get("cron", ""))
RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 6)]
for cron in schedules:
    fields = cron.split()
    if len(fields) != 5:
        print(f"LINT-FAIL {path}: cron '{cron}' has {len(fields)} fields (GitHub needs exactly 5)")
        sys.exit(1)
    for idx, (lo, hi) in enumerate(RANGES):
        for part in fields[idx].split(","):
            # Blind-Critic round-7: full part grammar base[-end][/step],
            # every bound AND the step validated.
            if not re.fullmatch(r"(?:\*|\d+(?:-\d+)?)(?:/\d+)?", part):
                print(f"LINT-FAIL {path}: cron '{cron}' field {idx + 1} malformed: '{part}'")
                sys.exit(1)
            if part == "*":
                continue
            base_step = part.split("/")
            if len(base_step) == 2:
                if int(base_step[1]) < 1:
                    print(f"LINT-FAIL {path}: cron '{cron}' field {idx + 1} step < 1: '{part}'")
                    sys.exit(1)
                if base_step[0] == "*":
                    continue  # */N is valid for any N >= 1
            bounds = base_step[0].split("-")
            v1 = int(bounds[0]); v2 = int(bounds[-1])
            if not (lo <= v1 <= hi) or not (lo <= v2 <= hi) or v1 > v2:
                print(f"LINT-FAIL {path}: cron '{cron}' field {idx + 1} out of range ({lo}-{hi}): '{part}'")
                sys.exit(1)
# runs-on must be non-empty; every step must have run or uses
for name, job in jobs.items():
    runs_on = job.get("runs-on")
    if "uses" not in job and (not runs_on or not isinstance(runs_on, (str, list)) or (isinstance(runs_on, list) and not runs_on)):
        print(f"LINT-FAIL {path}: job '{name}' has empty/invalid runs-on")
        sys.exit(1)
    for st in job.get("steps", []) or []:
        if not isinstance(st, dict) or not (st.get("run") or st.get("uses")):
            print(f"LINT-FAIL {path}: job '{name}' has a step without run/uses")
            sys.exit(1)
print(f"LINT-OK {path}: triggers={sorted(triggers) if isinstance(triggers, dict) else triggers} jobs={len(jobs)} crons={len(schedules)}")
PY
done

# REQUIRED workflows must exist and be dispatchable (config-driven, not vibes)
REQUIRED="${REQUIRED_WORKFLOWS-.github/workflows/opencode-worker-v3.yml .github/workflows/opencode-orchestrator-v3.yml}"
for wf in $REQUIRED; do
  if [ ! -f "$wf" ]; then
    echo "LINT-FAIL: REQUIRED workflow missing: $wf"
    rc=1
  else
    python3 - "$wf" <<'PY' || rc=1
import sys, yaml
path = sys.argv[1]
doc = yaml.safe_load(open(path, encoding="utf-8"))
triggers = doc.get("on") or doc.get(True) or {}
has_dispatch = "workflow_dispatch" in (triggers if isinstance(triggers, dict) else {})
if not has_dispatch:
    print(f"LINT-FAIL {path}: REQUIRED workflow lost workflow_dispatch trigger")
    sys.exit(1)
print(f"LINT-OK {path}: REQUIRED + dispatchable")
PY
  fi
done

if command -v actionlint >/dev/null 2>&1; then
  actionlint -shellcheck=- || rc=1
else
  echo "::notice::actionlint not installed; YAML+trigger+structure+REQUIRED+cron checks applied (actionlint optional bonus)"
fi
exit $rc
