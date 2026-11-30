import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_ROOT = ROOT / "exts" / "company.airport.live_reload" / "company" / "airport" / "live_reload"
sys.path.insert(0, str(MODULE_ROOT))
from nucleus import package_manifest, validate_nucleus_url


class NucleusConfigTests(unittest.TestCase):
    def test_accepts_nucleus_usd_url(self):
        value = "omniverse://nucleus.example.com/Projects/Airport/usd/runtime/live_session.usda"
        self.assertEqual(validate_nucleus_url(value), value)

    def test_rejects_non_nucleus_and_folder_urls(self):
        with self.assertRaises(ValueError): validate_nucleus_url("https://example.com/live.usda")
        with self.assertRaises(ValueError): validate_nucleus_url("omniverse://server/Projects/Airport/")

    def test_package_contains_complete_dependencies(self):
        manifest = package_manifest(ROOT)
        self.assertEqual(len(manifest), 12)
        self.assertTrue(all(source.exists() for source, _ in manifest))
        self.assertIn("../root/airport.usda", [target for _, target in manifest])


if __name__ == "__main__": unittest.main()
