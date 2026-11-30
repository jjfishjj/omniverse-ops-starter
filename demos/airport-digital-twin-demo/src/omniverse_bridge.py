#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import secrets
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from feedback_store import FeedbackStore
from acl_audit_store import AclAuditStore
from audit_export import export_report
from change_requests import ChangeRequestStore
from audit_ledger import AuditLedger
from identity import IdentityService
from notifications import NotificationService
from staging import StagingPublisher
from promotions import PromotionStore
from readiness import deployment_readiness
from siem import SiemExporter
from canary import evaluate_canary
from config_generator import generate_config_bundle
from connectivity import run_connectivity_checks
from connection_jobs import ConnectionJobStore
from connection_agent import build_demo_receipt
from agent_fleet import AgentFleetStore
from workload_identity import WorkloadIdentityStore
from environment_profiles import EnvironmentProfileStore
from maintenance_windows import MaintenanceWindowStore
from maintenance_evidence import build_evidence, export_evidence
from permissions import authorize_sync, load_policy, public_policy
from usd_event_layers import ROOT, write_live_session

FEEDBACK = FeedbackStore(ROOT / "results" / "omniverse_feedback.json")
ACL_AUDIT = AclAuditStore(ROOT / "results" / "nucleus_acl_audit.json")
LEDGER = AuditLedger(ROOT / "results" / "governance_ledger.json")
IDENTITY = IdentityService()
NOTIFICATIONS = NotificationService(ROOT / "results" / "notification_deliveries.json")
CHANGES = ChangeRequestStore(ROOT / "results" / "change_requests.json", ROOT / "usd" / "reviews", LEDGER)
STAGING = StagingPublisher(ROOT / "config" / "staging.example.json", ROOT / "results" / "staging_publish.json", ROOT / "usd" / "reviews" / "approved_changes.usda")
PROMOTIONS = PromotionStore(ROOT / "results" / "promotions.json", ROOT / "results" / "promotion_manifests", LEDGER)
SIEM = SiemExporter(ROOT / "results" / "siem_state.json")
CONNECTION_JOBS = ConnectionJobStore(ROOT / "results" / "connection_agent_jobs.json", LEDGER)
AGENT_FLEET = AgentFleetStore(ROOT / "results" / "agent_fleet.json", LEDGER)
WORKLOAD_IDENTITIES = WorkloadIdentityStore(ROOT / "results" / "workload_identities.json", LEDGER)
DEMO_RECEIPT_SECRET = secrets.token_urlsafe(48)
ENVIRONMENT_PROFILES = EnvironmentProfileStore(ROOT / "results" / "environment_profiles.json", LEDGER)
MAINTENANCE_WINDOWS = MaintenanceWindowStore(ROOT / "results" / "maintenance_windows.json", LEDGER)


def share_config():
    url = os.getenv("OMNIVERSE_NUCLEUS_URL", "").strip()
    return {"shareMode": "NUCLEUS_EXTENSION" if url else "LOCAL_ONLY", "nucleusConfigured": bool(url), "nucleusTarget": url or None}


def authenticate_agent(headers, agent_id):
    return WORKLOAD_IDENTITIES.authenticate(
        headers, agent_id,
        proxy_secret=os.getenv("AIRPORT_WORKLOAD_PROXY_SECRET", ""),
        allow_legacy=os.getenv("AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN", "0") == "1",
        legacy_token=os.getenv("AIRPORT_DEPLOY_AGENT_TOKEN", ""),
    )


def fleet_identity(identity, demo=False):
    return {"identityId": identity["id"], "workloadId": identity["workloadId"],
            "authLevel": "DEMO_WORKLOAD_IDENTITY" if demo else "WORKLOAD_IDENTITY",
            "method": identity["method"], "state": identity["state"],
            "productionEligible": bool(identity.get("productionEligible"))}


