(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;root.DynamicSimCore=api;})(typeof globalThis!=="undefined"?globalThis:this,function(){
  const events=[
    {time:0,type:"baseline",label:"基準營運",detail:"航班與旅客流量依排程運行"},
    {time:20,type:"surge",label:"旅客波峰",detail:"報到與安檢需求開始上升"},
    {time:40,type:"delay",label:"航班延誤",detail:"兩班航機延誤造成登機口壓力"},
    {time:55,type:"conflict",label:"登機門衝突",detail:"A2、A3周轉窗口重疊"},
    {time:75,type:"response",label:"啟動應變",detail:"增開櫃檯並調派地勤"},
    {time:85,type:"resolved",label:"衝突解除",detail:"完成登機門重新分配"},
    {time:110,type:"recovery",label:"流量恢復",detail:"排隊與延誤逐步回落"}
  ];
  function clamp(v,min,max){return Math.max(min,Math.min(max,v));}
  function phaseAt(time){let current=events[0];events.forEach(event=>{if(event.time<=time)current=event;});return current;}
  function pressureAt(time){if(time<20)return .7+time/20*.3;if(time<55)return 1+(time-20)/35*.75;if(time<75)return 1.75;if(time<110)return 1.75-(time-75)/35*.65;return 1.1-(time-110)/30*.35;}
  function snapshot(airport,time,loadPercent=150){
    const load=clamp(loadPercent,50,200)/100, pressure=pressureAt(clamp(time,0,140));
    const capacityFactor=clamp((airport.profile.gates/60+airport.profile.runways/3)/2,.65,1.8);
    const baseWait=airport.kpis.average_wait_min;
    const queue=Math.max(3,Math.round((airport.kpis.daily_passengers/2400)*load*pressure/capacityFactor));
    const wait=Number((baseWait*(.55+.45*load*pressure)/Math.sqrt(capacityFactor)).toFixed(1));
    const delayPeak=time>=40&&time<105;const delayedFlights=delayPeak?Math.max(1,Math.round(airport.kpis.daily_flights/550*load*(time>=75?.65:1))):0;
    const gateConflict=time>=55&&time<85;const risk=Math.round(queue*clamp((wait-8)/38,.04,.55));
    const recovery=clamp(Math.round(100-(load*pressure-1)*42-(wait-baseWait)*1.4-delayedFlights*2+(time>=75?10:0)),12,100);
    return {airportId:airport.id,time,loadPercent,queue,wait,delayedFlights,gateConflicts:gateConflict?Math.max(1,Math.round(airport.kpis.gate_utilization_percent/45)):0,risk,recovery,phase:phaseAt(time)};
  }
  function recommendations(items,time){
    const maxQueue=Math.max(...items.map(x=>x.queue)),maxWait=Math.max(...items.map(x=>x.wait)),conflicts=items.reduce((s,x)=>s+x.gateConflicts,0),delays=items.reduce((s,x)=>s+x.delayedFlights,0),result=[];
    if(maxQueue>80||maxWait>18)result.push({priority:"HIGH",title:"增開報到與安檢資源",detail:`尖峰排隊最高 ${maxQueue} 人、等待 ${maxWait} 分鐘；建議增開 2–4 個櫃檯。`});
    if(conflicts)result.push({priority:"HIGH",title:"重新分配登機門",detail:`目前偵測 ${conflicts} 件衝突；將延誤航班移至備援登機門並通知旅客。`});
    if(delays)result.push({priority:"MEDIUM",title:"調派機動地勤",detail:`共 ${delays} 班延誤；優先支援轉機旅客與行李轉運。`});
    if(time>=75)result.push({priority:"INFO",title:"監控恢復速度",detail:"每 5 分鐘檢查排隊與準點率，達到門檻後分批撤回支援人力。"});
    if(!result.length)result.push({priority:"NORMAL",title:"維持基準配置",detail:"目前未達應變門檻，持續監控旅客波峰與航班到場。"});
    return result;
  }
  return {events,phaseAt,pressureAt,snapshot,recommendations};
});
