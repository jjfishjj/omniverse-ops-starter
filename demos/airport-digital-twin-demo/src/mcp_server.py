#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

from simulator import ROOT, load_data, run
from usd_event_layers import write_live_session

TOOLS = [
    {"name": "inspect_airport", "description": "Inspect the fictional airport layout and schedules", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_scenarios", "description": "List available operational scenarios", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "run_airport_scenario", "description": "Run gate, taxiway and turnaround checks", "inputSchema": {"type": "object", "required": ["scenario"], "properties": {"scenario": {"type": "string", "enum": ["normal", "congestion", "gate_closure"]}}}},
    {"name": "validate_airport_usd", "description": "Validate the root OpenUSD stage", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "sync_omniverse_session", "description": "Write the current fictional web state to an OpenUSD session layer for an Omniverse-visible target", "inputSchema": {"type": "object", "required": ["airportId", "time", "loadPercent"], "properties": {"airportId": {"type": "string", "enum": ["TPE", "HND", "DXB", "ATL"]}, "time": {"type": "integer", "minimum": 0, "maximum": 140}, "loadPercent": {"type": "integer", "minimum": 50, "maximum": 200}}}}
]


def reply(i, result=None, error=None):
    value = {"jsonrpc": "2.0", "id": i}
    value["error" if error else "result"] = {"code": -32000, "message": error} if error else result
    return value


def content(value): return {"content": [{"type": "text", "text": json.dumps(value, indent=2)}]}


def handle(msg):
    if msg.get("method") == "initialize":
        return reply(msg.get("id"), {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}, "serverInfo": {"name": "airport-digital-twin-demo", "version": "0.1.0"}})
    if msg.get("method") == "tools/list": return reply(msg.get("id"), {"tools": TOOLS})
    if msg.get("method") != "tools/call": return reply(msg.get("id"), error="Unsupported method")
    params = msg.get("params", {}); name = params.get("name"); args = params.get("arguments", {})
    airport, scenarios = load_data()
    if name == "inspect_airport": return reply(msg.get("id"), content(airport))
    if name == "list_scenarios": return reply(msg.get("id"), content(scenarios))
    if name == "run_airport_scenario": return reply(msg.get("id"), content(run(args["scenario"])))
    if name == "validate_airport_usd":
        done = subprocess.run(["usdchecker", str(ROOT / "usd/root/airport.usda")], capture_output=True, text=True, timeout=30)
        return reply(msg.get("id"), content({"ok": done.returncode == 0, "stdout": done.stdout, "stderr": done.stderr}))
    if name == "sync_omniverse_session": return reply(msg.get("id"), content(write_live_session(args["airportId"], args["time"], args["loadPercent"])))
    return reply(msg.get("id"), error=f"Unknown tool: {name}")


for line in sys.stdin:
    if line.strip():
        try: result = handle(json.loads(line))
        except Exception as exc: result = reply(None, error=str(exc))
        print(json.dumps(result), flush=True)
