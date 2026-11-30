"""Portable attestation checks for RTX / Omniverse connection Agents.

The bridge stores public evidence only.  Private signing keys, TPM quotes and
registry credentials stay on the controlled host or its attestation service.
"""

from __future__ import annotations

import re
import os
from datetime import datetime, timezone


SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$")
KIT_VERSION = re.compile(r"^Kit-(\d+)\.(\d+)$")
STATUSES = {"VERIFIED", "UNVERIFIED", "EXPIRED"}
SBOM_STATUSES = {"PRESENT", "MISSING", "STALE"}
HOST_STATUSES = {"TRUSTED", "UNTRUSTED", "UNKNOWN"}
VERIFICATION_STATUSES = {"VERIFIED", "REVIEW", "INVALID"}
VERIFICATION_MODES = {"STRICT", "REPORT", "DEMO"}


def _parse_time(value, label):
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid attestation {label}") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"Attestation {label} must include timezone")
    return parsed.astimezone(timezone.utc)


def _safe(value, label, maximum=180):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"Invalid attestation {label}")
    lowered = value.lower()
    if any(word in lowered for word in ("password=", "secret=", "token=", "private key", "authorization:")):
        raise ValueError(f"Attestation {label} may not contain sensitive data")
    return value.strip()


def kit_tuple(value):
    match = KIT_VERSION.fullmatch(str(value or ""))
    if not match:
        raise ValueError("Kit version must use Kit-major.minor format")
    return tuple(int(item) for item in match.groups())


