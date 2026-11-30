from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _issue_map(report):
    issues = {}
    for entry in report.get("entries") or []:
        if entry.get("status") == "ERROR":
            key = f"layer|{entry.get('url')}|ERROR"
            issues[key] = {"kind": "layer", "url": entry.get("url"), "status": "ERROR", "subject": None}
        for check in entry.get("checks") or []:
            if check.get("status") != "MATCH":
                key = f"acl|{entry.get('url')}|{check.get('subject')}|{check.get('status')}|{check.get('expected')}|{check.get('actual')}"
                issues[key] = {"kind": "acl", "url": entry.get("url"), "status": check.get("status"), "subject": check.get("subject"), "expected": check.get("expected"), "actual": check.get("actual")}
    for group in report.get("groups") or []:
        if group.get("status") == "ERROR":
            key = f"group|{group.get('group')}|ERROR"
            issues[key] = {"kind": "group", "url": None, "status": "ERROR", "subject": group.get("group")}
    return issues


def risk_score(report):
    weights = {"MISSING_OR_INSUFFICIENT": 4, "EXCESS_ACCESS": 7, "UNEXPECTED_SUBJECT": 8, "ERROR": 3}
    return min(100, sum(weights.get(item["status"], 0) for item in _issue_map(report).values()))


def compare_drift(previous, current):
    score = risk_score(current)
    if previous is None:
        return {"baseline": True, "new": 0, "resolved": 0, "unchanged": 0, "riskScore": score, "riskDelta": 0, "newIssues": [], "resolvedIssues": []}
    before, after = _issue_map(previous), _issue_map(current)
    new_keys, resolved_keys = sorted(set(after) - set(before)), sorted(set(before) - set(after))
    return {"baseline": False, "new": len(new_keys), "resolved": len(resolved_keys), "unchanged": len(set(before) & set(after)), "riskScore": score, "riskDelta": score - risk_score(previous), "newIssues": [after[key] for key in new_keys], "resolvedIssues": [before[key] for key in resolved_keys]}


