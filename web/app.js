"use strict";
const $ = id => document.getElementById(id);
let catalogs,language="en",numberFormat;
const fmt = n => numberFormat.format(n);
function t(key,values={}){
  const text=catalogs[language][key]??catalogs.en[key]??key;
  return text.replace(/\{(\w+)\}/g,(_,name)=>values[name]);
}
function applyLanguage(code){
  language=code==="zh-CN"?code:"en";
  document.documentElement.lang=language;
  numberFormat=new Intl.NumberFormat(language,{maximumFractionDigits:2});
  $("language").value=language;
  document.querySelectorAll("[data-i18n]").forEach(el=>el.textContent=t(el.dataset.i18n));
  document.querySelectorAll("[data-label]").forEach(el=>el.setAttribute("aria-label",t(el.dataset.label)));
  document.querySelectorAll("[data-tip]").forEach(el=>el.title=t(el.dataset.tip));
  lastTable="";
  $("probe").hidden=true;
  $("toast").hidden=true;
}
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
  if (s<60) return t("time.seconds",{n:s});
  const hours=s>=3600?t("time.hours",{n:Math.floor(s/3600)})+" ":"";
  return hours+t("time.minutes",{n:Math.floor(s/60)%60});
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
  box.textContent=t("time.ago",{n:60-i})+"\n"+(p?"↓ "+bytes(p[1])+"/s   ↑ "+bytes(p[0])+"/s":t("time.missing"));
  box.style.left=Math.max(0,Math.min(x+8,rect.width-box.offsetWidth))+"px";
};
$("trace").onpointerleave=()=>$("probe").hidden=true;

function render(){
  const v=view,d=todayRow(),today=v.today===d.day;
  $("status").classList.toggle("off",!!v.error);
  $("status").textContent=t(v.error?"page.waiting":"page.active");
  $("date").max=v.today;
  if(document.activeElement!==$("date"))$("date").value=d.day;
  $("prev").disabled=d.day<="2000-01-01";
  $("next").disabled=today;
  $("today").disabled=today;
  $("chargeTitle").textContent=t(today?"card.today":"card.day");
  const partial=v.retentionStart>d.day.slice(0,7)+"-01";
  $("monthLabel").textContent=t(partial?"card.partial":today?"card.month":"card.through");
  metric("cost",d.cost);metric("monthly",v.monthCost);
  $("monthly").title=t(partial?"card.partialTitle":"card.monthTitle",{value:bytes(v.monthBytes)});
  metric("raw",d.gpt);
  $("raw").title=t("card.transfer",{up:bytes(d.up),down:bytes(d.down)});
  metric("down",v.downSpeed,"/s");metric("up",v.upSpeed,"/s");
  const guard=today&&v.guard?.enabled;
  const limit=v.limit+(guard?v.guard.extra:0);
  const pct=limit?d.cost/(limit*10000):0;
  $("arc").setAttribute("stroke-dasharray",Math.min(100,pct)+" 100");
  $("arc").style.stroke=pct>=100?"#ffca75":"#66e5bf";
  $("percent").textContent=!v.limit?t("card.off"):(pct>=1000?"999+":pct>0&&pct<0.1?"<0.1":fmt(Math.floor(pct*10)/10))+"%";
  const caption=t(guard?"card.quota":v.guard?.enabled?"card.base":"card.alert");
  $("ringLabel").textContent=caption;
  $("dailyLimit").textContent=limit?caption+" · "+bytes(limit*1e6)+
    (guard&&v.guard.extra?" · "+t("card.added",{value:fmt(v.guard.extra)}):""):t("card.noAlerts");
  $("connections").textContent=t(v.active===1?"card.single":"card.connections",{n:fmt(v.active)});
  $("currentNode").textContent=v.liveNodes.join(" · ")||(v.error?t("page.offline"):t("card.idle"));
  $("currentNode").title=$("currentNode").textContent;
  warn(v.error||(!v.guard?.enabled&&pct>=100?t(today?"card.reached":"card.pastReached"):""));
  showGuard(v);
  renderExits();
  plot(v.timeline);
  renderTable();
}

