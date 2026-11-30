from __future__ import annotations

import json
import hashlib
import hmac
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from permissions import load_policy

ATTRIBUTE_RULES={
    "operations:assignedGate":("aircraft.assignedGate","string"),
    "operations:closed":("gate.closed","bool"),
    "live:conflict":("gate.conflict","bool"),
    "xformOp:translate":("aircraft.position","double3"),
    "live:passengerLoadPercent":("simulation.loadPercent","int"),
    "live:timeCode":("simulation.time","int"),
    "live:phase":("simulation.phase","string"),
}
PATH_RE=re.compile(r"^/Airport(?:/[A-Za-z][A-Za-z0-9_]*){0,3}$")


def _now(): return datetime.now(timezone.utc).isoformat()


def _typed_value(value,type_name):
    if type_name=="bool":
        if value not in (True,False,"true","false"):raise ValueError("Boolean value must be true or false")
        return value is True or value=="true"
    if type_name=="int": return int(value)
    if type_name=="double3":
        if isinstance(value,str): value=[item.strip() for item in value.split(",")]
        if not isinstance(value,list) or len(value)!=3:raise ValueError("double3 requires three comma-separated numbers")
        return [float(item) for item in value]
    return str(value)[:160]


def validate_request(payload):
    policy=load_policy();department=payload.get("department")
    if department not in {"operations","ground","facilities"}:raise ValueError("Unsupported department")
    if payload.get("role") != department:raise PermissionError("The active role must match the submitting department")
    definition=policy["roles"][department];attribute=payload.get("attribute")
    if attribute not in ATTRIBUTE_RULES:raise ValueError("Unsupported USD attribute")
    capability,type_name=ATTRIBUTE_RULES[attribute]
    if capability not in definition["capabilities"] and "*" not in definition["capabilities"]:raise PermissionError(f"{department} cannot request {capability}")
    prim_path=str(payload.get("primPath","")).strip()
    if not PATH_RE.fullmatch(prim_path):raise ValueError("Invalid or out-of-scope primPath")
    if capability.startswith("aircraft.") and "/Aircraft/" not in prim_path:raise ValueError("Aircraft changes require an Aircraft prim")
    if capability.startswith("gate.") and "/Gates/" not in prim_path:raise ValueError("Gate changes require a Gates prim")
    title=str(payload.get("title","")).strip()[:100];reason=str(payload.get("reason","")).strip()[:500]
    if not title or not reason:raise ValueError("Title and reason are required")
    return {"department":department,"departmentLabel":definition["label"],"targetLayer":definition["layer"],"title":title,"reason":reason,"primPath":prim_path,"attribute":attribute,"capability":capability,"value":_typed_value(payload.get("value"),type_name),"valueType":type_name,"requestedBy":str(payload.get("requestedBy") or department)[:80]}