class AclAuditStore:
    def __init__(self, path):
        self.path, self._lock = Path(path), threading.Lock()
        self.history_dir = self.path.parent / "nucleus_acl_history"
        self.baseline_path = self.path.parent / "nucleus_acl_baseline.json"
        self.alerts_path = self.path.parent / "nucleus_acl_alerts.json"

    def publish(self, payload):
        if not isinstance(payload, dict) or payload.get("readOnly") is not True:
            raise ValueError("ACL audit must be a read-only report")
        if payload.get("overall") not in {"PASS", "REVIEW", "ERROR"}:
            raise ValueError("Unsupported ACL audit status")
        clean = {key: payload.get(key) for key in ("ok", "readOnly", "overall", "auditedAt", "summary", "entries", "groups")}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            previous = json.loads(self.path.read_text()) if self.path.exists() else None
            received_at = datetime.now(timezone.utc).isoformat()
            snapshot_id = uuid.uuid4().hex
            drift = compare_drift(previous, clean)
            baseline = self._baseline_report_unlocked()
            clean.update({"snapshotId": snapshot_id, "receivedAt": received_at, "drift": drift, "baselineDrift": compare_drift(baseline, clean) if baseline else None})
            clean["alerts"] = self._create_alerts_unlocked(snapshot_id, received_at, drift, clean)
            self.history_dir.mkdir(parents=True, exist_ok=True)
            snapshot_path = self.history_dir / f"{received_at.replace(':', '-')}_{snapshot_id}.json"
            snapshot_temporary = snapshot_path.with_suffix(".tmp")
            snapshot_temporary.write_text(json.dumps(clean, indent=2) + "\n")
            snapshot_temporary.replace(snapshot_path)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(clean, indent=2) + "\n")
            temporary.replace(self.path)
        return clean

    def latest(self):
        with self._lock:
            if not self.path.exists():
                return {"ok": True, "readOnly": True, "overall": "NOT_RUN", "summary": {"match": 0, "missing": 0, "excess": 0, "errors": 0}, "entries": [], "groups": []}
            return json.loads(self.path.read_text())

    def history(self, limit=30, days=None):
        with self._lock:
            if not self.history_dir.exists(): return {"ok": True, "count": 0, "snapshots": []}
            cutoff = datetime.now(timezone.utc) - timedelta(days=days) if days else None
            snapshots = []
            for path in sorted(self.history_dir.glob("*.json"), reverse=True):
                report = json.loads(path.read_text())
                received = datetime.fromisoformat(report["receivedAt"])
                if cutoff and received < cutoff: continue
                snapshots.append({key: report.get(key) for key in ("snapshotId", "receivedAt", "auditedAt", "overall", "summary", "drift")})
                if len(snapshots) >= limit: break
            return {"ok": True, "count": len(snapshots), "snapshots": snapshots}

    def snapshot(self, snapshot_id):
        if not snapshot_id or any(char not in "0123456789abcdef" for char in snapshot_id) or len(snapshot_id) != 32:
            raise ValueError("Invalid snapshot id")
        with self._lock:
            if not self.history_dir.exists(): raise FileNotFoundError("Snapshot not found")
            matches = list(self.history_dir.glob(f"*_{snapshot_id}.json"))
            if not matches: raise FileNotFoundError("Snapshot not found")
            return json.loads(matches[0].read_text())

    def _baseline_report_unlocked(self):
        if not self.baseline_path.exists(): return None
        baseline = json.loads(self.baseline_path.read_text())
        if not self.history_dir.exists(): return None
        matches = list(self.history_dir.glob(f"*_{baseline['snapshotId']}.json"))
        return json.loads(matches[0].read_text()) if matches else None

    def set_baseline(self, snapshot_id, actor="management"):
        report = self.snapshot(snapshot_id)
        record = {"snapshotId": snapshot_id, "selectedAt": datetime.now(timezone.utc).isoformat(), "selectedBy": str(actor)[:80], "auditedAt": report.get("auditedAt"), "riskScore": risk_score(report)}
        with self._lock:
            temporary = self.baseline_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(record, indent=2) + "\n")
            temporary.replace(self.baseline_path)
        return record

    def baseline(self):
        with self._lock:
            return json.loads(self.baseline_path.read_text()) if self.baseline_path.exists() else {"snapshotId": None, "selectedAt": None, "selectedBy": None}

    def _create_alerts_unlocked(self, snapshot_id, received_at, drift, report):
        alerts = json.loads(self.alerts_path.read_text()) if self.alerts_path.exists() else []
        created = []
        issues = list(_issue_map(report).values()) if drift.get("baseline") else drift.get("newIssues", [])
        for issue in issues:
            is_admin = issue.get("actual") == "ADMIN"
            is_unexpected = issue.get("status") == "UNEXPECTED_SUBJECT"
            if not (is_admin or is_unexpected): continue
            alert = {"id": uuid.uuid4().hex, "snapshotId": snapshot_id, "createdAt": received_at, "severity": "HIGH", "type": "NEW_ADMIN" if is_admin else "UNEXPECTED_SUBJECT", "title": "New Admin access detected" if is_admin else "Unexpected ACL subject detected", "issue": issue, "acknowledged": False}
            alerts.append(alert); created.append(alert)
        temporary = self.alerts_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(alerts[-500:], indent=2) + "\n")
        temporary.replace(self.alerts_path)
        return created

    def alerts(self):
        with self._lock:
            alerts = json.loads(self.alerts_path.read_text()) if self.alerts_path.exists() else []
            return {"ok": True, "unread": sum(not item.get("acknowledged") for item in alerts), "alerts": list(reversed(alerts[-100:]))}

    def acknowledge_alert(self, alert_id, actor="management"):
        with self._lock:
            alerts = json.loads(self.alerts_path.read_text()) if self.alerts_path.exists() else []
            for alert in alerts:
                if alert.get("id") == alert_id:
                    alert.update({"acknowledged": True, "acknowledgedAt": datetime.now(timezone.utc).isoformat(), "acknowledgedBy": str(actor)[:80]})
                    temporary = self.alerts_path.with_suffix(".tmp"); temporary.write_text(json.dumps(alerts, indent=2) + "\n"); temporary.replace(self.alerts_path)
                    return alert
            raise FileNotFoundError("Alert not found")