// Exit checks are opt-in and scoped to this tab. Nothing goes to browser storage.
const exitCards=new Map();
let checking="",exitTimer=0,exitKey="";
function setupExits(){
  for(const id of ["domestic","primary","gpt"]){
    const el=$("exitTemplate").content.firstElementChild.cloneNode(true);
    const part=selector=>el.querySelector(selector);
    const item={id,el,title:part("h3"),badge:part(".exitBadge"),address:part(".exitAddress"),
      meta:part(".exitMeta"),note:part(".exitNote"),check:part(".exitCheck"),copy:part(".exitCopy")};
    exitCards.set(id,item);
    item.check.onclick=()=>checkExits(id);
    item.copy.onclick=async()=>{
      const address=item.data?.ip;
      if(!address||item.copy.hidden)return;
      try{
        await navigator.clipboard.writeText(address);
        flash(t("ip.copied"));
      }catch{
        const range=document.createRange();
        range.selectNodeContents(item.address);
        const selection=window.getSelection();
        selection.removeAllRanges();selection.addRange(range);
        flash(t("ip.copyManual"));
      }
    };
    $("exitCards").append(el);
  }
  $("checkExits").onclick=()=>checkExits("all");
  $("exitDetails").onclick=()=>$("exitHelp").showModal();
  $("exitSchedule").value="0";
  $("exitSchedule").onchange=()=>{
    clearInterval(exitTimer);
    const minutes=Number($("exitSchedule").value);
    if([15,30,60].includes(minutes)){
      exitTimer=setInterval(()=>{
        if(!document.hidden&&running&&!checking&&view&&!view.error)checkExits("all");
      },minutes*60000);
      flash(t("ip.scheduled",{minutes}));
    }
  };
  renderExits(true);
}
function exitLocation(data,route){
  let region=data.country;
  if(region){
    try{region=new Intl.DisplayNames([language],{type:"region"}).of(region)}catch{}
  }
  const local=route==="domestic"&&language==="en";
  const area=local?"":data.area;
  const org=local&&data.organization?data.organization:data.network;
  return [region,area!==region?area:"",org,data.asn?"AS"+data.asn:""].filter(Boolean).join(" · ")||t("ip.unknown");
}
function renderExits(force=false){
  const blocked=["blocked","manual"].includes(view?.guard?.state);
  const context=[language,!!view,blocked,checking,running,view?.token].join("|");
  if(!force&&context===exitKey)return;
  exitKey=context;
  $("checkExits").disabled=!running||!!checking||!view;
  $("checkExitsLabel").textContent=t(checking==="all"?"ip.checking":"ip.all");
  const regular=exitCards.get("primary")?.data;
  for(const item of exitCards.values()){
    const {id,el}=item,gpt=id==="gpt",locked=gpt&&blocked;
    if(locked)item.data=null;
    const pending=!locked&&(checking==="all"||checking===id);
    const data=item.data;
    const state=locked?"blocked":pending?"checking":data?.state||"idle";
    const ok=state==="ok";
    const label=t(id==="domestic"?"ip.domestic":gpt?"ip.gpt":"ip.primary");
    item.title.textContent=label;
    item.check.disabled=!!checking||!view||locked||!running;
    item.check.textContent=t("ip.check");
    item.check.setAttribute("aria-label",t("ip.checkOne",{label}));
    item.copy.hidden=!ok;
    item.copy.title=t("ip.copy",{label});
    item.copy.setAttribute("aria-label",item.copy.title);
    item.address.textContent=ok?data.ip:"—";
    item.address.classList.toggle("long",ok&&data.ip.includes(":"));
    const notes=[];
    let badge=t("ip."+state),tone="idle";
    if(ok){
      tone="ok";
      if(gpt){
        if(data.country==="US")badge=t("ip.us");
        else if(data.country){badge=t("ip.nonUS");tone="warn"}
        if(data.observed==="other"){notes.push(t("ip.other"));tone="warn"}
        if(data.observed==="matched")notes.push(t("ip.matched"));
        if(data.observed==="none")notes.push(t("ip.none"));
        if(regular?.ip===data.ip&&Math.abs(regular.at-data.at)<300000){
          const expected=data.following&&regular.following;
          notes.push(t(expected?"ip.expected":"ip.same"));
          if(!expected)tone="warn";
        }
      }
      if(data.changed){notes.unshift(t("ip.changed"));tone="warn"}
      item.meta.textContent=exitLocation(data,id);
    }else{
      if(["failed","unverified","mismatch","port","rule"].includes(state))tone="bad";
      item.meta.textContent=t(state==="idle"?(id==="domestic"?"ip.directHint":gpt?"ip.gptHint":"ip.primaryHint"):
        state==="checking"?"ip.checkingHint":state==="blocked"?"ip.blockedHint":"ip."+state+"Hint");
    }
    if(!pending&&!locked&&data?.at)notes.push(new Date(data.at).toLocaleTimeString(language,{hour12:false}));
    item.note.textContent=notes.join(" · ");
    item.badge.textContent=badge;
    el.dataset.tone=tone;
  }
}
async function checkExits(scope){
  if(checking||!view||!running)return;
  const token=view.token;
  checking=scope;
  $("exitMessage").hidden=true;
  renderExits(true);
  try{
    const result=await post("egress",{scope});
    if(!running||token!==view.token)return;
    const at=Date.now();
    for(const item of exitCards.values()){
      if(scope!=="all"&&scope!==item.id)continue;
      const data=result[item.id]||{state:"failed"};
      if(data.ip){
        data.changed=!!item.last&&item.last!==data.ip;
        item.last=data.ip;
      }
      item.data={...data,at,following:view.guard?.state==="following"};
    }
  }catch(e){
    $("exitMessage").textContent=e instanceof TypeError?t("ip.failedHint"):e.message||t("ip.failedHint");
    $("exitMessage").hidden=false;
  }finally{
    checking="";
    renderExits(true);
  }
}
function clearExits(){
  clearInterval(exitTimer);
  $("exitSchedule").value="0";
  $("exitMessage").hidden=true;
  for(const item of exitCards.values()){item.data=null;item.last=""}
  renderExits(true);
}

