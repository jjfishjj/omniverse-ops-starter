(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;else root.AclDetailCore=api;})(this,function(){
  const filters={match:["MATCH"],missing:["MISSING_OR_INSUFFICIENT"],excess:["EXCESS_ACCESS","UNEXPECTED_SUBJECT"],errors:["ERROR"]};
  function layerName(url){const clean=String(url||"").replace(/\/$/,"");return clean.split("/").pop()||clean||"—";}
  function details(report,filter){
    const allowed=new Set(filters[filter]||[]),rows=[];
    for(const entry of report?.entries||[]){
      if(entry.status==="ERROR"){
        if(allowed.has("ERROR"))rows.push({kind:"layer",layer:layerName(entry.url),url:entry.url,group:"—",expected:"可讀取",actual:"ERROR",status:"ERROR",reason:entry.error||"無法讀取 ACL"});
        continue;
      }
      for(const check of entry.checks||[]){
        if(allowed.has(check.status))rows.push({kind:"acl",layer:layerName(entry.url),url:entry.url,group:check.subject,expected:check.expected,actual:check.actual,status:check.status,reason:reason(check.status)});
      }
    }
    if(allowed.has("ERROR"))for(const group of report?.groups||[]){if(group.status==="ERROR")rows.push({kind:"group",layer:"群組目錄",url:"—",group:group.group,expected:"群組存在",actual:"ERROR",status:"ERROR",reason:group.error||"無法讀取群組"});}
    return rows;
  }
  function reason(status){return {MATCH:"符合規劃",MISSING_OR_INSUFFICIENT:"權限缺少或低於規劃",EXCESS_ACCESS:"權限高於規劃",UNEXPECTED_SUBJECT:"規劃外的使用者或群組",ERROR:"讀取失敗"}[status]||status;}
  return {details,layerName,reason,filters};
});
