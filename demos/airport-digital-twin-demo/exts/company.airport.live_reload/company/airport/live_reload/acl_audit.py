from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from urllib import request


def department_base_url(nucleus_url, configured=""):
    if configured.strip(): return configured.strip().rstrip("/")
    marker="/usd/"
    if marker not in nucleus_url: raise ValueError("Set aclBaseUrl or use a Nucleus URL containing /usd/")
    return nucleus_url.split(marker,1)[0]+"/usd/departments"


def expected_plan(project_root, base_url):
    policy=json.loads((Path(project_root)/"config"/"permissions.json").read_text())
    base=base_url.rstrip("/")
    groups=[item["group"] for item in policy["roles"].values()]
    entries=[{"url":base,"acl":[{"group":group,"access":"READ"} for group in groups]}]
    for role_id in policy["layerOrder"]:
        definition=policy["roles"][role_id]
        entries.append({"url":f"{base}/{Path(definition['layer']).name}","acl":[{"group":definition["group"],"access":"WRITE"},{"group":policy["roles"]["management"]["group"],"access":"ADMIN"}]})
    return {"entries":entries,"groups":groups}


def access_name(access, access_flags):
    if access & access_flags.ADMIN: return "ADMIN"
    if access & access_flags.WRITE: return "WRITE"
    if access & access_flags.READ: return "READ"
    return "NO_ACCESS"


def compare(plan, observations, group_observations):
    rank={"NO_ACCESS":0,"READ":1,"WRITE":2,"ADMIN":3}; observed={item["url"]:item for item in observations}
    entries=[]; summary={"match":0,"missing":0,"excess":0,"errors":0}
    for expected in plan["entries"]:
        actual=observed.get(expected["url"],{})
        if actual.get("error"):
            summary["errors"]+=1; entries.append({"url":expected["url"],"status":"ERROR","error":actual["error"],"checks":[]}); continue
        wanted={item["group"]:item["access"] for item in expected["acl"]}; found={item["group"]:item["access"] for item in actual.get("acl",[])}; checks=[]
        for subject in sorted(set(wanted)|set(found)):
            want,have=wanted.get(subject,"NO_ACCESS"),found.get(subject,"NO_ACCESS")
            status="MATCH" if want==have else "MISSING_OR_INSUFFICIENT" if rank[have]<rank[want] else "EXCESS_ACCESS" if subject in wanted else "UNEXPECTED_SUBJECT"
            checks.append({"subject":subject,"expected":want,"actual":have,"status":status})
        states={item["status"] for item in checks}
        if states <= {"MATCH"}: status,bucket="MATCH","match"
        elif states & {"EXCESS_ACCESS","UNEXPECTED_SUBJECT"}: status,bucket="EXCESS_ACCESS","excess"
        else: status,bucket="MISSING_OR_INSUFFICIENT","missing"
        summary[bucket]+=1; entries.append({"url":expected["url"],"status":status,"checks":checks})
    groups=[{"group":item["group"],"status":"ERROR" if item.get("error") else "FOUND","memberCount":len(item.get("members",[])),**({"error":item["error"]} if item.get("error") else {})} for item in group_observations]
    overall="ERROR" if summary["errors"] else "REVIEW" if summary["missing"] or summary["excess"] else "PASS"
    return {"ok":True,"readOnly":True,"overall":overall,"auditedAt":datetime.now(timezone.utc).isoformat(),"summary":summary,"entries":entries,"groups":groups}


def post_report(base_url, report, timeout=4):
    call=request.Request(base_url.rstrip("/")+"/api/nucleus/audit",data=json.dumps(report).encode(),headers={"Content-Type":"application/json"},method="POST")
    with request.urlopen(call,timeout=timeout) as response: return json.loads(response.read())