function showGuard(v){
  const g=v.guard;
  $("protection").hidden=!g||(!g.enabled&&!g.ownsSelection);
  if($("protection").hidden)return;
  $("guardActions").hidden=!g.enabled;
  $("pauseGuard").textContent=g.paused?t("guard.resume"):t("guard.pause");
  $("addQuota").disabled=g.extra>=1000000;
  const remaining=(v.limit+g.extra)*1e6-g.used;
  const follow=g.mode==="follow";
  let title=t(follow?"guard.followArmed":"guard.armed"),note=t("guard.left",{value:bytes(Math.max(0,remaining))}),tone="normal";
  if(v.error||g.state==="checking"){
    title=t("guard.waiting");
    note=g.ownsSelection?t("guard.reconnect"):t("guard.retry");
    tone="caution";
  }else if(g.state==="error"){
    title=t("guard.error");note=t("guard.retryError",{reason:g.message});tone="caution";
  }else if(g.state==="manual"){
    title=t("guard.manual");note=t("guard.manualNote");tone="caution";
  }else if(g.state==="following"){
    title=t("guard.following");note=t("guard.followNote",{node:g.followNode});
  }else if(g.state==="blocked"){
    title=t("guard.blocked");note=t("guard.blockedNote");tone="blocked";
  }else if(g.paused){
    title=t("guard.paused");note=t("guard.pausedNote");tone="caution";
  }else if(remaining<=(v.limit+g.extra)*2e5){
    title=t(follow?"guard.followNear":"guard.near");tone="caution";
  }
  $("protection").dataset.tone=tone;
  $("guardTitle").textContent=title;
  if($("guardNote").textContent!==note)$("guardNote").textContent=note;
}

