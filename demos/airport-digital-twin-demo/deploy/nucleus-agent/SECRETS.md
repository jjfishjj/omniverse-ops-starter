# Controlled Agent workload identity and secrets

Mount the organization-approved Secret Manager CSI/tmpfs directory at `/run/secrets`.
The browser and bridge must never receive private keys or target credentials.

## Agent identity

Every RTX / Omniverse Agent must have a unique `AIRPORT_AGENT_WORKLOAD_ID` and use one of these transports:

- **mTLS (recommended):** mount `workload/tls.crt` and `workload/tls.key`; optionally set `AIRPORT_WORKLOAD_CA_FILE` for the approved private CA.
- **OIDC Workload Identity:** mount `workload/oidc_token.json`, a short-lived JSON envelope. The Agent rereads it for every request so the issuer can rotate it without restarting the container.
- **Agent Attestation:** mount `workload/attestation-manifest.json` plus its read-only SBOM and host-trust report. The controlled Agent runs the local verifier before heartbeat; the bridge stores only public digests, statuses and short check reasons. Never place private TPM quotes, registry tokens or signing keys in these files.

The mTLS private key and OIDC token stay on the Agent host. The Workload Gateway verifies the certificate chain or token signature, issuer, audience and expiry. It must strip all incoming `X-Airport-Workload-*`, `X-Agent-*`, `X-Client-Cert-*` and `X-OIDC-*` headers, then inject trusted claims for the bridge. See `deploy/workload-gateway/README.md`.

The bridge stores only the public certificate SHA-256 fingerprint or OIDC issuer/subject/audience binding. Revocation immediately blocks heartbeats, claims, completions and Nucleus publish receipts. Rotation supports an explicit grace window of at most one hour.

`--legacy-shared-token` exists only for a time-limited migration. It additionally requires `AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=1` on the bridge and is never accepted as Production evidence. New deployments must leave this flag off.

## Control and target secrets

`receipt_signing_key` is an HMAC receipt key, plain text, at least 24 characters. Target credential files are JSON envelopes with a maximum one-hour lifetime:

- `oidc_client.json`
- `nucleus_auth.json`
- `registry_token.json`
- `siem_credential.json` (omit only when SIEM mode is `none`)

Envelope schema:

```json
{
  "value": "<resolved-by-secret-manager-at-runtime>",
  "expiresAt": "2030-01-01T00:30:00Z"
}
```

Attestation evidence schema:

```json
{
  "imageDigest": "sha256:<64-hex-digest>",
  "signatureStatus": "VERIFIED",
  "signatureIssuer": "cosign",
  "sbomDigest": "sha256:<64-hex-digest>",
  "sbomStatus": "PRESENT",
  "hostTrustStatus": "TRUSTED",
  "hostEvidence": "TPM + Secure Boot",
  "kitVersion": "Kit-106.5",
  "verifiedAt": "2030-01-01T00:00:00Z",
  "expiresAt": "2030-01-01T01:00:00Z"
}
```

Verification manifest schema (paths must remain below the Secret Manager mount):

```json
{
  "agentId": "rtx-connection-agent",
  "imageRef": "registry.company.example/airport/agent@sha256:<64-hex-digest>",
  "imageDigest": "sha256:<64-hex-digest>",
  "signatureIssuer": "cosign",
  "sbomPath": "/run/secrets/workload/agent.sbom.json",
  "sbomDigest": "sha256:<64-hex-digest>",
  "hostTrustReport": "/run/secrets/workload/host-trust.json",
  "kitVersion": "Kit-106.5",
  "minimumKitVersion": "Kit-106.5",
  "expiresAt": "2030-01-01T01:00:00Z"
}
```

Run with `AIRPORT_ATTESTATION_VERIFY_MODE=strict` for Staging/Production. Strict mode requires `cosign`, `mokutil`, `tpm2_getcap`, a digest-pinned image reference, a matching SBOM hash and a host report declaring Secure Boot, TPM and quote verification. `report` mode is suitable only for diagnostics and never satisfies the Production verifier gate.

The Nucleus credential is exposed only inside the Agent process as `OMNI_CLIENT_AUTH_TOKEN` while `omni.client.stat` runs. Confirm that the approved Kit credential provider supports this handoff.

## Production checklist

- Set `AIRPORT_CONNECTION_AGENT_DEMO=0` and `AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0`.
- Give every worker a stable Agent ID and a unique SPIFFE URI or URN; never clone an identity onto two hosts.
- Put `AIRPORT_WORKLOAD_PROXY_SECRET` only on the private Gateway-to-bridge hop.
- Use HTTPS, trusted mTLS and exact hostnames in `AIRPORT_CONNECTION_AGENT_ALLOWED_HOSTS`.
- Pin immutable Agent and Omniverse Kit image versions; do not mount Docker sockets, home directories, or persistent token stores.
- Publish the image digest, signature verification result, SBOM digest and TPM/Secure Boot evidence with each controlled-host heartbeat. Keep `AIRPORT_REQUIRE_AGENT_ATTESTATION=1` enabled in Staging and Production.
- Keep `AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=1` enabled in Staging and Production; a `REPORT` or Demo verifier result must remain ineligible.
- Rotate before expiry, revoke decommissioned or compromised Agents, and test that a revoked Agent cannot claim work.
- Send heartbeats at least every 15 seconds. The bridge declares an Agent offline after 45 seconds and may fence its work onto another active compatible worker.
- Before host, driver, or Kit maintenance, Cordon the Agent and choose WAIT or SAFE_TRANSFER Drain. Confirm the Fleet reports `MAINTENANCE` before stopping the process; explicitly Uncordon only after post-maintenance identity, version, GPU, and Nucleus checks pass.
