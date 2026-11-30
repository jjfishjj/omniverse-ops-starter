# Airport Digital Twin Demo

## C4.1B deployment configuration generator

Management users can generate `airport-deployment-config.zip` from the web console using non-sensitive Entra/Okta, Nucleus, container-image, and SIEM identifiers. The bundle contains `.env.example`, OIDC gateway and Compose examples, plus deployment notes. Secrets, tokens, webhook URLs, credentials, and unknown fields are rejected; generated secret values remain `<secret-manager-reference>` placeholders.

## C4.1C safe connectivity preflight

The same management-only form can validate OIDC Discovery, Nucleus TCP, container registry, and SIEM readiness without collecting credentials. Demo placeholders are never contacted. Private service probes require an exact hostname in `AIRPORT_CONNECTIVITY_ALLOWED_HOSTS` (comma-separated), redirects are not followed, response size and timeout are bounded, and only sanitized status data is written to the audit ledger.

## C4.1D controlled host connection agent

Management can queue a non-sensitive connection job from the configuration panel. `scripts/run_connection_agent.py` claims the job from an approved RTX/Omniverse Kit container, resolves maximum-one-hour credential envelopes from `/run/secrets`, tests OIDC client credentials, Nucleus project access, container-registry repository access and a synthetic SIEM event, then returns an HMAC-signed sanitized receipt. The bridge verifies job ownership, configuration SHA-256, execution window, credential TTL, check schema and signature before saving the result to the hash-chained ledger.

The local login mode exposes a clearly marked `DEMO_SIMULATION` receipt action that performs no network request and reads no target credential. It is rejected outside `local-demo`. Production deployment must use `AIRPORT_CONNECTION_AGENT_DEMO=0`, HTTPS, exact host allowlists and matching bridge/agent secrets. See [deploy/nucleus-agent/SECRETS.md](deploy/nucleus-agent/SECRETS.md).

## C4.2 multi-environment configuration management

The configuration panel now manages Development, Staging and Production desired profiles, controlled-agent observed snapshots, field-level drift and profile comparisons. Development is the only directly editable profile. Staging and Production are server-enforced promotion targets in the fixed order Development → Staging → Production; direct writes and skipped environments are rejected.

A local `DEMO_SIMULATION` receipt may promote an in-sync Development profile to Staging so the workflow can be demonstrated, but the resulting profile is permanently labeled `DEMO_PROMOTED`. Production requires an in-sync Staging observation from a real `CONTROLLED_HOST` PASS, deployment readiness, and a valid governance ledger. Every save, observation and promotion records its revision and configuration SHA-256 in the ledger. Profile identifiers contain no secrets.

## C4.3 Agent Fleet Health

The controlled RTX/Omniverse agent now sends an authenticated heartbeat before polling, while running a job, and after completion. The Fleet Health control plane records non-sensitive Agent identity, semantic version, approved Kit version, site, capabilities, capacity and sanitized `nvidia-smi` GPU telemetry. It never accepts credentials, tokens, environment dumps or arbitrary capabilities.

Agents are marked offline after 45 seconds without a heartbeat. The transition creates one high-risk Fleet alert, writes a hash-chained ledger event and enters the existing Teams/Slack retry queue. A recovered heartbeat resolves the alert; acknowledgement alone does not hide an unresolved outage. Configure the minimum accepted worker version with `AIRPORT_AGENT_MIN_VERSION` (default `1.0.0`).

Running work owned by an offline Agent or an expired lease can be safely reassigned by a manager. The scheduler selects only a version-compatible Agent in the same `CONTROLLED_HOST` or `DEMO_SIMULATION` mode with the `connection-probe` capability and free capacity. Ownership is atomically replaced, a new five-minute lease and pending dispatch are issued, and a late receipt from the old Agent is rejected. In local-demo mode, **載入 Fleet Demo** creates three clearly labeled simulated Agents, one offline alert and one demo-only job for exercising the failover path; none of these records can become Production evidence.

The Staging → Production API additionally requires the Agent that produced the observed Staging evidence to be currently registered as a healthy `CONTROLLED_HOST`; a historical PASS from an offline, overloaded, outdated or simulated Agent is insufficient.

A fictional OpenUSD airport apron demo with one terminal, four gates, one taxiway, four aircraft, and ground-service vehicles. It demonstrates layered 3D assets, operational scenarios, gate scheduling, taxiway conflict detection, turnaround metrics, an auditable scenario layer, and safe MCP-style tools.

This is not a reconstruction of Taoyuan International Airport and must not be used for aviation operations or safety decisions.

## Run

