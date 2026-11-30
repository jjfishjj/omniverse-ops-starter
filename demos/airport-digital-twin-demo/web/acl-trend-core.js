(function(root,factory){const api=factory();if(typeof module==="object"&&module.exports)module.exports=api;else root.AclTrendCore=api;})(this,function(){
  function points(snapshots,width=620,height=110,padding=12){
    const ordered=[...(snapshots||[])].reverse(),usableW=width-padding*2,usableH=height-padding*2;
    return ordered.map((item,index)=>{const risk=Number(item.drift?.riskScore||0);return {...item,risk,x:padding+(ordered.length<2?usableW/2:index/(ordered.length-1)*usableW),y:padding+(100-risk)/100*usableH};});
  }
  function trendLabel(delta){const value=Number(delta||0);return value>0?`風險 +${value}`:value<0?`風險 ${value}`:"風險持平";}
  function preferredFilter(snapshot){const summary=snapshot?.summary||{};return summary.excess?"excess":summary.missing?"missing":summary.errors?"errors":"match";}
  return {points,trendLabel,preferredFilter};
});
