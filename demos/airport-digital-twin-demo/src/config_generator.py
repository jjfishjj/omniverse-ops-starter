from __future__ import annotations

import io
import re
import zipfile


ALLOWED_FIELDS = {
    "provider", "tenantId", "oktaDomain", "clientId", "nucleusHost",
    "projectPath", "kitImage", "siem", "siemIdentifier",
}
HOST_RE = re.compile(r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{2,127}$")
TENANT_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{1,159}$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{2,255}$")
SECRET_MARKERS = ("password", "passwd", "secret", "token", "webhook", "sharedkey", "private_key")


def _text(payload, key, required=True):
    value = payload.get(key, "")
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{key} is required")
    if any(marker in value.lower() for marker in SECRET_MARKERS):
        raise ValueError(f"{key} appears to contain sensitive data")
    if any(char in value for char in ("\n", "\r", "\x00")):
        raise ValueError(f"{key} contains invalid characters")
    return value


def validate_config(payload):
    if not isinstance(payload, dict):
        raise ValueError("Request must be a JSON object")
    unknown = set(payload) - ALLOWED_FIELDS
    if unknown:
        raise ValueError(f"Unsupported fields: {', '.join(sorted(unknown))}")
    provider = _text(payload, "provider").lower()
    if provider not in {"entra", "okta"}:
        raise ValueError("provider must be entra or okta")
    tenant = _text(payload, "tenantId", provider == "entra")
    okta_domain = _text(payload, "oktaDomain", provider == "okta")
    client_id = _text(payload, "clientId")
    nucleus_host = _text(payload, "nucleusHost")
    project_path = _text(payload, "projectPath").strip("/")
    kit_image = _text(payload, "kitImage")
    siem = _text(payload, "siem").lower()
    siem_identifier = _text(payload, "siemIdentifier", siem != "none")

    if provider == "entra" and not TENANT_RE.fullmatch(tenant):
        raise ValueError("tenantId must be a UUID")
    if provider == "okta" and not HOST_RE.fullmatch(okta_domain):
        raise ValueError("oktaDomain must be a hostname without scheme, path, or credentials")
    if not ID_RE.fullmatch(client_id):
        raise ValueError("clientId contains unsupported characters")
    if not HOST_RE.fullmatch(nucleus_host):
        raise ValueError("nucleusHost must be a hostname without scheme, path, or credentials")
    if not PATH_RE.fullmatch(project_path) or ".." in project_path.split("/"):
        raise ValueError("projectPath must contain safe relative path segments")
    if not IMAGE_RE.fullmatch(kit_image) or "//" in kit_image:
        raise ValueError("kitImage is not a safe container image reference")
    if siem not in {"none", "sentinel", "splunk"}:
        raise ValueError("siem must be none, sentinel, or splunk")
    if siem_identifier and not (TENANT_RE.fullmatch(siem_identifier) if siem == "sentinel" else HOST_RE.fullmatch(siem_identifier)):
        raise ValueError("siemIdentifier must be a Sentinel workspace UUID or Splunk hostname")
    return {"provider": provider, "tenantId": tenant, "oktaDomain": okta_domain, "clientId": client_id,
            "nucleusHost": nucleus_host, "projectPath": project_path, "kitImage": kit_image,
            "siem": siem, "siemIdentifier": siem_identifier}


def _files(config):
    if config["provider"] == "entra":
        issuer = f"https://login.microsoftonline.com/{config['tenantId']}/v2.0"
        oidc_host = "login.microsoftonline.com"
        identity_lines = [f"AIRPORT_ENTRA_TENANT_ID={config['tenantId']}"]
    else:
        issuer = f"https://{config['oktaDomain']}/oauth2/default"
        oidc_host = config["oktaDomain"]
        identity_lines = [f"AIRPORT_OKTA_DOMAIN={config['oktaDomain']}"]
    siem_lines = ["AIRPORT_SIEM_MODE=none"]
    if config["siem"] == "sentinel":
        siem_lines = ["AIRPORT_SIEM_MODE=sentinel", f"AIRPORT_SENTINEL_WORKSPACE_ID={config['siemIdentifier']}", "AIRPORT_SENTINEL_SHARED_KEY=<secret-manager-reference>"]
    elif config["siem"] == "splunk":
        siem_lines = ["AIRPORT_SIEM_MODE=splunk", f"AIRPORT_SPLUNK_HEC_URL=https://{config['siemIdentifier']}:8088/services/collector", "AIRPORT_SPLUNK_HEC_TOKEN=<secret-manager-reference>"]
    registry_host = config["kitImage"].split("/", 1)[0].rsplit(":", 1)[0]
    allowed_hosts = [oidc_host, config["nucleusHost"], registry_host]
    if config["siem"] == "splunk":
        allowed_hosts.append(config["siemIdentifier"])
    elif config["siem"] == "sentinel":
        allowed_hosts.append(f"{config['siemIdentifier']}.ods.opinsights.azure.com")
    env = "\n".join([
        "# Generated example only. Replace placeholders through your Secret Manager.",
        "AIRPORT_IDENTITY_MODE=oidc-proxy", f"AIRPORT_OIDC_PROVIDER={config['provider']}",
        f"AIRPORT_OIDC_ISSUER={issuer}", f"AIRPORT_OIDC_CLIENT_ID={config['clientId']}", *identity_lines,
        "AIRPORT_OIDC_CLIENT_SECRET=<secret-manager-reference>", "AIRPORT_OIDC_PROXY_SECRET=<secret-manager-reference>",
        "AIRPORT_SIGNING_SECRET=<secret-manager-reference>", "AIRPORT_WORKLOAD_PROXY_SECRET=<secret-manager-reference>",
        "AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0", "AIRPORT_AGENT_WORKLOAD_ID=spiffe://<trust-domain>/agents/rtx-connection-agent",
        "AIRPORT_AGENT_AUTH_METHOD=mtls",
        "AIRPORT_AGENT_RECEIPT_SECRET=<secret-manager-reference>", "AIRPORT_CONNECTION_AGENT_DEMO=0",
        "AIRPORT_REQUIRE_AGENT_ATTESTATION=1", "AIRPORT_MIN_KIT_VERSION=Kit-106.5",
        "AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=1", "AIRPORT_ATTESTATION_VERIFY_MODE=strict",
        "AIRPORT_ATTESTATION_MANIFEST=/run/secrets/workload/attestation-manifest.json",
        f"AIRPORT_CONNECTION_AGENT_ALLOWED_HOSTS={','.join(allowed_hosts)}",
        "AIRPORT_BRIDGE_URL=https://<airport-bridge-host>", "AIRPORT_SECRET_MOUNT=<secret-manager-csi-or-tmpfs-path>",
        f"OMNIVERSE_NUCLEUS_URL=omniverse://{config['nucleusHost']}/{config['projectPath']}",
        f"OMNIVERSE_KIT_BASE_IMAGE={config['kitImage']}", *siem_lines, "",
    ])
    gateway = f"""# Example OIDC gateway configuration; adapt to your approved gateway.
provider: {config['provider']}
issuer: {issuer}
clientId: {config['clientId']}
clientSecret: ${{AIRPORT_OIDC_CLIENT_SECRET}}
upstream: http://airport-web:8765
session:
  cookieSecure: true
forwardedHeaders:
  user: X-Forwarded-User
  groups: X-Forwarded-Groups
  proxySecret: X-Airport-Proxy-Secret
  csrfVerified: X-Airport-CSRF-Verified
"""
    compose = f"""services:
  airport-web:
    env_file: [.env]
    read_only: true
    security_opt: [no-new-privileges:true]
  oidc-gateway:
    image: <approved-oidc-gateway-image>
    depends_on: [airport-web]
    environment:
      OIDC_CONFIG: /etc/airport/oidc-gateway.yaml
      AIRPORT_OIDC_CLIENT_SECRET: ${{AIRPORT_OIDC_CLIENT_SECRET}}
    volumes:
      - ./oidc-gateway.yaml:/etc/airport/oidc-gateway.yaml:ro
    ports: [\"443:8443\"]
  nucleus-publish-agent:
    image: {config['kitImage']}
    env_file: [.env]
    read_only: true
    security_opt: [no-new-privileges:true]
  connection-agent:
    build:
      context: .
      dockerfile: deploy/nucleus-agent/Dockerfile
      args:
        OMNIVERSE_KIT_BASE_IMAGE: {config['kitImage']}
    entrypoint: ["python3", "/opt/airport-agent/run_connection_agent.py"]
    command: ["--bridge", "${{AIRPORT_BRIDGE_URL}}", "--agent-id", "rtx-connection-agent", "--workload-id", "${{AIRPORT_AGENT_WORKLOAD_ID}}", "--auth-method", "${{AIRPORT_AGENT_AUTH_METHOD}}"]
    env_file: [.env]
    read_only: true
    security_opt: [no-new-privileges:true]
    volumes:
      - ${{AIRPORT_SECRET_MOUNT}}:/run/secrets:ro
"""
    readme = """Airport Digital Twin deployment configuration bundle

1. Copy .env.example to .env in a protected deployment environment.
2. Resolve every <secret-manager-reference> from your enterprise Secret Manager; never commit .env.
3. Review image allowlists, TLS certificates, OIDC redirect URIs, group claims, and Nucleus ACLs.
4. Rename the example gateway and Compose files only after security review.

This bundle contains identifiers and placeholders only. It does not prove deployment readiness.
"""
    return {".env.example": env, "oidc-gateway.example.yaml": gateway, "compose.override.example.yaml": compose, "README.txt": readme}


def generate_config_bundle(payload):
    config = validate_config(payload)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in _files(config).items():
            archive.writestr(name, content)
    return output.getvalue(), config
