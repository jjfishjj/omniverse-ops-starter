const assert=require("node:assert/strict"),PermissionCore=require("../web/permission-core.js");
const viewer={capabilities:[]},operations={capabilities:["simulation.time","simulation.loadPercent","aircraft.assignedGate"]},management={capabilities:["*"]};
assert.equal(PermissionCore.canSync(viewer),false);
assert.equal(PermissionCore.canSync(operations),true);
assert.equal(PermissionCore.can(operations,"gate.closed"),false);
assert.equal(PermissionCore.can(management,"gate.closed"),true);
console.log("Department permission tests passed");