```bash
cd /Users/junbinkuo/airport-digital-twin-demo
./scripts/run_demo.sh
```

Outputs:

- `results/airport_preview.svg` — top-down scene preview
- `results/normal.md` — normal scenario report
- `results/congestion.md` — congested scenario report
- `results/gate_closure.md` — gate closure report
- `results/*.json` — machine-readable results

## Open the interactive interface

```bash
cd /Users/junbinkuo/airport-digital-twin-demo
./scripts/serve_demo.sh
```

Then open <http://127.0.0.1:8765/web/>. The interface includes a unified fictional PoC data model and KPI comparison for TPE, HND, DXB, and ATL, an interactive 2.5D apron view, scenario switching, timeline playback, gate and flight status, ground-service check-in guidance, animated passenger walking flows, missed-flight risk, conflict monitoring, turnaround metrics, and a real-time What-if console.

The values in `config/airports.json` are illustrative baselines, not current or authoritative airport statistics.

## GitHub and container deployment

This project is hosted as a subdirectory of `jjfishjj/omniverse-ops-starter`. Run `docker compose up --build` from this directory for the local PoC. Its CI and GHCR publishing workflows live at the parent repository's `.github/workflows/airport-demo-ci.yml` and `airport-demo-publish.yml`. See [docs/github-deployment.md](docs/github-deployment.md) for the release tag and deployment instructions.

GitHub Pages alone cannot run the Python bridge, session-layer writes, authentication, ACL audit, or Nucleus integration. Production should run the container on a controlled VM or RTX/Omniverse host with `AIRPORT_IDENTITY_MODE=oidc-proxy`, demo agents disabled, strict attestation verification enabled, and secrets supplied by a secret manager.

The synchronized dynamic stress test uses the shared timeline to model passenger surges, flight delays, a T+55–85 gate-conflict window, response actions, recovery scores, and contextual operating recommendations across all four airports.

## OpenUSD and Omniverse bridge

`usd/scenarios/dynamic_stress.usda` contains the non-destructive C1 event timeline. The web server now runs `src/omniverse_bridge.py`; the UI posts its current airport, time, and load to `/api/omniverse/sync`, which atomically updates `usd/runtime/live_session.usda`.

Set `OMNIVERSE_LIVE_DIR` to a local directory that is mounted or otherwise visible to your Omniverse environment. This PoC provides an OpenUSD file bridge; it does not claim a live Omniverse/Nucleus connection unless that shared target is configured.

### Omniverse automatic reload extension

The C2.1 Kit extension lives at `exts/company.airport.live_reload`. In Omniverse Kit, add this project's `exts` directory to the extension search paths, then enable `company.airport.live_reload`. Its window can open the session stage, manually reload it, and automatically reload the target `Sdf.Layer` after atomic file updates from the web bridge.

```bash
./scripts/install_omniverse_extension.sh
```

The default watched file is `usd/runtime/live_session.usda`. Override it with the Kit setting `/exts/company.airport.live_reload/sessionLayer` when the bridge writes to a shared Omniverse-visible location.

### Nucleus shared folder

Configure `/exts/company.airport.live_reload/nucleusUrl` with a complete session-layer URL such as `omniverse://your-server/Projects/AirportDigitalTwin/usd/runtime/live_session.usda`. The Extension keeps authentication inside Omniverse Kit, publishes the complete USD dependency package, creates Nucleus checkpoints through `omni.client`, subscribes to remote file updates, and reloads the shared layer when another department publishes a change.

Set `/exts/company.airport.live_reload/publishToNucleus=true` for automatic publishing after local Web updates. Keep it false on read-only consumer workstations. `config/nucleus.example.json` documents the expected URL without storing credentials.

### Omniverse to Web feedback

C2.3 adds a revisioned `/api/omniverse/feedback` channel. The Kit Extension snapshots the active `/Airport` stage every polling interval and sends only material changes to time, passenger load, event phase, gate state, aircraft gate assignment, or aircraft position. The Web UI polls for new revisions and applies supported time, load, airport, and gate changes while suppressing immediate echo writes.

Configure `/exts/company.airport.live_reload/webBridgeUrl` when the bridge is not at `http://127.0.0.1:8765`. Keep `feedbackEnabled=true` only for workstations authorized to control the Web simulation.

### Department permissions and USD layer ownership

C2.4 composes `usd/root/airport_collaboration.usda` from the base airport plus separate Facilities, Ground Services, Operations, and Management layers. `config/permissions.json` is the shared role policy used by the Web UI and bridge: viewers are read-only, Operations controls the timeline and aircraft, Ground Services controls passenger load and conflict reporting, Facilities controls gate closures, and Management can coordinate all approved fields.