class ChangeRequestStore:
    def __init__(self,path,review_dir,ledger=None):self.path,self.review_dir,self.ledger,self._lock=Path(path),Path(review_dir),ledger,threading.Lock()
    def _read(self):return json.loads(self.path.read_text()) if self.path.exists() else []
    def _write(self,records):
        self.path.parent.mkdir(parents=True,exist_ok=True);temporary=self.path.with_suffix(".tmp");temporary.write_text(json.dumps(records,indent=2)+"\n");temporary.replace(self.path)
    def create(self,payload):
        clean=validate_request(payload);record={"id":uuid.uuid4().hex[:12],"status":"PENDING","createdAt":_now(),"auditTrail":[],**clean};record["auditTrail"].append({"at":record["createdAt"],"actor":record["requestedBy"],"action":"SUBMITTED"})
        with self._lock:records=self._read();records.append(record);self._write(records)
        if self.ledger:self.ledger.append("USD_CHANGE_SUBMITTED",record["requestedBy"],record["id"],{"department":record["department"],"primPath":record["primPath"],"attribute":record["attribute"],"value":record["value"]})
        return record
    def list(self):
        with self._lock:return {"ok":True,"requests":list(reversed(self._read()))}
    def _find(self,records,request_id):
        for item in records:
            if item["id"]==request_id:return item
        raise FileNotFoundError("Change request not found")
    def decide(self,request_id,action,actor,comment="",actor_role=None):
        if (actor_role or actor)!="management":raise PermissionError("Management role required")
        if action not in {"approve","reject"}:raise ValueError("Unsupported decision")
        with self._lock:
            records=self._read();record=self._find(records,request_id)
            if record["status"]!="PENDING":raise ValueError("Only pending requests can be decided")
            record.update({"status":"APPROVED_NOT_MERGED" if action=="approve" else "REJECTED","decidedAt":_now(),"decidedBy":actor,"decisionComment":str(comment)[:500]})
            record["auditTrail"].append({"at":record["decidedAt"],"actor":actor,"action":action.upper()})
            if action=="approve":
                record["candidateLayer"]=self._write_candidate(record);content=Path(record["candidateLayer"]).read_bytes();record["usdDiffSha256"]=hashlib.sha256(content).hexdigest()
                message=f'{record["id"]}:{record["decidedBy"]}:{record["decidedAt"]}:{record["usdDiffSha256"]}'.encode();secret=os.getenv("AIRPORT_SIGNING_SECRET","airport-demo-signing-key").encode();record["approvalSignature"]=hmac.new(secret,message,hashlib.sha256).hexdigest()
            self._write(records)
        if self.ledger:self.ledger.append("USD_CHANGE_DECISION",actor,record["id"],{"action":action,"comment":record["decisionComment"],"usdDiffSha256":record.get("usdDiffSha256"),"approvalSignature":record.get("approvalSignature")})
        return record

    def merge(self,request_id,actor,actor_role=None):
        if (actor_role or actor)!="management":raise PermissionError("Management role required")
        with self._lock:
            records=self._read();record=self._find(records,request_id)
            if record["status"]!="APPROVED_NOT_MERGED":raise ValueError("Only approved requests can enter the Review Stage")
            record.update({"status":"MERGED_TO_REVIEW","mergedAt":_now(),"mergedBy":actor});record["auditTrail"].append({"at":record["mergedAt"],"actor":actor,"action":"MERGED_TO_REVIEW"})
            self._write_review_stage(records);self._write(records)
        if self.ledger:self.ledger.append("USD_CHANGE_MERGED_TO_REVIEW",actor,record["id"],{"candidateLayer":record.get("candidateLayer"),"usdDiffSha256":record.get("usdDiffSha256")})
        return record
    def _format_value(self,value,type_name):
        if type_name=="bool":return str(value).lower()
        if type_name=="double3":return "("+", ".join(str(item) for item in value)+")"
        if type_name=="int":return str(value)
        return json.dumps(value)
    def _write_candidate(self,record):
        self.review_dir.mkdir(parents=True,exist_ok=True);parts=record["primPath"].strip("/").split("/");indent="";lines=["#usda 1.0","(",'    defaultPrim = "Airport"',"    metersPerUnit = 1",'    upAxis = "Z"',f'    customLayerData = {{ string reviewRequestId = "{record["id"]}" }}',")"]
        for part in parts:lines.append(f'{indent}over "{part}"');lines.append(f"{indent}{{");indent+="    "
        custom="" if record["attribute"]=="xformOp:translate" else "custom "
        lines.append(f'{indent}{custom}{record["valueType"]} {record["attribute"]} = {self._format_value(record["value"],record["valueType"])}')
        for _ in parts:indent=indent[:-4];lines.append(f"{indent}}}")
        path=self.review_dir/f'approved_{record["id"]}.usda';path.write_text("\n".join(lines)+"\n");return str(path)
    def _write_review_stage(self,records):
        layers=[Path(item["candidateLayer"]).name for item in records if item["status"]=="MERGED_TO_REVIEW"]
        lines=["#usda 1.0","(",'    defaultPrim = "Airport"',"    metersPerUnit = 1",'    upAxis = "Z"',"    subLayers = ["]+[f"        @{name}@," for name in layers]+["    ]",")"]
        temporary=self.review_dir/"approved_changes.tmp";temporary.write_text("\n".join(lines)+"\n");temporary.replace(self.review_dir/"approved_changes.usda")
