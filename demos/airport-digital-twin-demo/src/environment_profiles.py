from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from config_generator import validate_config
from connection_jobs import config_digest


ENVIRONMENTS = ("DEVELOPMENT", "STAGING", "PRODUCTION")
TRANSITIONS = {("DEVELOPMENT", "STAGING"), ("STAGING", "PRODUCTION")}
FIELD_LABELS = {
    "provider": "身分供應商", "tenantId": "Entra Tenant", "oktaDomain": "Okta Domain",
    "clientId": "OIDC Client", "nucleusHost": "Nucleus 主機", "projectPath": "OpenUSD 專案路徑",
    "kitImage": "Kit Container Image", "siem": "SIEM 類型", "siemIdentifier": "SIEM 識別資訊",
}
HIGH_RISK_FIELDS = {"provider", "tenantId", "oktaDomain", "clientId", "nucleusHost", "projectPath", "kitImage", "siem", "siemIdentifier"}
DEFAULT_DEVELOPMENT = {
    "provider": "entra", "tenantId": "00000000-0000-0000-0000-000000000000", "oktaDomain": "",
    "clientId": "11111111-1111-1111-1111-111111111111", "nucleusHost": "nucleus.company.example",
    "projectPath": "Projects/AirportDigitalTwin", "kitImage": "registry.company.example/omniverse/kit-approved:stable",
    "siem": "sentinel", "siemIdentifier": "22222222-2222-2222-2222-222222222222",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def diff_configs(before, after):
    before, after = before or {}, after or {}
    differences = []
    for key in FIELD_LABELS:
        left, right = before.get(key, ""), after.get(key, "")
        if left != right:
            differences.append({"field": key, "label": FIELD_LABELS[key], "before": left or "未設定", "after": right or "未設定", "severity": "HIGH" if key in HIGH_RISK_FIELDS else "MEDIUM"})
    return differences


class EnvironmentProfileStore:
    def __init__(self, path, ledger=None):
        self.path, self.ledger, self._lock = Path(path), ledger, threading.Lock()

    def _initial(self):
        desired = validate_config(DEFAULT_DEVELOPMENT)
        return {"profiles": {
            "DEVELOPMENT": {"environment": "DEVELOPMENT", "revision": 1, "lifecycle": "DRAFT", "desired": desired, "desiredSha256": config_digest(desired), "observed": None, "updatedAt": _now(), "updatedBy": "system-seed"},
            "STAGING": {"environment": "STAGING", "revision": 0, "lifecycle": "EMPTY", "desired": None, "desiredSha256": None, "observed": None},
            "PRODUCTION": {"environment": "PRODUCTION", "revision": 0, "lifecycle": "EMPTY", "desired": None, "desiredSha256": None, "observed": None},
        }, "events": []}

    def _read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else self._initial()

    def _write(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        temp.replace(self.path)

    def _event(self, state, event, actor, details):
        item = {"at": _now(), "event": event, "actor": actor, **details}
        state["events"] = (state.get("events") or [])[-99:] + [item]
        return item

    def list(self, left="DEVELOPMENT", right="STAGING"):
        left, right = self._environment(left), self._environment(right)
        with self._lock:
            state = self._read()
            return {"ok": True, "profiles": [self._public(state["profiles"][name]) for name in ENVIRONMENTS],
                    "comparison": self._comparison(state, left, right), "events": list(reversed(state.get("events", [])[-15:])),
                    "rules": ["Development 可直接更新；Staging／Production 只能依序升級。", "每次升級前必須有同一設定 Digest 的 Agent Observed Snapshot 且無漂移。", "Demo 回執最多只能升級至 Staging；Production 必須是真實 Agent PASS、有效 Workload Identity、Readiness 通過且 Ledger 完整。"]}

    def save_development(self, actor, payload):
        desired = validate_config(payload)
        with self._lock:
            state = self._read();profile = state["profiles"]["DEVELOPMENT"]
            digest = config_digest(desired)
            if digest != profile.get("desiredSha256"):
                profile.update({"desired": desired, "desiredSha256": digest, "revision": int(profile.get("revision", 0)) + 1,
                                "lifecycle": "DRAFT", "observed": None, "updatedAt": _now(), "updatedBy": actor})
                self._event(state, "PROFILE_UPDATED", actor, {"environment": "DEVELOPMENT", "revision": profile["revision"], "desiredSha256": digest})
                self._write(state)
        if self.ledger:
            self.ledger.append("ENVIRONMENT_PROFILE_UPDATED", actor, "DEVELOPMENT", {"revision": profile["revision"], "desiredSha256": profile["desiredSha256"]})
        return self._public(profile)

    def observe(self, environment, actor, job):
        environment = self._environment(environment)
        if job.get("status") not in {"PASSED", "SIMULATED"} or not job.get("receipt"):
            raise ValueError("A completed controlled-agent receipt is required")
        with self._lock:
            state = self._read();profile = state["profiles"][environment]
            if not profile.get("desired"):
                raise ValueError("Environment has no desired profile")
            profile["observed"] = {"config": copy.deepcopy(job["config"]), "configSha256": job["configSha256"], "jobId": job["id"],
                                   "jobStatus": job["status"], "mode": job["receipt"]["mode"], "agentId": job["receipt"]["agentId"],
                                   "workloadIdentity": copy.deepcopy(job.get("workloadIdentity")),
                                   "receiptSignature": job["receipt"]["signature"], "observedAt": job.get("completedAt") or _now()}
            drift = diff_configs(profile["desired"], profile["observed"]["config"])
            self._event(state, "OBSERVATION_CAPTURED", actor, {"environment": environment, "jobId": job["id"], "driftCount": len(drift), "mode": job["receipt"]["mode"]})
            self._write(state)
        if self.ledger:
            self.ledger.append("ENVIRONMENT_OBSERVED", actor, environment, {"jobId": job["id"], "configSha256": job["configSha256"], "driftCount": len(drift), "mode": job["receipt"]["mode"]})
        return self._public(profile)

    def promote(self, actor, source, target, allow_demo=False, production_ready=False, ledger_ok=False):
        source, target = self._environment(source), self._environment(target)
        if (source, target) not in TRANSITIONS:
            raise ValueError("Only Development → Staging → Production promotion is allowed")
        with self._lock:
            state = self._read();source_profile = state["profiles"][source];target_profile = state["profiles"][target]
            if not source_profile.get("desired") or not source_profile.get("observed"):
                raise ValueError("Source environment requires desired and observed snapshots")
            drift = diff_configs(source_profile["desired"], source_profile["observed"]["config"])
            if drift:
                raise ValueError("Source environment has configuration drift")
            mode = source_profile["observed"]["mode"]
            actual_pass = source_profile["observed"]["jobStatus"] == "PASSED" and mode == "CONTROLLED_HOST"
            if target == "STAGING" and not actual_pass and not (allow_demo and mode == "DEMO_SIMULATION"):
                raise PermissionError("Staging requires an actual PASS or an explicitly allowed local-demo receipt")
            if target == "PRODUCTION":
                if not actual_pass:
                    raise PermissionError("Production requires an actual controlled-host PASS")
                identity = source_profile["observed"].get("workloadIdentity") or {}
                if identity.get("authLevel") != "WORKLOAD_IDENTITY" or not identity.get("productionEligible"):
                    raise PermissionError("Production requires workload-identity-bound Agent evidence")
                if not production_ready:
                    raise PermissionError("Production readiness checks have not passed")
                if not ledger_ok:
                    raise PermissionError("Governance ledger integrity is not verified")
            target_profile.update({"desired": copy.deepcopy(source_profile["desired"]), "desiredSha256": source_profile["desiredSha256"],
                                   "revision": int(target_profile.get("revision", 0)) + 1, "lifecycle": "DEMO_PROMOTED" if not actual_pass else "PROMOTED",
                                   "observed": None, "updatedAt": _now(), "updatedBy": actor, "promotedFrom": source,
                                   "promotionEvidenceJobId": source_profile["observed"]["jobId"]})
            self._event(state, "PROFILE_PROMOTED", actor, {"source": source, "target": target, "revision": target_profile["revision"], "mode": mode, "desiredSha256": target_profile["desiredSha256"]})
            self._write(state)
        if self.ledger:
            self.ledger.append("ENVIRONMENT_PROFILE_PROMOTED", actor, target, {"source": source, "revision": target_profile["revision"], "mode": mode, "desiredSha256": target_profile["desiredSha256"]})
        return self._public(target_profile)

    def comparison(self, left, right):
        left, right = self._environment(left), self._environment(right)
        with self._lock:
            return self._comparison(self._read(), left, right)

    def _comparison(self, state, left, right):
        a, b = state["profiles"][left], state["profiles"][right]
        return {"left": left, "right": right, "differences": diff_configs(a.get("desired"), b.get("desired")),
                "sameDigest": bool(a.get("desiredSha256")) and a.get("desiredSha256") == b.get("desiredSha256")}

    @staticmethod
    def _environment(value):
        value = str(value).upper()
        if value not in ENVIRONMENTS:
            raise ValueError("Unsupported environment")
        return value

    @staticmethod
    def _public(profile):
        drift = diff_configs(profile.get("desired"), (profile.get("observed") or {}).get("config")) if profile.get("observed") else []
        if not profile.get("desired"):
            status = "EMPTY"
        elif not profile.get("observed"):
            status = "UNVERIFIED"
        elif drift:
            status = "DRIFT"
        elif profile["observed"].get("mode") == "DEMO_SIMULATION":
            status = "DEMO_SYNC"
        else:
            status = "IN_SYNC"
        return {**{key: copy.deepcopy(value) for key, value in profile.items() if key != "observed"}, "status": status,
                "observed": copy.deepcopy(profile.get("observed")), "drift": drift, "driftCount": len(drift)}