The bridge returns HTTP 403 for unauthorized sync or structured Omniverse feedback. Configure the Kit Extension's `/exts/company.airport.live_reload/role` to match the workstation's department. This application-level check complements Nucleus ACLs; it does not replace them.

Generate a review-only Nucleus ACL plan with:

```bash
python3 scripts/generate_acl_plan.py --base-url omniverse://your-server/Projects/AirportDigitalTwin/usd/departments
```

Review `results/nucleus_acl_plan.json` with the Nucleus administrator. The demo intentionally does not call `set_acls`, because that API replaces the complete ACL list and requires administrator access.

### Read-only Nucleus ACL audit

C2.5A adds **Audit Nucleus ACLs** to the Kit Extension. It uses `omni.client.get_acls_async` for the planned department folder and layers, and `get_group_users_async` for each planned group. It compares the observations with the C2.4 policy and reports matching entries, missing or insufficient permissions, excess permissions, unexpected subjects, group availability, and read errors to `/api/nucleus/audit`. The Web dashboard polls the latest report; no ACL mutation API is called.

By default the Extension derives the audit target by replacing `/usd/...` in `nucleusUrl` with `/usd/departments`. Set `/exts/company.airport.live_reload/aclBaseUrl` when the Nucleus project uses a different layout.

For offline or CI verification, export a JSON snapshot with `observations` and optional `groups`, then run:

```bash
python3 scripts/audit_acl_snapshot.py path/to/snapshot.json
```

C2.5B makes the four Web audit counters interactive. Selecting Match, Missing, Excess, or Read Errors opens a read-only detail dialog showing the affected USD layer or group directory, subject, planned access, observed access, classification, and explanation. Empty categories display an explicit no-details state; Escape, the close button, or the backdrop closes the dialog.

### ACL audit history and drift trend

C2.5C stores every accepted audit as an immutable JSON Snapshot under `results/nucleus_acl_history/`, while `results/nucleus_acl_audit.json` remains the latest report. Each Snapshot receives a unique ID, server receipt time, risk score, and a comparison with the previous Snapshot: new issues, resolved issues, unchanged issues, and risk-score delta. Excess access and unexpected subjects receive higher risk weights than missing permissions or read errors.

The Web dashboard provides 7, 30, 90, and 365-day views, an SVG risk trend, current/new/resolved indicators, and a recent Snapshot list. Selecting a historical record loads that exact report into the C2.5B read-only detail dialog. APIs:

- `GET /api/nucleus/audit/history?days=30&limit=60` — summary series
- `GET /api/nucleus/audit/history/{snapshotId}` — immutable full Snapshot

### Governance control plane

C2.5D-F and C2.6 add a management governance console:

- Export the latest or selected historical audit as JSON, UTF-8 CSV, or a paginated PDF management report.
- Generate in-app HIGH alerts only for newly introduced Admin access or unexpected ACL subjects; Management can acknowledge alerts without deleting them.
- Select any immutable Snapshot as the formal Baseline. New audits retain both previous-Snapshot drift and formal-Baseline drift.
- Submit department-scoped USD attribute changes for Operations, Ground Services, or Facilities. The server validates role, capability, prim path, attribute, and typed value.
- Management approval generates an isolated `usd/reviews/approved_{requestId}.usda` candidate. A separate merge action adds it to `usd/reviews/approved_changes.usda`, a Review Stage composition that does not modify `usd/root/airport.usda` or Nucleus.

Governance endpoints include `/api/nucleus/audit/export`, `/api/nucleus/audit/baseline`, `/api/nucleus/audit/alerts`, and `/api/governance/changes`. Mutating governance endpoints derive identity and role from the server session; browser-supplied role fields are ignored.

### Enterprise identity, notification, signing, and Staging

C2.7-C3 replace the browser role switcher with a server-authoritative identity flow. The included `local-demo` provider creates HttpOnly, SameSite sessions, maps enterprise-style groups to roles, and requires a per-session CSRF token for mutations. Demo accounts are declared in `config/identity.json`; their default PoC password is `airport-demo` or `AIRPORT_DEMO_PASSWORD`. For deployment, set `AIRPORT_IDENTITY_MODE=oidc-proxy` only behind a gateway that authenticates OIDC and strips/recreates `X-Forwarded-User`, `X-Forwarded-Name`, and `X-Forwarded-Groups` headers.

