from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse


AGENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,79}$")
HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")
METHODS = {"MTLS", "OIDC"}
ENVIRONMENTS = {"DEVELOPMENT", "STAGING", "PRODUCTION", "SHARED"}


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat()


def _parse_time(value, label):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid {label}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include timezone")
    return parsed.astimezone(timezone.utc)


def _safe_text(value, label, maximum=240):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"Invalid {label}")
    lowered = value.lower()
    if any(word in lowered for word in ("password=", "secret=", "token=", "authorization:")):
        raise ValueError(f"{label} may not contain sensitive data")
    return value.strip()


def _validate_agent_id(value):
    value = _safe_text(value, "agent identity", 80)
    if not AGENT_ID.fullmatch(value):
        raise ValueError("Invalid agent identity")
    return value


def _validate_workload_id(value):
    value = _safe_text(value, "workload identity", 240)
    parsed = urlparse(value)
    if parsed.scheme == "spiffe" and parsed.netloc and parsed.path.startswith("/"):
        return value
    if value.startswith("urn:") and len(value.split(":")) >= 3:
        return value
    raise ValueError("Workload identity must be a SPIFFE URI or URN")


def _validate_https_url(value, label):
    value = _safe_text(value, label, 240)
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError(f"{label} must be a clean HTTPS URL")
    return value.rstrip("/")


def _normalize_binding(method, payload, now):
    if not isinstance(payload, dict):
        raise ValueError("Credential binding must be an object")
    expires = _parse_time(payload.get("expiresAt"), "credential expiresAt")
    if not now + timedelta(minutes=5) <= expires <= now + timedelta(days=397):
        raise ValueError("Credential validity must be between five minutes and 397 days")
    base = {
        "id": uuid.uuid4().hex[:12],
        "status": "ACTIVE",
        "createdAt": _iso(now),
        "notBeforeAt": _iso(now),
        "expiresAt": _iso(expires),
    }
    if method == "MTLS":
        allowed = {"fingerprintSha256", "subject", "issuer", "expiresAt"}
        if set(payload) - allowed:
            raise ValueError("Unsupported mTLS binding fields")
        fingerprint = str(payload.get("fingerprintSha256", "")).replace(":", "").lower()
        if not HEX_SHA256.fullmatch(fingerprint):
            raise ValueError("mTLS certificate fingerprint must be SHA-256")
        return {**base, "kind": "CERTIFICATE_SHA256", "fingerprintSha256": fingerprint,
                "subject": _safe_text(payload.get("subject"), "certificate subject"),
                "issuer": _safe_text(payload.get("issuer"), "certificate issuer")}
    if method == "OIDC":
        allowed = {"issuer", "subject", "audience", "expiresAt"}
        if set(payload) - allowed:
            raise ValueError("Unsupported OIDC binding fields")
        return {**base, "kind": "OIDC_SUBJECT", "issuer": _validate_https_url(payload.get("issuer"), "OIDC issuer"),
                "subject": _safe_text(payload.get("subject"), "OIDC subject"),
                "audience": _safe_text(payload.get("audience"), "OIDC audience", 160)}
    raise ValueError("Unsupported workload identity method")


