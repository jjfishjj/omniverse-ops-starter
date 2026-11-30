#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
EXT="$ROOT/exts/company.airport.live_reload"
printf '%s\n' "Add this extension search path in Omniverse Kit:" "$ROOT/exts"
printf '%s\n' "Then enable: company.airport.live_reload"
printf '%s\n' "Extension folder: $EXT"
printf '%s\n' "Nucleus setting: /exts/company.airport.live_reload/nucleusUrl"
printf '%s\n' "Example: omniverse://your-server/Projects/AirportDigitalTwin/usd/runtime/live_session.usda"
