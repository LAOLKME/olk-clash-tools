function main(config, profileName) {
  var group = "GPT 专用";
  var groups = config["proxy-groups"] || [];
  var nodes = config.proxies || [];
  var rules = config.rules || [];
  if (!rules.length) return config;
  for (var i = 0; i < groups.length; i++) {
    if (groups[i].name === group) return config;
  }

  // 每次重载订阅时重新识别地区。节点编号、套餐、协议和倍率均不影响入选。
  function isUS(name) {
    var s = name.replace(/[！-～]/g, function (ch) {
      return String.fromCharCode(ch.charCodeAt(0) - 65248);
    }).replace(/[\u200b-\u200d\ufeff]/g, "").toUpperCase();
    if (/🇺🇸/.test(s)) return true;
    // 明确标有其他国家或地区旗帜时，不用城市名推断。
    if (/\ud83c[\udde6-\uddff]\ud83c[\udde6-\uddff]/.test(s)) return false;
    if (/美[国國]|(^|[^南北欧歐拉])美(?:[东東西南北区區线線服]|[节節][点點]|[-_ ]*\d)/.test(s)) return true;
    if (/(^|[^A-Z])(?:U[. -]?S(?:[. -]?A)?|UNITED[\s_-]*STATES)(?=$|[^A-Z])/.test(s)) return true;
    if (/洛杉[矶磯]|[纽紐][约約]|西雅[图圖]|[旧舊]金山|三[藩番]市|[圣聖]何塞|[圣聖]荷西|芝加哥|[达達]拉斯|拉斯[维維]加斯|[迈邁]阿密|波士[顿頓]|[华華]盛[顿頓]|[亚亞]特[兰蘭]大/.test(s)) return true;
    return /(^|[^A-Z])(?:LOS[\s_-]*ANGELES|NEW[\s_-]*YORK|SEATTLE|SAN[\s_-]*(?:FRANCISCO|JOSE)|CHICAGO|DALLAS|LAS[\s_-]*VEGAS|MIAMI|BOSTON|WASHINGTON[\s_-]*D\.?C|ATLANTA|LAX|SFO|SJC|NYC|JFK|DFW|IAD|ORD)(?=$|[^A-Z])/.test(s);
  }

  var candidates = [];
  var choices = [];
  for (var j = 0; j < nodes.length; j++) {
    var name = nodes[j].name || "";
    if (!isUS(name)) continue;
    var match = name.match(/(\d+(?:\.\d+)?)\s*倍率/);
    candidates.push({name: name, rate: match ? Number(match[1]) : Infinity, order: j});
  }

  // 有倍率的从低到高，同倍率及未标倍率的保留订阅原顺序。
  candidates.sort(function (a, b) {
    return a.rate === b.rate ? a.order - b.order : a.rate - b.rate;
  });
  for (var k = 0; k < candidates.length; k++) {
    if (choices.indexOf(candidates[k].name) < 0) choices.push(candidates[k].name);
  }
  // 若未来订阅没有匹配项，沿用订阅原规则，避免生成空组。
  if (!choices.length) return config;
  groups.push({name: group, type: "select", proxies: choices});
  config["proxy-groups"] = groups;

  // 保留原有的 GPT 域名范围和 v2 首条 UDP 443 限制。
  var domains = [
    "chatgpt.com", "openai.com", "oaistatic.com",
    "oaiusercontent.com", "oaistatsig.com"
  ];
  var extra = [];
  for (var d = 0; d < domains.length; d++) {
    extra.push("DOMAIN-SUFFIX," + domains[d] + "," + group);
  }
  extra.push("DOMAIN,cdn.openaimerge.com," + group);
  var first = String(rules[0]).replace(/\s/g, "").toUpperCase();
  var pos = first === "AND,((NETWORK,UDP),(DST-PORT,443)),REJECT-DROP" ? 1 : 0;
  config.rules = rules.slice(0, pos).concat(extra, rules.slice(pos));
  return config;
}