def validate_attestation(value):
    if not isinstance(value, dict):
        raise ValueError("Agent attestation must be an object")
    allowed = {
        "imageDigest", "signatureStatus", "signatureIssuer", "sbomDigest", "sbomStatus",
        "hostTrustStatus", "hostEvidence", "kitVersion", "verifiedAt", "expiresAt", "verification",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ValueError("Unsupported attestation fields: " + ", ".join(sorted(unknown)))
    image_digest = _safe(value.get("imageDigest"), "image digest", 80)
    if not SHA256.fullmatch(image_digest):
        raise ValueError("Attestation image digest must be a sha256 digest")
    signature_status = _safe(value.get("signatureStatus"), "signature status", 20).upper()
    if signature_status not in STATUSES:
        raise ValueError("Invalid image signature status")
    signature_issuer = _safe(value.get("signatureIssuer", "cosign"), "signature issuer", 100)
    sbom_digest = _safe(value.get("sbomDigest"), "SBOM digest", 80)
    if not SHA256.fullmatch(sbom_digest):
        raise ValueError("Attestation SBOM digest must be a sha256 digest")
    sbom_status = _safe(value.get("sbomStatus"), "SBOM status", 20).upper()
    if sbom_status not in SBOM_STATUSES:
        raise ValueError("Invalid SBOM status")
    host_trust = _safe(value.get("hostTrustStatus"), "host trust status", 20).upper()
    if host_trust not in HOST_STATUSES:
        raise ValueError("Invalid host trust status")
    host_evidence = _safe(value.get("hostEvidence", "TPM + Secure Boot"), "host evidence", 160)
    kit_version = _safe(value.get("kitVersion"), "Kit version", 40)
    kit_tuple(kit_version)
    verified_at = _parse_time(value.get("verifiedAt"), "verifiedAt")
    expires_at = _parse_time(value.get("expiresAt"), "expiresAt")
    if expires_at and verified_at and expires_at < verified_at:
        raise ValueError("Attestation expiry precedes verification")
    verification = value.get("verification")
    normalized_verification = None
    if verification is not None:
        if not isinstance(verification, dict):
            raise ValueError("Attestation verification result must be an object")
        verification_allowed = {"status", "mode", "verifierVersion", "verifiedAt", "checks"}
        unsupported = set(verification) - verification_allowed
        if unsupported:
            raise ValueError("Unsupported attestation verification fields: " + ", ".join(sorted(unsupported)))
        verification_status = _safe(verification.get("status"), "verification status", 20).upper()
        verification_mode = _safe(verification.get("mode"), "verification mode", 20).upper()
        if verification_status not in VERIFICATION_STATUSES or verification_mode not in VERIFICATION_MODES:
            raise ValueError("Invalid attestation verification result")
        verifier_version = _safe(verification.get("verifierVersion"), "verifier version", 80)
        verification_at = _parse_time(verification.get("verifiedAt"), "verification verifiedAt")
        checks = verification.get("checks", {})
        if not isinstance(checks, dict) or len(checks) > 8:
            raise ValueError("Attestation verification checks are invalid")
        normalized_checks = {}
        for check_name, check in checks.items():
            if not re.fullmatch(r"^[A-Za-z][A-Za-z0-9_-]{1,40}$", str(check_name)) or not isinstance(check, dict):
                raise ValueError("Invalid attestation verification check")
            check_allowed = {"status", "reason", "tool", "tools", "observed", "minimum", "observedDigest"}
            if set(check) - check_allowed:
                raise ValueError("Unsupported attestation verification check fields")
            check_status = _safe(check.get("status"), "verification check status", 20).upper()
            if check_status not in {"VERIFIED", "REVIEW", "INVALID", "FAILED", "UNAVAILABLE"}:
                raise ValueError("Invalid attestation verification check status")
            normalized_check = {"status": check_status}
            for key in ("reason", "tool", "observed", "minimum", "observedDigest"):
                if check.get(key) is not None:
                    normalized_check[key] = _safe(check[key], f"verification {key}", 180)
            if check.get("tools") is not None:
                if not isinstance(check["tools"], list) or len(check["tools"]) > 8 or any(not isinstance(item, str) for item in check["tools"]):
                    raise ValueError("Invalid attestation verification tools")
                normalized_check["tools"] = [_safe(item, "verification tool", 80) for item in check["tools"]]
            normalized_checks[str(check_name)] = normalized_check
        normalized_verification = {"status": verification_status, "mode": verification_mode,
                                   "verifierVersion": verifier_version,
                                   "verifiedAt": verification_at.isoformat() if verification_at else None,
                                   "checks": normalized_checks}
    return {
        "imageDigest": image_digest,
        "signatureStatus": signature_status,
        "signatureIssuer": signature_issuer,
        "sbomDigest": sbom_digest,
        "sbomStatus": sbom_status,
        "hostTrustStatus": host_trust,
        "hostEvidence": host_evidence,
        "kitVersion": kit_version,
        "verifiedAt": verified_at.isoformat() if verified_at else None,
        "expiresAt": expires_at.isoformat() if expires_at else None,
        "verification": normalized_verification,
    }


def assess_attestation(value, minimum_kit_version="Kit-106.5", now=None):
    """Return a public decision; never returns a quote, signature or secret."""
    now = now or datetime.now(timezone.utc)
    if not value:
        return {"status": "UNKNOWN", "eligible": False, "reasons": ["NO_ATTESTATION"]}
    try:
        attestation = validate_attestation(value)
    except ValueError as exc:
        return {"status": "INVALID", "eligible": False, "reasons": [str(exc)]}
    reasons = []
    if attestation["signatureStatus"] != "VERIFIED":
        reasons.append("IMAGE_SIGNATURE_NOT_VERIFIED")
    if attestation["sbomStatus"] != "PRESENT":
        reasons.append("SBOM_NOT_PRESENT")
    if attestation["hostTrustStatus"] != "TRUSTED":
        reasons.append("HOST_NOT_TRUSTED")
    if kit_tuple(attestation["kitVersion"]) < kit_tuple(minimum_kit_version):
        reasons.append("KIT_VERSION_BELOW_MINIMUM")
    expires = _parse_time(attestation.get("expiresAt"), "expiresAt")
    if expires and expires < now:
        reasons.append("ATTESTATION_EXPIRED")
    verification = attestation.get("verification")
    if os.getenv("AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER", "0") == "1":
        if not verification:
            reasons.append("VERIFIER_RESULT_MISSING")
        elif verification["status"] != "VERIFIED":
            reasons.append("VERIFIER_RESULT_NOT_VERIFIED")
        elif verification["mode"] != "STRICT":
            reasons.append("VERIFIER_NOT_STRICT")
    return {
        "status": "VERIFIED" if not reasons else "REVIEW",
        "eligible": not reasons,
        "reasons": reasons,
        "imageDigest": attestation["imageDigest"],
        "signatureIssuer": attestation["signatureIssuer"],
        "sbomDigest": attestation["sbomDigest"],
        "kitVersion": attestation["kitVersion"],
        "hostEvidence": attestation["hostEvidence"],
        "verifiedAt": attestation.get("verifiedAt"),
        "expiresAt": attestation.get("expiresAt"),
        "verification": verification,
    }


def demo_attestation(agent_id, kit_version="Kit-106.5", trusted=True):
    """Deterministic public-only sample evidence for the local Demo."""
    import hashlib

    digest = hashlib.sha256(f"airport-demo-image:{agent_id}".encode()).hexdigest()
    sbom = hashlib.sha256(f"airport-demo-sbom:{agent_id}".encode()).hexdigest()
    return validate_attestation({
        "imageDigest": f"sha256:{digest}",
        "signatureStatus": "VERIFIED",
        "signatureIssuer": "demo-cosign",
        "sbomDigest": f"sha256:{sbom}",
        "sbomStatus": "PRESENT",
        "hostTrustStatus": "TRUSTED" if trusted else "UNKNOWN",
        "hostEvidence": "Demo TPM + Secure Boot evidence",
        "kitVersion": kit_version,
        "verifiedAt": datetime.now(timezone.utc).isoformat(),
        "verification": {
            "status": "VERIFIED", "mode": "DEMO", "verifierVersion": "airport-demo-attestation/1",
            "verifiedAt": datetime.now(timezone.utc).isoformat(),
            "checks": {"imageSignature": {"status": "VERIFIED", "reason": "DEMO_EVIDENCE"},
                        "sbom": {"status": "VERIFIED", "reason": "DEMO_EVIDENCE"},
                        "hostTrust": {"status": "VERIFIED", "reason": "DEMO_EVIDENCE"},
                        "kitVersion": {"status": "VERIFIED", "reason": "DEMO_EVIDENCE"}},
        },
    })
