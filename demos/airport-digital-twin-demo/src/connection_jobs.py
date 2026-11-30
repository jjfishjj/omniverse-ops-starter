from __future__ import annotations

import hashlib
import hmac
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config_generator import validate_config


CHECK_IDS = {"oidc", "nucleus", "registry", "siem"}
ACTUAL_STATUSES = {"PASS", "FAIL", "SKIPPED"}


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.isoformat()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def config_digest(config):
    return hashlib.sha256(_canonical(config)).hexdigest()


def sign_receipt(receipt, secret):
    unsigned = {key: value for key, value in receipt.items() if key != "signature"}
    return hmac.new(secret.encode(), _canonical(unsigned), hashlib.sha256).hexdigest()


def _parse_time(value, label):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid {label}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include timezone")
    return parsed.astimezone(timezone.utc)


def validate_receipt(receipt, job, secret, allow_simulated=False):
    if not isinstance(receipt, dict):
        raise ValueError("Receipt must be an object")
    allowed = {"version", "jobId", "agentId", "configSha256", "startedAt", "completedAt",
               "overall", "mode", "credentialTtlSeconds", "checks", "nonce", "signature"}
    if set(receipt) - allowed:
        raise ValueError("Receipt contains unsupported fields")
    if receipt.get("version") != 1 or receipt.get("jobId") != job["id"]:
        raise ValueError("Receipt identity does not match job")
    if receipt.get("configSha256") != job["configSha256"]:
        raise ValueError("Receipt configuration digest mismatch")
    if not isinstance(receipt.get("agentId"), str) or not 3 <= len(receipt["agentId"]) <= 80:
        raise ValueError("Invalid agent identity")
    started, completed = _parse_time(receipt.get("startedAt"), "startedAt"), _parse_time(receipt.get("completedAt"), "completedAt")
    if completed < started or completed - started > timedelta(minutes=15):
        raise ValueError("Receipt execution window is invalid")
    statuses = ACTUAL_STATUSES | ({"SIMULATED"} if allow_simulated else set())
    expected_overall = {"PASS", "FAIL"} | ({"SIMULATED"} if allow_simulated else set())
    if receipt.get("overall") not in expected_overall:
        raise ValueError("Invalid receipt overall status")
    checks = receipt.get("checks")
    if not isinstance(checks, list) or {item.get("id") for item in checks if isinstance(item, dict)} != CHECK_IDS or len(checks) != 4:
        raise ValueError("Receipt must include the four expected checks")
    for item in checks:
        if set(item) - {"id", "status", "latencyMs", "detail"} or item.get("status") not in statuses:
            raise ValueError("Invalid receipt check")
        if not isinstance(item.get("detail"), str) or len(item["detail"]) > 240:
            raise ValueError("Receipt detail is invalid")
        lowered = item["detail"].lower()
        if any(word in lowered for word in ("password=", "secret=", "token=", "authorization:")):
            raise ValueError("Receipt detail may contain sensitive data")
        latency = item.get("latencyMs")
        if latency is not None and (not isinstance(latency, int) or latency < 0 or latency > 900000):
            raise ValueError("Receipt latency is invalid")
    ttl = receipt.get("credentialTtlSeconds")
    if allow_simulated:
        if ttl != 0 or receipt.get("mode") != "DEMO_SIMULATION":
            raise ValueError("Simulated receipt is mislabeled")
    elif not isinstance(ttl, int) or not 1 <= ttl <= 3600 or receipt.get("mode") != "CONTROLLED_HOST":
        raise ValueError("Actual receipt requires short-lived credentials")
    supplied = str(receipt.get("signature", ""))
    if not secret or not hmac.compare_digest(supplied, sign_receipt(receipt, secret)):
        raise PermissionError("Invalid agent receipt signature")
    return receipt


