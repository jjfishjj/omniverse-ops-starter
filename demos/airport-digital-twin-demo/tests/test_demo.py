import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from simulator import simulate


class AirportDemoTests(unittest.TestCase):
    def test_normal_has_no_conflicts(self):
        result = simulate("normal")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["passenger_operations"]), 4)
        self.assertEqual(result["metrics"]["passenger_count"], 670)

    def test_congestion_requires_review(self):
        result = simulate("congestion")
        self.assertEqual(result["status"], "REVIEW")
        self.assertGreater(result["metrics"]["conflict_count"], 0)
        self.assertGreater(result["metrics"]["checkin_queue"], simulate("normal")["metrics"]["checkin_queue"])

    def test_gate_closure_is_reassigned(self):
        result = simulate("gate_closure")
        fo202 = next(f for f in result["flights"] if f["flight"] == "FO202")
        passenger_fo202 = next(f for f in result["passenger_operations"] if f["flight"] == "FO202")
        self.assertEqual(fo202["gate"], "A3")
        self.assertEqual(passenger_fo202["gate"], "A3")
        self.assertFalse(any(c["type"] == "closed_gate" for c in result["conflicts"]))


if __name__ == "__main__": unittest.main()
