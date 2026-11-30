#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from permissions import build_acl_plan, load_policy

parser = argparse.ArgumentParser(description="Generate a review-only Nucleus ACL plan")
parser.add_argument("--base-url", default="omniverse://your-server/Projects/AirportDigitalTwin/usd/departments")
args = parser.parse_args()
output = ROOT / "results" / "nucleus_acl_plan.json"
output.parent.mkdir(exist_ok=True)
output.write_text(json.dumps(build_acl_plan(args.base_url, load_policy()), indent=2) + "\n")
print(output)
