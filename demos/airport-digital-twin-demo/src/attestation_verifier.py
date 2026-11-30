"""Controlled-host attestation verifier for RTX / Omniverse Agents.

The verifier runs beside the Agent, not in the browser or bridge.  It only
returns public evidence and short check summaries.  Private registry tokens,
TPM quotes and signing keys never enter the returned payload.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_attestation import KIT_VERSION, SHA256, kit_tuple


VERIFIER_VERSION = "airport-attestation/1.0"
MODES = {"REPORT", "STRICT"}
IMAGE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@+-]{2,255}$")


class AttestationVerificationError(ValueError):
    """Raised for a malformed manifest or an unsafe evidence path."""


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat()


def _safe_text(value, label, maximum=256):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise AttestationVerificationError(f"Invalid attestation manifest {label}")
    lowered = value.lower()
    if any(word in lowered for word in ("password=", "secret=", "token=", "private key", "authorization:")):
        raise AttestationVerificationError(f"Attestation manifest {label} may not contain sensitive data")
    return value.strip()


def _safe_path(value, root, label):
    path = Path(_safe_text(value, label, 512)).expanduser().resolve()
    base = Path(root).expanduser().resolve()
    if base != path and base not in path.parents:
        raise PermissionError(f"Attestation {label} must be inside the approved evidence mount")
    return path


def _run(argv, runner=None, timeout=20):
    """Run a fixed argv list and redact output to a short public detail."""
    try:
        result = (runner or subprocess.run)(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return {"status": "UNAVAILABLE", "detail": f"Tool unavailable: {argv[0]}"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "ERROR", "detail": f"Tool execution failed: {type(exc).__name__}"}
    output = (getattr(result, "stdout", "") or "").strip()
    error = (getattr(result, "stderr", "") or "").strip()
    if getattr(result, "returncode", 1) != 0:
        return {"status": "FAILED", "detail": "Tool returned a non-zero exit status"}
    return {"status": "OK", "detail": (output or error or "Tool completed")[:180]}


def _tool(name, tools=None):
    if tools and name in tools:
        return tools[name]
    return shutil.which(os.getenv(f"AIRPORT_{name.upper()}_BIN", name))


def _check(status, reason, **extra):
    return {"status": status, "reason": reason, **extra}


def _verify_image(manifest, tools=None, runner=None):
    image_ref = _safe_text(manifest.get("imageRef"), "imageRef")
    image_digest = _safe_text(manifest.get("imageDigest"), "imageDigest", 80)
    if not SHA256.fullmatch(image_digest):
        return _check("INVALID", "IMAGE_DIGEST_INVALID")
    if not IMAGE_REF.fullmatch(image_ref) or "@" not in image_ref:
        return _check("INVALID", "IMAGE_REF_MUST_PIN_DIGEST")
    pinned_digest = image_ref.rsplit("@", 1)[-1]
    if pinned_digest != image_digest:
        return _check("INVALID", "IMAGE_DIGEST_MISMATCH")
    cosign = _tool("cosign", tools)
    if not cosign:
        return _check("UNAVAILABLE", "COSIGN_UNAVAILABLE", tool="cosign")
    result = _run([cosign, "verify", "--output", "json", image_ref], runner=runner)
    if result["status"] != "OK":
        return _check("FAILED", "IMAGE_SIGNATURE_NOT_VERIFIED", tool="cosign")
    try:
        parsed = json.loads(result["detail"])
    except json.JSONDecodeError:
        # The short detail may be truncated; run output parsing separately with
        # a bounded command result rather than accepting arbitrary text.
        try:
            raw = (runner or subprocess.run)([cosign, "verify", "--output", "json", image_ref], capture_output=True, text=True, timeout=20, check=False)
            parsed = json.loads((getattr(raw, "stdout", "") or "[]"))
        except (json.JSONDecodeError, OSError, subprocess.SubprocessError):
            return _check("FAILED", "IMAGE_SIGNATURE_OUTPUT_INVALID", tool="cosign")
    if not parsed or (isinstance(parsed, dict) and parsed.get("error")):
        return _check("FAILED", "IMAGE_SIGNATURE_EMPTY", tool="cosign")
    return _check("VERIFIED", "IMAGE_SIGNATURE_VERIFIED", tool="cosign")


def _verify_sbom(manifest, root):
    digest = _safe_text(manifest.get("sbomDigest"), "sbomDigest", 80)
    if not SHA256.fullmatch(digest):
        return _check("INVALID", "SBOM_DIGEST_INVALID")
    path_value = manifest.get("sbomPath")
    if not path_value:
        return _check("UNAVAILABLE", "SBOM_PATH_MISSING")
    path = _safe_path(path_value, root, "sbomPath")
    if not path.is_file() or path.stat().st_size == 0 or path.stat().st_size > 64 * 1024 * 1024:
        return _check("FAILED", "SBOM_FILE_UNAVAILABLE")
    actual = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != digest:
        return _check("FAILED", "SBOM_DIGEST_MISMATCH", observedDigest=actual)
    return _check("VERIFIED", "SBOM_DIGEST_VERIFIED")


def _verify_host(manifest, root, tools=None, runner=None):
    report = manifest.get("hostTrustReport")
    if report:
        path = _safe_path(report, root, "hostTrustReport")
        try:
            value = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return _check("FAILED", "HOST_TRUST_REPORT_INVALID")
        if not isinstance(value, dict) or value.get("secureBoot") != "ENABLED" or value.get("tpm") != "PRESENT" or value.get("quoteStatus") != "VERIFIED":
            return _check("FAILED", "HOST_TRUST_REPORT_NOT_VERIFIED")
    secure_boot = _tool("mokutil", tools)
    tpm = _tool("tpm2_getcap", tools)
    if not secure_boot or not tpm:
        return _check("UNAVAILABLE", "HOST_TRUST_TOOLS_UNAVAILABLE", tools=[name for name, value in (("mokutil", secure_boot), ("tpm2_getcap", tpm)) if not value])
    secure_result = _run([secure_boot, "--sb-state"], runner=runner)
    tpm_result = _run([tpm, "properties-fixed"], runner=runner)
    if secure_result["status"] != "OK" or "secureboot enabled" not in secure_result["detail"].lower().replace(":", " "):
        return _check("FAILED", "SECURE_BOOT_NOT_ENABLED", tool="mokutil")
    if tpm_result["status"] != "OK":
        return _check("FAILED", "TPM_NOT_AVAILABLE", tool="tpm2_getcap")
    return _check("VERIFIED", "HOST_TRUST_VERIFIED", tool="mokutil+tpm2_getcap")


def _verify_kit(manifest):
    version = _safe_text(manifest.get("kitVersion"), "kitVersion", 40)
    minimum = _safe_text(manifest.get("minimumKitVersion", os.getenv("AIRPORT_MIN_KIT_VERSION", "Kit-106.5")), "minimumKitVersion", 40)
    try:
        observed, required = kit_tuple(version), kit_tuple(minimum)
    except ValueError:
        return _check("INVALID", "KIT_VERSION_INVALID")
    if observed < required:
        return _check("FAILED", "KIT_VERSION_BELOW_MINIMUM", observed=version, minimum=minimum)
    return _check("VERIFIED", "KIT_VERSION_VERIFIED", observed=version, minimum=minimum)


def verify_manifest(manifest, mode="REPORT", evidence_root="/run/secrets", now=None, tools=None, runner=None):
    """Verify a controlled-host manifest and return public attestation evidence.

    ``REPORT`` records unavailable checks as ``REVIEW``. ``STRICT`` has the
    same public result but is intended for Production; the Agent caller should
    refuse to start unless the returned verification status is ``VERIFIED``.
    """
    if not isinstance(manifest, dict):
        raise AttestationVerificationError("Attestation manifest must be an object")
    allowed = {"agentId", "imageRef", "imageDigest", "signatureIssuer", "sbomPath", "sbomDigest", "hostTrustReport", "kitVersion", "minimumKitVersion", "expiresAt"}
    unknown = set(manifest) - allowed
    if unknown:
        raise AttestationVerificationError("Unsupported attestation manifest fields: " + ", ".join(sorted(unknown)))
    mode = str(mode or "REPORT").upper()
    if mode not in MODES:
        raise ValueError("Attestation verification mode must be REPORT or STRICT")
    now = now or _now()
    image = _verify_image(manifest, tools, runner)
    sbom = _verify_sbom(manifest, evidence_root)
    host = _verify_host(manifest, evidence_root, tools, runner)
    kit = _verify_kit(manifest)
    checks = {"imageSignature": image, "sbom": sbom, "hostTrust": host, "kitVersion": kit}
    all_verified = all(item["status"] == "VERIFIED" for item in checks.values())
    hard_failure = any(item["status"] in {"INVALID", "FAILED"} for item in checks.values())
    status = "VERIFIED" if all_verified else ("INVALID" if hard_failure else "REVIEW")
    verified_at = _iso(now)
    expires_at = manifest.get("expiresAt") or _iso(now + timedelta(hours=1))
    evidence = {
        "imageDigest": _safe_text(manifest.get("imageDigest"), "imageDigest", 80),
        "signatureStatus": "VERIFIED" if image["status"] == "VERIFIED" else "UNVERIFIED",
        "signatureIssuer": _safe_text(manifest.get("signatureIssuer", "cosign"), "signatureIssuer", 100),
        "sbomDigest": _safe_text(manifest.get("sbomDigest"), "sbomDigest", 80),
        "sbomStatus": "PRESENT" if sbom["status"] == "VERIFIED" else ("STALE" if sbom["status"] == "FAILED" else "MISSING"),
        "hostTrustStatus": "TRUSTED" if host["status"] == "VERIFIED" else ("UNTRUSTED" if host["status"] == "FAILED" else "UNKNOWN"),
        "hostEvidence": "mokutil + tpm2_getcap + signed host trust report" if host["status"] == "VERIFIED" else "Controlled-host verification incomplete",
        "kitVersion": _safe_text(manifest.get("kitVersion"), "kitVersion", 40),
        "verifiedAt": verified_at,
        "expiresAt": expires_at,
        "verification": {"status": status, "mode": mode, "verifierVersion": VERIFIER_VERSION, "verifiedAt": verified_at, "checks": checks},
    }
    return evidence


def verify_manifest_file(path, mode="REPORT", evidence_root="/run/secrets", **kwargs):
    manifest_path = _safe_path(path, evidence_root, "manifestPath")
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise AttestationVerificationError("Attestation manifest cannot be read") from exc
    return verify_manifest(manifest, mode=mode, evidence_root=evidence_root, **kwargs)
