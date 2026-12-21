#!/usr/bin/env bash
# lint_e4c.sh — validate E4c harness files before dispatch.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)" || exit 2
rc=0

python3 - <<'PY' || rc=1
import yaml
doc = yaml.safe_load(open('.github/workflows/bench-opencode-load.yml', encoding='utf-8'))
on = doc.get(True) or doc.get('on')
assert on and 'workflow_dispatch' in on, 'missing workflow_dispatch trigger'
j = doc['jobs']['session']
assert '${{ matrix.variant.v }}' in j['name'], 'job name must reference matrix'
assert 'fromJSON(inputs.variants)' in str(j['strategy']['matrix']['variant']), 'matrix from input'
assert 'bench/e4c_driver.sh' in str(j['steps'][4]['run']), 'driver must be external script'
print('YAML-OK bench-opencode-load.yml (E4c re-tune)')
PY

bash -n bench/e4c_driver.sh && echo "bash-OK bench/e4c_driver.sh" || rc=1
python3 -m py_compile bench/e4c_corpus.py bench/e4c_parse.py && echo "py-OK corpus+parse" || rc=1

# corpus determinism: two runs, same seed -> identical content hash
H1="$(python3 bench/e4c_corpus.py 80 17 --out /tmp/e4c_lint_1 >/dev/null && sha256sum /tmp/e4c_lint_1/specs/M004.md | cut -d' ' -f1)"
H2="$(python3 bench/e4c_corpus.py 80 17 --out /tmp/e4c_lint_2 >/dev/null && sha256sum /tmp/e4c_lint_2/specs/M004.md | cut -d' ' -f1)"
[ "$H1" = "$H2" ] && echo "corpus-determinism-OK ($H1)" || { echo "corpus NON-deterministic"; rc=1; }
SZ="$(stat -c%s /tmp/e4c_lint_1/specs/M004.md)"
echo "spec size sample: ${SZ} bytes (target ~2.5-2.8k)"

# parser self-check: feed it a synthetic event stream resembling opencode output
printf '%s\n%s\n' \
  '{"type":"step_start","timestamp":1,"sessionID":"s1","part":{"type":"step-start"}}' \
  '{"type":"message","sessionID":"s1","part":{"type":"tool","tool":"read"}}' \
  > /tmp/e4c_parse_in.jsonl
PM="$(python3 bench/e4c_parse.py /tmp/e4c_parse_in.jsonl)"
echo "$PM" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["events"]==2 and d["tool_calls"]==1 and d["free_limited"]==False, d; print("parse-OK synthetic stream")' || rc=1
# parser must flag the REAL 429 shape captured live from this sandbox (2026-12-21):
printf '%s\n' '{"type":"error","sessionID":"s1","error":{"type":"provider.free-limit","message":"Free usage limit reached.","status":429,"response":{"body":"{\"type\":\"error\",\"error\":{\"type\":\"FreeUsageLimitError\"}}" },"retryAfterMs":3976000}}' > /tmp/e4c_parse_429.jsonl
PM2="$(python3 bench/e4c_parse.py /tmp/e4c_parse_429.jsonl)"
echo "$PM2" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["free_limited"] is True and d["retry_after_ms"]==3976000, d; print("parse-OK free-limit detection")' || rc=1

exit $rc
