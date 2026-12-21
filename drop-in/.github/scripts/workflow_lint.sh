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
# Blind-Critic round-9 (P2): any truthy `on:` value passed the gate — a
# misspelled trigger (`schdule:`) was green. Triggers are now validated
# against the KNOWN GitHub trigger-key whitelist (fail-closed on unknown
# keys), list/string forms are normalized, and the REQUIRED re-check
# handles list-form `on: [workflow_dispatch]` without false-failing.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
rc=0
for f in .github/workflows/*.yml .github/workflows/*.yaml; do
  [ -f "$f" ] || continue
  python3 -I - "$f" <<'PY' || rc=1
import re, sys
import yaml

path = sys.argv[1]

# Blind-Critic round-9 (P2): the KNOWN GitHub event triggers — any `on:` key
# outside this set is a misspelling (schdule/woekflow_dispatch/...) that
# silently kills the real trigger. Fail closed.
KNOWN_TRIGGERS = {
    "push", "pull_request", "pull_request_target", "pull_request_review",
    "pull_request_review_comment", "workflow_dispatch", "schedule",
    "workflow_run", "repository_dispatch", "issues", "issue_comment",
    "release", "create", "delete", "deployment", "deployment_status",
    "fork", "page_build", "public", "status", "watch", "check_run",
    "check_suite", "discussion", "discussion_comment", "label",
    "milestone", "project", "projects_v2_item", "registry_package",
    "merge_group", "merge_queue", "workflow_call", "gollum", "member",
    "branch_protection_rule",
    "team", "org_block", "project_card", "project_column",
    "repository_vulnerability_alert", "security_and_analysis",
}

def normalize_triggers(raw):
    """-> (trigger_dict, error). Accepts dict / list / string trigger forms;
    every key must be a KNOWN trigger. Returns a dict for downstream checks."""
    if isinstance(raw, dict):
        for k in raw:
            if k not in KNOWN_TRIGGERS:
                return None, f"unknown trigger key {k!r} (misspelled? not a GitHub event)"
        # Round-13 (P2): trigger VALUES must be null or a mapping (schedule:
        # a non-empty list) — `workflow_dispatch: "junk"` or `push: 123` pass
        # the key check while GitHub rejects the workflow and silently drops
        # its triggers.
        for k, v in raw.items():
            if v is None:
                continue
            if k == "schedule":
                if not isinstance(v, list) or not v:
                    return None, f"schedule trigger must be a non-empty list (got {v!r})"
                continue
            if not isinstance(v, dict):
                return None, f"trigger '{k}' value must be null or a mapping (got {type(v).__name__})"
        return raw, None
    if isinstance(raw, list):
        for k in raw:
            if not isinstance(k, str) or k not in KNOWN_TRIGGERS:
                return None, f"unknown trigger {k!r} (misspelled? not a GitHub event)"
        return {k: None for k in raw}, None
    if isinstance(raw, str):
        if raw not in KNOWN_TRIGGERS:
            return None, f"unknown trigger {raw!r} (misspelled? not a GitHub event)"
        return {raw: None}, None
    return None, f"trigger value must be a mapping/list/known event, got {type(raw).__name__}"

class NoDuplicateKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        seen = {}
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            # Round-20 (P2): YAML-1.1 `on:` parses to boolean True and a
            # quoted "on" parses to the string — the OLD duplicate check
            # treated them as DISTINCT keys, so a file carrying both passed
            # the lint while GitHub's YAML-1.2 parser sees duplicate keys
            # and silently drops the workflow. True and "on"/"on" normalize
            # to the same bucket.
            norm = "on" if (key is True or key == "on" or key == "true") else key
            if norm in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate normalized trigger key {key!r} (collides with {seen[norm]!r})", key_node.start_mark)
            seen[norm] = key
        return super().construct_mapping(node, deep=deep)

try:
    doc = yaml.load(open(path, encoding="utf-8"), Loader=NoDuplicateKeyLoader)
except Exception as e:
    print(f"LINT-FAIL {path}: invalid YAML: {e}")
    sys.exit(1)
if not isinstance(doc, dict):
    print(f"LINT-FAIL {path}: not a mapping")
    sys.exit(1)
# Round-11 (P2): a quoted "true": key is NOT a trigger (GitHub's YAML parses
# bare `on:` as boolean True; the string "true" is a different key) — only
# "on" and the boolean True key are real.
triggers = doc.get("on") or doc.get(True)
if not triggers:
    print(f"LINT-FAIL {path}: no triggers under 'on:'")
    sys.exit(1)
triggers, terr = normalize_triggers(triggers)
if terr:
    print(f"LINT-FAIL {path}: {terr}")
    sys.exit(1)
# round-9: `schedule:` must be a LIST of {cron: ...} entries — a string or
# dict-shaped schedule silently validated zero crons before.
# Round-12 (P2): the list must also be NON-EMPTY with at least one cron —
# `schedule: []` lints green with zero crons while GitHub never fires it.
if "schedule" in triggers and not isinstance(triggers["schedule"], list):
    print(f"LINT-FAIL {path}: schedule trigger must be a list of cron entries, got {type(triggers['schedule']).__name__}")
    sys.exit(1)
if "schedule" in triggers and isinstance(triggers["schedule"], list) and not triggers["schedule"]:
    print(f"LINT-FAIL {path}: schedule trigger is an EMPTY list (zero crons — GitHub never fires it; the silent-dead-trigger class)")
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
    # Round-11 (P2): `uses` combined with runs-on/steps is INVALID on GitHub
    # (reusable-workflow jobs define neither) — the workflow would be
    # silently dropped, the exact failure class this lint kills.
    if "uses" in job and ("runs-on" in job or "steps" in job):
        print(f"LINT-FAIL {path}: job '{name}' combines 'uses' with runs-on/steps (invalid on GitHub — the workflow would be dropped)")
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
RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]  # round-13 (P3): day-of-week 0-7 (7=Sunday, GitHub-valid)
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
# Round-17 (P2): the checks were PRESENCE-only — `uses: ""`, `uses: 123`,
# `run: 42`, `runs-on: [""]` all linted green while the valid GitHub form
# `runs-on: {group: ..., labels: [...]}` was REJECTED (a silently dead
# workflow passes, or a valid one stalls the factory at the lint).
def _valid_runs_on(ro):
    if isinstance(ro, str):
        return bool(ro.strip())
    if isinstance(ro, list):
        return bool(ro) and all(isinstance(t, str) and t.strip() for t in ro)
    if isinstance(ro, dict):
        g = ro.get("group")
        labels = ro.get("labels", [])
        return (isinstance(g, str) and bool(g.strip())) and (
            labels is None
            or (isinstance(labels, list)
                and all(isinstance(t, str) and t.strip() for t in labels)))
    return False
for name, job in jobs.items():
    runs_on = job.get("runs-on")
    # Round-18 (P2): job-level `uses` is TYPE-checked — `uses: 123` (or an
    # empty string) previously linted green while GitHub rejects it and
    # silently drops the workflow (the exact dead-workflow class this gate
    # exists to kill).
    ju = job.get("uses")
    if ju is not None and not (isinstance(ju, str) and ju.strip()):
        print(f"LINT-FAIL {path}: job '{name}' uses must be a non-empty string (got {ju!r})")
        sys.exit(1)
    if "uses" not in job and not _valid_runs_on(runs_on):
        print(f"LINT-FAIL {path}: job '{name}' has empty/invalid runs-on (string, list of non-empty strings, or {{group, labels}})")
        sys.exit(1)
    for st in job.get("steps", []) or []:
        # Round-22 (P3): the type check runs BEFORE the .get calls — a
        # scalar step raised AttributeError instead of the LINT-FAIL.
        if not isinstance(st, dict):
            print(f"LINT-FAIL {path}: job '{name}' has a non-mapping step")
            sys.exit(1)
        r, u = st.get("run"), st.get("uses")
        if r is not None and not (isinstance(r, str) and r.strip()):
            print(f"LINT-FAIL {path}: job '{name}' step run must be a non-empty string (got {r!r})")
            sys.exit(1)
        if u is not None and not (isinstance(u, str) and u.strip()):
            print(f"LINT-FAIL {path}: job '{name}' step uses must be a non-empty string (got {u!r})")
            sys.exit(1)
        if r is None and u is None:
            print(f"LINT-FAIL {path}: job '{name}' has a step without run/uses")
            sys.exit(1)
        # Round-18 (P2): a step carrying BOTH run and uses is invalid for
        # GitHub (the workflow is rejected at registration) — the lint
        # previously passed it.
        if r is not None and u is not None:
            print(f"LINT-FAIL {path}: job '{name}' step carries BOTH run and uses — GitHub invalidates the workflow")
            sys.exit(1)
# Round-19 (P2): dead-cron detection — never-firing schedules such as
# '0 0 30 2 *' (Feb 30) or '0 0 31 4 *' (Apr 31) previously linted green
# (per-field range checks only), the exact silent-dead-trigger class this
# gate exists to kill. Vixie OR-semantics: when BOTH day-of-month and
# day-of-week are restricted, either may match; a cron with ZERO matching
# dates over a 4-year leap cycle is rejected.
def _cron_matches_any(cron):
    fields = cron.split()
    if len(fields) != 5:
        return True
    mi, ho, dom, mon, dow = fields

    def _expands(part, lo, hi):
        out = set()
        for seg in part.split(","):
            base, _, step_s = seg.partition("/")
            step = max(int(step_s), 1) if step_s else 1
            if base == "*":
                cur, end = lo, hi
            else:
                b, _, e = base.partition("-")
                cur = int(b)
                end = int(e) if e else cur
            while cur <= end:
                if lo <= cur <= hi:
                    out.add(cur)
                cur += step
        return out

    mins = _expands(mi, 0, 59)
    hours = _expands(ho, 0, 23)
    doms = _expands(dom, 1, 31)
    mons = _expands(mon, 1, 12)
    dows = _expands(dow, 0, 7)
    # Round-20 (P2): cron dow 7 is a VALID Sunday alias — map 7->0 before
    # the Python-weekday comparison (py_dow only yields 0-6).
    if 7 in dows:
        dows.add(0)
        dows.discard(7)
    dom_star = dom == "*"
    dow_star = dow == "*"
    import datetime as _dt
    day0 = _dt.date(2024, 1, 1)
    for i in range(1461):  # 4 years incl. one leap day
        d = day0 + _dt.timedelta(days=i)
        dom_ok = (d.day in doms) if not dom_star else True
        # GitHub dow: 0=Sunday. Python weekday(): 0=Monday -> Sunday=6.
        py_dow = (d.weekday() + 1) % 7
        dow_ok = (py_dow in dows) if not dow_star else True
        day_ok = (dom_ok or dow_ok) if (not dom_star and not dow_star) else (dom_ok and dow_ok)
        if d.month in mons and day_ok:
            return True
    return False

for cron in schedules:
    if not _cron_matches_any(cron):
        print(f"LINT-FAIL {path}: cron '{cron}' has ZERO matching dates in a 4-year cycle — a silent dead trigger")
        sys.exit(1)

# Round-21 (P0): single-brace `if: ${ ... }` expressions (a typo class that
# is either a registration parse error or a literal truthy string — dead
# gating) are rejected BEFORE GitHub ever sees them.
for name, job in jobs.items():
    # Round-22 (P2): the single-brace check covers JOB-LEVEL if too — the
    # gating-critical form in the publish/cleanup jobs of these workflows.
    jcond = job.get("if")
    if isinstance(jcond, str) and re.search(r"\$\{(?!\{)", jcond):
        print(f"LINT-FAIL {path}: job '{name}' has a single-brace if expression: {jcond!r} — must be a double-brace expression or a bare expression")
        sys.exit(1)
    for st in job.get("steps", []) or []:
        if not isinstance(st, dict):
            continue
        cond = st.get("if")
        if isinstance(cond, str) and re.search(r"\$\{(?!\{)", cond):
            print(f"LINT-FAIL {path}: job '{name}' step '{st.get('name','?')}' has a single-brace if expression: {cond!r} — must be a double-brace expression or a bare expression")
            sys.exit(1)

print(f"LINT-OK {path}: triggers={sorted(triggers) if isinstance(triggers, dict) else triggers} jobs={len(jobs)} crons={len(schedules)}")
PY
done

# REQUIRED workflows must exist and be dispatchable (config-driven, not vibes)
# Round-11 (P2): factory-hygiene joins the REQUIRED list, and every REQUIRED
# factory workflow must keep BOTH its workflow_dispatch AND its schedule
# triggers — hygiene losing triggers (or a worker losing its whole schedule
# block while keeping dispatch) previously passed lint green while the
# nightly/scheduled factory silently stopped.
REQUIRED="${REQUIRED_WORKFLOWS:-.github/workflows/opencode-worker-v3.yml .github/workflows/opencode-orchestrator-v3.yml .github/workflows/factory-hygiene.yml}"
# Round-14 (P2): a SET-BUT-EMPTY REQUIRED_WORKFLOWS (dash, not :-, form)
# silently disabled the required-workflow gate entirely.
if [ -z "$REQUIRED" ]; then
  echo "LINT-FAIL: REQUIRED_WORKFLOWS resolved to an empty list — the required-workflow gate is disabled; refusing to pass"
  exit 1
fi
# Round-21 (P3): whitespace-only values (" ") previously passed the -z
# check and iterated zero times — green with the gate silently disabled.
if ! printf '%s' "$REQUIRED" | grep -q '[^[:space:]]'; then
  echo "LINT-FAIL: REQUIRED_WORKFLOWS is whitespace-only — the required-workflow gate is disabled; refusing to pass"
  exit 1
fi
for wf in $REQUIRED; do
  if [ ! -f "$wf" ]; then
    echo "LINT-FAIL: REQUIRED workflow missing: $wf"
    rc=1
  else
    python3 -I - "$wf" <<'PY' || rc=1
import sys, yaml
path = sys.argv[1]
doc = yaml.safe_load(open(path, encoding="utf-8"))
triggers = doc.get("on") or doc.get(True) or {}
# round-9: list-form `on: [workflow_dispatch]` is valid GitHub syntax —
# normalize before the membership check so it does not false-fail.
if isinstance(triggers, list):
    has_dispatch = "workflow_dispatch" in triggers
elif isinstance(triggers, str):
    has_dispatch = triggers == "workflow_dispatch"
else:
    has_dispatch = "workflow_dispatch" in (triggers or {})
if not has_dispatch:
    print(f"LINT-FAIL {path}: REQUIRED workflow lost workflow_dispatch trigger")
    sys.exit(1)
has_schedule = ((triggers or {}).get("schedule") is not None) if isinstance(triggers, dict) else ("schedule" in triggers if isinstance(triggers, list) else False)
if not has_schedule:
    print(f"LINT-FAIL {path}: REQUIRED factory workflow lost its schedule trigger (nightly/scheduled factory would silently stop)")
    sys.exit(1)
print(f"LINT-OK {path}: REQUIRED + dispatchable + scheduled")
PY
  fi
done

if command -v actionlint >/dev/null 2>&1; then
  actionlint -shellcheck=- || rc=1
else
  echo "::notice::actionlint not installed; YAML+trigger+structure+REQUIRED+cron checks applied (actionlint optional bonus)"
fi
exit $rc