class WorkloadIdentityStore:
    def __init__(self, path, ledger=None, rotation_due_days=7):
        self.path = Path(path)
        self.ledger = ledger
        self.rotation_due_days = rotation_due_days
        self._lock = threading.Lock()

    def _read(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {"identities": [], "events": []}

    def _write(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        temp.replace(self.path)

    def _event(self, state, event, actor, identity, details=None, now=None):
        item = {"at": _iso(now or _now()), "event": event, "actor": actor, "identityId": identity["id"],
                "agentId": identity["agentId"], **(details or {})}
        state["events"] = (state.get("events") or [])[-199:] + [item]
        return item

    def _active_credential(self, identity, now):
        for credential in reversed(identity.get("credentials", [])):
            if credential["status"] == "REVOKED":
                continue
            not_before = _parse_time(credential["notBeforeAt"], "credential notBeforeAt")
            expires = _parse_time(credential["expiresAt"], "credential expiresAt")
            if not not_before <= now < expires:
                continue
            if credential["status"] == "GRACE" and now >= _parse_time(credential["graceUntil"], "credential graceUntil"):
                continue
            return credential
        return None

    def _public(self, identity, now):
        active = self._active_credential(identity, now) if identity.get("state") == "ACTIVE" else None
        effective_state = identity.get("state", "ACTIVE")
        if effective_state == "ACTIVE" and active is None:
            effective_state = "EXPIRED"
        days_remaining = max(0, int((_parse_time(active["expiresAt"], "credential expiresAt") - now).total_seconds() // 86400)) if active else 0
        return {**{key: value for key, value in identity.items() if key != "state"}, "state": effective_state,
                "activeCredentialId": active["id"] if active else None, "daysRemaining": days_remaining,
                "rotationDue": bool(active and days_remaining <= self.rotation_due_days),
                "productionEligible": bool(active and not identity.get("demo") and effective_state == "ACTIVE" and identity.get("environment") in {"PRODUCTION", "SHARED"})}

    def list(self, now=None):
        now = now or _now()
        with self._lock:
            state = self._read()
            identities = [self._public(item, now) for item in state["identities"]]
            identities.sort(key=lambda item: (item["state"] != "ACTIVE", item["environment"], item["agentId"]))
            return {"ok": True, "generatedAt": _iso(now), "rotationDueDays": self.rotation_due_days,
                    "summary": {"total": len(identities), "active": sum(item["state"] == "ACTIVE" for item in identities),
                                "mtls": sum(item["method"] == "MTLS" for item in identities),
                                "oidc": sum(item["method"] == "OIDC" for item in identities),
                                "rotationDue": sum(item["rotationDue"] for item in identities),
                                "revoked": sum(item["state"] == "REVOKED" for item in identities)},
                    "identities": identities, "events": list(reversed(state.get("events", [])[-20:]))}

    def provision(self, actor, payload, demo=False, now=None):
        now = now or _now()
        if not isinstance(payload, dict):
            raise ValueError("Workload identity request must be an object")
        allowed = {"agentId", "workloadId", "environment", "method", "binding"}
        if set(payload) - allowed:
            raise ValueError("Unsupported workload identity fields")
        agent_id = _validate_agent_id(payload.get("agentId"))
        workload_id = _validate_workload_id(payload.get("workloadId"))
        environment = _safe_text(payload.get("environment", "STAGING"), "environment", 20).upper()
        method = _safe_text(payload.get("method"), "identity method", 10).upper()
        if environment not in ENVIRONMENTS or method not in METHODS:
            raise ValueError("Unsupported workload identity environment or method")
        credential = _normalize_binding(method, payload.get("binding"), now)
        record = {"id": uuid.uuid4().hex[:12], "agentId": agent_id, "workloadId": workload_id,
                  "environment": environment, "method": method, "state": "ACTIVE", "demo": bool(demo),
                  "createdAt": _iso(now), "createdBy": actor, "credentials": [credential], "rotations": []}
        with self._lock:
            state = self._read()
            if any(item["workloadId"] == workload_id for item in state["identities"]):
                raise ValueError("Workload identity already exists")
            if any(item["agentId"] == agent_id and item.get("state") == "ACTIVE" for item in state["identities"]):
                raise ValueError("Agent already has an active workload identity")
            state["identities"].append(record)
            self._event(state, "WORKLOAD_IDENTITY_PROVISIONED", actor, record, {"method": method, "environment": environment}, now)
            self._write(state)
        if self.ledger:
            self.ledger.append("WORKLOAD_IDENTITY_PROVISIONED", actor, record["id"], {"agentId": agent_id, "workloadId": workload_id, "method": method, "environment": environment, "demo": bool(demo)})
        return self._public(record, now)

    def rotate(self, identity_id, actor, binding, grace_seconds=900, now=None):
        now = now or _now()
        if not isinstance(grace_seconds, int) or not 0 <= grace_seconds <= 3600:
            raise ValueError("Rotation grace period must be between 0 and 3600 seconds")
        with self._lock:
            state = self._read()
            identity = next((item for item in state["identities"] if item["id"] == identity_id), None)
            if not identity:
                raise FileNotFoundError("Workload identity not found")
            if identity.get("state") != "ACTIVE":
                raise PermissionError("Revoked workload identity cannot be rotated")
            credential = _normalize_binding(identity["method"], binding, now)
            previous = self._active_credential(identity, now)
            if not previous:
                raise ValueError("Workload identity has no active credential to rotate")
            unchanged = credential["fingerprintSha256"] == previous["fingerprintSha256"] if identity["method"] == "MTLS" else all(credential[key] == previous[key] for key in ("issuer", "subject", "audience"))
            if unchanged:
                raise ValueError("Rotation requires a different credential binding")
            previous["status"] = "GRACE"
            previous["graceUntil"] = _iso(min(_parse_time(previous["expiresAt"], "credential expiresAt"), now + timedelta(seconds=grace_seconds)))
            identity["credentials"].append(credential)
            rotation = {"at": _iso(now), "actor": actor, "previousCredentialId": previous["id"],
                        "newCredentialId": credential["id"], "graceSeconds": grace_seconds}
            identity["rotations"] = (identity.get("rotations") or [])[-19:] + [rotation]
            self._event(state, "WORKLOAD_CREDENTIAL_ROTATED", actor, identity, rotation, now)
            self._write(state)
            result = self._public(identity, now)
        if self.ledger:
            self.ledger.append("WORKLOAD_CREDENTIAL_ROTATED", actor, identity_id, {"agentId": result["agentId"], "method": result["method"], "previousCredentialId": previous["id"], "newCredentialId": credential["id"], "graceSeconds": grace_seconds})
        return result

    def revoke(self, identity_id, actor, reason, now=None):
        now = now or _now()
        reason = _safe_text(reason, "revocation reason", 240)
        with self._lock:
            state = self._read()
            identity = next((item for item in state["identities"] if item["id"] == identity_id), None)
            if not identity:
                raise FileNotFoundError("Workload identity not found")
            if identity.get("state") == "REVOKED":
                raise ValueError("Workload identity is already revoked")
            identity.update({"state": "REVOKED", "revokedAt": _iso(now), "revokedBy": actor, "revocationReason": reason})
            for credential in identity.get("credentials", []):
                credential["status"] = "REVOKED"
                credential["revokedAt"] = _iso(now)
            self._event(state, "WORKLOAD_IDENTITY_REVOKED", actor, identity, {"reason": reason}, now)
            self._write(state)
            result = self._public(identity, now)
        if self.ledger:
            self.ledger.append("WORKLOAD_IDENTITY_REVOKED", actor, identity_id, {"agentId": result["agentId"], "reason": reason})
        return result

    def authenticate(self, headers, expected_agent_id=None, proxy_secret="", allow_legacy=False, legacy_token="", now=None):
        now = now or _now()
        if expected_agent_id is not None:
            expected_agent_id = _validate_agent_id(expected_agent_id)
        verified = str(headers.get("X-Airport-Workload-Verified", "")).lower() == "true"
        supplied_proxy = str(headers.get("X-Airport-Workload-Proxy-Secret", ""))
        if verified and proxy_secret and hmac.compare_digest(supplied_proxy, proxy_secret):
            workload_id = str(headers.get("X-Agent-Workload-Id", ""))
            credential_id = str(headers.get("X-Agent-Credential-Id", ""))
            with self._lock:
                state = self._read()
                identity = next((item for item in state["identities"] if item["workloadId"] == workload_id), None)
                if not identity or identity.get("state") != "ACTIVE":
                    raise PermissionError("Workload identity is unknown or revoked")
                if expected_agent_id and identity["agentId"] != expected_agent_id:
                    raise PermissionError("Workload identity does not match Agent identity")
                active_ids = {item["id"] for item in identity.get("credentials", []) if item["status"] != "REVOKED" and _parse_time(item["notBeforeAt"], "credential notBeforeAt") <= now < _parse_time(item["expiresAt"], "credential expiresAt") and (item["status"] != "GRACE" or now < _parse_time(item["graceUntil"], "credential graceUntil"))}
                method = str(headers.get("X-Agent-Auth-Method", "")).upper()
                if method != identity["method"]:
                    raise PermissionError("Workload authentication method mismatch")
                if method == "MTLS":
                    fingerprint = str(headers.get("X-Client-Cert-SHA256", "")).replace(":", "").lower()
                    credential = next((item for item in identity.get("credentials", []) if item["id"] in active_ids and hmac.compare_digest(fingerprint,item.get("fingerprintSha256","")) and (not credential_id or item["id"]==credential_id)),None)
                else:
                    values = (str(headers.get("X-OIDC-Issuer", "")).rstrip("/"), str(headers.get("X-OIDC-Subject", "")), str(headers.get("X-OIDC-Audience", "")))
                    credential = next((item for item in identity.get("credentials", []) if item["id"] in active_ids and all(hmac.compare_digest(left,right) for left,right in zip(values,(item.get("issuer",""),item.get("subject",""),item.get("audience","")))) and (not credential_id or item["id"]==credential_id)),None)
                if not credential:
                    raise PermissionError("Workload credential is expired, revoked or does not match verified gateway claims")
                credential_id=credential["id"]
                identity["lastAuthenticatedAt"] = _iso(now)
                identity["lastCredentialId"] = credential_id
                self._write(state)
                result = self._public(identity, now)
            return {"authLevel": "WORKLOAD_IDENTITY", "identityId": result["id"], "agentId": result["agentId"],
                    "workloadId": result["workloadId"], "method": result["method"], "credentialId": credential_id,
                    "productionEligible": result["productionEligible"], "state": result["state"]}
        if allow_legacy and legacy_token:
            supplied = str(headers.get("X-Deploy-Agent-Token", ""))
            if supplied and hmac.compare_digest(supplied, legacy_token):
                if not expected_agent_id:
                    raise PermissionError("Legacy Agent authentication requires an explicit Agent identity")
                return {"authLevel": "LEGACY_SHARED_TOKEN", "identityId": None, "agentId": expected_agent_id,
                        "workloadId": f"legacy://{expected_agent_id}", "method": "LEGACY", "credentialId": None,
                        "productionEligible": False, "state": "LEGACY"}
        raise PermissionError("Verified Agent workload identity required")

    def get(self, identity_id, now=None):
        now = now or _now()
        with self._lock:
            identity = next((item for item in self._read()["identities"] if item["id"] == identity_id), None)
            if not identity:
                raise FileNotFoundError("Workload identity not found")
            return self._public(identity, now)

    def for_agent(self, agent_id, now=None):
        now = now or _now()
        with self._lock:
            candidates = [item for item in self._read()["identities"] if item["agentId"] == agent_id]
            identity = next((item for item in reversed(candidates) if item.get("state") == "ACTIVE"), candidates[-1] if candidates else None)
            return self._public(identity, now) if identity else None

    def is_active(self, identity_id, agent_id=None, now=None):
        identity = self.get(identity_id, now)
        return identity["state"] == "ACTIVE" and identity["productionEligible"] and (agent_id is None or identity["agentId"] == agent_id)

    def rotate_demo(self, identity_id, actor, now=None):
        now = now or _now()
        identity = self.get(identity_id, now)
        if not identity.get("demo"):
            raise PermissionError("Automatic demo rotation is limited to demo identities")
        generation = len(identity.get("credentials", [])) + 1
        expires = _iso(now + timedelta(days=30))
        if identity["method"] == "MTLS":
            binding = {"fingerprintSha256": hashlib.sha256(f"{identity['agentId']}:rotation:{generation}".encode()).hexdigest(),
                       "subject": f"CN={identity['agentId']}", "issuer": "CN=Airport Demo Workload CA", "expiresAt": expires}
        else:
            binding = {"issuer": "https://workload.demo.invalid", "subject": f"system:serviceaccount:omniverse:{identity['agentId']}-v{generation}",
                       "audience": "airport-agent-bridge", "expiresAt": expires}
        return self.rotate(identity_id, actor, binding, now=now)

    def seed_demo(self, actor, now=None):
        now = now or _now()
        specs = [
            {"agentId": "demo-rtx-tpe-01", "workloadId": "spiffe://airport.demo/agents/demo-rtx-tpe-01", "environment": "STAGING", "method": "MTLS",
             "binding": {"fingerprintSha256": hashlib.sha256(b"demo-rtx-tpe-01:v1").hexdigest(), "subject": "CN=demo-rtx-tpe-01", "issuer": "CN=Airport Demo Workload CA", "expiresAt": _iso(now + timedelta(days=30))}},
            {"agentId": "demo-rtx-tpe-02", "workloadId": "spiffe://airport.demo/agents/demo-rtx-tpe-02", "environment": "STAGING", "method": "OIDC",
             "binding": {"issuer": "https://workload.demo.invalid", "subject": "system:serviceaccount:omniverse:demo-rtx-tpe-02", "audience": "airport-agent-bridge", "expiresAt": _iso(now + timedelta(days=30))}},
            {"agentId": "demo-rtx-offline", "workloadId": "spiffe://airport.demo/agents/demo-rtx-offline", "environment": "STAGING", "method": "MTLS",
             "binding": {"fingerprintSha256": hashlib.sha256(b"demo-rtx-offline:v1").hexdigest(), "subject": "CN=demo-rtx-offline", "issuer": "CN=Airport Demo Workload CA", "expiresAt": _iso(now + timedelta(days=5))}},
        ]
        for spec in specs:
            existing = self.for_agent(spec["agentId"], now)
            if existing is None:
                self.provision(actor, spec, demo=True, now=now)
            elif existing["state"] == "REVOKED" and existing.get("demo"):
                generation = sum(item["agentId"] == spec["agentId"] for item in self.list(now)["identities"]) + 1
                replacement = {**spec, "workloadId": f"{spec['workloadId']}/generation-{generation}",
                               "binding": dict(spec["binding"])}
                if replacement["method"] == "OIDC":
                    replacement["binding"]["subject"] = f"{replacement['binding']['subject']}:generation-{generation}"
                self.provision(actor, replacement, demo=True, now=now)
        return self.list(now)
