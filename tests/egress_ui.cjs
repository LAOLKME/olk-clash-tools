/* Dashboard behavior with synthetic responses, a fake clock and no network. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync("web/app.js","utf8").replace(/start\(\);\s*$/, "");
const html = fs.readFileSync("web/index.html","utf8");
const dictionaries = Object.fromEntries(["en","zh-CN"].map(lang =>
  [lang, JSON.parse(fs.readFileSync("locales/"+lang+".json","utf8"))]));

function mockNode() {
  const parts=new Map();
  return {
    dataset:{}, children:[], classList:{toggle(){}}, append(node){this.children.push(node)},
    setAttribute(name,value){this[name]=value},
    querySelector(selector){
      assert.ok(html.includes(selector.startsWith(".")?'class="'+selector.slice(1)+'"':"<"+selector+">"));
      if(!parts.has(selector))parts.set(selector,mockNode());
      return parts.get(selector);
    }
  };
}

async function test(lang) {
  const entries=new Map();
  const el=id=>{
    if(!entries.has(id))entries.set(id,mockNode());
    return entries.get(id);
  };
  el("exitTemplate").content={firstElementChild:{cloneNode:mockNode}};
  const catalog=dictionaries[lang], calls=[];
  let copied, timer;
  const regular={state:"ok",ip:"192.0.2.1",country:"US",network:"Fixture"};
  const results={
    primary:regular, domestic:{state:"failed"},
    gpt:{...regular,observed:"matched"}
  };
  const context=vm.createContext({
    document:{getElementById:el,querySelectorAll:()=>[],hidden:false},window:{addEventListener(){}},
    navigator:{clipboard:{writeText:async text=>{copied=text}}},
    setInterval(callback,ms){
      if(ms===5000)return 2; // Existing storage panel refresh.
      timer={callback,ms};return 1;
    },clearInterval(id){if(id===1)timer=null},
    clearTimeout(){},setTimeout(){},dictionaries,lang,
    fetch:async(url,request)=>{
      assert.equal(url,"/api/egress");
      assert.equal(request.method,"POST");
      const {scope}=JSON.parse(request.body);
      calls.push(scope);
      return {ok:true,json:async()=>scope==="all"?results:{[scope]:results[scope]}};
    }
  });
  const run=js=>vm.runInContext(js,context);
  run(source);
  run('catalogs=dictionaries;language=lang;view={token:"fixture",guard:{state:"armed"}};setupExits()');
  const [domestic,primary,gpt]=el("exitCards").children;
  assert.equal(el("exitSchedule").value,"0");
  assert.equal(gpt.querySelector("h3").textContent,catalog["ip.gpt"]);
  assert.equal(calls.length,0);
  assert.equal(timer,undefined);
  await el("checkExits").onclick();
  assert.deepEqual(calls,["all"]);
  assert.equal(domestic.dataset.tone,"bad");
  assert.equal(primary.dataset.tone,"ok");
  assert.equal(gpt.dataset.tone,"warn");
  assert.ok(gpt.querySelector(".exitNote").textContent.includes(catalog["ip.same"]));
  await primary.querySelector(".exitCopy").onclick();
  assert.equal(copied,regular.ip);
  run('view.guard.state="following"');
  await el("checkExits").onclick();
  assert.equal(gpt.dataset.tone,"ok");
  assert.ok(gpt.querySelector(".exitNote").textContent.includes(catalog["ip.expected"]));
  results.gpt={...regular,ip:"2001:db8::123",country:"JP",observed:"other"};
  await gpt.querySelector(".exitCheck").onclick();
  assert.equal(calls.at(-1),"gpt");
  assert.equal(gpt.querySelector(".exitBadge").textContent,catalog["ip.nonUS"]);
  for(const key of ["ip.changed","ip.other"])
    assert.ok(gpt.querySelector(".exitNote").textContent.includes(catalog[key]));
  run('view.guard.state="blocked";renderExits()');
  assert.equal(gpt.querySelector(".exitBadge").textContent,catalog["ip.blocked"]);
  assert.equal(gpt.querySelector(".exitAddress").textContent,"—");
  assert.equal(gpt.querySelector(".exitCopy").hidden,true);
  assert.equal(gpt.querySelector(".exitCheck").disabled,true);
  el("exitSchedule").value="15";
  el("exitSchedule").onchange();
  assert.equal(timer.ms,900000);
  context.document.hidden=true;
  timer.callback();
  assert.equal(calls.length,3);
  context.document.hidden=false;
  timer.callback();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(calls.length,4);
  assert.equal(gpt.querySelector(".exitCopy").hidden,true);
  run("clearExits()");
  assert.equal(timer,null);
  assert.equal(primary.querySelector(".exitAddress").textContent,"—");
  assert.equal(el("exitSchedule").value,"0");
}
(async()=>{
  for(const lang of Object.keys(dictionaries))await test(lang);
  console.log("Exit checks passed in both languages.");
})().catch(e=>{console.error(e);process.exitCode=1});