function renderTable(){
  if(!view)return;
  const nodes=mode==="nodes",f=$("filter").value,d=todayRow();
  $("period").hidden=nodes;
  $("filter").hidden=!nodes;
  $("nodesTab").classList.toggle("on",nodes);
  $("daysTab").classList.toggle("on",!nodes);
  $("duration").textContent=nodes?t("table.coverage",{duration:elapsed(d.seconds),total:bytes(d.total)}):
    t("table.through",{date:d.day});
  $("gap").textContent=nodes?t("table.gap",{value:bytes(d.unassigned)}):t("table.running");
  const columns=nodes?["node","kind","rate","up","down","total","cost"]:
    ["date","duration","gpt","gptCost","other","direct","unassigned"];
  currentTitles=columns.map(key=>t("table."+key));
  const list=nodes?view.nodes.filter(n=>f==="all"||n.kind===f):view.days.slice().reverse();
  currentRows=list.map(r=>nodes?
    [r.node,t("type."+r.kind),r.rate, r.up,r.down,r.up+r.down,r.cost]:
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
      }else if(j===1)cell.textContent=v?elapsed(v):t("time.missing");
      else if(nodes&&j===2){
        if(r.kind==="direct")cell.textContent="—";
        else{
          const b=document.createElement("button");
          b.className="rate"; b.textContent=String(v)+"×"+(r.source==="default"?" *":"");
          b.title=t("rate.edit",{source:t("rate."+r.source)}); b.onclick=()=>settings(r.node);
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
    c.textContent=d.seconds?t("table.noTraffic"):d.day<view.retentionStart?t("table.expired"):t("table.noData");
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
  const title=currentTitles.map((name,i)=>i>=(nodes?3:2)?name+" (B)":!nodes&&i===1?name+" ("+t("table.seconds")+")":name);
  const data=[title,...currentRows].map(row=>row.map(csv).join(",")).join("\r\n");
  const a=document.createElement("a");
  a.href=URL.createObjectURL(new Blob(["\ufeff"+data],{type:"text/csv;charset=utf-8"}));
  a.download=t("table.csv")+"-"+todayRow().day+"-"+t(nodes?"table.csvNodes":"table.csvDays")+".csv";
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
};
function savedMode(){
  return view.guard?.mode||(view.guard?.enabled?"block":"alert");
}
function settings(target){
  if(!view)return;
  $("limit").value=view.limit;
  $("form").elements.namedItem("guardMode").value=savedMode();
  $("guardMode").disabled=!view.guard;
  loadRoutingScript();
  updateGuardForm();
  const rateList=$("rateList");rateList.replaceChildren();
  const nodes=new Map(view.nodes.filter(r=>r.kind!=="direct").map(r=>[r.node,r]));
  for(const name of Object.keys(view.rates))if(!nodes.has(name))nodes.set(name,{node:name});
  let focus=$("limit");
  nodes.forEach((r,name)=>{
    const label=document.createElement("label"),inp=document.createElement("input");
    label.className="editRate";label.textContent=name;
    inp.type="number";inp.min="0";inp.max="1000";inp.step="any";
    inp.dataset.node=name;inp.value=view.rates[name]??"";
    inp.placeholder=r.source==="manual"||!r.source?t("rate.auto"):r.rate+"×";
    if(target===name)focus=inp;
    label.append(inp);rateList.append(label);
  });
  if(!nodes.size)rateList.textContent=t("rate.wait");
  $("config").showModal();focus.focus();
}
function updateGuardForm(){
  const mode=$("form").elements.namedItem("guardMode").value;
  $("limit").min=mode==="alert"?"0":"1";
  $("guardHint").textContent=t(mode==="follow"?"settings.followHint":mode==="block"?"settings.guardHint":"settings.alertHint");
  $("guardError").hidden=true;
  $("saveSettings").textContent=mode!=="alert"&&mode!==savedMode()?t("settings.enable"):t("settings.save");
}
$("guardMode").onchange=updateGuardForm;
let scriptRequest=0;
function showScript(visible){
  $("scriptText").hidden=!visible;
  $("toggleScript").setAttribute("aria-expanded",String(visible));
  $("toggleScript").textContent=t(visible?"settings.hide":"settings.view");
}
function scriptStatus(key,failed=false){
  $("copyStatus").textContent=t(key);
  $("copyStatus").classList.toggle("failed",failed);
  $("copyStatus").hidden=false;
}
async function loadRoutingScript(){
  // Load before the click so clipboard access stays inside the user gesture.
  const request=++scriptRequest;
  $("copyStatus").hidden=true;
  $("copyScript").disabled=$("toggleScript").disabled=true;
  $("scriptText").value="";
  showScript(false);
  try{
    const r=await fetch("/gpt-us.js",{cache:"no-store",signal:AbortSignal.timeout(5000)});
    if(!r.ok)throw Error();
    const source=await r.text();
    if(request!==scriptRequest)return;
    if(!source.trim())throw Error();
    $("scriptText").value=source;
    $("copyScript").disabled=$("toggleScript").disabled=false;
  }catch{
    if(request===scriptRequest)scriptStatus("settings.loadFailed",true);
  }
}
$("toggleScript").onclick=()=>{
  $("copyStatus").hidden=true;
  showScript($("scriptText").hidden);
};
$("copyScript").onclick=async()=>{
  const request=scriptRequest;
  const field=$("scriptText");
  if(!field.value)return;
  try{
    await navigator.clipboard.writeText(field.value);
    if(request===scriptRequest)scriptStatus("settings.copied");
  }catch{
    if(request!==scriptRequest||!$("config").open)return;
    showScript(true);
    field.focus();
    field.select();
    scriptStatus("settings.copyFailed",true);
  }
};
function openQuotaSettings(){
  if(!view||location.hash!=="#quota-settings"||document.querySelector("dialog[open]"))return;
  history.replaceState(null,"",location.pathname+location.search);
  settings();
}
window.addEventListener("hashchange",openQuotaSettings);
$("settings").onclick=$("setLimit").onclick=()=>settings();
$("how").onclick=()=>$("info").showModal();
$("exit").onclick=()=>$("quit").showModal();
document.querySelectorAll(".close").forEach(b=>b.onclick=()=>b.closest("dialog").close());
async function post(action,obj){
  if(!view)throw Error(t("error.notReady"));
  const r=await fetch("/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Meter-Token":view.token},body:JSON.stringify(obj)});
  const data=await r.json();
  if(!r.ok)throw Error(data.error||t("error.retry"));
  return data;
}

