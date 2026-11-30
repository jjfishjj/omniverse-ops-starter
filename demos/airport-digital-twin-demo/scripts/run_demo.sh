#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CODEX_PYTHON="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
PYTHON=${AIRPORT_DEMO_PYTHON:-python3}
if [ -x "$CODEX_PYTHON" ]; then PYTHON="$CODEX_PYTHON"; fi
cd "$ROOT"
./scripts/validate_usd.sh
"$PYTHON" src/render_preview.py
"$PYTHON" src/simulator.py --scenario normal
"$PYTHON" src/simulator.py --scenario congestion
"$PYTHON" src/simulator.py --scenario gate_closure
"$PYTHON" -m unittest discover -s tests -v
node tests/test_whatif.js
node tests/test_airport_compare.js
node tests/test_dynamic_sim.js
node tests/test_feedback_core.js
node tests/test_permissions.js
node tests/test_acl_detail.js
node tests/test_acl_trend.js
printf '%s\n' "Demo complete: results/airport_preview.svg"
