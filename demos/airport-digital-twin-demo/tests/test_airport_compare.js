const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const {compare}=require("../web/airport-compare-core.js");
const catalog=JSON.parse(fs.readFileSync(path.join(__dirname,"..","config","airports.json"),"utf8"));
assert.equal(catalog.data_classification,"FICTIONAL_POC_BASELINE");
assert.deepEqual(catalog.airports.map(item=>item.id),["TPE","HND","DXB","ATL"]);
catalog.airports.forEach(airport=>["daily_passengers","daily_flights","average_wait_min","average_walk_min","average_turnaround_min","on_time_percent","gate_utilization_percent"].forEach(key=>assert.equal(typeof airport.kpis[key],"number")));
const rows=compare(catalog.airports[0],catalog.airports[1]);
assert.equal(rows.length,7);assert.equal(rows.find(row=>row.key==="average_wait_min").winner,"right");assert.equal(rows.find(row=>row.key==="daily_passengers").delta,107000);assert.throws(()=>compare(null,catalog.airports[0]),/兩座有效機場/);
console.log("Airport comparison tests passed");
