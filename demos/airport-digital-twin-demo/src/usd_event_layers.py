#!/usr/bin/env python3
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALID_AIRPORTS = {"TPE", "HND", "DXB", "ATL"}


def clamp(value, minimum, maximum):
    return max(minimum, min(maximum, value))


def phase_at(time_code):
    phase = "baseline"
    for at, value in [(20, "surge"), (40, "delay"), (55, "conflict"), (75, "response"), (85, "resolved"), (110, "recovery")]:
        if time_code >= at:
            phase = value
    return phase


def build_live_layer(airport_id="TPE", time_code=0, load_percent=150):
    if airport_id not in VALID_AIRPORTS:
        raise ValueError(f"Unsupported airport: {airport_id}")
    time_code = int(clamp(int(time_code), 0, 140))
    load_percent = int(clamp(int(load_percent), 50, 200))
    phase = phase_at(time_code)
    conflict = 55 <= time_code < 85
    color = "[(0.95, 0.08, 0.06)]" if conflict else "[(0.08, 0.32, 0.48)]"
    return f'''#usda 1.0
(
    defaultPrim = "Airport"
    metersPerUnit = 1
    subLayers = [@../scenarios/dynamic_stress.usda@]
    upAxis = "Z"
)

over "Airport"
{{
    custom string live:airportId = "{airport_id}"
    custom int live:timeCode = {time_code}
    custom int live:passengerLoadPercent = {load_percent}
    custom token live:phase = "{phase}"
    custom string live:source = "airport-digital-twin-web"
    over "Gates"
    {{
        over "A2"
        {{
            custom bool live:conflict = {str(conflict).lower()}
            color3f[] primvars:displayColor = {color}
        }}
        over "A3"
        {{
            custom bool live:conflict = {str(conflict).lower()}
            color3f[] primvars:displayColor = {color}
        }}
    }}
}}
'''


def write_live_session(airport_id="TPE", time_code=0, load_percent=150, output_dir=None):
    output_dir = Path(output_dir or ROOT / "usd" / "runtime")
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "live_session.usda"
    temporary = output_dir / ".live_session.usda.tmp"
    temporary.write_text(build_live_layer(airport_id, time_code, load_percent))
    temporary.replace(target)
    status = {
        "ok": True, "mode": "OPENUSD_FILE_BRIDGE", "airportId": airport_id,
        "time": int(clamp(int(time_code), 0, 140)), "loadPercent": int(clamp(int(load_percent), 50, 200)),
        "phase": phase_at(int(time_code)), "layer": str(target),
        "syncedAt": datetime.now(timezone.utc).isoformat(),
        "notice": "OpenUSD session layer generated; Omniverse connection requires a shared/mounted target directory."
    }
    (ROOT / "results" / "omniverse_sync.json").write_text(json.dumps(status, indent=2) + "\n")
    return status


if __name__ == "__main__":
    print(json.dumps(write_live_session(), indent=2))
