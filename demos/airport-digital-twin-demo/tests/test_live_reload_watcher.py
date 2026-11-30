import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE_ROOT = ROOT / "exts" / "company.airport.live_reload" / "company" / "airport" / "live_reload"
sys.path.insert(0, str(MODULE_ROOT))
from watcher import FileChangeDetector, find_default_session_layer


class FileChangeDetectorTests(unittest.TestCase):
    def test_detects_initial_unchanged_and_atomic_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "live.usda"
            target.write_text("first")
            detector = FileChangeDetector(target)
            self.assertEqual(detector.sample(), "initial")
            self.assertEqual(detector.sample(), "unchanged")
            replacement = target.with_suffix(".tmp")
            replacement.write_text("second layer")
            replacement.replace(target)
            self.assertEqual(detector.sample(), "changed")

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            detector = FileChangeDetector(Path(directory) / "missing.usda")
            self.assertEqual(detector.sample(), "missing")

    def test_finds_project_runtime_layer(self):
        found = find_default_session_layer(ROOT / "exts" / "company.airport.live_reload")
        self.assertEqual(found, ROOT / "usd" / "runtime" / "live_session.usda")


if __name__ == "__main__": unittest.main()
