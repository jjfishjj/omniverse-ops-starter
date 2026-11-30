#!/usr/bin/env python3
"""Verify a controlled RTX / Omniverse Agent attestation manifest locally."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from attestation_verifier import AttestationVerificationError, verify_manifest_file


def main():
    parser = argparse.ArgumentParser(description="Run local image, SBOM, host-trust and Kit attestation checks")
    parser.add_argument("manifest", help="JSON verification manifest inside the evidence mount")
    parser.add_argument("--evidence-root", default="/run/secrets", help="Approved read-only evidence mount")
    parser.add_argument("--mode", choices=("report", "strict"), default="report")
    args = parser.parse_args()
    try:
        evidence = verify_manifest_file(args.manifest, mode=args.mode.upper(), evidence_root=args.evidence_root)
    except (AttestationVerificationError, PermissionError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": evidence["verification"]["status"] == "VERIFIED", "attestation": evidence}, ensure_ascii=False, indent=2))
    return 0 if evidence["verification"]["status"] == "VERIFIED" else (2 if args.mode == "strict" else 1)


if __name__ == "__main__":
    raise SystemExit(main())
