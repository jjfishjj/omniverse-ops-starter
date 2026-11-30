#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PYTHON=${PYTHON:-python3}
cd "$ROOT"

if ! "$PYTHON" -c "import reportlab" >/dev/null 2>&1; then
  "$PYTHON" -m pip install -r requirements.txt
fi
"$PYTHON" -m py_compile src/*.py scripts/*.py
"$PYTHON" src/usd_event_layers.py >/dev/null
"$PYTHON" src/simulator.py --scenario normal >/dev/null
"$PYTHON" src/simulator.py --scenario congestion >/dev/null
"$PYTHON" src/simulator.py --scenario gate_closure >/dev/null
"$PYTHON" -m unittest discover -s tests -v

node --check web/app.js
node tests/test_whatif.js
node tests/test_airport_compare.js
node tests/test_dynamic_sim.js
node tests/test_feedback_core.js
node tests/test_permissions.js
node tests/test_acl_detail.js
node tests/test_acl_trend.js

if command -v usdchecker >/dev/null 2>&1; then
  ./scripts/validate_usd.sh
elif [ "${USD_VALIDATE_REQUIRED:-0}" = "1" ]; then
  echo "usdchecker is required but was not found" >&2
  exit 1
else
  echo "usdchecker not found; skipped OpenUSD CLI validation (set USD_VALIDATE_REQUIRED=1 to fail)"
fi

echo "CI checks passed"
