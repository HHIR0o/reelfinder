(function(root){
  const DAY=86400000;
  function limit(value){
    const n=Number(value);
    return Number.isSafeInteger(n)&&n>=0?n:0;
  }
  function recent(entries,now=Date.now()){
    return (Array.isArray(entries)?entries:[]).filter(e=>e&&typeof e.id==="string"&&Number.isFinite(e.time)&&e.time>now-DAY&&e.time<=now);
  }
  function check(entries,value,now=Date.now()){
    const starts=recent(entries,now),max=limit(value),count=starts.length;
    return {count,limit:max,allowed:!max||count<max,
      nextAt:max&&count>=max?starts.map(e=>e.time).sort((a,b)=>a-b)[count-max]+DAY:null};
  }
  const api={limit,recent,check};
  if(typeof module!=="undefined"&&module.exports)module.exports=api;else root.ReelBudget=api;
})(typeof self!=="undefined"?self:globalThis);
