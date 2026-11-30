from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from permissions import authorize_changes, load_policy

VALID_AIRPORTS = {"TPE", "HND", "DXB", "ATL"}
VALID_GATES = {"A1", "A2", "A3", "A4"}
VALID_FLIGHTS = {"FO101", "FO202", "FO303", "FO404"}
VALID_PHASES = {"baseline", "surge", "delay", "conflict", "response", "resolved", "recovery"}


def _bounded_int(value, minimum, maximum, name):
    value = int(value)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def validate_feedback(payload):
    if not isinstance(payload, dict): raise ValueError("Feedback payload must be an object")
    airport_id = payload.get("airportId", "TPE")
    if airport_id not in VALID_AIRPORTS: raise ValueError("Unsupported airportId")
    incoming = payload.get("state") or {}
    state = {
        "time": _bounded_int(incoming.get("time", 0), 0, 140, "time"),
        "loadPercent": _bounded_int(incoming.get("loadPercent", 150), 50, 200, "loadPercent"),
        "phase": incoming.get("phase", "baseline"), "gates": {}, "aircraft": {}
    }
    if state["phase"] not in VALID_PHASES: raise ValueError("Unsupported phase")
    for gate, values in (incoming.get("gates") or {}).items():
        if gate not in VALID_GATES: raise ValueError(f"Unsupported gate: {gate}")
        state["gates"][gate] = {"closed": bool(values.get("closed", False)), "conflict": bool(values.get("conflict", False))}
    for flight, values in (incoming.get("aircraft") or {}).items():
        if flight not in VALID_FLIGHTS: raise ValueError(f"Unsupported flight: {flight}")
        assigned_gate = values.get("assignedGate")
        if assigned_gate is not None and assigned_gate not in VALID_GATES: raise ValueError(f"Unsupported assigned gate: {assigned_gate}")
        position = values.get("position")
        if position is not None:
            if not isinstance(position, list) or len(position) != 3: raise ValueError("Aircraft position must contain three numbers")
            position = [round(float(value), 3) for value in position]
            if any(abs(value) > 10000 for value in position): raise ValueError("Aircraft position exceeds demo bounds")
        state["aircraft"][flight] = {"assignedGate": assigned_gate, "position": position}
    changes = [str(item)[:160] for item in (payload.get("changes") or [])[:20]]
    role_id = payload.get("role", "viewer")
    change_set = (payload.get("changeSet") or [])[:40]
    authorize_changes(load_policy(), role_id, change_set)
    if changes and not change_set:
        raise ValueError("Material feedback requires a structured changeSet")
    return {"source": "omniverse-kit", "role": role_id, "airportId": airport_id, "state": state, "changes": changes, "changeSet": change_set}


class FeedbackStore:
    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        try: self._revision = int(json.loads(self.path.read_text()).get("revision", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError): self._revision = 0

    def publish(self, payload):
        clean = validate_feedback(payload)
        with self._lock:
            self._revision += 1
            record = {"ok": True, "revision": self._revision, "receivedAt": datetime.now(timezone.utc).isoformat(), **clean}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(record, indent=2) + "\n")
            temporary.replace(self.path)
            return record

    def latest(self, since=0):
        with self._lock:
            if not self.path.exists(): return {"ok": True, "revision": self._revision, "changed": False}
            record = json.loads(self.path.read_text())
            record["changed"] = record["revision"] > int(since)
            return record
