#!/usr/bin/env python3
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
from acl_audit import audit_acl_plan

parser=argparse.ArgumentParser(description="Compare a read-only Nucleus ACL snapshot with the planned ACLs")
parser.add_argument("snapshot", help="JSON containing observations and optional groups")
parser.add_argument("--plan", default=str(ROOT/"results"/"nucleus_acl_plan.json"))
parser.add_argument("--output", default=str(ROOT/"results"/"nucleus_acl_audit.json"))
args=parser.parse_args()
plan=json.loads(Path(args.plan).read_text())
snapshot=json.loads(Path(args.snapshot).read_text())
report=audit_acl_plan(plan,snapshot.get("observations",[]),snapshot.get("groups",[]))
Path(args.output).write_text(json.dumps(report,indent=2)+"\n")
print(args.output)
