"""Scheduled maintenance windows and conservative batch planning."""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


WINDOW_STATES = {"SCHEDULED", "ACTIVE", "COMPLETED", "CANCELLED"}
WINDOW_POLICIES = {"WAIT", "SAFE_TRANSFER"}
WINDOW_ID = re.compile(r"^[a-f0-9]{12}$")


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat()


def _parse(value, label):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid maintenance window {label}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"Maintenance window {label} must include timezone")
    return parsed.astimezone(timezone.utc)


def _text(value, label, maximum=120):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"Invalid maintenance window {label}")
    lowered = value.lower()
    if any(word in lowered for word in ("password=", "secret=", "token=", "authorization:")):
        raise ValueError(f"Maintenance window {label} may not contain sensitive data")
    return value.strip()


def validate_window_payload(payload):
    if not isinstance(payload, dict):
        raise ValueError("Maintenance window must be an object")
    allowed = {"name", "startAt", "endAt", "agentIds", "policy", "maxUnavailable", "reason"}
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError("Unsupported maintenance window fields: " + ", ".join(sorted(unknown)))
    name = _text(payload.get("name"), "name", 100)
    start = _parse(payload.get("startAt"), "startAt")
    end = _parse(payload.get("endAt"), "endAt")
    if end <= start or end - start > timedelta(days=7):
        raise ValueError("Maintenance window must be positive and no longer than 7 days")
    agent_ids = payload.get("agentIds")
    if not isinstance(agent_ids, list) or not 1 <= len(agent_ids) <= 64 or len(set(agent_ids)) != len(agent_ids):
        raise ValueError("Maintenance window must select 1 to 64 unique Agent IDs")
    for agent_id in agent_ids:
        _text(agent_id, "Agent ID", 80)
        if not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,79}$", agent_id):
            raise ValueError("Invalid maintenance Agent ID")
    policy = str(payload.get("policy", "SAFE_TRANSFER")).upper()
    if policy not in WINDOW_POLICIES:
        raise ValueError("Maintenance policy must be WAIT or SAFE_TRANSFER")
    max_unavailable = payload.get("maxUnavailable", 1)
    if not isinstance(max_unavailable, int) or not 1 <= max_unavailable <= min(16, len(agent_ids)):
        raise ValueError("maxUnavailable must be between 1 and the selected Agent count")
    return {"name": name, "startAt": _iso(start), "endAt": _iso(end), "agentIds": agent_ids,
            "policy": policy, "maxUnavailable": max_unavailable,
            "reason": _text(payload.get("reason", "Scheduled host maintenance"), "reason", 160)}