New HIGH ACL alerts are delivered through Slack and Microsoft Teams adapters when `AIRPORT_SLACK_WEBHOOK_URL` or `AIRPORT_TEAMS_WEBHOOK_URL` is configured. Secrets remain environment-only; disabled and failed attempts are recorded in `results/notification_deliveries.json`.

USD submissions, decisions, merges, logins, baseline changes, alert acknowledgements, and staging preparations are appended to `results/governance_ledger.json`. Each record includes the previous record hash and its own SHA-256 hash. Approved candidate layers also receive a content digest and HMAC approval signature; set `AIRPORT_SIGNING_SECRET` outside source control in non-demo environments.

`config/staging.example.json` defines the Review → Staging boundary. The default is `DRY_RUN`: it verifies the ledger and prepares a target manifest but never changes `usd/root/airport.usda`. Set `OMNIVERSE_NUCLEUS_URL` on an authenticated Omniverse deployment host to resolve the real Staging target. Actual Nucleus upload remains intentionally delegated to that trusted host rather than accepting credentials in the browser.

### C3 production integration

- **Nucleus Staging:** two approvals produce `results/promotion_manifests/promotion_{id}.json`. Run `scripts/publish_nucleus_staging.py MANIFEST --nucleus-base omniverse://HOST/Projects/AirportDigitalTwin` first as a dry run, then add `--execute` inside authenticated Omniverse Kit Python. The agent verifies the approved SHA-256 before copying and verifies the destination.
- **Entra ID / Okta:** `config/oidc.example.json` documents issuer and claim requirements. Deploy an OIDC-aware gateway, set `AIRPORT_IDENTITY_MODE=oidc-proxy` and `AIRPORT_OIDC_PROXY_SECRET`, and ensure the gateway validates signature, issuer, audience, nonce and expiry. Direct untrusted forwarded headers are rejected.
- **Teams / Slack:** webhook deliveries use a durable idempotent queue, five attempts, exponential backoff, manual retry and dead-letter state.
- **Four-eyes release:** the requester cannot approve their own promotion. Two distinct management identities are required for Staging, Production, and rollback manifests. Agent completion receipts require an active, non-revoked mTLS or OIDC Workload Identity.

Keep these values in the deployment secret manager, never in source control: `AIRPORT_OIDC_PROXY_SECRET`, `AIRPORT_WORKLOAD_PROXY_SECRET`, `AIRPORT_SIGNING_SECRET`, workload private keys/tokens, `AIRPORT_SLACK_WEBHOOK_URL`, and `AIRPORT_TEAMS_WEBHOOK_URL`.

### C4.3B Agent Workload Identity

Each controlled RTX / Omniverse Agent now binds to one SPIFFE URI or URN and authenticates through mTLS or short-lived OIDC. The Gateway validates the cryptographic credential and replaces all identity headers before the bridge compares the public certificate fingerprint or OIDC claims with its registry. Heartbeat, job claim, completion, Nucleus publish and Production evidence all use the same bound Agent identity.

The management console exposes active, rotation-due and revoked identities, plus safe Demo actions for credential rotation and revocation. Rotation retains the previous binding only for an explicit grace window; revocation immediately removes the Agent from scheduling. Demo identities are clearly marked and cannot satisfy Production readiness. A legacy shared Deploy Token is disabled by default, requires an explicit migration flag, and remains ineligible for Production.

### C4.3C Agent Cordon / Drain

The Agent Fleet console provides a controlled maintenance state machine: `ACTIVE → CORDONED → DRAINING → MAINTENANCE → ACTIVE`. Cordon immediately prevents new job claims, Nucleus publish assignment, and Production evidence from using the host while heartbeats and already-owned job completion receipts remain accepted. This lets operators observe a live drain without making the Agent appear offline.

Drain supports two explicit policies:

- **WAIT:** keep existing work on the Agent and enter Maintenance automatically after its heartbeat reports zero running jobs.
- **SAFE_TRANSFER:** reassign restartable control-plane jobs only to an active, online, version-compatible Agent with the same capability, valid Workload Identity, and spare capacity. If no compatible target exists, the job stays fenced on the source and the drain remains pending instead of forcing termination.

Management endpoints are `POST /api/deployment/agent/fleet/{agentId}/cordon`, `/drain`, and `/uncordon`. Every transition and transfer records the actor, reason, time, policy, pending count, and job ownership change. Uncordon is explicit and is the only operation that restores scheduling.

This Demo transfers durable job ownership and rejects stale completion receipts after reassignment. It does not checkpoint or live-migrate arbitrary CUDA/Kit process memory; a real workload must implement idempotent restart or an application-specific checkpoint before enabling `SAFE_TRANSFER`.

### C4.3D Agent Attestation

