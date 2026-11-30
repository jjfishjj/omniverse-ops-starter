import json
import hashlib
import os
import sys
import tempfile
import unittest
import io
import zipfile
from datetime import datetime,timedelta,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from audit_ledger import AuditLedger
from identity import IdentityService
from notifications import NotificationService
from permissions import load_policy
from staging import StagingPublisher
from promotions import PromotionStore
from canary import evaluate_canary
from siem import SiemExporter
from readiness import deployment_readiness,GUIDES
from config_generator import generate_config_bundle,validate_config
from connectivity import run_connectivity_checks
from connection_jobs import ConnectionJobStore,sign_receipt
from connection_agent import build_demo_receipt,load_secret_envelope
from agent_fleet import AgentFleetStore,validate_heartbeat
from environment_profiles import EnvironmentProfileStore,diff_configs
from workload_identity import WorkloadIdentityStore
from agent_attestation import assess_attestation, demo_attestation
from attestation_verifier import verify_manifest
from maintenance_windows import MaintenanceWindowStore
from maintenance_evidence import build_evidence, export_evidence


class EnterpriseGovernanceTests(unittest.TestCase):
    def test_agent_attestation_verifies_public_evidence(self):
        evidence=demo_attestation("demo-rtx-test")
        assessment=assess_attestation(evidence)
        self.assertTrue(assessment["eligible"]);self.assertEqual(assessment["status"],"VERIFIED")
        review=assess_attestation({**evidence,"hostTrustStatus":"UNKNOWN"})
        self.assertFalse(review["eligible"]);self.assertIn("HOST_NOT_TRUSTED",review["reasons"])

    def test_strict_agent_attestation_verifier_checks_image_sbom_host_and_kit(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);sbom=root/"agent.sbom.json";sbom.write_text('{"spdxVersion":"SPDX-2.3"}')
            host=root/"host-trust.json";host.write_text(json.dumps({"secureBoot":"ENABLED","tpm":"PRESENT","quoteStatus":"VERIFIED"}))
            image_digest="sha256:"+hashlib.sha256(b"approved-image").hexdigest();sbom_digest="sha256:"+hashlib.sha256(sbom.read_bytes()).hexdigest()
            manifest={"agentId":"rtx-agent-01","imageRef":"registry.example/airport/agent@"+image_digest,"imageDigest":image_digest,"signatureIssuer":"cosign","sbomPath":str(sbom),"sbomDigest":sbom_digest,"hostTrustReport":str(host),"kitVersion":"Kit-106.5","minimumKitVersion":"Kit-106.5"}
            class Result:
                def __init__(self, output): self.returncode=0;self.stdout=output;self.stderr=""
            def runner(argv, **_kwargs):
                if argv[0]=="cosign": return Result('[{"critical":{}}]')
                if argv[0]=="mokutil": return Result("SecureBoot enabled")
                return Result("TPM2_PT_FIXED")
            verified=verify_manifest(manifest,"STRICT",root,tools={"cosign":"cosign","mokutil":"mokutil","tpm2_getcap":"tpm2_getcap"},runner=runner)
            self.assertEqual(verified["verification"]["status"],"VERIFIED");self.assertEqual(verified["hostTrustStatus"],"TRUSTED")
            review=verify_manifest(manifest,"STRICT",root,tools={},runner=runner)
            self.assertEqual(review["verification"]["status"],"REVIEW")
            mismatch=verify_manifest({**manifest,"sbomDigest":"sha256:"+"0"*64},"REPORT",root,tools={"cosign":"cosign","mokutil":"mokutil","tpm2_getcap":"tpm2_getcap"},runner=runner)
            self.assertEqual(mismatch["verification"]["status"],"INVALID")

    def test_production_attestation_gate_requires_strict_verifier_result(self):
        old=os.environ.get("AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER")
        try:
            os.environ["AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER"]="1"
            demo=assess_attestation(demo_attestation("demo-verifier-gate"))
            self.assertFalse(demo["eligible"]);self.assertIn("VERIFIER_NOT_STRICT",demo["reasons"])
        finally:
            if old is None:os.environ.pop("AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER",None)
            else:os.environ["AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER"]=old

    def test_maintenance_window_batches_respect_capacity_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            now=datetime.now(timezone.utc);store=MaintenanceWindowStore(Path(directory)/"windows.json")
            item=store.create("manager",{"name":"Kit wave","startAt":(now-timedelta(minutes=1)).isoformat(),"endAt":(now+timedelta(hours=1)).isoformat(),"agentIds":["agent-a","agent-b"],"policy":"WAIT","maxUnavailable":1,"reason":"driver update"},now)
            fleet={"agents":[{"agentId":"agent-a","health":"ONLINE","attestationEligible":True},{"agentId":"agent-b","health":"ONLINE","attestationEligible":True}]}
            planned=store.plan(item["id"],fleet,"manager",now);self.assertEqual(len(planned["batches"]),2)
            active=store.mark_batch(item["id"],1,"ACTIVE","manager",now=now);self.assertEqual(active["state"],"ACTIVE")
            complete=store.mark_batch(item["id"],1,"COMPLETED","manager",["agent-a"],now);self.assertEqual(complete["currentBatch"],2)

    def test_maintenance_evidence_exports_hash_verifiable_pack(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger=AuditLedger(Path(directory)/"ledger.json");ledger.append("AGENT_FLEET_CORDONED","manager","agent-a");ledger.append("AGENT_FLEET_JOB_TRANSFERRED","agent-fleet","agent-a",{"jobId":"j1","targetAgentId":"agent-b"});ledger.append("AGENT_FLEET_DRAIN_COMPLETED","agent-fleet","agent-a");ledger.append("AGENT_FLEET_UNCORDONED","manager","agent-a")
            evidence=build_evidence(ledger,{"agents":[]},[]);self.assertTrue(evidence["ledgerIntegrity"]["ok"]);self.assertEqual(evidence["summary"]["transfers"],1);self.assertTrue(evidence["packageSha256"])
            for format_name,content_type,extension in (("json","application/json","json"),("csv","text/csv; charset=utf-8","csv"),("pdf","application/pdf","pdf")):
                body,kind,ext=export_evidence(evidence,format_name);self.assertEqual(kind,content_type);self.assertEqual(ext,extension);self.assertGreater(len(body),40)

    def test_login_maps_group_to_server_role_and_enforces_csrf(self):
        service=IdentityService(ROOT/"config"/"identity.json");policy=load_policy()
        token,csrf,user=service.login("manager","airport-demo",policy)
        self.assertEqual(user["role"],"management")
        headers={"Cookie":f"airport_session={token}","X-CSRF-Token":csrf}
        self.assertEqual(service.require(headers,policy,{"management"},csrf=True)["username"],"manager")
        with self.assertRaises(PermissionError):service.require({"Cookie":f"airport_session={token}","X-CSRF-Token":"wrong"},policy,{"management"},csrf=True)
        with self.assertRaises(PermissionError):service.login("manager","wrong",policy)

    def test_hash_chained_ledger_detects_tampering(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"ledger.json";ledger=AuditLedger(path)
            ledger.append("SUBMITTED","ops.user","abc",{"value":True});ledger.append("APPROVED","manager","abc")
            self.assertTrue(ledger.verify()["ok"])
            records=json.loads(path.read_text());records[0]["actor"]="attacker";path.write_text(json.dumps(records))
            self.assertFalse(ledger.verify()["ok"])

    def test_notifications_are_safe_when_webhooks_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            old={key:os.environ.pop(key,None) for key in ("AIRPORT_SLACK_WEBHOOK_URL","AIRPORT_TEAMS_WEBHOOK_URL")}
            try:
                service=NotificationService(Path(directory)/"deliveries.json")
                results=service.notify_high_risk([{"id":"a1","title":"Unexpected Admin","issue":{"subject":"guest"}}])
                self.assertEqual([item["status"] for item in results],["DISABLED","DISABLED"])
            finally:
                for key,value in old.items():
                    if value is not None:os.environ[key]=value

    def test_staging_is_dry_run_and_never_modifies_production(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);review=root/"approved_changes.usda";review.write_text("#usda 1.0\n")
            config=root/"staging.json";config.write_text(json.dumps({"enabled":False,"nucleusBaseUrl":"omniverse://example/Project","reviewLayer":"review.usda","stagingLayer":"staging.usda","productionLayer":"production.usda","publishMode":"DRY_RUN"}))
            publisher=StagingPublisher(config,root/"status.json",review);result=publisher.prepare("manager",{"ok":True,"count":2,"headHash":"abc"})
            self.assertEqual(result["state"],"DRY_RUN_READY");self.assertFalse(result["productionModified"])

    def test_oidc_proxy_requires_shared_gateway_secret(self):
        old_mode=os.environ.get("AIRPORT_IDENTITY_MODE");old_secret=os.environ.get("AIRPORT_OIDC_PROXY_SECRET")
        try:
            os.environ["AIRPORT_IDENTITY_MODE"]="oidc-proxy";os.environ["AIRPORT_OIDC_PROXY_SECRET"]="proxy-secret"
            service=IdentityService(ROOT/"config"/"identity.json");policy=load_policy()
            self.assertIsNone(service.from_headers({"X-Forwarded-User":"manager","X-Forwarded-Groups":"airport-management"},policy)[0])
            user,_=service.from_headers({"X-Airport-Proxy-Secret":"proxy-secret","X-Forwarded-User":"entra-user","X-Forwarded-Groups":"airport-management"},policy)
            self.assertEqual(user["role"],"management")
            base={"X-Airport-Proxy-Secret":"proxy-secret","X-Forwarded-User":"entra-user","X-Forwarded-Groups":"airport-management"}
            with self.assertRaises(PermissionError):service.require(base,policy,{"management"},csrf=True)
            self.assertEqual(service.require({**base,"X-Airport-CSRF-Verified":"true"},policy,{"management"},csrf=True)["username"],"entra-user")
        finally:
            if old_mode is None:os.environ.pop("AIRPORT_IDENTITY_MODE",None)
            else:os.environ["AIRPORT_IDENTITY_MODE"]=old_mode
            if old_secret is None:os.environ.pop("AIRPORT_OIDC_PROXY_SECRET",None)
            else:os.environ["AIRPORT_OIDC_PROXY_SECRET"]=old_secret

    def test_four_eyes_promotion_and_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/"review.usda";source.write_text("#usda 1.0\n")
            store=PromotionStore(root/"promotions.json",root/"manifests")
            item=store.request("manager",source,"PRODUCTION")
            with self.assertRaises(PermissionError):store.approve(item["id"],"manager")
            first=store.approve(item["id"],"manager.security");self.assertEqual(first["status"],"APPROVED")
            second=store.approve(item["id"],"manager.release");self.assertEqual(second["status"],"READY_TO_PUBLISH")
            self.assertTrue(Path(second["manifest"]).exists())

    def test_canary_pass_and_failure(self):
        self.assertTrue(evaluate_canary({"stageOpened":True,"usdValidation":"PASS","assetErrors":0,"latencyMs":900})["ok"])
        failed=evaluate_canary({"stageOpened":True,"usdValidation":"PASS","assetErrors":2,"latencyMs":900})
        self.assertFalse(failed["ok"]);self.assertFalse(next(item for item in failed["checks"] if item["id"]=="asset-errors")["ok"])

    def test_siem_disabled_keeps_events_pending(self):
        with tempfile.TemporaryDirectory() as directory:
            keys=("AIRPORT_SENTINEL_WORKSPACE_ID","AIRPORT_SPLUNK_HEC_URL")
            old={key:os.environ.pop(key,None) for key in keys}
            try:
                exporter=SiemExporter(Path(directory)/"state.json");result=exporter.sync([{"sequence":1,"event":"LOGIN"}])
                self.assertEqual(result["mode"],"DISABLED");self.assertEqual(result["pending"],1)
            finally:
                for key,value in old.items():
                    if value is not None:os.environ[key]=value

    def test_readiness_guides_cover_every_check_without_real_secrets(self):
        self.assertEqual(set(GUIDES),{'tenant','nucleus','webhook','signing','groups','siem','agent'})
        for guide in GUIDES.values():
            self.assertTrue(guide['platform']);self.assertGreaterEqual(len(guide['steps']),3);self.assertTrue('<' in guide['env'] or guide['env'].startswith('# Required'))
            self.assertNotIn('airport-demo',guide['env'])

    def test_config_generator_builds_safe_entra_bundle(self):
        payload={"provider":"entra","tenantId":"00000000-0000-0000-0000-000000000000","oktaDomain":"","clientId":"11111111-1111-1111-1111-111111111111","nucleusHost":"nucleus.company.example","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.company.example/omniverse/kit-approved:stable","siem":"sentinel","siemIdentifier":"22222222-2222-2222-2222-222222222222"}
        body,config=generate_config_bundle(payload)
        self.assertEqual(config["provider"],"entra")
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            self.assertEqual(set(archive.namelist()),{".env.example","oidc-gateway.example.yaml","compose.override.example.yaml","README.txt"})
            env=archive.read(".env.example").decode()
            self.assertIn("OMNIVERSE_NUCLEUS_URL=omniverse://nucleus.company.example/Projects/AirportDigitalTwin",env)
            self.assertIn("AIRPORT_OIDC_CLIENT_SECRET=<secret-manager-reference>",env)
            self.assertIn("AIRPORT_CONNECTION_AGENT_DEMO=0",env)
            self.assertIn("AIRPORT_REQUIRE_AGENT_ATTESTATION=1",env)
            self.assertIn("AIRPORT_REQUIRE_AGENT_ATTESTATION_VERIFIER=1",env)
            self.assertIn("AIRPORT_ATTESTATION_VERIFY_MODE=strict",env)
            self.assertIn("AIRPORT_AGENT_RECEIPT_SECRET=<secret-manager-reference>",env)
            self.assertIn("AIRPORT_WORKLOAD_PROXY_SECRET=<secret-manager-reference>",env)
            self.assertIn("AIRPORT_ALLOW_LEGACY_DEPLOY_TOKEN=0",env)
            self.assertNotIn("AIRPORT_DEPLOY_AGENT_TOKEN",env)
            self.assertNotIn("airport-demo",env)

    def test_config_generator_supports_okta_and_splunk(self):
        payload={"provider":"okta","tenantId":"","oktaDomain":"company.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.company.example","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.company.example/kit:stable","siem":"splunk","siemIdentifier":"splunk.company.example"}
        body,_=generate_config_bundle(payload)
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            env=archive.read(".env.example").decode()
            self.assertIn("AIRPORT_OKTA_DOMAIN=company.okta.com",env)
            self.assertIn("AIRPORT_SPLUNK_HEC_TOKEN=<secret-manager-reference>",env)

    def test_config_generator_rejects_credentials_and_unknown_fields(self):
        base={"provider":"entra","tenantId":"00000000-0000-0000-0000-000000000000","oktaDomain":"","clientId":"airport-client-01","nucleusHost":"nucleus.company.example","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.company.example/kit:stable","siem":"none","siemIdentifier":""}
        with self.assertRaisesRegex(ValueError,"hostname"):
            validate_config({**base,"nucleusHost":"user:pass@nucleus.company.example"})
        with self.assertRaisesRegex(ValueError,"Unsupported fields"):
            validate_config({**base,"clientSecret":"do-not-accept"})
        with self.assertRaisesRegex(ValueError,"sensitive"):
            validate_config({**base,"clientId":"password=abc"})

    def test_connectivity_preflight_does_not_contact_placeholder_targets(self):
        payload={"provider":"entra","tenantId":"00000000-0000-0000-0000-000000000000","oktaDomain":"","clientId":"11111111-1111-1111-1111-111111111111","nucleusHost":"nucleus.company.example","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.company.example/kit:stable","siem":"sentinel","siemIdentifier":"22222222-2222-2222-2222-222222222222"}
        def unexpected(*_args):
            raise AssertionError("placeholder target must not be contacted")
        result=run_connectivity_checks(payload,http_probe=unexpected,tcp_probe=unexpected,allowed_hosts=set())
        self.assertEqual(result["overall"],"ACTION")
        self.assertEqual({item["status"] for item in result["checks"]},{"ACTION"})

    def test_connectivity_preflight_passes_approved_okta_targets(self):
        payload={"provider":"okta","tenantId":"","oktaDomain":"airport.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"splunk","siemIdentifier":"splunk.airport.test"}
        http_calls=[];tcp_calls=[]
        def http_probe(url,issuer):
            http_calls.append((url,issuer));return 41
        def tcp_probe(host,port):
            tcp_calls.append((host,port));return 12
        result=run_connectivity_checks(payload,http_probe=http_probe,tcp_probe=tcp_probe,allowed_hosts={"nucleus.airport.test","registry.airport.test","splunk.airport.test"})
        self.assertTrue(result["ok"]);self.assertEqual(result["score"],100)
        self.assertEqual(len(http_calls),1)
        self.assertEqual(tcp_calls,[("nucleus.airport.test",3009),("registry.airport.test",443),("splunk.airport.test",8088)])

    def test_connectivity_preflight_reports_probe_failure_without_secrets(self):
        payload={"provider":"okta","tenantId":"","oktaDomain":"airport.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"none","siemIdentifier":""}
        def fail_tcp(_host,_port):
            raise TimeoutError("internal detail must not escape")
        result=run_connectivity_checks(payload,http_probe=lambda *_:4,tcp_probe=fail_tcp,allowed_hosts={"nucleus.airport.test","registry.airport.test"})
        self.assertEqual(result["overall"],"FAIL")
        failures=[item for item in result["checks"] if item["status"]=="FAIL"]
        self.assertEqual(len(failures),2)
        self.assertNotIn("internal detail",json.dumps(result))

    def test_controlled_agent_job_accepts_signed_short_lived_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            store=ConnectionJobStore(Path(directory)/"jobs.json")
            payload={"provider":"okta","tenantId":"","oktaDomain":"airport.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"none","siemIdentifier":""}
            created=store.create("manager",payload);job=store.claim("rtx-agent-01")
            self.assertEqual(job["id"],created["id"])
            now=datetime.now(timezone.utc).isoformat();secret="receipt-signing-secret-123456789"
            receipt={"version":1,"jobId":job["id"],"agentId":"rtx-agent-01","configSha256":job["configSha256"],"startedAt":now,"completedAt":now,"overall":"PASS","mode":"CONTROLLED_HOST","credentialTtlSeconds":300,"checks":[{"id":check_id,"status":"SKIPPED" if check_id=="siem" else "PASS","latencyMs":12,"detail":"Sanitized probe result."} for check_id in ("oidc","nucleus","registry","siem")],"nonce":"abc123"}
            receipt["signature"]=sign_receipt(receipt,secret)
            completed=store.complete(job["id"],receipt,secret)
            self.assertEqual(completed["status"],"PASSED");self.assertNotIn("config",completed)

    def test_controlled_agent_rejects_tampered_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            store=ConnectionJobStore(Path(directory)/"jobs.json")
            payload={"provider":"entra","tenantId":"12345678-1234-1234-1234-123456789012","oktaDomain":"","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"sentinel","siemIdentifier":"87654321-4321-4321-4321-210987654321"}
            job=store.create("manager",payload);job=store.claim("rtx-agent-01")
            receipt=build_demo_receipt(job,"rtx-agent-01","demo-signing-secret-123456789")
            receipt["checks"][0]["detail"]="tampered"
            with self.assertRaises(PermissionError):store.complete(job["id"],receipt,"demo-signing-secret-123456789",allow_simulated=True)

    def test_agent_fleet_heartbeat_offline_alert_and_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            fleet=AgentFleetStore(Path(directory)/"fleet.json",offline_after_seconds=45)
            start=datetime(2026,8,31,1,0,tzinfo=timezone.utc)
            heartbeat={"agentId":"rtx-agent-01","version":"1.2.0","kitVersion":"Kit-106.5","site":"TPE-STAGING-A","capabilities":["connection-probe","omniverse-kit"],"maxConcurrent":2,"runningJobs":0,"telemetry":{"gpuName":"RTX 6000 Ada","gpuUtilizationPercent":22,"gpuMemoryUsedMiB":8000,"gpuMemoryTotalMiB":48000}}
            online=fleet.heartbeat(heartbeat,now=start)
            self.assertEqual(online["health"],"ONLINE");self.assertEqual(online["availability"],"AVAILABLE")
            offline=fleet.sweep(start+timedelta(seconds=46))
            self.assertEqual(offline["summary"]["offline"],1);self.assertEqual(len(offline["newAlerts"]),1)
            self.assertEqual(len(fleet.sweep(start+timedelta(seconds=60))["newAlerts"]),0)
            recovered=fleet.heartbeat(heartbeat,now=start+timedelta(seconds=61))
            self.assertEqual(recovered["health"],"ONLINE");self.assertEqual(fleet.snapshot(start+timedelta(seconds=61))["summary"]["activeAlerts"],0)

    def test_agent_fleet_recommends_compatible_available_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            fleet=AgentFleetStore(Path(directory)/"fleet.json",minimum_version="1.1.0")
            now=datetime(2026,8,31,1,0,tzinfo=timezone.utc)
            base={"kitVersion":"Kit-106.5","site":"TPE","capabilities":["connection-probe","omniverse-kit"],"maxConcurrent":2,"telemetry":{}}
            identity={"authLevel":"WORKLOAD_IDENTITY","state":"ACTIVE","identityId":"wid-test","method":"MTLS"}
            fleet.heartbeat({**base,"agentId":"agent-healthy","version":"1.2.0","runningJobs":0},now=now,identity=identity)
            fleet.heartbeat({**base,"agentId":"agent-busy","version":"1.2.0","runningJobs":2},now=now,identity=identity)
            fleet.heartbeat({**base,"agentId":"agent-old","version":"1.0.0","runningJobs":0},now=now,identity=identity)
            self.assertEqual(fleet.recommend(now=now)["agentId"],"agent-healthy")
            with self.assertRaises(FileNotFoundError):fleet.recommend(exclude_agent="agent-healthy",now=now)

    def test_agent_cordon_wait_drain_and_uncordon_state_machine(self):
        with tempfile.TemporaryDirectory() as directory:
            fleet=AgentFleetStore(Path(directory)/"fleet.json")
            now=datetime(2026,8,31,1,0,tzinfo=timezone.utc)
            identity={"authLevel":"WORKLOAD_IDENTITY","state":"ACTIVE","identityId":"wid-maint","method":"MTLS"}
            base={"version":"1.2.0","kitVersion":"Kit-106.5","site":"TPE","capabilities":["connection-probe","omniverse-kit"],"maxConcurrent":2,"telemetry":{}}
            fleet.heartbeat({**base,"agentId":"agent-maint","runningJobs":1},now=now,identity=identity)
            fleet.heartbeat({**base,"agentId":"agent-spare","runningJobs":0},now=now,identity=identity)
            cordoned=fleet.cordon("agent-maint","manager","Planned Kit image update",now+timedelta(seconds=1))
            self.assertEqual(cordoned["schedulingState"],"CORDONED")
            self.assertEqual(fleet.recommend(now=now+timedelta(seconds=1))["agentId"],"agent-spare")
            with self.assertRaisesRegex(PermissionError,"CORDONED"):fleet.can_accept_work("agent-maint",now+timedelta(seconds=1))
            draining=fleet.begin_drain("agent-maint","manager","WAIT",now+timedelta(seconds=2))
            self.assertEqual(draining["schedulingState"],"DRAINING")
            with self.assertRaisesRegex(PermissionError,"jobs are running"):fleet.uncordon("agent-maint","manager",now+timedelta(seconds=3))
            maintained=fleet.heartbeat({**base,"agentId":"agent-maint","runningJobs":0},now=now+timedelta(seconds=4),identity=identity)
            self.assertEqual(maintained["schedulingState"],"MAINTENANCE")
            active=fleet.uncordon("agent-maint","manager",now+timedelta(seconds=5))
            self.assertEqual(active["schedulingState"],"ACTIVE");self.assertIsNone(active["maintenance"])

    def test_safe_transfer_moves_owned_job_and_finishes_drain(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);fleet=AgentFleetStore(root/"fleet.json");jobs=ConnectionJobStore(root/"jobs.json")
            now=datetime.now(timezone.utc);base={"version":"1.2.0","kitVersion":"Kit-106.5","site":"TPE","capabilities":["connection-probe"],"maxConcurrent":1,"telemetry":{}}
            fleet.heartbeat({**base,"agentId":"demo-source","runningJobs":1},mode="DEMO_SIMULATION",now=now)
            fleet.heartbeat({**base,"agentId":"demo-target","runningJobs":0},mode="DEMO_SIMULATION",now=now)
            payload={"provider":"okta","tenantId":"","oktaDomain":"airport.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"none","siemIdentifier":""}
            job=jobs.create("manager",payload,demo_only=True);jobs.claim("demo-source",job["id"])
            fleet.cordon("demo-source","manager","GPU maintenance",now+timedelta(seconds=1));fleet.begin_drain("demo-source","manager","SAFE_TRANSFER",now+timedelta(seconds=2))
            target=fleet.recommend("demo-source","DEMO_SIMULATION",now+timedelta(seconds=2));jobs.reassign(job["id"],"manager",target["agentId"],"SCHEDULED_MAINTENANCE");fleet.move_assignment("demo-source",target["agentId"],now+timedelta(seconds=3));source=fleet.record_transfer("demo-source",job["id"],target["agentId"],now+timedelta(seconds=3))
            self.assertEqual(source["schedulingState"],"MAINTENANCE");self.assertEqual(source["maintenance"]["transferredJobs"][0]["jobId"],job["id"])
            self.assertEqual(jobs.get(job["id"])["agentId"],"demo-target");self.assertTrue(jobs.get(job["id"])["dispatchPending"])

    def test_demo_fleet_refresh_resolves_only_recovered_agents(self):
        with tempfile.TemporaryDirectory() as directory:
            fleet=AgentFleetStore(Path(directory)/"fleet.json",offline_after_seconds=45)
            start=datetime(2026,8,31,1,0,tzinfo=timezone.utc)
            fleet.seed_demo("manager",start)
            self.assertEqual(fleet.sweep(start+timedelta(seconds=60))["summary"]["activeAlerts"],3)
            refreshed=fleet.seed_demo("manager",start+timedelta(seconds=61))
            self.assertEqual(refreshed["summary"]["online"],2);self.assertEqual(refreshed["summary"]["activeAlerts"],1)
            self.assertEqual(refreshed["alerts"][0]["agentId"],"demo-rtx-offline")

    def test_agent_job_reassignment_fences_old_agent_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            jobs=ConnectionJobStore(Path(directory)/"jobs.json")
            payload={"provider":"okta","tenantId":"","oktaDomain":"airport.okta.com","clientId":"airport-client-01","nucleusHost":"nucleus.airport.test","projectPath":"Projects/AirportDigitalTwin","kitImage":"registry.airport.test/kit:stable","siem":"none","siemIdentifier":""}
            created=jobs.create("manager",payload,demo_only=True);owned=jobs.claim("demo-rtx-offline",created["id"])
            stale=build_demo_receipt(owned,"demo-rtx-offline","demo-signing-secret-123456789")
            moved=jobs.reassign(created["id"],"manager","demo-rtx-healthy")
            self.assertEqual(moved["agentId"],"demo-rtx-healthy");self.assertTrue(moved["dispatchPending"])
            dispatched=jobs.claim("demo-rtx-healthy")
            self.assertEqual(dispatched["id"],created["id"]);self.assertFalse(dispatched["dispatchPending"])
            with self.assertRaises(PermissionError):jobs.complete(created["id"],stale,"demo-signing-secret-123456789",allow_simulated=True)

    def test_agent_heartbeat_rejects_secrets_and_unknown_capabilities(self):
        base={"agentId":"rtx-agent-01","version":"1.0.0","kitVersion":"Kit-106.5","site":"TPE","capabilities":["connection-probe"],"maxConcurrent":1,"runningJobs":0,"telemetry":{}}
        with self.assertRaisesRegex(ValueError,"sensitive"):
            validate_heartbeat({**base,"site":"token=must-not-enter-browser"})
        with self.assertRaisesRegex(ValueError,"unsupported capability"):
            validate_heartbeat({**base,"capabilities":["shell-access"]})

    def test_short_lived_secret_envelope_enforces_mount_and_ttl(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);secret=root/"oidc.json"
            secret.write_text(json.dumps({"value":"short-lived-value","expiresAt":(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()}))
            loaded=load_secret_envelope(secret,root)
            self.assertGreater(loaded.ttl_seconds,500);self.assertLessEqual(loaded.ttl_seconds,600)
            outside=root.parent/"outside-agent-secret.json";outside.write_text(secret.read_text())
            try:
                with self.assertRaises(PermissionError):load_secret_envelope(outside,root)
            finally:outside.unlink()
            secret.write_text(json.dumps({"value":"too-long","expiresAt":(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat()}))
            with self.assertRaisesRegex(ValueError,"one-hour"):load_secret_envelope(secret,root)

    def test_mtls_workload_identity_rejects_spoofing_rotates_and_revokes(self):
        with tempfile.TemporaryDirectory() as directory:
            store=WorkloadIdentityStore(Path(directory)/"workloads.json")
            now=datetime(2026,8,31,1,0,tzinfo=timezone.utc);proxy="gateway-trust-secret-123456789"
            first="a"*64;second="b"*64
            identity=store.provision("manager",{"agentId":"rtx-agent-01","workloadId":"spiffe://airport.example/agents/rtx-agent-01","environment":"PRODUCTION","method":"MTLS","binding":{"fingerprintSha256":first,"subject":"CN=rtx-agent-01","issuer":"CN=Airport Workload CA","expiresAt":(now+timedelta(days=30)).isoformat()}},now=now)
            headers={"X-Airport-Workload-Verified":"true","X-Airport-Workload-Proxy-Secret":proxy,"X-Agent-Workload-Id":identity["workloadId"],"X-Agent-Auth-Method":"MTLS","X-Client-Cert-SHA256":first}
            result=store.authenticate(headers,"rtx-agent-01",proxy_secret=proxy,now=now)
            self.assertEqual(result["authLevel"],"WORKLOAD_IDENTITY");self.assertTrue(result["productionEligible"])
            with self.assertRaises(PermissionError):store.authenticate({**headers,"X-Airport-Workload-Proxy-Secret":"spoofed"},"rtx-agent-01",proxy_secret=proxy,now=now)
            rotated=store.rotate(identity["id"],"manager",{"fingerprintSha256":second,"subject":"CN=rtx-agent-01","issuer":"CN=Airport Workload CA","expiresAt":(now+timedelta(days=60)).isoformat()},grace_seconds=60,now=now+timedelta(seconds=1))
            self.assertNotEqual(rotated["activeCredentialId"],identity["activeCredentialId"])
            self.assertEqual(store.authenticate(headers,"rtx-agent-01",proxy_secret=proxy,now=now+timedelta(seconds=30))["identityId"],identity["id"])
            with self.assertRaises(PermissionError):store.authenticate(headers,"rtx-agent-01",proxy_secret=proxy,now=now+timedelta(seconds=62))
            new_headers={**headers,"X-Client-Cert-SHA256":second}
            store.revoke(identity["id"],"manager","Host decommissioned",now=now+timedelta(seconds=63))
            with self.assertRaises(PermissionError):store.authenticate(new_headers,"rtx-agent-01",proxy_secret=proxy,now=now+timedelta(seconds=64))

    def test_oidc_workload_claims_and_legacy_token_are_not_equivalent(self):
        with tempfile.TemporaryDirectory() as directory:
            store=WorkloadIdentityStore(Path(directory)/"workloads.json")
            now=datetime(2026,8,31,1,0,tzinfo=timezone.utc);proxy="gateway-trust-secret-123456789"
            identity=store.provision("manager",{"agentId":"rtx-agent-oidc","workloadId":"urn:airport:agents:rtx-agent-oidc","environment":"STAGING","method":"OIDC","binding":{"issuer":"https://identity.example.com","subject":"system:serviceaccount:omniverse:rtx-agent-oidc","audience":"airport-agent-bridge","expiresAt":(now+timedelta(hours=1)).isoformat()}},now=now)
            headers={"X-Airport-Workload-Verified":"true","X-Airport-Workload-Proxy-Secret":proxy,"X-Agent-Workload-Id":identity["workloadId"],"X-Agent-Auth-Method":"OIDC","X-OIDC-Issuer":"https://identity.example.com","X-OIDC-Subject":"system:serviceaccount:omniverse:rtx-agent-oidc","X-OIDC-Audience":"airport-agent-bridge"}
            oidc=store.authenticate(headers,"rtx-agent-oidc",proxy_secret=proxy,now=now)
            self.assertEqual(oidc["method"],"OIDC");self.assertFalse(oidc["productionEligible"])
            with self.assertRaises(PermissionError):store.authenticate({**headers,"X-OIDC-Subject":"attacker"},"rtx-agent-oidc",proxy_secret=proxy,now=now)
            legacy_headers={"X-Deploy-Agent-Token":"legacy-migration-token-123456789"}
            with self.assertRaises(PermissionError):store.authenticate(legacy_headers,"rtx-agent-oidc",legacy_token="legacy-migration-token-123456789",now=now)
            legacy=store.authenticate(legacy_headers,"rtx-agent-oidc",allow_legacy=True,legacy_token="legacy-migration-token-123456789",now=now)
            self.assertEqual(legacy["authLevel"],"LEGACY_SHARED_TOKEN");self.assertFalse(legacy["productionEligible"])

    def test_demo_seed_replaces_revoked_identity_without_reactivating_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store=WorkloadIdentityStore(Path(directory)/"workloads.json");now=datetime(2026,8,31,1,0,tzinfo=timezone.utc)
            first=store.seed_demo("manager",now);oidc=next(item for item in first["identities"] if item["agentId"]=="demo-rtx-tpe-02")
            store.revoke(oidc["id"],"manager","Demo compromise",now+timedelta(seconds=1));second=store.seed_demo("manager",now+timedelta(seconds=2))
            histories=[item for item in second["identities"] if item["agentId"]=="demo-rtx-tpe-02"]
            self.assertEqual(len(histories),2);self.assertEqual({item["state"] for item in histories},{"ACTIVE","REVOKED"})
            self.assertTrue(store.for_agent("demo-rtx-tpe-02",now+timedelta(seconds=2))["workloadId"].endswith("generation-2"))

    def test_environment_profile_detects_drift_and_allows_demo_staging_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);jobs=ConnectionJobStore(root/"jobs.json");profiles=EnvironmentProfileStore(root/"environments.json")
            desired=profiles.list()["profiles"][0]["desired"]
            job=jobs.create("manager",desired);job=jobs.claim("local-demo-agent");receipt=build_demo_receipt(job,"local-demo-agent","demo-signing-secret-123456789");jobs.complete(job["id"],receipt,"demo-signing-secret-123456789",allow_simulated=True);job=jobs.get(job["id"])
            observed=profiles.observe("development","manager",job)
            self.assertEqual(observed["status"],"DEMO_SYNC");self.assertEqual(observed["driftCount"],0)
            staging=profiles.promote("manager","development","staging",allow_demo=True)
            self.assertEqual(staging["lifecycle"],"DEMO_PROMOTED");self.assertEqual(staging["status"],"UNVERIFIED")
            profiles.observe("staging","manager",job)
            with self.assertRaisesRegex(PermissionError,"actual controlled-host PASS"):
                profiles.promote("manager","staging","production",allow_demo=True,production_ready=True,ledger_ok=True)
            changed={**desired,"clientId":"changed-client-id"};profiles.save_development("manager",changed)
            drifted=profiles.observe("development","manager",job)
            self.assertEqual(drifted["status"],"DRIFT");self.assertEqual(drifted["drift"][0]["field"],"clientId")

    def test_environment_profile_requires_readiness_for_production(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);jobs=ConnectionJobStore(root/"jobs.json");profiles=EnvironmentProfileStore(root/"environments.json")
            desired=profiles.list()["profiles"][0]["desired"]
            now=datetime.now(timezone.utc).isoformat();secret="receipt-signing-secret-123456789"
            def actual_job():
                item=jobs.create("manager",desired);item=jobs.claim("rtx-agent-prod")
                receipt={"version":1,"jobId":item["id"],"agentId":"rtx-agent-prod","configSha256":item["configSha256"],"startedAt":now,"completedAt":now,"overall":"PASS","mode":"CONTROLLED_HOST","credentialTtlSeconds":300,"checks":[{"id":check_id,"status":"PASS","latencyMs":10,"detail":"Sanitized pass."} for check_id in ("oidc","nucleus","registry","siem")],"nonce":item["id"]}
                identity={"authLevel":"WORKLOAD_IDENTITY","identityId":"wid-prod-01","agentId":"rtx-agent-prod","method":"MTLS","state":"ACTIVE","productionEligible":True}
                receipt["signature"]=sign_receipt(receipt,secret);jobs.complete(item["id"],receipt,secret,workload_identity=identity);return jobs.get(item["id"])
            first=actual_job();profiles.observe("development","manager",first);profiles.promote("manager","development","staging")
            second=actual_job();profiles.observe("staging","manager",second)
            with self.assertRaisesRegex(PermissionError,"readiness"):
                profiles.promote("manager","staging","production",production_ready=False,ledger_ok=True)
            production=profiles.promote("manager","staging","production",production_ready=True,ledger_ok=True)
            self.assertEqual(production["lifecycle"],"PROMOTED");self.assertEqual(production["status"],"UNVERIFIED")

    def test_environment_diff_is_non_sensitive_and_deterministic(self):
        base={"provider":"entra","clientId":"client-a"};other={"provider":"okta","clientId":"client-b"}
        differences=diff_configs(base,other)
        self.assertEqual([item["field"] for item in differences],["provider","clientId"])
        self.assertTrue(all(item["severity"]=="HIGH" for item in differences))


if __name__=="__main__":unittest.main()
