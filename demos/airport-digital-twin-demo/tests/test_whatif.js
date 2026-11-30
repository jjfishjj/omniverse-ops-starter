const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { calculate } = require("../web/whatif-core.js");

const root = path.resolve(__dirname, "..");
const baseline = JSON.parse(fs.readFileSync(path.join(root, "results", "normal.json"), "utf8"));

const light = calculate(baseline, {passengerPercent:50, counters:8, flight:"FO101", gate:"A1"}, "normal");
const heavy = calculate(baseline, {passengerPercent:200, counters:1, flight:"FO101", gate:"A1"}, "normal");
assert.equal(light.metrics.passenger_count, 335);
assert.equal(heavy.metrics.passenger_count, 1340);
assert.ok(light.metrics.checkin_queue < baseline.metrics.checkin_queue);
assert.ok(heavy.metrics.checkin_queue > baseline.metrics.checkin_queue);
assert.ok(heavy.metrics.average_wait_minutes > light.metrics.average_wait_minutes);
assert.ok(heavy.metrics.miss_risk_count > light.metrics.miss_risk_count);
assert.ok(heavy.metrics.ground_staff_needed > light.metrics.ground_staff_needed);

const gateConflict = calculate(baseline, {passengerPercent:100, counters:4, flight:"FO101", gate:"A2"}, "normal");
assert.equal(gateConflict.metrics.gate_conflict_count, 1);
assert.ok(gateConflict.conflicts.some(item => item.type === "what_if_gate_conflict"));
assert.equal(gateConflict.passenger_operations.find(item => item.flight === "FO101").gate, "A2");

const closureViolation = calculate(JSON.parse(fs.readFileSync(path.join(root, "results", "gate_closure.json"), "utf8")), {passengerPercent:100, counters:4, flight:"FO202", gate:"A2"}, "gate_closure");
assert.ok(closureViolation.conflicts.some(item => item.type === "closed_gate"));

console.log("What-if boundary tests passed");
