from __future__ import annotations

from datetime import datetime, timezone

ACCESS_RANK = {"NO_ACCESS": 0, "READ": 1, "WRITE": 2, "ADMIN": 3}


def _normalize(entries):
    normalized = {}
    for entry in entries or []:
        name = str(entry.get("group") or entry.get("name") or "").strip()
        access = str(entry.get("access", "NO_ACCESS")).upper()
        if name and access in ACCESS_RANK:
            normalized[name] = access
    return normalized


def compare_entry(expected, actual):
    wanted, found = _normalize(expected), _normalize(actual)
    checks = []
    for subject in sorted(set(wanted) | set(found)):
        expected_access, actual_access = wanted.get(subject, "NO_ACCESS"), found.get(subject, "NO_ACCESS")
        if expected_access == actual_access:
            status = "MATCH"
        elif ACCESS_RANK[actual_access] < ACCESS_RANK[expected_access]:
            status = "MISSING_OR_INSUFFICIENT"
        else:
            status = "EXCESS_ACCESS" if subject in wanted else "UNEXPECTED_SUBJECT"
        checks.append({"subject": subject, "expected": expected_access, "actual": actual_access, "status": status})
    return checks


def audit_acl_plan(plan, observations, groups=None):
    observed = {item["url"]: item for item in observations}
    entries, totals = [], {"match": 0, "missing": 0, "excess": 0, "errors": 0}
    for expected in plan["entries"]:
        actual = observed.get(expected["url"])
        if not actual or actual.get("error"):
            totals["errors"] += 1
            entries.append({"url": expected["url"], "status": "ERROR", "error": (actual or {}).get("error", "No observation returned"), "checks": []})
            continue
        checks = compare_entry(expected["acl"], actual.get("acl", []))
        statuses = {item["status"] for item in checks}
        if statuses <= {"MATCH"}:
            status, bucket = "MATCH", "match"
        elif statuses & {"EXCESS_ACCESS", "UNEXPECTED_SUBJECT"}:
            status, bucket = "EXCESS_ACCESS", "excess"
        else:
            status, bucket = "MISSING_OR_INSUFFICIENT", "missing"
        totals[bucket] += 1
        entries.append({"url": expected["url"], "status": status, "checks": checks})
    group_checks = []
    for item in groups or []:
        group_checks.append({"group": item["group"], "status": "ERROR" if item.get("error") else "FOUND", "memberCount": len(item.get("members", [])), **({"error": item["error"]} if item.get("error") else {})})
    overall = "ERROR" if totals["errors"] else "REVIEW" if totals["missing"] or totals["excess"] else "PASS"
    return {"ok": True, "readOnly": True, "overall": overall, "auditedAt": datetime.now(timezone.utc).isoformat(), "summary": totals, "entries": entries, "groups": group_checks}
