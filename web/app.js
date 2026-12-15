"use strict";
const $ = id => document.getElementById(id);
const fmt = n => n.toLocaleString("zh-CN", {maximumFractionDigits: 2});
const labels = {gpt:"GPT 专用", proxy:"普通代理", direct:"直连"};
let view, chosen="", mode="nodes", generation=0, toastTimer, running=true;
let lastTable="", currentRows=[], currentTitles=[], busy=false;
const unitNames=["B","KB","MB","GB","TB","PB"];
function size(n) {
  const i = Math.min(5, Math.floor(Math.log10(Math.max(1,n)) / 3));
  return [fmt(n/1000**i),unitNames[i]];
}
function bytes(n) { return size(n).join(" "); }
function metric(id,n,suffix="") {
  const [num,unit] = size(n);
  $(id).innerHTML=num+'<span class="unit">'+unit+suffix+'</span>';
}
function elapsed(s) {
  s=Math.floor(s);
  if (s<60) return s+" 秒";
  return (s>=3600?Math.floor(s/3600)+" 小时 ":"")+Math.floor(s/60)%60+" 分钟";
}
const todayRow=()=>view.days.at(-1);
const dateOffset = (date, delta) => {
  let d=new Date(date+"T00:00:00Z");
  d.setUTCDate(d.getUTCDate()+delta);
  return d.toISOString().slice(0,10);
};
function flash(message) {
  clearTimeout(toastTimer);
  $("toast").textContent=message;
  $("toast").hidden=false;
  toastTimer=setTimeout(()=>$("toast").hidden=true,3500);
}
function warn(message) {
  $("warning").textContent=message;
  $("warning").hidden=!message;
}
function plot(data) {
  const max=Math.max(100,...data.flatMap(pair=>pair||[]));
  const ceiling=Math.ceil(max/10**Math.floor(Math.log10(max)))*10**Math.floor(Math.log10(max));
  $("scale").textContent=bytes(ceiling)+"/s";
  for(let k=0;k<2;k++){
    let path="",fill="",start=null,prev=0,part="";
    function close(){
      if(start!==null){
        path+=part;
        fill+=part+"L"+prev+" 85 L"+start+" 85 Z ";
        start=null;
        part="";
      }
    }
    data.forEach((pair,i)=>{
      if(!pair){close();return;}
      const x=(600*i/59).toFixed(1), y=(85-83*pair[k]/ceiling).toFixed(2);
      part+=(start===null?"M":"L")+x+" "+y+" ";
      if(start===null)start=x;
      prev=x;
    });
    close();
    $(k?"lineDown":"lineUp").setAttribute("d",path);
    if(k)$("fill").setAttribute("d",fill);
  }
}
$("trace").onpointermove=e=>{
  if(!view)return;
  const rect=$("trace").getBoundingClientRect(),x=e.clientX-rect.left;
  const i=Math.max(0,Math.min(59,Math.round(x*59/rect.width))),p=view.timeline[i];
  const box=$("probe");
  box.hidden=false;
  box.textContent=(60-i)+" 秒前\n"+(p?"↓ "+bytes(p[1])+"/s   ↑ "+bytes(p[0])+"/s":"未采集");
  box.style.left=Math.max(0,Math.min(x+8,rect.width-box.offsetWidth))+"px";
};
$("trace").onpointerleave=()=>$("probe").hidden=true;

function render(){
  const v=view,d=todayRow(),today=v.today===d.day;
  $("status").classList.toggle("off",!!v.error);
  $("status").textContent=v.error?"等待连接":"正在采集";
  $("date").max=v.today;
  if(document.activeElement!==$("date"))$("date").value=d.day;
  $("prev").disabled=d.day<="2000-01-01";
  $("next").disabled=today;
  $("today").disabled=today;
  $("chargeTitle").textContent=(today?"今日":"当日")+"预估扣量";
  $("monthLabel").textContent=today?"本月预估扣量":"月初至当日预估";
  metric("cost",d.cost);metric("monthly",v.monthCost);
  $("monthly").title="月初至所选日期实测 "+bytes(v.monthBytes);
  metric("raw",d.gpt);
  $("raw").title="上传 "+bytes(d.up)+" · 下载 "+bytes(d.down);
  metric("down",v.downSpeed,"/s");metric("up",v.upSpeed,"/s");
  const pct=v.limit?d.cost/(v.limit*10000):0;
  $("arc").setAttribute("stroke-dasharray",Math.min(100,pct)+" 100");
  $("arc").style.stroke=pct>=100?"#ffca75":"#66e5bf";
  $("percent").textContent=!v.limit?"关":(pct>=1000?"999+":pct>0&&pct<0.1?"<0.1":fmt(Math.floor(pct*10)/10))+"%";
  $("dailyLimit").textContent=v.limit?"每日提醒 "+bytes(v.limit*1e6):"每日提醒已关闭";
  $("connections").textContent=v.active+" 条活跃连接";
  $("currentNode").textContent=v.liveNodes.join(" · ")||(v.error?"未连接":"等待 GPT 流量");
  $("currentNode").title=$("currentNode").textContent;
  warn(v.error||(pct>=100?(today?"今日":"所选日")+" GPT 预估扣量已达到当前提醒值。此提醒不会断开连接。":""));
  plot(v.timeline);
  renderTable();
}