Fleet heartbeats can carry public-only evidence for the container image digest, image signature issuer/status, SBOM digest/status, Kit version, and host trust state (for example TPM plus Secure Boot). The bridge returns an `attestationAssessment` with `VERIFIED`, `REVIEW`, `INVALID`, or `UNKNOWN`; private signing keys, TPM quotes, and registry credentials remain on the controlled host. Production promotion requires a healthy, schedulable controlled Agent with a current `VERIFIED` assessment. Set `AIRPORT_REQUIRE_AGENT_ATTESTATION=1` to make controlled Agent claims and safe-transfer targets enforce the same gate.

The controlled Agent can now run `src/attestation_verifier.py` locally before its first heartbeat. A verification manifest pins the image to a digest, runs `cosign verify`, hashes the mounted SBOM, checks `mokutil --sb-state` and `tpm2_getcap properties-fixed`, and enforces the minimum Kit version. `REPORT` mode records missing tools as `REVIEW`; `STRICT` refuses to start unless all checks are `VERIFIED`. Set `AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=1` on Staging/Production so a Demo or report-only result cannot satisfy the gate. The verifier returns only check statuses, digests and short reasons; it never sends command output, registry credentials or TPM quote material to the bridge.

Example controlled-host invocation (the manifest and evidence files must be mounted read-only under the approved Secret Manager mount):

```bash
python3 scripts/run_connection_agent.py \
  --bridge "$AIRPORT_BRIDGE_URL" \
  --agent-id "$AIRPORT_AGENT_ID" \
  --workload-id "$AIRPORT_AGENT_WORKLOAD_ID" \
  --attestation-manifest /run/secrets/workload/attestation-manifest.json \
  --attestation-verify-mode strict
```

### C4.3E Maintenance Window

Management can schedule a UTC-bounded window, select Agents, choose `WAIT` or `SAFE_TRANSFER`, and set `maxUnavailable`. The planner splits the selection into batches; only one batch is advanced at a time and the next batch is blocked until the prior batch reaches `MAINTENANCE`. `POST /api/deployment/maintenance-windows` creates a window, `/plan` produces the capacity-guarded batches, and `/advance` executes the next batch. The window store records the schedule, policy, warnings, completed Agents, and hash-chain event references.

### C4.4 Maintenance Evidence Pack

The management console exports JSON, CSV, or PDF from `POST /api/deployment/maintenance-evidence/export`. The package includes the selected window(s), current Fleet state, Cordon/Drain/transfer/completion/Uncordon events, the verified governance-ledger result, a package SHA-256 digest, and an HMAC signature. Export is read-only with respect to Agent and Nucleus state; verify the ledger before treating the package as evidence. Demo signing uses `airport-demo-signing-key`; production must set `AIRPORT_SIGNING_SECRET` in the organization Secret Manager.

### C3.5-C3.8 deployment operations

The Web console now includes a readiness wizard for OIDC, Nucleus, webhooks, signing/deploy secrets, enterprise groups, SIEM and the controlled agent definition. `deploy/nucleus-agent/compose.example.yaml` runs the Nucleus publisher read-only with `no-new-privileges`; supply an organization-approved Omniverse Kit base image through `OMNIVERSE_KIT_BASE_IMAGE`.

Each failed readiness item expands into a C4.1 remediation guide with its management platform, three ordered setup actions, and a copyable shell environment template. Templates contain placeholders or Secret Manager references only; the API never returns configured secret values.

Production publish receipts are evaluated as a canary: the Stage must open, USD validation must pass, asset errors must be zero, and latency must be at most five seconds. A failed Production canary changes the promotion to `CANARY_FAILED` and automatically creates a `ROLLBACK` request. It does not execute rollback directly; two different managers must still approve it.

SIEM forwarding supports Microsoft Sentinel Log Analytics and Splunk HEC. It forwards the hash-chained governance ledger every 30 seconds, remembers the last acknowledged sequence, and retains failed events for retry. Configure either `AIRPORT_SENTINEL_WORKSPACE_ID` plus `AIRPORT_SENTINEL_SHARED_KEY`, or `AIRPORT_SPLUNK_HEC_URL` plus `AIRPORT_SPLUNK_HEC_TOKEN`.

## Scenarios

```bash
python3 src/simulator.py --scenario normal
python3 src/simulator.py --scenario congestion
python3 src/simulator.py --scenario gate_closure
```

## MCP-style server

```bash
python3 src/mcp_server.py
```

Tools: `inspect_airport`, `run_airport_scenario`, `validate_airport_usd`, and `list_scenarios`.
