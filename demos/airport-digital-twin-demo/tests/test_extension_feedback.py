import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
MODULE_ROOT=ROOT/"exts"/"company.airport.live_reload"/"company"/"airport"/"live_reload"
sys.path.insert(0,str(MODULE_ROOT))
from feedback import diff_states, feedback_payload, structured_changes


class ExtensionFeedbackTests(unittest.TestCase):
    def test_detects_gate_time_and_position(self):
        before={"time":0,"loadPercent":150,"phase":"baseline","gates":{},"aircraft":{"FO101":{"assignedGate":"A1","position":[-90,8,4]}}}
        after={"time":60,"loadPercent":200,"phase":"conflict","gates":{},"aircraft":{"FO101":{"assignedGate":"A2","position":[-30,8,4]}}}
        changes=diff_states(before,after)
        self.assertGreaterEqual(len(changes),5)
        self.assertIn("FO101 登機門", " ".join(changes))
        payload=feedback_payload("TPE",before,after)
        self.assertEqual(payload["source"],"omniverse-kit")
        self.assertEqual(payload["role"],"operations")
        self.assertIn("aircraft.assignedGate",{item["capability"] for item in structured_changes(before,after)})

    def test_no_change(self):
        state={"time":0,"loadPercent":150,"phase":"baseline","gates":{},"aircraft":{}}
        self.assertEqual(diff_states(state,state),[])


if __name__=="__main__": unittest.main()