class MaintenanceWindowStore:
    def __init__(self, path, ledger=None):
        self.path, self.ledger, self._lock = Path(path), ledger, threading.Lock()

    def _read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def _write(self, records):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(records[-100:], indent=2, ensure_ascii=False) + "\n")
        temp.replace(self.path)

    def create(self, actor, payload, now=None):
        now = now or _now()
        spec = validate_window_payload(payload)
        record = {"id": uuid.uuid4().hex[:12], "state": "SCHEDULED", "createdAt": _iso(now),
                  "createdBy": actor, **spec, "batches": [], "currentBatch": None,
                  "events": [{"at": _iso(now), "event": "WINDOW_CREATED", "actor": actor}]}
        with self._lock:
            records = self._read(); records.append(record); self._write(records)
        if self.ledger:
            self.ledger.append("MAINTENANCE_WINDOW_CREATED", actor, record["id"], {"agentIds": spec["agentIds"], "policy": spec["policy"], "maxUnavailable": spec["maxUnavailable"]})
        return dict(record)

    def _get_locked(self, records, window_id):
        if not WINDOW_ID.fullmatch(str(window_id)):
            raise ValueError("Invalid maintenance window ID")
        record = next((item for item in records if item.get("id") == window_id), None)
        if not record:
            raise FileNotFoundError("Maintenance window not found")
        return record

    def get(self, window_id):
        with self._lock:
            return dict(self._get_locked(self._read(), window_id))

    def list(self, now=None):
        now = now or _now()
        with self._lock:
            records = [dict(item) for item in reversed(self._read())]
        for record in records:
            if record.get("state") == "SCHEDULED" and _parse(record["endAt"], "endAt") < now:
                record["displayState"] = "EXPIRED"
            elif record.get("state") == "SCHEDULED" and _parse(record["startAt"], "startAt") <= now:
                record["displayState"] = "READY"
            else:
                record["displayState"] = record.get("state", "SCHEDULED")
        return {"ok": True, "windows": records, "rules": [
            "同一批次最多停用 maxUnavailable 台 Agent",
            "下一批須等前一批進入 MAINTENANCE 才能執行",
            "SAFE_TRANSFER 只選擇健康、相容、已驗證身分且有容量的 Agent",
        ]}

    def plan(self, window_id, fleet, actor, now=None):
        now = now or _now()
        with self._lock:
            records = self._read(); record = self._get_locked(records, window_id)
            if record.get("state") in {"COMPLETED", "CANCELLED"}:
                raise ValueError("Completed or cancelled maintenance window cannot be replanned")
            by_id = {item["agentId"]: item for item in fleet.get("agents", [])}
            missing = [agent_id for agent_id in record["agentIds"] if agent_id not in by_id]
            if missing:
                raise ValueError("Unknown Agent IDs: " + ", ".join(missing))
            batches = []
            selected = record["agentIds"]
            for offset in range(0, len(selected), record["maxUnavailable"]):
                batch_ids = selected[offset:offset + record["maxUnavailable"]]
                batch_agents = [by_id[agent_id] for agent_id in batch_ids]
                unavailable = [item["agentId"] for item in batch_agents if item["health"] != "ONLINE"]
                warnings = []
                if unavailable:
                    warnings.append("OFFLINE_OR_UNHEALTHY_AGENT")
                if record["policy"] == "SAFE_TRANSFER" and not any(item["attestationEligible"] for item in fleet.get("agents", []) if item["agentId"] not in batch_ids):
                    warnings.append("NO_ATTESTED_TARGET")
                batches.append({"index": len(batches) + 1, "agentIds": batch_ids, "state": "PENDING",
                                "warnings": warnings, "startedAt": None, "completedAt": None,
                                "completedAgents": []})
            record["batches"] = batches
            record["plannedAt"] = _iso(now); record["plannedBy"] = actor; record["currentBatch"] = None
            record["events"] = (record.get("events") or []) + [{"at": _iso(now), "event": "WINDOW_PLANNED", "actor": actor, "batchCount": len(batches)}]
            self._write(records)
            result = dict(record)
        if self.ledger:
            self.ledger.append("MAINTENANCE_WINDOW_PLANNED", actor, window_id, {"batchCount": len(result["batches"]), "maxUnavailable": result["maxUnavailable"]})
        return result

    def mark_batch(self, window_id, index, state, actor, completed_agents=None, now=None, blocked=None):
        now = now or _now()
        if state not in {"ACTIVE", "COMPLETED", "BLOCKED"}:
            raise ValueError("Invalid maintenance batch state")
        with self._lock:
            records = self._read(); record = self._get_locked(records, window_id)
            batch = next((item for item in record.get("batches", []) if item["index"] == index), None)
            if not batch:
                raise FileNotFoundError("Maintenance batch not found")
            batch["state"] = state
            if state == "ACTIVE" and not batch.get("startedAt"):
                batch["startedAt"] = _iso(now); record["state"] = "ACTIVE"; record["currentBatch"] = index
            if completed_agents is not None:
                batch["completedAgents"] = list(completed_agents)
            if blocked is not None:
                batch["blocked"] = list(blocked)
            if state == "COMPLETED":
                batch["completedAt"] = _iso(now)
                pending = [item for item in record["batches"] if item["state"] != "COMPLETED"]
                record["currentBatch"] = pending[0]["index"] if pending else None
                record["state"] = "COMPLETED" if not pending else "ACTIVE"
            record["events"] = (record.get("events") or []) + [{"at": _iso(now), "event": f"WINDOW_BATCH_{state}", "actor": actor, "batch": index, "agents": completed_agents or [], "blocked": blocked or []}]
            self._write(records)
            result = dict(record)
        if self.ledger:
            self.ledger.append(f"MAINTENANCE_WINDOW_BATCH_{state}", actor, window_id, {"batch": index, "agents": completed_agents or []})
        return result
