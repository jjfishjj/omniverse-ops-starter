# Agent Workload Gateway trust boundary

This directory describes the required boundary between RTX / Omniverse Agents and the Airport bridge. It is an integration contract, not a deployable certificate authority or identity provider.

## Required request flow

1. Accept Agent traffic only on the workload listener.
2. For mTLS, validate the client chain, SAN workload ID, EKU, validity and revocation status. For OIDC, validate signature, issuer, audience, subject and expiry.
3. Delete every client-supplied header whose name begins with `X-Airport-Workload-`, `X-Agent-`, `X-Client-Cert-`, or `X-OIDC-`.
4. Inject the verified identity headers below and proxy over a private authenticated hop to the bridge.
5. Prevent Agents from reaching the bridge directly.

Verified headers:

| Header | Value |
| --- | --- |
| `X-Airport-Workload-Verified` | literal `true` |
| `X-Airport-Workload-Proxy-Secret` | Secret Manager value shared only by Gateway and bridge |
| `X-Agent-Workload-Id` | normalized certificate SAN / OIDC workload ID |
| `X-Agent-Auth-Method` | `MTLS` or `OIDC` |
| `X-Client-Cert-SHA256` | leaf certificate fingerprint for mTLS |
| `X-OIDC-Issuer` | verified issuer for OIDC |
| `X-OIDC-Subject` | verified subject for OIDC |
| `X-OIDC-Audience` | verified audience for OIDC |

`X-Agent-Credential-Id` is optional. If included, it must be looked up from the public registry after claims verification; it must never be copied from an untrusted request.

## Separation from the human OIDC gateway

Human sessions use the existing `X-Airport-Proxy-Secret`, forwarded user/group claims and CSRF verification. Agent workload traffic uses a different listener, a different `AIRPORT_WORKLOAD_PROXY_SECRET`, no browser cookie and no human role mapping. Do not reuse either trust secret for the other boundary.

## Rotation and revocation

Issue a new binding in the management UI/API, deploy the short-lived certificate or OIDC binding to one Agent, validate a heartbeat, then retire the old binding after the configured grace period. On compromise, use immediate revocation and cordon/reassign jobs. The bridge never returns private keys, tokens or the Gateway trust secret.
