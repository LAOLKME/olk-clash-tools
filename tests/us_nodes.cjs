/* Run with Node 18+ from the repository root. No actual subscription is read. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('extensions/gpt-us.js','utf8');
const main = vm.runInNewContext("("+source+")");
const us = [
  '🇺🇸 新套餐-8','日本中转-美国03','美國 1','US01','us-02','U.S.A. Premium',
  'USA_VIP','ＵＳ１２','VIP | United States 17','美西旗舰','洛杉矶-新','紐約',
  'Seattle','us-west-02','Los Angeles 07','San-Francisco','纽约 3','SJC 2',
  'LA节点-美国-新套餐','纽约-0.5倍率','美国郊区-2倍率','USA-10倍率','美01'
];
const nonUS = [
  'Australia','Russia','RUS-2','AUS01','PLUS','VIP-Business','香港','日本',
  '🇨🇦 Seattle','🇦🇺 US01','英国','香港 BGP','北美区-加拿大','南美区-巴西',
  'USSR','普通线路','未知 10倍率','自动选择','备用-02'
];
const base = names=>({proxies:names.map(name=>({name})), 'proxy-groups':[{name:'常规代理'}],
  rules:['AND,((NETWORK,UDP),(DST-PORT,443)),REJECT-DROP','MATCH,常规代理']});
const v=main(base([...us,...nonUS,us[0]]));
const g=v['proxy-groups'][1];
assert.equal(g.name,'GPT 专用');
assert.equal(g.type,'select');
assert.deepEqual([...g.proxies].slice(0,-1).sort(),[...us].sort());
assert.equal(g.proxies.at(-1),'REJECT');
assert.deepEqual([...g.proxies].slice(0,3),['纽约-0.5倍率','美国郊区-2倍率','USA-10倍率']);
assert.equal(v.rules[0],base([]).rules[0]);
assert.equal(v.rules.at(-1),'MATCH,常规代理');
assert.equal(v.rules.length,8);
assert.equal(main(v)['proxy-groups'].length,2);
assert.equal(g.proxies.filter(x=>x==='REJECT').length,1);
assert.deepEqual(main(base(nonUS)),base(nonUS));
assert.deepEqual([...main(base(['美东-新编号-99']))['proxy-groups'][1].proxies],['美东-新编号-99','REJECT']);
const primary = {name:'🔰节点选择',type:'select',proxies:['Tokyo','US01']};
function grouped(...groups) {
  const c=base(['Tokyo','US01']);
  c['proxy-groups']=groups;
  return main(c)['proxy-groups'].at(-1).proxies;
}
assert.deepEqual([...grouped(primary)],['US01',primary.name,'REJECT']);
assert.deepEqual(primary.proxies,['Tokyo','US01']);
assert.deepEqual([...grouped({...primary,name:'🚀 節點選擇'})],['US01','🚀 節點選擇','REJECT']);
for(const groups of [[primary,{...primary,name:'节点选择'}],[{...primary,type:'url-test'}],
                     [{...primary,proxies:['GPT 专用']}],[primary,{name:'Nested',proxies:['GPT 专用']}]]){
  assert.deepEqual([...grouped(...groups)],['US01','REJECT']);
}
console.log('US filtering, primary selector linking, rename, fallback and order tests passed.');
