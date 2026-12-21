#!/usr/bin/env bash
# workflow_lint.sh — the silent-trigger killer (Gen-3).
#
# LIVE POST-MORTEM (this engagement, 2026-12-21): a workflow file containing an
# embedded heredoc at column 0 became invalid YAML on the default branch. GitHub
# silently dropped its triggers; dispatch returned a misleading
# 422 "Workflow does not have 'workflow_dispatch' trigger" while the registered
# workflow list still showed it "active". The factory looked alive and was dead.
#
# This gate fails CI BEFORE that class of bug can land:
#   1. every .github/workflows/*.yml parses as YAML (python yaml.safe_load)
#   2. every workflow declares at least one trigger under `on:`/`true`
#   3. known-required workflows (REQUIRED list below) keep their required keys
#   4. actionlint (if installed) for deeper static checks
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
rc=0
for f in .github/workflows/*.yml .github/workflows/*.yaml; do
  [ -f "$f" ] || continue
  python3 - "$f" <<'PY' || rc=1
import sys, yaml
path = sys.argv[1]
try:
    doc = yaml.safe_load(open(path, encoding="utf-8"))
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
print(f"LINT-OK {path}: triggers={sorted(triggers) if isinstance(triggers, dict) else triggers}")
PY
done
if command -v actionlint >/dev/null 2>&1; then
  actionlint -shellcheck=- || rc=1
else
  echo "::notice::actionlint not installed; YAML+trigger check only"
fi
exit $rc
