from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import socket
import ssl
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from connection_jobs import sign_receipt


def _now():
    return datetime.now(timezone.utc)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class SecretEnvelope:
    value: str
    expires_at: datetime

    @property
    def ttl_seconds(self):
        return int((self.expires_at - _now()).total_seconds())


def load_secret_envelope(path, allowed_root="/run/secrets", max_ttl_seconds=3600):
    secret_path = Path(path).resolve()
    root = Path(allowed_root).resolve()
    if root not in secret_path.parents:
        raise PermissionError("Credential file must be inside the approved secret mount")
    if not secret_path.is_file() or secret_path.stat().st_size > 8192:
        raise ValueError("Credential file is missing or too large")
    try:
        payload = json.loads(secret_path.read_text())
        expires = datetime.fromisoformat(str(payload["expiresAt"]).replace("Z", "+00:00")).astimezone(timezone.utc)
        value = payload["value"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Credential must be a JSON envelope with value and expiresAt") from exc
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError("Credential value is invalid")
    ttl = int((expires - _now()).total_seconds())
    if not 1 <= ttl <= max_ttl_seconds:
        raise ValueError("Credential is expired or exceeds the one-hour TTL")
    return SecretEnvelope(value, expires)


def read_control_secret(path):
    secret_path = Path(path)
    if not secret_path.is_file() or secret_path.stat().st_size > 8192:
        raise ValueError("Control secret file is missing or too large")
    value = secret_path.read_text().strip()
    if len(value) < 24:
        raise ValueError("Control secret is too short")
    return value


def _opener():
    return build_opener(_NoRedirect(), HTTPSHandler(context=ssl.create_default_context()))


def _json_request(url, body=None, headers=None, timeout=8):
    request = Request(url, body, headers or {})
    with _opener().open(request, timeout=timeout) as response:
        data = response.read(65537)
        if response.status >= 300 or len(data) > 65536:
            raise ValueError("Remote response was not accepted")
        return response.status, json.loads(data or b"{}")


def _timed(check_id, operation):
    started = time.monotonic()
    try:
        detail = operation()
        return {"id": check_id, "status": "PASS", "latencyMs": round((time.monotonic() - started) * 1000), "detail": str(detail)[:240]}
    except Exception as exc:
        return {"id": check_id, "status": "FAIL", "latencyMs": round((time.monotonic() - started) * 1000), "detail": f"Controlled probe failed: {type(exc).__name__}"}


def _registry_parts(image):
    first, remainder = image.split("/", 1) if "/" in image else ("registry-1.docker.io", image)
    if "." not in first and ":" not in first:
        remainder, first = image, "registry-1.docker.io"
    repository = remainder.rsplit("@", 1)[0].rsplit(":", 1)[0]
    return first.rsplit(":", 1)[0], repository


def _hosts(config):
    oidc = "login.microsoftonline.com" if config["provider"] == "entra" else config["oktaDomain"]
    registry, _ = _registry_parts(config["kitImage"])
    result = {"oidc": oidc, "nucleus": config["nucleusHost"], "registry": registry}
    if config["siem"] == "splunk":
        result["siem"] = config["siemIdentifier"]
    elif config["siem"] == "sentinel":
        result["siem"] = f"{config['siemIdentifier']}.ods.opinsights.azure.com"
    return result


def _require_allowlist(config, allowed_hosts):
    missing = sorted({host.lower() for host in _hosts(config).values()} - {item.lower() for item in allowed_hosts})
    if missing:
        raise PermissionError("Targets are not in the controlled-agent allowlist: " + ", ".join(missing))


def _probe_oidc(config, credential):
    issuer = f"https://login.microsoftonline.com/{config['tenantId']}/v2.0" if config["provider"] == "entra" else f"https://{config['oktaDomain']}/oauth2/default"
    _, discovery = _json_request(f"{issuer}/.well-known/openid-configuration", headers={"Accept": "application/json"})
    token_url = str(discovery.get("token_endpoint", ""))
    if not token_url.startswith("https://"):
        raise ValueError("Secure token endpoint is missing")
    body = urlencode({"grant_type": "client_credentials", "client_id": config["clientId"], "client_secret": credential.value}).encode()
    _, token = _json_request(token_url, body, {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    if not token.get("access_token"):
        raise ValueError("OIDC client credentials were not accepted")
    return "Client-credentials token issued; token value discarded."


def _probe_registry(config, credential):
    host, repository = _registry_parts(config["kitImage"])
    request = Request(f"https://{host}/v2/{repository}/tags/list?n=1", headers={"Authorization": f"Bearer {credential.value}", "Accept": "application/json"})
    with _opener().open(request, timeout=8) as response:
        response.read(4097)
        if response.status >= 300:
            raise ValueError("Registry rejected credential")
    return "Registry repository metadata is readable; credential discarded."


def _probe_nucleus(config, credential):
    previous = os.environ.get("OMNI_CLIENT_AUTH_TOKEN")
    os.environ["OMNI_CLIENT_AUTH_TOKEN"] = credential.value
    try:
        import omni.client
        result, _entry = omni.client.stat(f"omniverse://{config['nucleusHost']}/{config['projectPath']}")
        if result != omni.client.Result.OK:
            raise ValueError("Nucleus stat failed")
    finally:
        if previous is None:
            os.environ.pop("OMNI_CLIENT_AUTH_TOKEN", None)
        else:
            os.environ["OMNI_CLIENT_AUTH_TOKEN"] = previous
    return "Nucleus project is readable through the Kit credential provider."


def _probe_siem(config, credential, job_id):
    event = {"event": "airport_connection_agent_test", "jobId": job_id, "at": _now().isoformat(), "fictionalDemo": False}
    if config["siem"] == "splunk":
        body = json.dumps({"event": event, "sourcetype": "airport:digital-twin:readiness"}).encode()
        request = Request(f"https://{config['siemIdentifier']}:8088/services/collector/event", body, {"Authorization": f"Splunk {credential.value}", "Content-Type": "application/json"})
    else:
        workspace = config["siemIdentifier"]
        body = json.dumps([event]).encode()
        date = _now().strftime("%a, %d %b %Y %H:%M:%S GMT")
        canonical = f"POST\n{len(body)}\napplication/json\nx-ms-date:{date}\n/api/logs".encode()
        digest = hmac.new(base64.b64decode(credential.value), canonical, hashlib.sha256).digest()
        headers = {"Authorization": f"SharedKey {workspace}:{base64.b64encode(digest).decode()}", "Content-Type": "application/json", "Log-Type": "AirportConnectionAgent", "x-ms-date": date}
        request = Request(f"https://{workspace}.ods.opinsights.azure.com/api/logs?api-version=2016-04-01", body, headers)
    with _opener().open(request, timeout=8) as response:
        response.read(4097)
        if response.status >= 300:
            raise ValueError("SIEM test event was rejected")
    return "Synthetic readiness event accepted by SIEM."


def build_demo_receipt(job, agent_id, signing_secret):
    now = _now().isoformat()
    receipt = {"version": 1, "jobId": job["id"], "agentId": agent_id, "configSha256": job["configSha256"],
               "startedAt": now, "completedAt": now, "overall": "SIMULATED", "mode": "DEMO_SIMULATION",
               "credentialTtlSeconds": 0, "checks": [{"id": check_id, "status": "SIMULATED", "latencyMs": 0, "detail": "Demo receipt only; no network request or credential was used."} for check_id in ("oidc", "nucleus", "registry", "siem")],
               "nonce": os.urandom(12).hex()}
    receipt["signature"] = sign_receipt(receipt, signing_secret)
    return receipt


def execute_job(job, agent_id, signing_secret, secret_dir="/run/secrets", allowed_hosts=None):
    started = _now()
    config = job["config"]
    allowed = allowed_hosts if allowed_hosts is not None else {item.strip() for item in os.getenv("AIRPORT_CONNECTION_AGENT_ALLOWED_HOSTS", "").split(",") if item.strip()}
    _require_allowlist(config, allowed)
    paths = {"oidc": "oidc_client.json", "nucleus": "nucleus_auth.json", "registry": "registry_token.json", "siem": "siem_credential.json"}
    credentials = {key: load_secret_envelope(Path(secret_dir) / name, secret_dir) for key, name in paths.items() if key != "siem" or config["siem"] != "none"}
    checks = [
        _timed("oidc", lambda: _probe_oidc(config, credentials["oidc"])),
        _timed("nucleus", lambda: _probe_nucleus(config, credentials["nucleus"])),
        _timed("registry", lambda: _probe_registry(config, credentials["registry"])),
    ]
    checks.append({"id": "siem", "status": "SKIPPED", "latencyMs": None, "detail": "SIEM is not configured for this job."} if config["siem"] == "none" else _timed("siem", lambda: _probe_siem(config, credentials["siem"], job["id"])))
    completed = _now()
    receipt = {"version": 1, "jobId": job["id"], "agentId": agent_id, "configSha256": job["configSha256"], "startedAt": started.isoformat(), "completedAt": completed.isoformat(),
               "overall": "FAIL" if any(item["status"] == "FAIL" for item in checks) else "PASS", "mode": "CONTROLLED_HOST",
               "credentialTtlSeconds": min(item.ttl_seconds for item in credentials.values()), "checks": checks, "nonce": os.urandom(12).hex()}
    receipt["signature"] = sign_receipt(receipt, signing_secret)
    return receipt
