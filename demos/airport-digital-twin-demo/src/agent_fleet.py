from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_attestation import assess_attestation, demo_attestation, validate_attestation


CAPABILITIES = {
    "connection-probe",
    "omniverse-kit",
    "nucleus-publish",
    "openusd-validation",
    "production-canary",
}
AGENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,79}$")
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+][A-Za-z0-9.-]+)?$")
SCHEDULING_STATES = {"ACTIVE", "CORDONED", "DRAINING", "MAINTENANCE"}
DRAIN_POLICIES = {"WAIT", "SAFE_TRANSFER"}


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat()


def _parse_time(value):
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Agent timestamp must include timezone")
    return parsed.astimezone(timezone.utc)


def _safe_text(value, label, maximum=80, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()) or len(value) > maximum:
        raise ValueError(f"Invalid {label}")
    lowered = value.lower()
    if any(word in lowered for word in ("password=", "secret=", "token=", "authorization:")):
        raise ValueError(f"{label} may not contain sensitive data")
    return value.strip()


def _version_tuple(value):
    match = VERSION.fullmatch(value)
    if not match:
        raise ValueError("Agent version must use semantic versioning")
    return tuple(int(item) for item in match.groups())


def validate_heartbeat(payload):
    if not isinstance(payload, dict):
        raise ValueError("Heartbeat must be an object")
    allowed = {"agentId", "version", "kitVersion", "site", "capabilities", "maxConcurrent", "runningJobs", "telemetry", "attestation"}
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError("Unsupported heartbeat fields: " + ", ".join(sorted(unknown)))
    agent_id = _safe_text(payload.get("agentId"), "agent identity")
    if not AGENT_ID.fullmatch(agent_id):
        raise ValueError("Invalid agent identity")
    version = _safe_text(payload.get("version"), "agent version", 40)
    _version_tuple(version)
    kit_version = _safe_text(payload.get("kitVersion", "not-reported"), "Kit version", 80)
    site = _safe_text(payload.get("site", "unassigned"), "agent site", 80)
    capabilities = payload.get("capabilities", [])
    if not isinstance(capabilities, list) or not capabilities or len(capabilities) > len(CAPABILITIES):
        raise ValueError("Agent capabilities are invalid")
    capabilities = sorted(set(capabilities))
    if set(capabilities) - CAPABILITIES or any(not isinstance(item, str) for item in capabilities):
        raise ValueError("Agent reported an unsupported capability")
    maximum = payload.get("maxConcurrent", 1)
    running = payload.get("runningJobs", 0)
    if not isinstance(maximum, int) or not 1 <= maximum <= 16:
        raise ValueError("Agent maxConcurrent must be between 1 and 16")
    if not isinstance(running, int) or not 0 <= running <= maximum:
        raise ValueError("Agent runningJobs exceeds capacity")
    telemetry = payload.get("telemetry") or {}
    if not isinstance(telemetry, dict):
        raise ValueError("Agent telemetry must be an object")
    telemetry_allowed = {"gpuName", "gpuUtilizationPercent", "gpuMemoryUsedMiB", "gpuMemoryTotalMiB"}
    if set(telemetry) - telemetry_allowed:
        raise ValueError("Unsupported telemetry fields")
    normalized_telemetry = {}
    if telemetry.get("gpuName") is not None:
        normalized_telemetry["gpuName"] = _safe_text(telemetry["gpuName"], "GPU name", 100)
    if telemetry.get("gpuUtilizationPercent") is not None:
        value = telemetry["gpuUtilizationPercent"]
        if not isinstance(value, (int, float)) or not 0 <= value <= 100:
            raise ValueError("GPU utilization must be between 0 and 100")
        normalized_telemetry["gpuUtilizationPercent"] = round(float(value), 1)
    for key in ("gpuMemoryUsedMiB", "gpuMemoryTotalMiB"):
        if telemetry.get(key) is not None:
            value = telemetry[key]
            if not isinstance(value, (int, float)) or value < 0 or value > 1048576:
                raise ValueError("GPU memory telemetry is invalid")
            normalized_telemetry[key] = round(float(value), 1)
    used, total = normalized_telemetry.get("gpuMemoryUsedMiB"), normalized_telemetry.get("gpuMemoryTotalMiB")
    if used is not None and total is not None and (not total or used > total):
        raise ValueError("GPU memory usage exceeds total memory")
    attestation = payload.get("attestation")
    if attestation is not None:
        attestation = validate_attestation(attestation)
    return {
        "agentId": agent_id,
        "version": version,
        "kitVersion": kit_version,
        "site": site,
        "capabilities": capabilities,
        "maxConcurrent": maximum,
        "runningJobs": running,
        "telemetry": normalized_telemetry,
        "attestation": attestation,
    }