let diskInfo, diskBusy=false, diskRequest=0, pendingConfirmation=null;
function diskMessage(text, error=false){
  $("storageStatus").textContent=text;
  $("storageStatus").hidden=!text;
  $("storageStatus").classList.toggle("failed",error);
}
function showCutoff(){
  if(!diskInfo)return;
  const choice=diskInfo.options.find(item=>item.keep===Number($("keep").value));
  $("applyKeep").disabled=choice.keep===diskInfo.keep;
  $("keepHint").textContent=t("storage.start",{date:choice.start})+" "+
    (choice.expired?t("storage.expires",{n:choice.expired}):t("storage.auto"));
}
function showDisk(data, reset){
  diskInfo=data;
  $("diskTotal").textContent=bytes(data.total);
  const sizes=[data.files.main,data.files.wal,data.files.shm];
  for(const [i,key] of ["Main","Wal","Shm"].entries()){
    $("disk"+key).textContent=bytes(sizes[i]);
    $("disk"+key).title=fmt(sizes[i])+" B";
    document.querySelectorAll(".diskBar i")[i].style.width=(100*sizes[i]/(data.total||1))+"%";
  }
  const range=data.last===data.first?data.first:data.first+" – "+data.last;
  $("diskDates").textContent=data.count?t("storage.days",{n:data.count,range}):t("storage.empty");
  $("backups").textContent=data.backupCount?
    t("storage.files",{n:data.backupCount,size:bytes(data.backupBytes)}):t("storage.noFiles");
  $("backups").title=data.latest||"";
  $("openBackups").hidden=!data.backupCount;
  if(reset)$("keep").value=String(data.keep);
  showCutoff();
}
async function loadDisk(reset=false){
  const request=++diskRequest;
  try{
    const r=await fetch("/api/storage",{signal:AbortSignal.timeout(5000)});
    if(!r.ok)throw Error();
    const data=await r.json();
    if(request!==diskRequest||!$("storage").open)return;
    showDisk(data,reset||!diskInfo);
    $("storageControls").disabled=diskBusy;
  }catch{
    if(request===diskRequest&&$("storage").open){
      $("storageControls").disabled=true;
      diskMessage(t("storage.loadError"),true);
    }
  }
}
$("storageButton").onclick=()=>{
  diskInfo=null;
  diskMessage("");
  $("storageControls").disabled=true;
  $("storage").showModal();
  loadDisk(true);
};
$("storage").onclose=()=>{diskRequest++};
$("storage").oncancel=e=>{if(diskBusy)e.preventDefault()};
setInterval(()=>{
  if($("storage").open&&!document.hidden&&!diskBusy&&!$("storageConfirm").open)loadDisk();
},5000);
async function manage(action, body={}){
  if(diskBusy||!diskInfo)return;
  diskBusy=true;
  diskRequest++;
  $("storageControls").disabled=true;
  $("storage").querySelector(".close").disabled=true;
  diskMessage(t("storage.busy"));
  try{
    const result=await post(action,body);
    if(action==="backup")diskMessage(t("storage.backedUp",{name:result.filename}));
    if(action==="folder")diskMessage(t("storage.opened"));
    if(action==="compact"){
      const amount=result.before-result.after;
      diskMessage(result.busy?t("storage.locked"):
        amount>0?t("storage.freed",{amount:bytes(amount)}):t("storage.noSpace"));
    }
    if(action==="retention")diskMessage(t("storage.kept",{keep:body.keep,n:result.removed}));
    if(action==="clear")diskMessage(t("storage.cleared"));
    refresh(true);
  }catch(e){
    diskMessage(e.message||t("error.retry"),true);
  }finally{
    await loadDisk(action==="retention");
    diskBusy=false;
    $("storageControls").disabled=!diskInfo;
    $("storage").querySelector(".close").disabled=false;
  }
}
function confirmAction(title,text,label,operation){
  $("confirmTitle").textContent=title;
  $("confirmText").textContent=text;
  $("confirmAction").textContent=label;
  pendingConfirmation=operation;
  $("storageConfirm").showModal();
}
$("confirmAction").onclick=()=>{
  const operation=pendingConfirmation;
  pendingConfirmation=null;
  $("storageConfirm").close();
  if(operation)operation();
};
$("storageConfirm").onclose=()=>{pendingConfirmation=null};
$("keep").onchange=showCutoff;
$("applyKeep").onclick=()=>{
  const option=diskInfo.options.find(item=>item.keep===Number($("keep").value));
  if(!option.expired)return manage("retention",{keep:option.keep});
  confirmAction(t("storage.shorten"),t("storage.shortenHelp",{date:option.start,n:option.expired}),
    t("storage.remove"),()=>manage("retention",{keep:option.keep,confirm:true}));
};
$("backup").onclick=()=>manage("backup");
$("openBackups").onclick=()=>manage("folder");
$("compact").onclick=()=>manage("compact");
$("clear").onclick=()=>confirmAction(t("storage.confirm"),t("storage.confirmHelp"),
  t("button.clear"),()=>manage("clear",{confirm:"CLEAR_HISTORY"}));
