import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from feedback_store import FeedbackStore, validate_feedback


class FeedbackStoreTests(unittest.TestCase):
    def test_revision_and_since(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FeedbackStore(Path(directory) / "feedback.json")
            payload = {"role":"operations","airportId":"TPE","state":{"time":60,"loadPercent":200,"phase":"conflict","aircraft":{"FO101":{"assignedGate":"A2","position":[-30,8,4]}}},"changes":["FO101 gate A1 → A2"],"changeSet":[{"capability":"aircraft.assignedGate"}]}
            first = store.publish(payload); second = store.publish(payload)
            self.assertEqual((first["revision"], second["revision"]), (1, 2))
            self.assertFalse(store.latest(2)["changed"]); self.assertTrue(store.latest(1)["changed"])
            restarted = FeedbackStore(Path(directory) / "feedback.json")
            self.assertEqual(restarted.publish(payload)["revision"], 3)

    def test_rejects_invalid_values(self):
        with self.assertRaises(ValueError): validate_feedback({"airportId":"XXX","state":{}})
        with self.assertRaises(ValueError): validate_feedback({"state":{"time":999}})
        with self.assertRaises(ValueError): validate_feedback({"state":{"aircraft":{"FO101":{"assignedGate":"Z9"}}}})
        with self.assertRaises(PermissionError): validate_feedback({"role":"viewer","state":{},"changeSet":[{"capability":"aircraft.position"}]})
        with self.assertRaises(ValueError): validate_feedback({"role":"operations","state":{},"changes":["changed"]})


if __name__ == "__main__": unittest.main()
