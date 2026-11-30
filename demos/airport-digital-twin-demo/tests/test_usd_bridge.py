import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from usd_event_layers import build_live_layer, phase_at, write_live_session


class UsdBridgeTests(unittest.TestCase):
    def test_phase_boundaries(self):
        self.assertEqual(phase_at(54), "delay")
        self.assertEqual(phase_at(55), "conflict")
        self.assertEqual(phase_at(85), "resolved")

    def test_live_layer_contains_conflict_state(self):
        layer = build_live_layer("DXB", 60, 200)
        self.assertIn('live:airportId = "DXB"', layer)
        self.assertIn("live:conflict = true", layer)
        self.assertIn("live:passengerLoadPercent = 200", layer)

    def test_write_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            status = write_live_session("ATL", 100, 150, directory)
            self.assertTrue(Path(status["layer"]).exists())
            self.assertEqual(status["phase"], "resolved")

    def test_rejects_unknown_airport(self):
        with self.assertRaises(ValueError):
            build_live_layer("XXX", 0, 150)


if __name__ == "__main__": unittest.main()
