(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;root.AirportCompareCore=api;})(typeof globalThis!=="undefined"?globalThis:this,function(){
  const definitions=[
    {key:"daily_passengers",label:"每日旅客",unit:"人",lowerBetter:false},{key:"daily_flights",label:"每日航班",unit:"班",lowerBetter:false},
    {key:"average_wait_min",label:"平均等待",unit:"min",lowerBetter:true},{key:"average_walk_min",label:"平均步行",unit:"min",lowerBetter:true},
    {key:"average_turnaround_min",label:"平均 Turnaround",unit:"min",lowerBetter:true},{key:"on_time_percent",label:"準點率",unit:"%",lowerBetter:false},
    {key:"gate_utilization_percent",label:"登機門使用率",unit:"%",lowerBetter:false}
  ];
  function compare(left,right){if(!left||!right)throw new Error("需要兩座有效機場");return definitions.map(def=>{const leftValue=left.kpis[def.key],rightValue=right.kpis[def.key],delta=Number((rightValue-leftValue).toFixed(1));const winner=delta===0?"tie":((delta<0)===def.lowerBetter?"right":"left");return {...def,leftValue,rightValue,delta,winner};});}
  return {definitions,compare};
});