$("form").onsubmit=e=>{
  e.preventDefault();
  const rates=Object.create(null);
  $("rateList").querySelectorAll("input").forEach(i=>{if(i.value!=="")rates[i.dataset.node]=Number(i.value)});
  const mode=$("form").elements.namedItem("guardMode").value;
  const body={limit:Number($("limit").value),rates,mode,guard:mode!=="alert"};
  if(body.guard&&mode!==savedMode()){
    const follow=mode==="follow";
    body.confirm=follow?"ENABLE_GPT_FOLLOW":"ENABLE_GPT_GUARD";
    return confirmAction(t(follow?"guard.confirmFollow":"guard.confirm"),
      t(follow?"guard.confirmFollowHelp":"guard.confirmHelp",{value:fmt(body.limit)}),
      t("guard.enable"),()=>saveSettings(body));
  }
  saveSettings(body);
};
async function saveSettings(body){
  $("saveSettings").disabled=true;
  $("guardError").hidden=true;
  try{
    await post("settings",body);
    $("config").close();flash(t("settings.saved"));refresh(true);
  }catch(e){
    $("guardError").textContent=t("settings.error",{reason:e.message});
    $("guardError").hidden=false;
    $("guardError").scrollIntoView({block:"nearest"});
  }finally{$("saveSettings").disabled=false}
}
$("pauseGuard").onclick=()=>{
  const resume=view.guard.paused,day=view.today;
  confirmAction(resume?t("guard.resumeTitle"):t("guard.pauseTitle"),
    resume?t(view.guard.mode==="follow"?"guard.resumeFollowHelp":"guard.resumeHelp"):t("guard.pauseHelp"),
    resume?t("guard.resume"):t("guard.pause"),async()=>{
      try{
        await post("guard",{action:resume?"resume":"pause",day});
        refresh(true);
      }catch(e){flash(e.message)}
    });
};
function quotaPreview(){
  const g=view.guard,amount=Number($("extraMB").value),limit=view.limit+g.extra;
  $("quotaInfo").textContent=t("quota.info",{limit:fmt(limit),used:fmt(g.used/1e6)});
  $("afterExtra").textContent=t("quota.after",{limit:fmt(limit+amount)})+" "+
    t(g.paused?"quota.paused":(limit+amount)*1e6<=g.used?"quota.low":"quota.restore");
}
$("addQuota").onclick=()=>{
  const g=view.guard;
  $("quota").dataset.day=view.today;
  $("quotaError").hidden=true;
  $("extraMB").max=String(1000000-g.extra);
  $("extraMB").value=Math.min(1000000-g.extra,Math.max(100,Math.floor(g.used/1e6)-view.limit-g.extra+100));
  quotaPreview();
  $("quota").showModal();$("extraMB").select();
};
$("extraMB").oninput=quotaPreview;
$("quotaForm").onsubmit=async e=>{
  e.preventDefault();
  $("applyExtra").disabled=true;
  try{
    const amount=Number($("extraMB").value);
    await post("guard",{action:"extra",amount,day:$("quota").dataset.day});
    $("quota").close();flash(t("quota.added",{amount:fmt(amount)}));refresh(true);
  }catch(e){
    $("quotaError").textContent=e.message;
    $("quotaError").hidden=false;
  }finally{$("applyExtra").disabled=false}
};
$("stop").onclick=async()=>{
  try{
    await post("quit",{});running=false;generation++;
    clearExits();
    $("protection").hidden=true;
    $("status").textContent=t("page.stopped");$("status").classList.add("off");
    $("quit").close();warn(t("page.stoppedNote"));
    document.querySelectorAll("button,select,input").forEach(b=>b.disabled=true);
  }catch{window.alert(t("page.noTray"))}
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
    if(data.language!==language&&!document.querySelector("dialog[open]"))applyLanguage(data.language);
    if(view&&view.token!==data.token)clearExits();
    view=data;
    $("language").disabled=false;
    render();
    openQuotaSettings();
  }catch{
    if(id!==generation)return;
    $("status").classList.add("off");$("status").textContent=t("page.offline");
    warn(t("page.unreachable"));
  }finally{if(id===generation)busy=false}
}
$("language").onchange=async()=>{
  const code=$("language").value;
  $("language").disabled=true;
  try{
    await post("language",{language:code});
    await refresh(true);
  }catch{
    $("language").value=language;
    flash(t("page.languageError"));
  }finally{$("language").disabled=false}
};
async function start(){
  try{
    const response=await fetch("/api/locales",{signal:AbortSignal.timeout(5000)});
    if(!response.ok)throw Error();
    catalogs=await response.json();
    applyLanguage("en");
    setupExits();
  }catch{
    warn("Cannot load languages. Restart Traffic Meter and refresh this tab.");
    setTimeout(start,3000);
    return;
  }
  refresh();
  setInterval(()=>{if(!document.hidden)refresh()},1200);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh(true)});
}
start();
