#!/usr/bin/env python3
"""Controlled RTX/Omniverse connectivity agent.

Run inside the approved Kit container. Credentials are read only from mounted
secret files and are never returned to the bridge or printed.
"""
from __future__ import annotations

import argparse
import json
import os
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent if (SCRIPT_DIR.parent / "src").is_dir() else SCRIPT_DIR
sys.path.insert(0, str(ROOT / "src"))

from connection_agent import build_demo_receipt, execute_job, load_secret_envelope, read_control_secret
from attestation_verifier import verify_manifest_file


def post_json(base, path, payload, auth, timeout=12, demo=False):
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "X-Agent-Workload-Id": auth["workloadId"]}
    if auth["method"] == "OIDC":
        token = load_secret_envelope(auth["tokenFile"], auth["secretDir"])
        headers["Authorization"] = f"Bearer {token.value}"
    elif auth["method"] == "LEGACY":
        headers["X-Deploy-Agent-Token"] = auth["token"]
    if demo:
        headers["X-Connection-Agent-Demo"] = "true"
    request = Request(base.rstrip("/") + path, body, headers)
    with urlopen(request, timeout=timeout, context=auth.get("sslContext")) as response:
        return json.loads(response.read(262145))


def validate_bridge(url, allow_http_localhost):
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url.rstrip("/")
    if allow_http_localhost and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return url.rstrip("/")
    raise ValueError("Bridge must use HTTPS; HTTP is accepted only for explicit localhost demo use")


def gpu_telemetry():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2, check=True,
        )
        first = result.stdout.strip().splitlines()[0]
        name, utilization, used, total = [item.strip() for item in first.split(",", 3)]
        return {"gpuName": name, "gpuUtilizationPercent": float(utilization), "gpuMemoryUsedMiB": float(used), "gpuMemoryTotalMiB": float(total)}
    except (FileNotFoundError, IndexError, ValueError, subprocess.SubprocessError):
        return {}


def heartbeat_payload(args, running_jobs):
    payload = {
        "agentId": args.agent_id,
        "version": args.version,
        "kitVersion": args.kit_version,
        "site": args.site,
        "capabilities": ["connection-probe", "omniverse-kit", "openusd-validation"],
        "maxConcurrent": args.max_concurrent,
        "runningJobs": running_jobs,
        "telemetry": gpu_telemetry(),
    }
    if getattr(args, "attestation", None):
        payload["attestation"] = args.attestation
    return payload


def load_public_attestation(path, secret_dir):
    evidence_path = Path(path).resolve()
    root = Path(secret_dir).resolve()
    if root not in evidence_path.parents:
        raise PermissionError("Attestation evidence must be inside the approved secret mount")
    if not evidence_path.is_file() or evidence_path.stat().st_size > 16384:
        return None
    evidence = json.loads(evidence_path.read_text())
    if not isinstance(evidence, dict):
        raise ValueError("Attestation evidence must be a JSON object")
    return evidence