class ConnectionJobStore:
    def __init__(self, path, ledger=None):
        self.path, self.ledger, self._lock = Path(path), ledger, threading.Lock()

    def _read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else []

    def _write(self, records):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")
        temp.replace(self.path)

    def create(self, actor, payload, demo_only=False):
        config = validate_config(payload)
        now = _now()
        record = {"id": uuid.uuid4().hex[:12], "status": "QUEUED", "requestedBy": actor,
                  "requestedAt": _iso(now), "expiresAt": _iso(now + timedelta(minutes=15)),
                  "config": config, "configSha256": config_digest(config), "receipt": None,
                  "demoOnly": bool(demo_only), "reassignments": []}
        with self._lock:
            records = self._read()
            if sum(item["status"] in {"QUEUED", "RUNNING"} for item in records) >= 20:
                raise ValueError("Too many pending connection jobs")
            records.append(record)
            self._write(records[-100:])
        if self.ledger:
            self.ledger.append("CONNECTION_AGENT_JOB_CREATED", actor, record["id"], {"configSha256": record["configSha256"], "provider": config["provider"], "siem": config["siem"]})
        return record

    def list(self):
        with self._lock:
            records = self._read()
            return {"ok": True, "jobs": [self._public(item) for item in reversed(records[-30:])]}

    def claim(self, agent_id, job_id=None):
        if not isinstance(agent_id, str) or not 3 <= len(agent_id.strip()) <= 80:
            raise ValueError("Invalid agent identity")
        now = _now()
        with self._lock:
            records = self._read()
            for item in records:
                if item["status"] == "RUNNING" and _parse_time(item["leaseExpiresAt"], "leaseExpiresAt") < now:
                    previous = item.get("agentId")
                    item.update({"status": "QUEUED", "previousAgentId": previous, "agentId": None,
                                 "dispatchPending": False, "leaseExpiredAt": _iso(now)})
                if item["status"] == "QUEUED" and _parse_time(item["expiresAt"], "expiresAt") < now:
                    item["status"] = "EXPIRED"
            dispatched = next((item for item in records if item["status"] == "RUNNING" and item.get("agentId") == agent_id.strip() and item.get("dispatchPending") and (job_id is None or item["id"] == job_id)), None)
            if dispatched:
                dispatched["dispatchPending"] = False
                dispatched["dispatchedAt"] = _iso(now)
                self._write(records)
                return dispatched
            job = next((item for item in records if item["status"] == "QUEUED" and (not item.get("preferredAgentId") or item.get("preferredAgentId") == agent_id.strip()) and (job_id is None or item["id"] == job_id)), None)
            if not job:
                self._write(records)
                return None
            job.update({"status": "RUNNING", "agentId": agent_id.strip(), "claimedAt": _iso(now), "leaseExpiresAt": _iso(now + timedelta(minutes=5)), "dispatchPending": False})
            job.pop("preferredAgentId", None)
            self._write(records)
        if self.ledger:
            self.ledger.append("CONNECTION_AGENT_JOB_CLAIMED", agent_id, job["id"], {"configSha256": job["configSha256"]})
        return job

    def reassign(self, job_id, actor, target_agent_id, reason="CURRENT_AGENT_OFFLINE"):
        if not isinstance(target_agent_id, str) or not 3 <= len(target_agent_id.strip()) <= 80:
            raise ValueError("Invalid target agent identity")
        now = _now()
        with self._lock:
            records = self._read()
            job = next((item for item in records if item["id"] == job_id), None)
            if not job:
                raise FileNotFoundError("Connection job not found")
            if job["status"] != "RUNNING":
                raise ValueError("Only a running job can be reassigned")
            previous = job.get("agentId")
            target = target_agent_id.strip()
            if not previous or previous == target:
                raise ValueError("Job requires a different target agent")
            history = list(job.get("reassignments", []))
            history.append({"at": _iso(now), "actor": actor, "sourceAgentId": previous, "targetAgentId": target, "reason": reason})
            job.update({"agentId": target, "claimedAt": _iso(now), "leaseExpiresAt": _iso(now + timedelta(minutes=5)),
                        "dispatchPending": True, "reassignments": history[-10:]})
            self._write(records)
        if self.ledger:
            self.ledger.append("CONNECTION_AGENT_JOB_REASSIGNED", actor, job_id, {"sourceAgentId": previous, "targetAgentId": target, "reason": reason, "attempt": len(history)})
        return self._public(job)

    def running_for_agent(self, agent_id):
        with self._lock:
            return next((item for item in reversed(self._read()) if item.get("status") == "RUNNING" and item.get("agentId") == agent_id), None)

    def running_jobs_for_agent(self, agent_id):
        with self._lock:
            return [self._public(item) for item in self._read() if item.get("status") == "RUNNING" and item.get("agentId") == agent_id]

    def complete(self, job_id, receipt, secret, allow_simulated=False, workload_identity=None):
        with self._lock:
            records = self._read()
            job = next((item for item in records if item["id"] == job_id), None)
            if not job:
                raise FileNotFoundError("Connection job not found")
            if job["status"] != "RUNNING":
                raise ValueError("Connection job is not running")
            validate_receipt(receipt, job, secret, allow_simulated)
            if receipt["agentId"] != job.get("agentId"):
                raise PermissionError("Receipt agent does not own this job")
            final = "SIMULATED" if receipt["overall"] == "SIMULATED" else ("PASSED" if receipt["overall"] == "PASS" else "FAILED")
            job.update({"status": final, "completedAt": receipt["completedAt"], "receipt": receipt,
                        "workloadIdentity": workload_identity})
            self._write(records)
        if self.ledger:
            self.ledger.append("CONNECTION_AGENT_JOB_COMPLETED", receipt["agentId"], job_id, {"status": final, "configSha256": job["configSha256"], "workloadIdentityId": (workload_identity or {}).get("identityId"), "authLevel": (workload_identity or {}).get("authLevel"), "checks": {item["id"]: item["status"] for item in receipt["checks"]}})
        return self._public(job)

    def get(self, job_id):
        with self._lock:
            job = next((item for item in self._read() if item["id"] == job_id), None)
            if not job:
                raise FileNotFoundError("Connection job not found")
            return job

    def latest_completed(self, config_sha256=None):
        with self._lock:
            records = self._read()
            job = next((item for item in reversed(records) if item.get("status") in {"PASSED", "SIMULATED"} and (config_sha256 is None or item.get("configSha256") == config_sha256)), None)
            if not job:
                raise FileNotFoundError("No completed connection-agent receipt is available")
            return job

    @staticmethod
    def _public(item):
        result = {key: value for key, value in item.items() if key != "config"}
        result["targets"] = {"provider": item["config"]["provider"], "nucleusHost": item["config"]["nucleusHost"], "siem": item["config"]["siem"]}
        return result
