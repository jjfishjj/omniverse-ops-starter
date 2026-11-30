import importlib.util
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MODULE_ROOT=ROOT/"exts"/"company.airport.live_reload"/"company"/"airport"/"live_reload"
spec=importlib.util.spec_from_file_location("extension_acl_audit",MODULE_ROOT/"acl_audit.py")
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
compare,department_base_url,expected_plan=module.compare,module.department_base_url,module.expected_plan


class ExtensionAclAuditTests(unittest.TestCase):
    def test_derives_department_url(self):
        self.assertEqual(department_base_url("omniverse://server/Projects/Airport/usd/runtime/live_session.usda"),"omniverse://server/Projects/Airport/usd/departments")

    def test_extension_comparison_matches_plan(self):
        plan=expected_plan(ROOT,"omniverse://server/Projects/Airport/usd/departments")
        observations=[{"url":entry["url"],"acl":entry["acl"]} for entry in plan["entries"]]
        self.assertEqual(compare(plan,observations,[])["overall"],"PASS")


if __name__=="__main__": unittest.main()