def execute_agent_drain(agent_id, actor, policy, reason="Scheduled host maintenance"):
    """Drain durable control-plane jobs without force-killing a Kit process."""
    agent = AGENT_FLEET.begin_drain(agent_id, actor, policy)
    transfers, blocked = [], []
    if policy == "SAFE_TRANSFER":
        for job in CONNECTION_JOBS.running_jobs_for_agent(agent_id):
            try:
                target = AGENT_FLEET.recommend(agent_id, agent["mode"])
            except FileNotFoundError:
                blocked.append({"jobId": job["id"], "reason": "NO_COMPATIBLE_CAPACITY"})
                break
            CONNECTION_JOBS.reassign(job["id"], actor, target["agentId"], "SCHEDULED_MAINTENANCE")
            AGENT_FLEET.move_assignment(agent_id, target["agentId"])
            agent = AGENT_FLEET.record_transfer(agent_id, job["id"], target["agentId"])
            transfers.append({"jobId": job["id"], "targetAgentId": target["agentId"]})
    return AGENT_FLEET.health(agent_id), transfers, blocked


def advance_maintenance_window(window_id, actor):
    window = MAINTENANCE_WINDOWS.get(window_id)
    now = datetime.now(timezone.utc)
    if datetime.fromisoformat(window["startAt"]) > now:
        raise PermissionError("Maintenance window has not started")
    if datetime.fromisoformat(window["endAt"]) < now:
        raise PermissionError("Maintenance window has expired")
    pending = next((item for item in window.get("batches", []) if item["state"] != "COMPLETED"), None)
    if not pending:
        raise ValueError("Maintenance window has no pending batch; plan it first")
    batch_index = pending["index"]
    MAINTENANCE_WINDOWS.mark_batch(window_id, batch_index, "ACTIVE", actor)
    completed, blocked = [], []
    for agent_id in pending["agentIds"]:
        current = AGENT_FLEET.health(agent_id)
        if not current:
            blocked.append({"agentId": agent_id, "reason": "AGENT_NOT_REGISTERED"})
            continue
        if current["schedulingState"] == "ACTIVE":
            AGENT_FLEET.cordon(agent_id, actor, window["reason"])
        current = AGENT_FLEET.health(agent_id)
        if current["schedulingState"] in {"CORDONED", "DRAINING"}:
            current, transfers, drain_blocked = execute_agent_drain(agent_id, actor, window["policy"], window["reason"])
            if drain_blocked:
                blocked.extend({"agentId": agent_id, **item} for item in drain_blocked)
        if current and current["schedulingState"] == "MAINTENANCE":
            completed.append(agent_id)
        elif current:
            # A batch is not complete while an Agent still has in-flight work.
            # This keeps the capacity guard honest for WAIT and SAFE_TRANSFER,
            # including jobs reported by the Agent that are not in the demo store.
            blocked.append({"agentId": agent_id, "reason": "DRAIN_PENDING_JOBS", "pendingJobs": current.get("runningJobs", 0)})
    state = "BLOCKED" if blocked or len(completed) != len(pending["agentIds"]) else "COMPLETED"
    result = MAINTENANCE_WINDOWS.mark_batch(window_id, batch_index, state, actor, completed, blocked=blocked)
    return {"window": result, "batch": pending, "completedAgents": completed, "blocked": blocked}


