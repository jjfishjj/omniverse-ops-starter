const assert=require("node:assert/strict"),core=require("../web/acl-detail-core.js");
const report={entries:[
  {url:"omniverse://server/project/operations.usda",status:"EXCESS_ACCESS",checks:[
    {subject:"airport-operations",expected:"WRITE",actual:"WRITE",status:"MATCH"},
    {subject:"guest",expected:"NO_ACCESS",actual:"ADMIN",status:"UNEXPECTED_SUBJECT"}
  ]},
  {url:"omniverse://server/project/facilities.usda",status:"MISSING_OR_INSUFFICIENT",checks:[
    {subject:"airport-facilities",expected:"WRITE",actual:"READ",status:"MISSING_OR_INSUFFICIENT"}
  ]},
  {url:"omniverse://server/project/ground_services.usda",status:"ERROR",error:"Access denied",checks:[]}
],groups:[{group:"airport-management",status:"ERROR",error:"Group not found"}]};
assert.equal(core.details(report,"match").length,1);
assert.equal(core.details(report,"missing")[0].layer,"facilities.usda");
assert.equal(core.details(report,"excess")[0].group,"guest");
assert.equal(core.details(report,"errors").length,2);
assert.equal(core.details(null,"excess").length,0);
console.log("ACL audit detail tests passed");