def workload_transport(args):
    secret_dir = Path(args.secret_dir).resolve()
    if args.legacy_shared_token:
        return {"method": "LEGACY", "workloadId": f"legacy://{args.agent_id}",
                "token": read_control_secret(secret_dir / "deploy_agent_token")}
    if not args.workload_id:
        raise ValueError("--workload-id is required when legacy shared-token mode is disabled")
    if args.auth_method == "oidc":
        token_file = Path(args.oidc_token_file).resolve()
        if secret_dir not in token_file.parents:
            raise PermissionError("OIDC workload token must be inside the approved secret mount")
        load_secret_envelope(token_file, secret_dir)
        return {"method": "OIDC", "workloadId": args.workload_id, "tokenFile": token_file, "secretDir": secret_dir}
    certificate, key = Path(args.tls_cert).resolve(), Path(args.tls_key).resolve()
    if secret_dir not in certificate.parents or secret_dir not in key.parents:
        raise PermissionError("mTLS certificate and key must be inside the approved secret mount")
    context = ssl.create_default_context(cafile=args.tls_ca or None)
    context.load_cert_chain(certificate, key)
    return {"method": "MTLS", "workloadId": args.workload_id, "sslContext": context}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bridge", required=True)
    parser.add_argument("--agent-id", default="rtx-connection-agent")
    parser.add_argument("--secret-dir", default="/run/secrets")
    parser.add_argument("--poll-seconds", type=int, default=10)
    parser.add_argument("--version", default=os.getenv("AIRPORT_CONNECTION_AGENT_VERSION", "1.0.0"))
    parser.add_argument("--kit-version", default=os.getenv("OMNIVERSE_KIT_VERSION", "Kit-106.5"))
    parser.add_argument("--site", default=os.getenv("AIRPORT_CONNECTION_AGENT_SITE", "unassigned"))
    parser.add_argument("--max-concurrent", type=int, default=1)
    parser.add_argument("--workload-id", default=os.getenv("AIRPORT_AGENT_WORKLOAD_ID", ""))
    parser.add_argument("--auth-method", choices=("mtls", "oidc"), default=os.getenv("AIRPORT_AGENT_AUTH_METHOD", "mtls").lower())
    parser.add_argument("--tls-cert", default="/run/secrets/workload/tls.crt")
    parser.add_argument("--tls-key", default="/run/secrets/workload/tls.key")
    parser.add_argument("--tls-ca", default=os.getenv("AIRPORT_WORKLOAD_CA_FILE", ""))
    parser.add_argument("--oidc-token-file", default="/run/secrets/workload/oidc_token.json")
    parser.add_argument("--attestation-file", default="/run/secrets/workload/attestation.json", help="Public image/SBOM/host evidence JSON; never put private quotes in the bridge")
    parser.add_argument("--attestation-manifest", default=os.getenv("AIRPORT_ATTESTATION_MANIFEST", ""), help="Controlled-host verification manifest inside the approved secret mount")
    parser.add_argument("--attestation-verify-mode", choices=("off", "report", "strict"), default=os.getenv("AIRPORT_ATTESTATION_VERIFY_MODE", "off").lower(), help="Run local Cosign/SBOM/Secure Boot/TPM checks before heartbeat")
    parser.add_argument("--legacy-shared-token", action="store_true", help="Temporary migration mode; never eligible for Production evidence")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--demo", action="store_true", help="Produce a clearly labeled simulation receipt without reading target credentials")
    parser.add_argument("--allow-http-localhost", action="store_true")
    args = parser.parse_args()
    bridge = validate_bridge(args.bridge, args.allow_http_localhost)
    auth = workload_transport(args)
    if args.attestation_manifest:
        if args.attestation_verify_mode == "off":
            raise ValueError("--attestation-manifest requires --attestation-verify-mode report or strict")
        args.attestation = verify_manifest_file(args.attestation_manifest, mode=args.attestation_verify_mode.upper(), evidence_root=args.secret_dir)
        if args.attestation_verify_mode == "strict" and args.attestation["verification"]["status"] != "VERIFIED":
            raise SystemExit("Agent attestation verification did not reach VERIFIED; refusing to start in strict mode")
    else:
        args.attestation = load_public_attestation(args.attestation_file, args.secret_dir)
    signing_secret = read_control_secret(Path(args.secret_dir) / "receipt_signing_key")
    while True:
        post_json(bridge, "/api/deployment/agent/fleet/heartbeat", heartbeat_payload(args, 0), auth, demo=args.demo)
        claimed = post_json(bridge, "/api/deployment/agent/jobs/claim", {"agentId": args.agent_id}, auth)
        job = claimed.get("job")
        if not job:
            if args.once:
                print(json.dumps({"ok": True, "state": "IDLE"}))
                return
            time.sleep(max(2, args.poll_seconds))
            continue
        post_json(bridge, "/api/deployment/agent/fleet/heartbeat", heartbeat_payload(args, 1), auth, demo=args.demo)
        receipt = build_demo_receipt(job, args.agent_id, signing_secret) if args.demo else execute_job(job, args.agent_id, signing_secret, args.secret_dir)
        result = post_json(bridge, f"/api/deployment/agent/jobs/{job['id']}/complete", {"receipt": receipt}, auth, demo=args.demo)
        post_json(bridge, "/api/deployment/agent/fleet/heartbeat", heartbeat_payload(args, 0), auth, demo=args.demo)
        print(json.dumps({"ok": True, "jobId": job["id"], "status": result["job"]["status"], "overall": receipt["overall"]}))
        if args.once:
            return


if __name__ == "__main__":
    main()
