(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;else root.PermissionCore=api;})(this,function(){
  function can(role, capability) { return Boolean(role && (role.capabilities.includes("*") || role.capabilities.includes(capability))); }
  function canSync(role) { return can(role,"simulation.time") && can(role,"simulation.loadPercent"); }
  function summarize(role) { return role.capabilities.includes("*") ? "全部核准欄位" : role.capabilities.join(" · ") || "唯讀"; }
  return {can,canSync,summarize};
});
