import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from acl_audit import audit_acl_plan, compare_entry
from acl_audit_store import AclAuditStore, compare_drift, risk_score
from permissions import build_acl_plan, load_policy


class AclAuditTests(unittest.TestCase):
    def setUp(self): self.plan=build_acl_plan("omniverse://server/Projects/Airport/usd/departments",load_policy())

    def test_exact_plan_passes(self):
        observations=[{"url":entry["url"],"acl":entry["acl"]} for entry in self.plan["entries"]]
        report=audit_acl_plan(self.plan,observations,[{"group":"airport-operations","members":["alice"]}])
        self.assertEqual(report["overall"],"PASS")
        self.assertTrue(report["readOnly"])
        self.assertEqual(report["summary"]["match"],5)

    def test_detects_missing_excess_and_error(self):
        checks=compare_entry([{"group":"team","access":"READ"}],[{"group":"team","access":"ADMIN"},{"group":"guest","access":"WRITE"}])
        self.assertEqual({item["status"] for item in checks},{"EXCESS_ACCESS","UNEXPECTED_SUBJECT"})
        observations=[{"url":self.plan["entries"][0]["url"],"error":"Access denied"}]
        report=audit_acl_plan(self.plan,observations)
        self.assertEqual(report["overall"],"ERROR")
        self.assertEqual(report["summary"]["errors"],5)

    def test_store_accepts_only_read_only_report(self):
        with tempfile.TemporaryDirectory() as directory:
            store=AclAuditStore(Path(directory)/"audit.json")
            report={"ok":True,"readOnly":True,"overall":"PASS","summary":{},"entries":[],"groups":[]}
            first=store.publish(report)
            self.assertEqual(first["overall"],"PASS")
            self.assertTrue(first["drift"]["baseline"])
            history=store.history()
            self.assertEqual(history["count"],1)
            self.assertEqual(store.snapshot(first["snapshotId"])["snapshotId"],first["snapshotId"])
            with self.assertRaises(ValueError): store.publish({"readOnly":False,"overall":"PASS"})
            with self.assertRaises(ValueError): store.snapshot("../bad")

    def test_drift_tracks_new_and_resolved_issues(self):
        previous={"entries":[{"url":"operations.usda","checks":[{"subject":"guest","status":"UNEXPECTED_SUBJECT"}]}],"groups":[]}
        current={"entries":[{"url":"facilities.usda","checks":[{"subject":"airport-facilities","status":"MISSING_OR_INSUFFICIENT"}]}],"groups":[]}
        drift=compare_drift(previous,current)
        self.assertEqual((drift["new"],drift["resolved"]),(1,1))
        self.assertLess(risk_score(current),risk_score(previous))
        self.assertLess(drift["riskDelta"],0)


if __name__=="__main__": unittest.main()
