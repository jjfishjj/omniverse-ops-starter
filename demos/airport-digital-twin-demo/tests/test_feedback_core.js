const assert=require("node:assert/strict"),{plan}=require("../web/feedback-core.js");
const record={changed:true,airportId:"DXB",state:{time:60,loadPercent:200,aircraft:{FO101:{assignedGate:"A2"}}}};
assert.deepEqual(plan(record,{airportId:"TPE"},["FO101","FO202"]),{airportId:"DXB",time:60,loadPercent:200,gateChange:{flight:"FO101",gate:"A2"}});
assert.equal(plan({changed:false},{airportId:"TPE"},[]),null);
const invalid=plan({changed:true,airportId:"XXX",state:{time:999,loadPercent:2,aircraft:{FO101:{assignedGate:"Z9"}}}},{airportId:"TPE"},["FO101"]);
assert.deepEqual(invalid,{airportId:"TPE",time:140,loadPercent:50,gateChange:null});
console.log("Feedback core tests passed");
