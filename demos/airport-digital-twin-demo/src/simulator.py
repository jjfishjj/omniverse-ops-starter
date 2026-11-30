#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_data():
    airport = json.loads((ROOT / "config" / "airport.json").read_text())
    scenarios = json.loads((ROOT / "config" / "scenarios.json").read_text())
    return airport, scenarios


def overlap(a_start, a_end, b_start, b_end, separation=0):
    return a_start < b_end + separation and b_start < a_end + separation


def apply_scenario(airport, scenario):
    flights = deepcopy(airport["aircraft"])
    for flight in flights:
        code = flight["flight"]
        shift = scenario.get("arrival_shift", {}).get(code, 0)
        delay = scenario.get("departure_delay", {}).get(code, 0)
        for field in ("arrival", "taxi_in_start", "taxi_in_end"):
            flight[field] += shift
        for field in ("departure", "taxi_out_start", "taxi_out_end"):
            flight[field] += delay
        flight["gate"] = scenario.get("gate_override", {}).get(code, flight["gate"])
    return flights


def build_passenger_operations(airport, scenario, flights):
    flight_by_code = {flight["flight"]: flight for flight in flights}
    queue_multiplier = scenario.get("passenger_queue_multiplier", 1.0)
    walk_delay = scenario.get("walk_delay_minutes", 0)
    operations = []
    for baseline in airport["passenger_operations"]:
        item = deepcopy(baseline)
        flight = flight_by_code[item["flight"]]
        item["gate"] = flight["gate"]
        item["queue"] = round(item["queue"] * queue_multiplier)
        item["walk_minutes"] += walk_delay
        if item["flight"] in scenario.get("departure_delay", {}):
            delay = scenario["departure_delay"][item["flight"]]
            item["boarding_open"] += delay
            item["boarding_close"] += delay
        if item["flight"] in scenario.get("arrival_shift", {}) and item["flight"] == "FO303":
            shift = scenario["arrival_shift"][item["flight"]]
            item["boarding_open"] += shift
            item["boarding_close"] += shift
        remaining = max(0, item["passengers"] - item["checked_in"])
        item["checkin_percent"] = round(item["checked_in"] / item["passengers"] * 100)
        item["remaining_checkin"] = remaining
        item["miss_risk"] = max(
            0,
            round(
                remaining * min(1, item["walk_minutes"] / 18)
                + max(0, item["queue"] - 12) * 0.35
            ),
        )
        operations.append(item)
    return operations


def simulate(scenario_name):
    airport, scenarios = load_data()
    if scenario_name not in scenarios:
        raise ValueError(f"Unknown scenario: {scenario_name}")
    scenario = scenarios[scenario_name]
    flights = apply_scenario(airport, scenario)
    passenger_operations = build_passenger_operations(airport, scenario, flights)
    rules = airport["rules"]
    conflicts = []

    for gate in scenario.get("closed_gates", []):
        for flight in flights:
            if flight["gate"] == gate:
                conflicts.append({"type": "closed_gate", "gate": gate, "flight": flight["flight"]})

    for i, first in enumerate(flights):
        for second in flights[i + 1:]:
            if first["gate"] == second["gate"] and overlap(first["arrival"], first["departure"], second["arrival"], second["departure"], rules["minimum_gate_buffer_min"]):
                conflicts.append({"type": "gate_overlap", "gate": first["gate"], "flights": [first["flight"], second["flight"]]})
            movements_a = [("in", first["taxi_in_start"], first["taxi_in_end"]), ("out", first["taxi_out_start"], first["taxi_out_end"])]
            movements_b = [("in", second["taxi_in_start"], second["taxi_in_end"]), ("out", second["taxi_out_start"], second["taxi_out_end"])]
            for kind_a, start_a, end_a in movements_a:
                for kind_b, start_b, end_b in movements_b:
                    if overlap(start_a, end_a, start_b, end_b, rules["minimum_taxiway_separation_min"]):
                        conflicts.append({"type": "taxiway_separation", "flights": [first["flight"], second["flight"]], "movements": [kind_a, kind_b], "intervals": [[start_a, end_a], [start_b, end_b]]})

    turnarounds = [{"flight": f["flight"], "gate": f["gate"], "minutes": f["departure"] - f["arrival"], "within_target": f["departure"] - f["arrival"] <= rules["target_turnaround_min"]} for f in flights]
    result = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "airport": airport["name"],
        "fictional": True,
        "scenario": scenario_name,
        "description": scenario["description"],
        "status": "PASS" if not conflicts else "REVIEW",
        "flights": flights,
        "conflicts": conflicts,
        "turnarounds": turnarounds,
        "passenger_operations": passenger_operations,
        "metrics": {
            "flight_count": len(flights),
            "conflict_count": len(conflicts),
            "average_turnaround_min": round(sum(t["minutes"] for t in turnarounds) / len(turnarounds), 1),
            "on_target_count": sum(t["within_target"] for t in turnarounds),
            "passenger_count": sum(item["passengers"] for item in passenger_operations),
            "checked_in_count": sum(item["checked_in"] for item in passenger_operations),
            "checkin_queue": sum(item["queue"] for item in passenger_operations),
            "miss_risk_count": sum(item["miss_risk"] for item in passenger_operations)
        },
        "notice": "Fictional software demo; not valid for aviation operations or safety decisions."
    }
    return result


def report(result):
    lines = [f"# Airport scenario: {result['scenario']}", "", f"**Status:** {result['status']}", "", result["description"], "", f"> {result['notice']}", "", "## Metrics", "", f"- Flights: {result['metrics']['flight_count']}", f"- Conflicts requiring review: {result['metrics']['conflict_count']}", f"- Average turnaround: {result['metrics']['average_turnaround_min']} min", f"- Flights within target: {result['metrics']['on_target_count']}", f"- Passengers: {result['metrics']['passenger_count']}", f"- Check-in queue: {result['metrics']['checkin_queue']}", f"- Miss risk: {result['metrics']['miss_risk_count']}", "", "## Flights", "", "| Flight | Gate | Arrival | Departure | Turnaround |", "|---|---|---:|---:|---:|"]
    for f, t in zip(result["flights"], result["turnarounds"]):
        lines.append(f"| {f['flight']} | {f['gate']} | {f['arrival']} | {f['departure']} | {t['minutes']} min |")
    lines += ["", "## Conflicts", ""]
    if result["conflicts"]:
        lines.append("```json")
        lines.append(json.dumps(result["conflicts"], indent=2))
        lines.append("```")
    else:
        lines.append("No gate or taxiway conflicts detected.")
    lines += ["", "## Passenger guidance", "", "| Flight | Check-in | Gate | Complete | Queue | Walk | Miss risk |", "|---|---|---|---:|---:|---:|---:|"]
    for item in result["passenger_operations"]:
        lines.append(f"| {item['flight']} | {item['checkin_zone']} | {item['gate']} | {item['checkin_percent']}% | {item['queue']} | {item['walk_minutes']} min | {item['miss_risk']} |")
    return "\n".join(lines) + "\n"


def run(scenario_name, output_dir=None):
    result = simulate(scenario_name)
    output_dir = Path(output_dir or ROOT / "results")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{scenario_name}.json").write_text(json.dumps(result, indent=2) + "\n")
    (output_dir / f"{scenario_name}.md").write_text(report(result))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=["normal", "congestion", "gate_closure"], default="normal")
    args = parser.parse_args()
    result = run(args.scenario)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
