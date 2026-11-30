(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;root.FeedbackCore=api;})(typeof globalThis!=="undefined"?globalThis:this,function(){
  const gates=new Set(["A1","A2","A3","A4"]),airports=new Set(["TPE","HND","DXB","ATL"]);
  function plan(record,current,flights){
    if(!record?.changed||!record.state)return null;
    const next={airportId:airports.has(record.airportId)?record.airportId:current.airportId,time:Math.max(0,Math.min(140,Number(record.state.time))),loadPercent:Math.max(50,Math.min(200,Number(record.state.loadPercent))),gateChange:null};
    for(const flight of flights){const gate=record.state.aircraft?.[flight]?.assignedGate;if(gates.has(gate)){next.gateChange={flight,gate};break;}}
    return next;
  }
  return {plan};
});
