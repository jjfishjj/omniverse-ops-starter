import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from permissions import authorize_changes, authorize_sync, build_acl_plan, load_policy


class PermissionTests(unittest.TestCase):
    def setUp(self): self.policy=load_policy()

    def test_department_boundaries(self):
        authorize_changes(self.policy,"facilities",[{"capability":"gate.closed"}])
        authorize_changes(self.policy,"ground",[{"capability":"gate.conflict"}])
        authorize_sync(self.policy,"operations")
        with self.assertRaises(PermissionError): authorize_changes(self.policy,"facilities",[{"capability":"aircraft.position"}])
        with self.assertRaises(PermissionError): authorize_sync(self.policy,"viewer")

    def test_management_and_acl_plan(self):
        authorize_changes(self.policy,"management",[{"capability":"anything.approved"}])
        plan=build_acl_plan("omniverse://server/Projects/Airport/usd/departments",self.policy)
        self.assertEqual(plan["mode"],"PREVIEW_ONLY")
        self.assertEqual(len(plan["entries"]),5)
        self.assertTrue(all(any(item["access"]=="ADMIN" for item in entry["acl"]) for entry in plan["entries"][1:]))


if __name__=="__main__": unittest.main()
