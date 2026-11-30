(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.WhatIfCore = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  function intervalsOverlap(first, second, separation = 0) {
    return first.arrival < second.departure + separation && second.arrival < first.departure + separation;
  }

  function calculate(baseData, options, scenario) {
    const data = structuredClone(baseData);
    const factor = options.passengerPercent / 100;
    const counters = options.counters;
    const selectedFlight = data.flights.find(flight => flight.flight === options.flight);
    if (selectedFlight) selectedFlight.gate = options.gate;

    data.passenger_operations.forEach(item => {
      if (item.flight === options.flight) item.gate = options.gate;
      const completionRate = item.checked_in / item.passengers;
      item.passengers = Math.round(item.passengers * factor);
      item.checked_in = Math.round(item.passengers * completionRate);
      item.remaining_checkin = Math.max(0, item.passengers - item.checked_in);
      item.queue = Math.max(0, Math.round(item.queue * factor * (4 / counters)));
      item.average_wait_minutes = Math.round((item.queue / counters * 2.2) * 10) / 10;
      item.walk_minutes = Math.round((item.walk_minutes + Math.max(0, factor - 1) * 5 + Math.max(0, 4 - counters) * .6) * 10) / 10;
      item.miss_risk = Math.max(0, Math.round(item.remaining_checkin * Math.min(1, (item.walk_minutes + item.average_wait_minutes) / 25) + Math.max(0, item.queue - 12) * .35));
      item.checkin_percent = Math.round(item.checked_in / item.passengers * 100);
    });

    data.conflicts = data.conflicts.filter(conflict => conflict.type !== "gate_overlap" && conflict.type !== "what_if_gate_conflict");
    for (let i = 0; i < data.flights.length; i++) {
      for (let j = i + 1; j < data.flights.length; j++) {
        const first = data.flights[i], second = data.flights[j];
        if (first.gate === second.gate && intervalsOverlap(first, second, 8)) {
          data.conflicts.push({type:"what_if_gate_conflict", gate:first.gate, flights:[first.flight, second.flight]});
        }
      }
    }
    if (scenario === "gate_closure" && selectedFlight?.gate === "A2") {
      data.conflicts.push({type:"closed_gate", gate:"A2", flight:selectedFlight.flight});
    }

    const ops = data.passenger_operations;
    data.metrics.passenger_count = ops.reduce((sum, item) => sum + item.passengers, 0);
    data.metrics.checked_in_count = ops.reduce((sum, item) => sum + item.checked_in, 0);
    data.metrics.checkin_queue = ops.reduce((sum, item) => sum + item.queue, 0);
    data.metrics.miss_risk_count = ops.reduce((sum, item) => sum + item.miss_risk, 0);
    data.metrics.average_wait_minutes = Math.round(ops.reduce((sum, item) => sum + item.average_wait_minutes, 0) / ops.length * 10) / 10;
    data.metrics.average_walk_minutes = Math.round(ops.reduce((sum, item) => sum + item.walk_minutes, 0) / ops.length * 10) / 10;
    const staffedCounters = Math.max(counters * 2, Math.ceil(data.metrics.passenger_count / 80) * 2);
    data.metrics.ground_staff_needed = staffedCounters + Math.ceil(data.metrics.checkin_queue / 18) + Math.ceil(ops.reduce((sum, item) => sum + item.assistance, 0) / 4);
    data.metrics.gate_conflict_count = data.conflicts.filter(conflict => ["gate_overlap", "what_if_gate_conflict", "closed_gate"].includes(conflict.type)).length;
    data.metrics.conflict_count = data.conflicts.length;
    data.status = data.conflicts.length ? "REVIEW" : "PASS";
    return data;
  }

  return { calculate };
});
