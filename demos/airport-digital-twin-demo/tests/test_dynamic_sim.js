const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const core=require("../web/dynamic-sim-core.js");
const airports=JSON.parse(fs.readFileSync(path.join(__dirname,"..","config","airports.json"),"utf8")).airports;
const base=core.snapshot(airports[0],0,150),peak=core.snapshot(airports[0],60,150),response=core.snapshot(airports[0],100,150);
assert.equal(core.events.length,7);assert.equal(core.phaseAt(56).type,"conflict");assert.ok(peak.queue>base.queue);assert.ok(peak.wait>base.wait);assert.ok(peak.gateConflicts>0);assert.equal(response.gateConflicts,0);assert.ok(response.recovery>peak.recovery);
const all=airports.map(a=>core.snapshot(a,60,150)),advice=core.recommendations(all,60);assert.ok(advice.some(x=>x.title.includes("登機門")));assert.ok(core.snapshot(airports[0],60,200).queue>peak.queue);
console.log("Dynamic simulation tests passed");