function renderTable(){
  if(!view)return;
  const nodes=mode==="nodes",f=$("filter").value,d=todayRow();
  $("period").hidden=nodes;
  $("filter").hidden=!nodes;
  $("nodesTab").classList.toggle("on",nodes);
  $("daysTab").classList.toggle("on",!nodes);
  $("duration").textContent=nodes?"已采集 "+elapsed(d.seconds)+" · 内核总量 "+bytes(d.total):
    "截至 "+d.day+" · 选择日期查看当天节点明细";
  $("gap").textContent=nodes?"未归属 "+bytes(d.unassigned)+"（不计入扣量）":"仅统计实际运行时段";
  currentTitles=nodes?["节点","类型","倍率","上传","下载","实测合计","预估扣量"]:
    ["日期","采集时长","GPT 实测","GPT 预估扣量","普通代理实测","直连实测","未归属"];
  const list=nodes?view.nodes.filter(n=>f==="all"||n.kind===f):view.days.slice().reverse();
  currentRows=list.map(r=>nodes?
    [r.node,labels[r.kind],r.rate, r.up,r.down,r.up+r.down,r.cost]:
    [r.day,Math.floor(r.seconds),r.gpt,r.cost,r.proxy,r.direct,r.unassigned]);
  $("export").disabled=!list.length;
  const stamp=mode+JSON.stringify(currentRows)+JSON.stringify(list.map(r=>r.source));
  if(stamp===lastTable)return;
  lastTable=stamp;
  $("rows").className=mode;
  const head=document.createElement("tr"),rows=document.createDocumentFragment();
  currentTitles.forEach(t=>{const h=document.createElement("th");h.textContent=t;head.append(h)});
  list.forEach((r,i)=>{
    const row=document.createElement("tr");
    if(!nodes&&!r.seconds)row.className="inactive";
    currentRows[i].forEach((v,j)=>{
      const cell=row.insertCell();
      cell.dataset.title=currentTitles[j];
      if(!j && !nodes){
        const b=document.createElement("button");
        b.className="rate"; b.textContent=v;
        b.onclick=()=>{mode="nodes";$("filter").value="all";selectDate(v);};cell.append(b);
      }else if(!j)cell.textContent=v;
      else if(j===1 && nodes){
        const badge=document.createElement("span");badge.className="badge "+r.kind;
        badge.textContent=v;cell.append(badge);
      }else if(j===1)cell.textContent=v?elapsed(v):"未采集";
      else if(nodes&&j===2){
        if(r.kind==="direct")cell.textContent="—";
        else{
          const b=document.createElement("button");
          b.className="rate"; b.textContent=String(v)+"×"+(r.source==="默认"?" *":"");
          b.title=r.source+" · 点击调整倍率"; b.onclick=()=>settings(r.node);
          cell.append(b);
        }
      }else{
        cell.textContent=(!nodes&&!r.seconds) || (nodes&&j===6&&r.kind==="direct")?"—":bytes(v);
        if(cell.textContent!=="—")cell.title=fmt(v)+" B";
      }
    });
    rows.append(row);
  });
  if(!list.length){
    const row=document.createElement("tr"),c=row.insertCell();
    c.colSpan=currentTitles.length; c.className="empty";
    c.textContent=d.seconds?"所选分类暂无流量":"该日暂无采集记录";
    rows.append(row);
  }
  $("columns").replaceChildren(head);
  $("rows").replaceChildren(rows);
}
function selectDate(day){
  if(day<"2000-01-01"||day>view.today)return;
  chosen=day===view.today?"":day;
  refresh(true);
}
$("prev").onclick=()=>view&&selectDate(dateOffset(todayRow().day,-1));
$("next").onclick=()=>view&&selectDate(dateOffset(todayRow().day,1));
$("today").onclick=()=>view&&selectDate(view.today);
$("date").onchange=e=>{if(view && e.target.value)selectDate(e.target.value)};
$("filter").onchange=renderTable;
$("period").onchange=()=>refresh(true);
$("daysTab").onclick=()=>{mode="days";renderTable()};
$("nodesTab").onclick=()=>{mode="nodes";renderTable()};
$("export").onclick=()=>{
  if(!view||!currentRows.length)return;
  function csv(v) {
    let s=String(v);
    if(typeof v==="string"&&/^[\s]*[=+\-@\t\r\n]/.test(s))s="'"+s;
    return '"'+s.replaceAll('"','""')+'"';
  }
  const nodes=mode==="nodes";
  const title=currentTitles.map((name,i)=>i>=(nodes?3:2)?name+" (B)":!nodes&&i===1?name+" (秒)":name);
  const data=[title,...currentRows].map(row=>row.map(csv).join(",")).join("\r\n");
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob(["\ufeff"+data],{type:"text/csv;charset=utf-8"}));
  a.download="流量簿-"+todayRow().day+(nodes?"-节点":"-每日")+".csv";
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
};
function settings(target){
  if(!view)return;
  $("limit").value=view.limit;
  const rateList=$("rateList");rateList.replaceChildren();
  const nodes=new Map(view.nodes.filter(r=>r.kind!=="direct").map(r=>[r.node,r]));
  for(const name of Object.keys(view.rates))if(!nodes.has(name))nodes.set(name,{node:name});
  let focus=$("limit");
  nodes.forEach((r,name)=>{
    const label=document.createElement("label"),inp=document.createElement("input");
    label.className="editRate";label.textContent=name;
    inp.type="number";inp.min="0";inp.max="1000";inp.step="any";
    inp.dataset.node=name;inp.value=view.rates[name]??"";
    inp.placeholder=r.source==="手动"||!r.source?"自动":r.rate+"×";
    if(target===name)focus=inp;
    label.append(inp);rateList.append(label);
  });
  if(!nodes.size)rateList.textContent="有代理连接后可调整对应节点倍率。";
  $("config").showModal();focus.focus();
}
$("settings").onclick=$("setLimit").onclick=()=>settings();
$("how").onclick=()=>$("info").showModal();
$("exit").onclick=()=>$("quit").showModal();
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
async function post(action,obj){
  if(!view)throw Error();
  const r=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Meter-Token":view.token},body:JSON.stringify(obj)});
  if(!r.ok)throw Error();
}
$("form").onsubmit=async e=>{
  e.preventDefault();
  const rates=Object.create(null);
  $("rateList").querySelectorAll("input").forEach(i=>{if(i.value!=="")rates[i.dataset.node]=Number(i.value)});
  try{
    await post("settings",{limit:Number($("limit").value),rates});
    $("config").close();flash("设置已保存");refresh(true);
  }catch{window.alert("保存失败，请检查输入值和后台连接。")}
};
$("stop").onclick=async()=>{
  try{
    await post("quit",{});running=false;generation++;
    $("status").textContent="已退出";$("status").classList.add("off");
    $("quit").close();warn("流量簿已退出，统计已保存。双击 Start.cmd 可重新启动。");
    document.querySelectorAll("button,select,input").forEach(b=>b.disabled=true);
  }catch{window.alert("无法连接后台，请检查托盘图标。")}
};
async function refresh(force=false){
  if(!running||(!force&&busy))return;
  const id=++generation;
  busy=true;
  try{
    const q=new URLSearchParams({period:$("period").value,date:chosen});
    const response=await fetch("/api/status?"+q,{signal:AbortSignal.timeout(5000)});
    if(!response.ok)throw Error();
    const data=await response.json();
    if(id!==generation)return;
    view=data;render();
  }catch{
    if(id!==generation)return;
    $("status").classList.add("off");$("status").textContent="未连接";
    warn("本地监控暂不可用，显示的是上次读数。请检查流量簿是否运行。");
  }finally{if(id===generation)busy=false}
}
refresh();setInterval(()=>{if(!document.hidden)refresh()},1200);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh(true)});
