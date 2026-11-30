#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PORT=${1:-8765}
HOST=${AIRPORT_BRIDGE_HOST:-127.0.0.1}
CODEX_PYTHON="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
PYTHON=${AIRPORT_DEMO_PYTHON:-python3}
if [ -x "$CODEX_PYTHON" ]; then PYTHON="$CODEX_PYTHON"; fi
cd "$ROOT"
"$PYTHON" src/simulator.py --scenario normal >/dev/null
"$PYTHON" src/simulator.py --scenario congestion >/dev/null
"$PYTHON" src/simulator.py --scenario gate_closure >/dev/null
printf '%s\n' "Airport Digital Twin UI: http://127.0.0.1:$PORT/web/"
exec "$PYTHON" src/omniverse_bridge.py --host "$HOST" --port "$PORT"