class BridgeHandler(SimpleHTTPRequestHandler):
    def _json(self, status, payload, headers=None):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key,value in (headers or {}).items(): self.send_header(key,value)
        self.end_headers()
        self.wfile.write(body)

    def _download(self, payload, content_type, filename):
        self.send_response(200);self.send_header("Content-Type",content_type);self.send_header("Content-Disposition",f'attachment; filename="{filename}"');self.send_header("Content-Length",str(len(payload)));self.end_headers();self.wfile.write(payload)

    def do_GET(self):
        parsed = urlparse(self.path)
        policy=load_policy()
        if parsed.path == "/api/auth/session": return self._json(200, IDENTITY.public_status(self.headers,policy))
        if parsed.path == "/api/enterprise/readiness":
            try: IDENTITY.require(self.headers,policy)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
            return self._json(200,deployment_readiness(ROOT,policy,IDENTITY,NOTIFICATIONS,STAGING,SIEM,WORKLOAD_IDENTITIES))
        if parsed.path == "/api/deployment/agent/jobs":
            try:
                IDENTITY.require(self.headers,policy,{"management"});result=CONNECTION_JOBS.list();result["demoAvailable"]=IDENTITY.mode=="local-demo";return self._json(200,result)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/deployment/maintenance-windows":
            try:
                IDENTITY.require(self.headers,policy,{"management"});return self._json(200,MAINTENANCE_WINDOWS.list())
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/deployment/maintenance-evidence":
            try:
                IDENTITY.require(self.headers,policy,{"management"});evidence=build_evidence(LEDGER,AGENT_FLEET.snapshot(),MAINTENANCE_WINDOWS.list()["windows"]);return self._json(200,{"ok":True,**evidence})
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/deployment/agent/fleet":
            try:
                IDENTITY.require(self.headers,policy,{"management"});result=AGENT_FLEET.snapshot();result["demoAvailable"]=IDENTITY.mode=="local-demo";return self._json(200,result)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/deployment/workload-identities":
            try:
                IDENTITY.require(self.headers,policy,{"management"});result=WORKLOAD_IDENTITIES.list();result["demoAvailable"]=IDENTITY.mode=="local-demo";result["gatewayConfigured"]=bool(os.getenv("AIRPORT_WORKLOAD_PROXY_SECRET"));result["legacySharedTokenAllowed"]=os.getenv("AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN","0")=="1";return self._json(200,result)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/deployment/environments":
            try:
                IDENTITY.require(self.headers,policy,{"management"});query=parse_qs(parsed.query);result=ENVIRONMENT_PROFILES.list(query.get("left",["DEVELOPMENT"])[0],query.get("right",["STAGING"])[0]);result["demoMode"]=IDENTITY.mode=="local-demo";return self._json(200,result)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
            except ValueError as exc:return self._json(400,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/siem/status":
            try: IDENTITY.require(self.headers,policy,{"management"});return self._json(200,SIEM.status())
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/permissions":
            result=public_policy(policy);result["identity"]=IDENTITY.public_status(self.headers,policy);return self._json(200,result)
        if parsed.path == "/api/nucleus/audit":
            return self._json(200, ACL_AUDIT.latest())
        if parsed.path == "/api/nucleus/audit/history":
            query = parse_qs(parsed.query)
            try:
                limit = min(100, max(1, int(query.get("limit", ["30"])[0])))
                days_value = query.get("days", [None])[0]
                days = min(3650, max(1, int(days_value))) if days_value else None
                return self._json(200, ACL_AUDIT.history(limit, days))
            except ValueError as exc:
                return self._json(400, {"ok": False, "error": str(exc)})
        if parsed.path.startswith("/api/nucleus/audit/history/"):
            try: return self._json(200, ACL_AUDIT.snapshot(parsed.path.rsplit("/", 1)[-1]))
            except ValueError as exc: return self._json(400, {"ok": False, "error": str(exc)})
            except FileNotFoundError as exc: return self._json(404, {"ok": False, "error": str(exc)})
        if parsed.path == "/api/nucleus/audit/export":
            query=parse_qs(parsed.query);format_name=query.get("format",["json"])[0];snapshot_id=query.get("snapshot",["latest"])[0]
            try:
                report=ACL_AUDIT.latest() if snapshot_id=="latest" else ACL_AUDIT.snapshot(snapshot_id)
                if report.get("overall")=="NOT_RUN":raise ValueError("No ACL audit is available to export")
                body,content_type,extension=export_report(report,format_name)
                return self._download(body,content_type,f"nucleus-acl-audit-{report.get('snapshotId','latest')}.{extension}")
            except ValueError as exc:return self._json(400,{"ok":False,"error":str(exc)})
            except FileNotFoundError as exc:return self._json(404,{"ok":False,"error":str(exc)})
        if parsed.path in {"/api/nucleus/audit/baseline","/api/nucleus/audit/alerts","/api/governance/changes"}:
            try: IDENTITY.require(self.headers,policy)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
            if parsed.path == "/api/nucleus/audit/baseline":return self._json(200,{"ok":True,**ACL_AUDIT.baseline()})
            if parsed.path == "/api/nucleus/audit/alerts":return self._json(200,ACL_AUDIT.alerts())
            return self._json(200,CHANGES.list())
        if parsed.path == "/api/governance/ledger":
            try: IDENTITY.require(self.headers,policy,{"management"});return self._json(200,LEDGER.list())
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/governance/promotions":
            try: IDENTITY.require(self.headers,policy,{"management"});return self._json(200,PROMOTIONS.list())
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
        if parsed.path == "/api/nucleus/staging":
            try: IDENTITY.require(self.headers,policy)
            except PermissionError as exc:return self._json(403,{"ok":False,"error":str(exc)})
            return self._json(200,STAGING.status())
        if parsed.path == "/api/omniverse/feedback":
            since = parse_qs(parsed.query).get("since", ["0"])[0]
            try: return self._json(200, FEEDBACK.latest(int(since)))
            except ValueError: return self._json(400, {"ok": False, "error": "since must be an integer"})
        if self.path == "/api/omniverse/status":
            status_file = ROOT / "results" / "omniverse_sync.json"
            payload = json.loads(status_file.read_text()) if status_file.exists() else {"ok": True, "mode": "OPENUSD_FILE_BRIDGE", "state": "READY"}
            payload.update(share_config())
            return self._json(200, payload)
        return super().do_GET()

    def do_POST(self):
        parsed=urlparse(self.path)
        allowed_exact={"/api/auth/login","/api/auth/logout","/api/omniverse/sync","/api/omniverse/feedback","/api/nucleus/audit","/api/nucleus/audit/baseline","/api/governance/changes","/api/nucleus/staging/prepare","/api/governance/promotions","/api/notifications/retry","/api/siem/sync","/api/deployment/config-bundle","/api/deployment/connectivity-check","/api/deployment/agent/jobs","/api/deployment/agent/jobs/claim","/api/deployment/agent/fleet/heartbeat","/api/deployment/agent/fleet/demo","/api/deployment/workload-identities","/api/deployment/workload-identities/demo","/api/deployment/environments/promote","/api/deployment/maintenance-windows","/api/deployment/maintenance-evidence/export"}
        allowed_prefix=("/api/nucleus/audit/alerts/","/api/governance/changes/","/api/governance/promotions/","/api/deployment/agent/jobs/","/api/deployment/agent/fleet/","/api/deployment/workload-identities/","/api/deployment/environments/","/api/deployment/maintenance-windows/")
        if parsed.path not in allowed_exact and not parsed.path.startswith(allowed_prefix):
            return self._json(404, {"ok": False, "error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = 32768 if parsed.path in {"/api/nucleus/audit","/api/governance/changes"} else 4096
            if length > limit:
                raise ValueError("Payload too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
            policy=load_policy()
            if parsed.path == "/api/auth/login":
                token,csrf,user=IDENTITY.login(payload.get("username",""),payload.get("password",""),policy);LEDGER.append("USER_LOGIN",user["username"],"session",{"provider":user["provider"],"role":user["role"]})
                return self._json(200,{"ok":True,"user":user,"csrfToken":csrf},{"Set-Cookie":f"airport_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800"})
            if parsed.path == "/api/auth/logout":
                user,_=IDENTITY.from_headers(self.headers,policy);IDENTITY.logout(self.headers)
                if user:LEDGER.append("USER_LOGOUT",user["username"],"session")
                return self._json(200,{"ok":True},{"Set-Cookie":"airport_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"})
            if parsed.path == "/api/nucleus/audit":
                report=ACL_AUDIT.publish(payload);report["deliveries"]=NOTIFICATIONS.notify_high_risk(report.get("alerts",[]));return self._json(200,report)
            if parsed.path == "/api/nucleus/audit/baseline":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);result=ACL_AUDIT.set_baseline(payload.get("snapshotId"),user["username"]);LEDGER.append("ACL_BASELINE_SET",user["username"],payload.get("snapshotId"));return self._json(200,{"ok":True,**result})
            if parsed.path.startswith("/api/nucleus/audit/alerts/") and parsed.path.endswith("/acknowledge"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);alert_id=parsed.path.split("/")[-2];alert=ACL_AUDIT.acknowledge_alert(alert_id,user["username"]);LEDGER.append("ACL_ALERT_ACKNOWLEDGED",user["username"],alert_id);return self._json(200,{"ok":True,"alert":alert})
            if parsed.path == "/api/governance/changes":
                user=IDENTITY.require(self.headers,policy,{"operations","ground","facilities"},csrf=True);payload.update({"role":user["role"],"department":user["role"],"requestedBy":user["username"]});return self._json(200,{"ok":True,"request":CHANGES.create(payload)})
            if parsed.path.startswith("/api/governance/changes/"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True)
                parts=parsed.path.strip("/").split("/");request_id=parts[-2];action=parts[-1]
                if action=="decision":return self._json(200,{"ok":True,"request":CHANGES.decide(request_id,payload.get("action"),user["username"],payload.get("comment",""),user["role"])})
                if action=="merge":return self._json(200,{"ok":True,"request":CHANGES.merge(request_id,user["username"],user["role"])})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/nucleus/staging/prepare":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);result=STAGING.prepare(user["username"],LEDGER.verify());LEDGER.append("NUCLEUS_STAGING_PREPARED",user["username"],result.get("target") or "unconfigured",{"source":result["source"],"productionModified":False});return self._json(200,result)
            if parsed.path == "/api/notifications/retry":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);results=NOTIFICATIONS.retry_due(force=bool(payload.get("force")));LEDGER.append("NOTIFICATION_RETRY",user["username"],"notification-queue",{"count":len(results)});return self._json(200,{"ok":True,"deliveries":results,"status":NOTIFICATIONS.status()})
            if parsed.path == "/api/siem/sync":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);records=list(reversed(LEDGER.list()["records"]));result=SIEM.sync(records);return self._json(200 if result.get('ok') else 502,result)
            if parsed.path == "/api/deployment/config-bundle":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);body,config=generate_config_bundle(payload);LEDGER.append("CONFIG_BUNDLE_GENERATED",user["username"],config["nucleusHost"],{"provider":config["provider"],"projectPath":config["projectPath"],"siem":config["siem"]});return self._download(body,"application/zip","airport-deployment-config.zip")
            if parsed.path == "/api/deployment/connectivity-check":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);result=run_connectivity_checks(payload);LEDGER.append("CONNECTIVITY_PREFLIGHT_RUN",user["username"],"deployment-targets",{"overall":result["overall"],"score":result["score"],"checks":{item["id"]:item["status"] for item in result["checks"]}});return self._json(200,result)
            if parsed.path == "/api/deployment/maintenance-windows":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);return self._json(200,{"ok":True,"window":MAINTENANCE_WINDOWS.create(user["username"],payload)})
            if parsed.path == "/api/deployment/maintenance-evidence/export":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);format_name=str(payload.get("format","json")).lower();scope=payload.get("windowId")
                LEDGER.append("MAINTENANCE_EVIDENCE_EXPORTED",user["username"],scope or "all-maintenance",{"format":format_name})
                evidence=build_evidence(LEDGER,AGENT_FLEET.snapshot(),MAINTENANCE_WINDOWS.list()["windows"],scope);body,content_type,extension=export_evidence(evidence,format_name)
                return self._download(body,content_type,f"agent-maintenance-evidence-{evidence['scope']}.{extension}")
            if parsed.path.startswith("/api/deployment/maintenance-windows/"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);parts=parsed.path.strip("/").split("/");window_id=parts[-2];action=parts[-1]
                if action=="plan":
                    result=MAINTENANCE_WINDOWS.plan(window_id,AGENT_FLEET.snapshot(),user["username"]);return self._json(200,{"ok":True,"window":result})
                if action=="advance":
                    result=advance_maintenance_window(window_id,user["username"]);return self._json(200,{"ok":True,**result})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/deployment/agent/jobs":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);job=CONNECTION_JOBS.create(user["username"],payload);return self._json(200,{"ok":True,"job":CONNECTION_JOBS._public(job),"demoAvailable":IDENTITY.mode=="local-demo"})
            if parsed.path == "/api/deployment/workload-identities":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);identity=WORKLOAD_IDENTITIES.provision(user["username"],payload);return self._json(200,{"ok":True,"identity":identity})
            if parsed.path == "/api/deployment/workload-identities/demo":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True)
                if IDENTITY.mode!="local-demo":raise PermissionError("Demo workload identities are disabled outside local-demo mode")
                result=WORKLOAD_IDENTITIES.seed_demo(user["username"])
                for agent_id in {item["agentId"] for item in result["identities"]}:
                    identity=WORKLOAD_IDENTITIES.for_agent(agent_id);AGENT_FLEET.bind_identity(agent_id,fleet_identity(identity,True))
                return self._json(200,{"ok":True,**result})
            if parsed.path.startswith("/api/deployment/workload-identities/"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);parts=parsed.path.strip("/").split("/");identity_id=parts[-2];action=parts[-1]
                if action=="rotate":
                    identity=WORKLOAD_IDENTITIES.rotate(identity_id,user["username"],payload.get("binding"),int(payload.get("graceSeconds",900))) if payload.get("binding") else WORKLOAD_IDENTITIES.rotate_demo(identity_id,user["username"])
                    AGENT_FLEET.bind_identity(identity["agentId"],fleet_identity(identity,bool(identity.get("demo"))));return self._json(200,{"ok":True,"identity":identity})
                if action=="revoke":
                    identity=WORKLOAD_IDENTITIES.revoke(identity_id,user["username"],payload.get("reason","Manager revoked workload identity"));AGENT_FLEET.bind_identity(identity["agentId"],fleet_identity(identity,bool(identity.get("demo"))));return self._json(200,{"ok":True,"identity":identity})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/deployment/agent/fleet/heartbeat":
                auth=authenticate_agent(self.headers,payload.get("agentId",""))
                demo_requested=self.headers.get("X-Connection-Agent-Demo","").lower()=="true"
                if demo_requested and IDENTITY.mode!="local-demo":raise PermissionError("Demo agent heartbeat is disabled outside local-demo mode")
                mode="DEMO_SIMULATION" if demo_requested else "CONTROLLED_HOST"
                return self._json(200,{"ok":True,"agent":AGENT_FLEET.heartbeat(payload,mode,identity=auth)})
            if parsed.path == "/api/deployment/agent/fleet/demo":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True)
                if IDENTITY.mode!="local-demo":raise PermissionError("Demo fleet is disabled outside local-demo mode")
                identities=WORKLOAD_IDENTITIES.seed_demo(user["username"]);fleet_result=AGENT_FLEET.seed_demo(user["username"])
                for agent_id in {item["agentId"] for item in identities["identities"]}:
                    identity=WORKLOAD_IDENTITIES.for_agent(agent_id);AGENT_FLEET.bind_identity(agent_id,fleet_identity(identity,True))
                fleet=AGENT_FLEET.snapshot();NOTIFICATIONS.notify_high_risk(fleet_result.get("newAlerts",[]))
                job=CONNECTION_JOBS.running_for_agent("demo-rtx-offline")
                if not job:
                    job=CONNECTION_JOBS.create(user["username"],payload,demo_only=True);job=CONNECTION_JOBS.claim("demo-rtx-offline",job["id"])
                return self._json(200,{"ok":True,"fleet":AGENT_FLEET.snapshot(),"job":CONNECTION_JOBS._public(job)})
            if parsed.path.startswith("/api/deployment/agent/fleet/alerts/") and parsed.path.endswith("/acknowledge"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);alert_id=parsed.path.split("/")[-2];return self._json(200,{"ok":True,"alert":AGENT_FLEET.acknowledge(alert_id,user["username"])})
            if parsed.path.startswith("/api/deployment/agent/fleet/"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);parts=parsed.path.strip("/").split("/");agent_id=parts[-2];action=parts[-1]
                if action=="attestation":
                    attestation=payload.get("attestation") or payload
                    agent=AGENT_FLEET.set_attestation(agent_id,attestation,user["username"])
                    return self._json(200,{"ok":True,"agent":agent,"assessment":agent["attestationAssessment"]})
                if action=="cordon":
                    agent=AGENT_FLEET.cordon(agent_id,user["username"],payload.get("reason","Scheduled maintenance"));return self._json(200,{"ok":True,"agent":agent,"fleet":AGENT_FLEET.snapshot()})
                if action=="drain":
                    policy_name=str(payload.get("policy","WAIT")).upper();agent,transfers,blocked=execute_agent_drain(agent_id,user["username"],policy_name,payload.get("reason","Scheduled host maintenance"));return self._json(200,{"ok":True,"agent":agent,"transfers":transfers,"blocked":blocked,"fleet":AGENT_FLEET.snapshot()})
                if action=="uncordon":
                    agent=AGENT_FLEET.uncordon(agent_id,user["username"]);return self._json(200,{"ok":True,"agent":agent,"fleet":AGENT_FLEET.snapshot()})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/deployment/agent/jobs/claim":
                auth=authenticate_agent(self.headers,payload.get("agentId",""));agent=AGENT_FLEET.health(auth["agentId"])
                if agent and agent.get("schedulingState")!="ACTIVE":return self._json(200,{"ok":True,"job":None,"schedulingState":agent["schedulingState"]})
                AGENT_FLEET.can_accept_work(auth["agentId"]);return self._json(200,{"ok":True,"job":CONNECTION_JOBS.claim(auth["agentId"])})
            if parsed.path.startswith("/api/deployment/agent/jobs/"):
                parts=parsed.path.strip("/").split("/");job_id=parts[-2];action=parts[-1]
                if action=="reassign":
                    user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);job=CONNECTION_JOBS.get(job_id);source=job.get("agentId")
                    if job.get("status")!="RUNNING":raise ValueError("Only a running job can be reassigned")
                    source_health=AGENT_FLEET.health(source)
                    lease_expired=bool(job.get("leaseExpiresAt") and datetime.fromisoformat(job["leaseExpiresAt"]) < datetime.now(timezone.utc))
                    if not (source_health and source_health["health"]=="OFFLINE") and not lease_expired:raise PermissionError("Reassignment requires an offline Agent or expired lease")
                    mode="DEMO_SIMULATION" if job.get("demoOnly") else "CONTROLLED_HOST";target=AGENT_FLEET.recommend(source,mode);updated=CONNECTION_JOBS.reassign(job_id,user["username"],target["agentId"]);AGENT_FLEET.move_assignment(source,target["agentId"]);return self._json(200,{"ok":True,"job":updated,"targetAgent":target})
                if action=="demo":
                    user=IDENTITY.require(self.headers,policy,{"management"},csrf=True)
                    if IDENTITY.mode!="local-demo":raise PermissionError("Demo agent is disabled outside local-demo mode")
                    job=CONNECTION_JOBS.claim("local-demo-rtx-agent",job_id)
                    if not job:raise ValueError("Job is not available for demo execution")
                    AGENT_FLEET.heartbeat({"agentId":"local-demo-rtx-agent","version":"1.0.0","kitVersion":"DEMO","site":"LOCAL-DEMO","capabilities":["connection-probe","omniverse-kit"],"maxConcurrent":1,"runningJobs":1,"telemetry":{}},"DEMO_SIMULATION")
                    receipt=build_demo_receipt(job,"local-demo-rtx-agent",DEMO_RECEIPT_SECRET);completed=CONNECTION_JOBS.complete(job_id,receipt,DEMO_RECEIPT_SECRET,allow_simulated=True);AGENT_FLEET.heartbeat({"agentId":"local-demo-rtx-agent","version":"1.0.0","kitVersion":"DEMO","site":"LOCAL-DEMO","capabilities":["connection-probe","omniverse-kit"],"maxConcurrent":1,"runningJobs":0,"telemetry":{}},"DEMO_SIMULATION");return self._json(200,{"ok":True,"job":completed})
                if action=="complete":
                    receipt=payload.get("receipt") or {};auth=authenticate_agent(self.headers,receipt.get("agentId",""))
                    demo=IDENTITY.mode=="local-demo" and self.headers.get("X-Connection-Agent-Demo","").lower()=="true"
                    secret=(os.getenv("AIRPORT_AGENT_RECEIPT_SECRET") or DEMO_RECEIPT_SECRET) if demo else os.getenv("AIRPORT_AGENT_RECEIPT_SECRET","")
                    completed=CONNECTION_JOBS.complete(job_id,receipt,secret,allow_simulated=demo,workload_identity=auth);return self._json(200,{"ok":True,"job":completed})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/deployment/environments/promote":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);source,target=payload.get("source"),payload.get("target")
                if str(target).upper()=="PRODUCTION":
                    source_profile=next((item for item in ENVIRONMENT_PROFILES.list()["profiles"] if item["environment"]==str(source).upper()),None);observed=(source_profile or {}).get("observed") or {};observed_agent=observed.get("agentId");identity_evidence=observed.get("workloadIdentity") or {};agent_health=AGENT_FLEET.health(observed_agent)
                    if not agent_health or agent_health.get("mode")!="CONTROLLED_HOST" or agent_health.get("health")!="ONLINE" or agent_health.get("schedulingState")!="ACTIVE":raise PermissionError("Production requires the observed controlled Agent to be online, healthy and schedulable")
                    if not agent_health.get("attestationEligible"):raise PermissionError("Production requires verified image signature, SBOM, Kit version and trusted host attestation")
                    if not identity_evidence.get("identityId") or not WORKLOAD_IDENTITIES.is_active(identity_evidence["identityId"],observed_agent):raise PermissionError("Production requires an active, non-revoked Agent Workload Identity")
                readiness=deployment_readiness(ROOT,policy,IDENTITY,NOTIFICATIONS,STAGING,SIEM,WORKLOAD_IDENTITIES);profile=ENVIRONMENT_PROFILES.promote(user["username"],source,target,allow_demo=IDENTITY.mode=="local-demo",production_ready=readiness["ready"],ledger_ok=LEDGER.verify()["ok"]);return self._json(200,{"ok":True,"profile":profile})
            if parsed.path.startswith("/api/deployment/environments/"):
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);parts=parsed.path.strip("/").split("/");environment=parts[-2];action=parts[-1]
                if action=="desired":
                    if environment.upper()!="DEVELOPMENT":raise PermissionError("Staging and Production cannot be edited directly")
                    return self._json(200,{"ok":True,"profile":ENVIRONMENT_PROFILES.save_development(user["username"],payload)})
                if action=="observe":
                    job=CONNECTION_JOBS.get(payload["jobId"]) if payload.get("jobId") else CONNECTION_JOBS.latest_completed();return self._json(200,{"ok":True,"profile":ENVIRONMENT_PROFILES.observe(environment,user["username"],job)})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/governance/promotions":
                user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);target=payload.get("target","STAGING");source=ROOT/("usd/staging/airport_staging.usda" if target=="PRODUCTION" else "usd/reviews/approved_changes.usda");record=PROMOTIONS.request(user["username"],source,target,payload.get("kind","PROMOTE"),payload.get("rollbackTo"));return self._json(200,{"ok":True,"promotion":record})
            if parsed.path.startswith("/api/governance/promotions/"):
                parts=parsed.path.strip('/').split('/');promotion_id=parts[-2];action=parts[-1]
                if action=="approve":
                    user=IDENTITY.require(self.headers,policy,{"management"},csrf=True);return self._json(200,{"ok":True,"promotion":PROMOTIONS.approve(promotion_id,user["username"])})
                if action=="published":
                    receipt=payload.get("receipt",{});auth=authenticate_agent(self.headers,payload.get("agentId","nucleus-deploy-agent"));AGENT_FLEET.can_accept_work(auth["agentId"]);published=PROMOTIONS.mark_published(promotion_id,auth["agentId"],receipt);canary=evaluate_canary(receipt)
                    rollback=None
                    if published["target"]=="PRODUCTION" and not canary["ok"]:
                        rollback=PROMOTIONS.request("nucleus-canary-agent",ROOT/"usd/staging/airport_staging.usda","PRODUCTION","ROLLBACK",published.get("sourceSha256"));LEDGER.append("CANARY_FAILED","nucleus-canary-agent",promotion_id,{"rollbackRequestId":rollback["id"],"checks":canary["checks"]})
                    updated=PROMOTIONS.attach_canary(promotion_id,canary,rollback["id"] if rollback else None);return self._json(200,{"ok":True,"promotion":updated,"canary":canary,"rollback":rollback})
                return self._json(404,{"ok":False,"error":"Not found"})
            if parsed.path == "/api/omniverse/feedback":
                return self._json(200, FEEDBACK.publish(payload))
            user=IDENTITY.require(self.headers,policy,{"operations","management"},csrf=True);authorize_sync(policy,user["role"])
            output_dir = os.getenv("OMNIVERSE_LIVE_DIR") or None
            result = write_live_session(payload.get("airportId", "TPE"), payload.get("time", 0), payload.get("loadPercent", 150), output_dir)
            result.update(share_config())
            self._json(200, result)
        except PermissionError as exc:
            self._json(403, {"ok": False, "error": str(exc)})
        except FileNotFoundError as exc:
            self._json(404, {"ok": False, "error": str(exc)})
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._json(400, {"ok": False, "error": str(exc)})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.getenv("AIRPORT_BRIDGE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    os.chdir(ROOT)
    write_live_session()
    def sync_siem_loop():
        while True:
            time.sleep(30)
            if SIEM.configured(): SIEM.sync(list(reversed(LEDGER.list()["records"])))
    def fleet_health_loop():
        while True:
            time.sleep(10)
            result=AGENT_FLEET.sweep()
            if result.get("newAlerts"):NOTIFICATIONS.notify_high_risk(result["newAlerts"])
    threading.Thread(target=sync_siem_loop,daemon=True,name="siem-forwarder").start()
    threading.Thread(target=fleet_health_loop,daemon=True,name="agent-fleet-health").start()
    display_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
    print(f"Airport Digital Twin + OpenUSD bridge: http://{display_host}:{args.port}/web/", flush=True)
    ThreadingHTTPServer((args.host, args.port), BridgeHandler).serve_forever()


if __name__ == "__main__":
    main()