class AgentFleetStore:
    def __init__(self, path, ledger=None, offline_after_seconds=45, minimum_version=None):
        self.path = Path(path)
        self.ledger = ledger
        self.offline_after_seconds = offline_after_seconds
        self.minimum_version = minimum_version or os.getenv("AIRPORT_AGENT_MIN_VERSION", "1.0.0")
        _version_tuple(self.minimum_version)
        self._lock = threading.Lock()

    def _empty(self):
        return {"agents": {}, "alerts": [], "events": []}

    def _read(self):
        if not self.path.exists():
            return self._empty()
        data = json.loads(self.path.read_text())
        if not isinstance(data, dict):
            raise ValueError("Agent fleet state is invalid")
        data.setdefault("agents", {})
        data.setdefault("alerts", [])
        data.setdefault("events", [])
        return data

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        temp.replace(self.path)

    def _compatible(self, version):
        return _version_tuple(version) >= _version_tuple(self.minimum_version)

    def _decorate(self, record, now):
        result = dict(record)
        scheduling_state = record.get("schedulingState", "ACTIVE")
        if scheduling_state not in SCHEDULING_STATES:
            scheduling_state = "ACTIVE"
        age = max(0, int((now - _parse_time(record["lastSeenAt"])).total_seconds()))
        compatible = self._compatible(record["version"])
        gpu = record.get("telemetry", {}).get("gpuUtilizationPercent")
        saturated = record["runningJobs"] >= record["maxConcurrent"] or (gpu is not None and gpu >= 95)
        if age > self.offline_after_seconds:
            health, availability = "OFFLINE", "OFFLINE"
        elif not compatible:
            health, availability = "OUTDATED", "UNAVAILABLE"
        elif saturated:
            health, availability = "OVERLOADED", "BUSY"
        elif record["runningJobs"]:
            health, availability = "ONLINE", "BUSY"
        else:
            health, availability = "ONLINE", "AVAILABLE"
        if scheduling_state != "ACTIVE" and health != "OFFLINE":
            availability = scheduling_state
        result.update({"health": health, "availability": availability, "schedulingState": scheduling_state,
                       "heartbeatAgeSeconds": age, "versionCompatible": compatible})
        assessment = assess_attestation(record.get("attestation"), os.getenv("AIRPORT_MIN_KIT_VERSION", "Kit-106.5"), now)
        result.update({"attestation": record.get("attestation"), "attestationAssessment": assessment,
                       "attestationStatus": assessment["status"], "attestationEligible": assessment["eligible"]})
        result.pop("lastHealth", None)
        return result

    def _public_locked(self, data, now, new_alerts=None):
        agents = [self._decorate(item, now) for item in data["agents"].values()]
        agents.sort(key=lambda item: (item["health"] == "OFFLINE", item["site"], item["agentId"]))
        active_alerts = [item for item in reversed(data["alerts"]) if not item.get("resolvedAt")]
        return {
            "ok": True,
            "generatedAt": _iso(now),
            "offlineAfterSeconds": self.offline_after_seconds,
            "minimumVersion": self.minimum_version,
            "summary": {
                "total": len(agents),
                "online": sum(item["health"] != "OFFLINE" for item in agents),
                "available": sum(item["availability"] == "AVAILABLE" for item in agents),
                "busy": sum(item["availability"] == "BUSY" for item in agents),
                "offline": sum(item["health"] == "OFFLINE" for item in agents),
                "activeAlerts": len(active_alerts),
                "schedulable": sum(
                    item["schedulingState"] == "ACTIVE"
                    and item["health"] == "ONLINE"
                    and item["runningJobs"] < item["maxConcurrent"]
                    and (not item.get("identity") or item["identity"].get("state") == "ACTIVE")
                    for item in agents
                ),
                "cordoned": sum(item["schedulingState"] == "CORDONED" for item in agents),
                "draining": sum(item["schedulingState"] == "DRAINING" for item in agents),
                "maintenance": sum(item["schedulingState"] == "MAINTENANCE" for item in agents),
                "attested": sum(item["attestationEligible"] for item in agents),
                "attestationReview": sum(not item["attestationEligible"] for item in agents),
                "attestationVerifier": sum(
                    1 for item in agents
                    if (item.get("attestationAssessment") or {}).get("verification", {}).get("status") == "VERIFIED"
                    and (item.get("attestationAssessment") or {}).get("verification", {}).get("mode") == "STRICT"
                ),
            },
            "agents": agents,
            "alerts": active_alerts[:20],
            "newAlerts": new_alerts or [],
            "events": list(reversed(data["events"][-20:])),
        }

    def heartbeat(self, payload, mode="CONTROLLED_HOST", now=None, identity=None):
        heartbeat = validate_heartbeat(payload)
        if mode not in {"CONTROLLED_HOST", "DEMO_SIMULATION"}:
            raise ValueError("Invalid agent mode")
        now = now or _now()
        registered = False
        recovered = []
        drain_completed = False
        with self._lock:
            data = self._read()
            previous = data["agents"].get(heartbeat["agentId"])
            if previous and previous.get("mode") != mode:
                raise PermissionError("Agent mode cannot change for an existing identity")
            registered = previous is None
            record = {
                **heartbeat,
                "mode": mode,
                "identity": identity or (previous.get("identity") if previous else None),
                "attestation": heartbeat.get("attestation") or (previous.get("attestation") if previous else None),
                "schedulingState": previous.get("schedulingState", "ACTIVE") if previous else "ACTIVE",
                "maintenance": previous.get("maintenance") if previous else None,
                "maintenanceHistory": previous.get("maintenanceHistory", []) if previous else [],
                "registeredAt": previous.get("registeredAt") if previous else _iso(now),
                "lastSeenAt": _iso(now),
                "heartbeatCount": int(previous.get("heartbeatCount", 0)) + 1 if previous else 1,
                "lastHealth": "ONLINE",
            }
            if record["schedulingState"] == "DRAINING" and record["runningJobs"] == 0:
                record["schedulingState"] = "MAINTENANCE"
                drain_completed = True
                record["maintenance"] = {**(record.get("maintenance") or {}), "pendingJobs": 0, "completedAt": _iso(now)}
                data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_DRAIN_COMPLETED", "agentId": record["agentId"], "source": "HEARTBEAT"}])[-200:]
            data["agents"][record["agentId"]] = record
            for alert in data["alerts"]:
                if alert["agentId"] == record["agentId"] and not alert.get("resolvedAt"):
                    alert["resolvedAt"] = _iso(now)
                    alert["resolution"] = "HEARTBEAT_RECOVERED"
                    recovered.append(alert["id"])
            event = {"at": _iso(now), "event": "AGENT_REGISTERED" if registered else "HEARTBEAT", "agentId": record["agentId"], "mode": mode}
            data["events"] = (data["events"] + [event])[-200:]
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger and registered:
            self.ledger.append("AGENT_FLEET_REGISTERED", record["agentId"], record["site"], {"version": record["version"], "kitVersion": record["kitVersion"], "mode": mode, "capabilities": record["capabilities"]})
        if self.ledger and recovered:
            self.ledger.append("AGENT_FLEET_RECOVERED", record["agentId"], record["site"], {"resolvedAlerts": recovered})
        if self.ledger and drain_completed:
            self.ledger.append("AGENT_FLEET_DRAIN_COMPLETED", record["agentId"], record["agentId"], {"source": "HEARTBEAT"})
        return result

    def sweep(self, now=None):
        now = now or _now()
        new_alerts = []
        with self._lock:
            data = self._read()
            for record in data["agents"].values():
                decorated = self._decorate(record, now)
                previous_health = record.get("lastHealth", "ONLINE")
                record["lastHealth"] = decorated["health"]
                if decorated["health"] != "OFFLINE" or previous_health == "OFFLINE":
                    continue
                active = any(item["agentId"] == record["agentId"] and not item.get("resolvedAt") for item in data["alerts"])
                if active:
                    continue
                alert = {
                    "id": uuid.uuid4().hex[:12],
                    "kind": "AGENT_OFFLINE",
                    "category": "AGENT FLEET",
                    "severity": "HIGH",
                    "title": f"RTX / Omniverse Agent offline: {record['agentId']}",
                    "agentId": record["agentId"],
                    "site": record["site"],
                    "detectedAt": _iso(now),
                    "status": "UNACKNOWLEDGED",
                    "issue": {"subject": record["agentId"]},
                }
                data["alerts"].append(alert)
                data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_OFFLINE", "agentId": record["agentId"], "site": record["site"]}])[-200:]
                new_alerts.append(alert)
            data["alerts"] = data["alerts"][-200:]
            self._write(data)
            result = self._public_locked(data, now, new_alerts)
        if self.ledger:
            for alert in new_alerts:
                self.ledger.append("AGENT_FLEET_OFFLINE", alert["agentId"], alert["site"], {"alertId": alert["id"], "severity": "HIGH"})
        return result

    def snapshot(self, now=None):
        now = now or _now()
        with self._lock:
            return self._public_locked(self._read(), now)

    def acknowledge(self, alert_id, actor, now=None):
        now = now or _now()
        with self._lock:
            data = self._read()
            alert = next((item for item in data["alerts"] if item["id"] == alert_id), None)
            if not alert:
                raise FileNotFoundError("Agent fleet alert not found")
            if alert.get("resolvedAt"):
                raise ValueError("Resolved agent alert cannot be acknowledged")
            alert.update({"status": "ACKNOWLEDGED", "acknowledgedAt": _iso(now), "acknowledgedBy": actor})
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_ALERT_ACKNOWLEDGED", "agentId": alert["agentId"], "actor": actor}])[-200:]
            self._write(data)
            result = dict(alert)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_ALERT_ACKNOWLEDGED", actor, alert_id, {"agentId": result["agentId"]})
        return result

    def health(self, agent_id, now=None):
        now = now or _now()
        with self._lock:
            record = self._read()["agents"].get(agent_id)
            return self._decorate(record, now) if record else None

    def recommend(self, exclude_agent=None, mode="CONTROLLED_HOST", now=None):
        now = now or _now()
        with self._lock:
            candidates = [self._decorate(item, now) for item in self._read()["agents"].values()]
        candidates = [item for item in candidates if item["agentId"] != exclude_agent and item["mode"] == mode and item["health"] == "ONLINE" and item["schedulingState"] == "ACTIVE" and "connection-probe" in item["capabilities"] and item["runningJobs"] < item["maxConcurrent"] and (not item.get("identity") or item["identity"].get("state") == "ACTIVE") and (mode != "CONTROLLED_HOST" or (item.get("identity") or {}).get("authLevel") == "WORKLOAD_IDENTITY") and (os.getenv("AIRPORT_REQUIRE_AGENT_ATTESTATION", "0") != "1" or item["attestationEligible"])]
        if not candidates:
            raise FileNotFoundError("No healthy compatible Agent has available capacity")
        candidates.sort(key=lambda item: (item["runningJobs"] / item["maxConcurrent"], item.get("telemetry", {}).get("gpuUtilizationPercent", 0), item["agentId"]))
        return candidates[0]

    def move_assignment(self, source_agent, target_agent, now=None):
        now = now or _now()
        drain_completed = False
        with self._lock:
            data = self._read()
            source, target = data["agents"].get(source_agent), data["agents"].get(target_agent)
            if source:
                source["runningJobs"] = max(0, source["runningJobs"] - 1)
                if source.get("schedulingState") == "DRAINING" and source["runningJobs"] == 0:
                    source["schedulingState"] = "MAINTENANCE"
                    drain_completed = True
                    source["maintenance"] = {**(source.get("maintenance") or {}), "pendingJobs": 0, "completedAt": _iso(now)}
                    data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_DRAIN_COMPLETED", "agentId": source_agent, "source": "SAFE_TRANSFER"}])[-200:]
            if target:
                target["runningJobs"] = min(target["maxConcurrent"], target["runningJobs"] + 1)
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "JOB_ASSIGNMENT_MOVED", "sourceAgent": source_agent, "targetAgent": target_agent}])[-200:]
            self._write(data)
        if self.ledger and drain_completed:
            self.ledger.append("AGENT_FLEET_DRAIN_COMPLETED", "agent-fleet", source_agent, {"source": "SAFE_TRANSFER"})

    def can_accept_work(self, agent_id, now=None):
        agent = self.health(agent_id, now)
        if not agent:
            raise FileNotFoundError("Agent is not registered in Fleet Health")
        if agent["schedulingState"] != "ACTIVE":
            raise PermissionError(f"Agent is {agent['schedulingState']} and cannot accept new work")
        if agent["health"] != "ONLINE" or agent["runningJobs"] >= agent["maxConcurrent"]:
            raise PermissionError("Agent is not healthy or has no available capacity")
        identity = agent.get("identity") or {}
        if identity and identity.get("state") != "ACTIVE":
            raise PermissionError("Agent workload identity is not active")
        if agent["mode"] == "CONTROLLED_HOST" and identity.get("authLevel") != "WORKLOAD_IDENTITY":
            raise PermissionError("Controlled Agent requires Workload Identity")
        if agent["mode"] == "CONTROLLED_HOST" and os.getenv("AIRPORT_REQUIRE_AGENT_ATTESTATION", "0") == "1" and not agent["attestationEligible"]:
            raise PermissionError("Controlled Agent attestation is not verified")
        return agent

    def cordon(self, agent_id, actor, reason, now=None):
        now = now or _now()
        reason = _safe_text(reason, "maintenance reason", 160)
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record:
                raise FileNotFoundError("Agent is not registered in Fleet Health")
            state = record.get("schedulingState", "ACTIVE")
            if state != "ACTIVE":
                raise ValueError(f"Agent is already {state}")
            record["schedulingState"] = "CORDONED"
            record["maintenance"] = {"reason": reason, "cordonedAt": _iso(now), "cordonedBy": actor,
                                     "drainPolicy": None, "pendingJobs": record["runningJobs"], "transferredJobs": []}
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_CORDONED", "agentId": agent_id, "actor": actor, "reason": reason}])[-200:]
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_CORDONED", actor, agent_id, {"reason": reason, "runningJobs": result["runningJobs"]})
        return result

    def begin_drain(self, agent_id, actor, policy, now=None):
        now = now or _now()
        policy = str(policy or "WAIT").upper()
        if policy not in DRAIN_POLICIES:
            raise ValueError("Drain policy must be WAIT or SAFE_TRANSFER")
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record:
                raise FileNotFoundError("Agent is not registered in Fleet Health")
            state = record.get("schedulingState", "ACTIVE")
            if state not in {"CORDONED", "DRAINING"}:
                raise PermissionError("Agent must be cordoned before drain starts")
            record["schedulingState"] = "MAINTENANCE" if record["runningJobs"] == 0 else "DRAINING"
            record["maintenance"] = {**(record.get("maintenance") or {}), "drainPolicy": policy,
                                     "drainStartedAt": (record.get("maintenance") or {}).get("drainStartedAt") or _iso(now),
                                     "drainStartedBy": actor, "pendingJobs": record["runningJobs"]}
            if record["schedulingState"] == "MAINTENANCE":
                record["maintenance"]["completedAt"] = _iso(now)
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_DRAIN_STARTED", "agentId": agent_id, "actor": actor, "policy": policy, "runningJobs": record["runningJobs"]}])[-200:]
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_DRAIN_STARTED", actor, agent_id, {"policy": policy, "runningJobs": result["runningJobs"]})
            if result["schedulingState"] == "MAINTENANCE":
                self.ledger.append("AGENT_FLEET_DRAIN_COMPLETED", actor, agent_id, {"source": "DRAIN", "policy": policy})
        return result

    def record_transfer(self, agent_id, job_id, target_agent_id, now=None):
        now = now or _now()
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record or record.get("schedulingState") not in {"DRAINING", "MAINTENANCE"}:
                raise PermissionError("Agent is not draining")
            maintenance = record.get("maintenance") or {}
            transfers = list(maintenance.get("transferredJobs") or [])
            transfers.append({"at": _iso(now), "jobId": job_id, "targetAgentId": target_agent_id})
            maintenance["transferredJobs"] = transfers[-20:]
            maintenance["pendingJobs"] = record["runningJobs"]
            record["maintenance"] = maintenance
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_JOB_TRANSFERRED", "agent-fleet", agent_id, {"jobId": job_id, "targetAgentId": target_agent_id})
        return result

    def uncordon(self, agent_id, actor, now=None):
        now = now or _now()
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record:
                raise FileNotFoundError("Agent is not registered in Fleet Health")
            state = record.get("schedulingState", "ACTIVE")
            if state == "ACTIVE":
                raise ValueError("Agent is already schedulable")
            if state == "DRAINING" and record["runningJobs"]:
                raise PermissionError("Draining Agent cannot return to service while jobs are running")
            maintenance = {**(record.get("maintenance") or {}), "uncordonedAt": _iso(now), "uncordonedBy": actor}
            record["maintenanceHistory"] = (record.get("maintenanceHistory") or [])[-9:] + [maintenance]
            record["maintenance"] = None
            record["schedulingState"] = "ACTIVE"
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_UNCORDONED", "agentId": agent_id, "actor": actor, "previousState": state}])[-200:]
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_UNCORDONED", actor, agent_id, {"previousState": state})
        return result

    def bind_identity(self, agent_id, identity):
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record:
                return False
            record["identity"] = identity
            self._write(data)
            return True

    def set_attestation(self, agent_id, attestation, actor, now=None):
        now = now or _now()
        normalized = validate_attestation(attestation)
        with self._lock:
            data = self._read()
            record = data["agents"].get(agent_id)
            if not record:
                raise FileNotFoundError("Agent is not registered in Fleet Health")
            record["attestation"] = normalized
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "AGENT_ATTESTATION_UPDATED", "agentId": agent_id, "actor": actor, "status": assess_attestation(normalized)["status"]}])[-200:]
            self._write(data)
            result = self._decorate(record, now)
        if self.ledger:
            self.ledger.append("AGENT_ATTESTATION_UPDATED", actor, agent_id, {"status": result["attestationStatus"], "imageDigest": normalized["imageDigest"], "sbomDigest": normalized["sbomDigest"]})
        return result

    def seed_demo(self, actor, now=None):
        now = now or _now()
        templates = [
            ({"agentId": "demo-rtx-tpe-01", "version": "1.2.0", "kitVersion": "Kit-106.5", "site": "TPE-STAGING-A", "capabilities": ["connection-probe", "omniverse-kit", "openusd-validation"], "maxConcurrent": 2, "runningJobs": 0, "telemetry": {"gpuName": "RTX 6000 Ada", "gpuUtilizationPercent": 34, "gpuMemoryUsedMiB": 9216, "gpuMemoryTotalMiB": 49140}}, now),
            ({"agentId": "demo-rtx-tpe-02", "version": "1.2.0", "kitVersion": "Kit-106.5", "site": "TPE-STAGING-B", "capabilities": ["connection-probe", "omniverse-kit", "nucleus-publish", "openusd-validation"], "maxConcurrent": 2, "runningJobs": 1, "telemetry": {"gpuName": "RTX 6000 Ada", "gpuUtilizationPercent": 91, "gpuMemoryUsedMiB": 40200, "gpuMemoryTotalMiB": 49140}}, now - timedelta(seconds=8)),
            ({"agentId": "demo-rtx-offline", "version": "1.1.0", "kitVersion": "Kit-106.5", "site": "TPE-STAGING-C", "capabilities": ["connection-probe", "omniverse-kit", "openusd-validation"], "maxConcurrent": 1, "runningJobs": 1, "telemetry": {"gpuName": "RTX A6000", "gpuUtilizationPercent": 0, "gpuMemoryUsedMiB": 4096, "gpuMemoryTotalMiB": 49140}}, now - timedelta(seconds=self.offline_after_seconds + 30)),
        ]
        with self._lock:
            data = self._read()
            for payload, seen_at in templates:
                heartbeat = validate_heartbeat(payload)
                heartbeat["attestation"] = demo_attestation(heartbeat["agentId"], heartbeat["kitVersion"], trusted=heartbeat["agentId"] != "demo-rtx-offline")
                existing = data["agents"].get(heartbeat["agentId"])
                data["agents"][heartbeat["agentId"]] = {**heartbeat, "mode": "DEMO_SIMULATION", "schedulingState": "ACTIVE", "maintenance": None, "maintenanceHistory": existing.get("maintenanceHistory", []) if existing else [], "registeredAt": existing.get("registeredAt") if existing else _iso(now), "lastSeenAt": _iso(seen_at), "heartbeatCount": int(existing.get("heartbeatCount", 0)) + 1 if existing else 1, "lastHealth": "ONLINE"}
            recovered_ids = {"demo-rtx-tpe-01", "demo-rtx-tpe-02"}
            for alert in data["alerts"]:
                if alert["agentId"] in recovered_ids and not alert.get("resolvedAt"):
                    alert["resolvedAt"] = _iso(now)
                    alert["resolution"] = "DEMO_HEARTBEAT_RECOVERED"
            data["events"] = (data["events"] + [{"at": _iso(now), "event": "DEMO_FLEET_SEEDED", "actor": actor}])[-200:]
            self._write(data)
        if self.ledger:
            self.ledger.append("AGENT_FLEET_DEMO_SEEDED", actor, "demo-fleet", {"agents": len(templates), "productionEvidence": False})
        return self.sweep(now)
