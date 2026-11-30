import json
import sys
import tempfile
import unittest
import subprocess
import shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from acl_audit_store import AclAuditStore
from audit_export import audit_rows,export_report
from change_requests import ChangeRequestStore,validate_request


def report(entries=None,overall="PASS"):
    return {"ok":True,"readOnly":True,"overall":overall,"auditedAt":"2026-08-04T00:00:00Z","summary":{"match":0,"missing":0,"excess":0,"errors":0},"entries":entries or [],"groups":[]}


class GovernanceTests(unittest.TestCase):
    def test_baseline_and_high_risk_alert(self):
        with tempfile.TemporaryDirectory() as directory:
            store=AclAuditStore(Path(directory)/"latest.json")
            first=store.publish(report());baseline=store.set_baseline(first["snapshotId"])
            self.assertEqual(store.baseline()["snapshotId"],baseline["snapshotId"])
            risky=report([{"url":"operations.usda","status":"EXCESS_ACCESS","checks":[{"subject":"guest","expected":"NO_ACCESS","actual":"ADMIN","status":"UNEXPECTED_SUBJECT"}]}],"REVIEW")
            second=store.publish(risky)
            self.assertEqual(second["baselineDrift"]["new"],1)
            self.assertEqual(second["alerts"][0]["severity"],"HIGH")
            alert_id=second["alerts"][0]["id"]
            self.assertTrue(store.acknowledge_alert(alert_id)["acknowledged"])

    def test_json_csv_pdf_exports(self):
        sample=report([{"url":"operations.usda","status":"EXCESS_ACCESS","checks":[{"subject":"guest","expected":"NO_ACCESS","actual":"ADMIN","status":"UNEXPECTED_SUBJECT"}]}],"REVIEW")
        sample.update({"snapshotId":"abc","receivedAt":"2026-08-04T00:01:00Z","drift":{"riskScore":8},"baselineDrift":{"riskDelta":8}})
        self.assertEqual(len(audit_rows(sample)),1)
        json_body,_,_=export_report(sample,"json");csv_body,_,_=export_report(sample,"csv");pdf_body,_,_=export_report(sample,"pdf")
        self.assertIn(b'"snapshotId": "abc"',json_body);self.assertIn(b"operations.usda",csv_body);self.assertTrue(pdf_body.startswith(b"%PDF"))
        with self.assertRaises(ValueError):export_report(sample,"xml")

    def test_change_review_and_review_stage_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            store=ChangeRequestStore(Path(directory)/"changes.json",Path(directory)/"reviews")
            created=store.create({"role":"facilities","department":"facilities","title":"Close A2","reason":"Maintenance window","primPath":"/Airport/Gates/A2","attribute":"operations:closed","value":"true","requestedBy":"facility-user"})
            self.assertEqual(created["status"],"PENDING")
            with self.assertRaises(PermissionError):store.decide(created["id"],"approve","operations")
            approved=store.decide(created["id"],"approve","management","Reviewed")
            self.assertTrue(Path(approved["candidateLayer"]).exists())
            if shutil.which("usdchecker"):
                candidate_check=subprocess.run(["usdchecker",approved["candidateLayer"]],capture_output=True,text=True)
                self.assertEqual(candidate_check.returncode,0,candidate_check.stdout+candidate_check.stderr)
            merged=store.merge(created["id"],"management")
            self.assertEqual(merged["status"],"MERGED_TO_REVIEW")
            self.assertIn(f"approved_{created['id']}.usda",(Path(directory)/"reviews"/"approved_changes.usda").read_text())
            if shutil.which("usdchecker"):
                stage_check=subprocess.run(["usdchecker",str(Path(directory)/"reviews"/"approved_changes.usda")],capture_output=True,text=True)
                self.assertEqual(stage_check.returncode,0,stage_check.stdout+stage_check.stderr)

    def test_rejects_out_of_scope_change(self):
        with self.assertRaises(PermissionError):validate_request({"role":"ground","department":"ground","title":"Move aircraft","reason":"x","primPath":"/Airport/Aircraft/FO101","attribute":"xformOp:translate","value":"1,2,3"})
        with self.assertRaises(ValueError):validate_request({"role":"facilities","department":"facilities","title":"Bad","reason":"x","primPath":"/Outside","attribute":"operations:closed","value":"true"})


if __name__=="__main__":unittest.main()
