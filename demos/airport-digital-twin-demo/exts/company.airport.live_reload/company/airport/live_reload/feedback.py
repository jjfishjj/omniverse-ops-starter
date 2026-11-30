from __future__ import annotations

import json
from urllib import request


def diff_states(previous, current):
    changes = []
    for key, label in [("time", "時間"), ("loadPercent", "旅客負載"), ("phase", "事件階段")]:
        if previous.get(key) != current.get(key): changes.append(f"{label}: {previous.get(key)} → {current.get(key)}")
    for flight, values in current.get("aircraft", {}).items():
        before = previous.get("aircraft", {}).get(flight, {})
        if before.get("assignedGate") != values.get("assignedGate"):
            changes.append(f"{flight} 登機門: {before.get('assignedGate')} → {values.get('assignedGate')}")
        if before.get("position") != values.get("position"):
            changes.append(f"{flight} 位置已更新")
    for gate, values in current.get("gates", {}).items():
        before = previous.get("gates", {}).get(gate, {})
        if before != values: changes.append(f"{gate} 狀態已更新")
    return changes


def structured_changes(previous, current):
    changes = []
    for key in ("time", "loadPercent", "phase"):
        if previous.get(key) != current.get(key):
            changes.append({"capability": f"simulation.{key}", "field": key})
    for flight, values in current.get("aircraft", {}).items():
        before = previous.get("aircraft", {}).get(flight, {})
        for key in ("assignedGate", "position"):
            if before.get(key) != values.get(key):
                changes.append({"capability": f"aircraft.{key}", "prim": f"/Airport/Aircraft/{flight}", "field": key})
    for gate, values in current.get("gates", {}).items():
        before = previous.get("gates", {}).get(gate, {})
        for key in ("closed", "conflict"):
            if before.get(key) != values.get(key):
                changes.append({"capability": f"gate.{key}", "prim": f"/Airport/Gates/{gate}", "field": key})
    return changes


def feedback_payload(airport_id, previous, current, role="operations"):
    return {"source":"omniverse-kit", "role":role, "airportId":airport_id, "state":current, "changes":diff_states(previous,current), "changeSet":structured_changes(previous,current)}


def post_feedback(base_url, payload, timeout=3):
    url = base_url.rstrip("/") + "/api/omniverse/feedback"
    body = json.dumps(payload).encode()
    call = request.Request(url, data=body, headers={"Content-Type":"application/json"}, method="POST")
    with request.urlopen(call, timeout=timeout) as response:
        return json.loads(response.read())
