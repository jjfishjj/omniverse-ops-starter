from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "config" / "permissions.json"


def load_policy(path=POLICY_PATH):
    return json.loads(Path(path).read_text())


def role(policy, role_id):
    try:
        return policy["roles"][role_id]
    except KeyError as exc:
        raise ValueError(f"Unknown role: {role_id}") from exc


def authorize_changes(policy, role_id, changes):
    definition = role(policy, role_id)
    allowed = set(definition["capabilities"])
    requested = {item.get("capability") for item in changes}
    if None in requested:
        raise ValueError("Each changeSet item requires capability")
    denied = sorted(requested) if "*" not in allowed else []
    if "*" not in allowed:
        denied = sorted(requested - allowed)
    if denied:
        raise PermissionError(f"Role {role_id} cannot write: {', '.join(denied)}")
    return definition


def authorize_sync(policy, role_id):
    return authorize_changes(policy, role_id, [
        {"capability": "simulation.time"},
        {"capability": "simulation.loadPercent"},
    ])


def public_policy(policy):
    return {
        "version": policy["version"],
        "defaultRole": policy["defaultRole"],
        "roles": policy["roles"],
        "layerOrder": policy["layerOrder"],
    }


def build_acl_plan(base_url, policy):
    base = base_url.rstrip("/")
    shared_readers = [item["group"] for item in policy["roles"].values()]
    entries = [{"url": base, "acl": [{"group": group, "access": "READ"} for group in shared_readers]}]
    for role_id in policy["layerOrder"]:
        definition = policy["roles"][role_id]
        entries.append({
            "url": f"{base}/{Path(definition['layer']).name}",
            "acl": [
                {"group": definition["group"], "access": "WRITE"},
                {"group": policy["roles"]["management"]["group"], "access": "ADMIN"},
            ],
        })
    return {"mode": "PREVIEW_ONLY", "warning": "set_acls replaces the complete ACL list; review before applying.", "entries": entries}
