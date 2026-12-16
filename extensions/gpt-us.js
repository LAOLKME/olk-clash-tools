function main(config, profileName) {
  var group = "GPT 专用";
  var groups = config["proxy-groups"] || [];
  var nodes = config.proxies || [];
  var rules = config.rules || [];
  if (!rules.length) return config;
  for (var i = 0; i < groups.length; i++) {
    if (groups[i].name === group) return config;
  }

  // Match regions on every refresh, regardless of plan, protocol, number or multiplier.
  function isUS(name) {
    var s = name.replace(/[！-～]/g, function (ch) {
      return String.fromCharCode(ch.charCodeAt(0) - 65248);
    }).replace(/[\u200b-\u200d\ufeff]/g, "").toUpperCase();
    if (/🇺🇸/.test(s)) return true;
    // An explicit non-US flag takes precedence over city names.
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

  // Sort by multiplier. Keep the provider's order for ties and unlabeled nodes.
  candidates.sort(function (a, b) {
    return a.rate === b.rate ? a.order - b.order : a.rate - b.rate;
  });
  for (var k = 0; k < candidates.length; k++) {
    if (choices.indexOf(candidates[k].name) < 0) choices.push(candidates[k].name);
  }
  // Leave the original rules intact if no US node matches.
  if (!choices.length) return config;
  // Link a unique primary selector so it can route GPT traffic at the limit.
  // Never make it the first choice or create a reference back to this group.
  var primary = [];
  for (var g = 0; g < groups.length; g++) {
    var candidate = groups[g];
    if (candidate.type === "select" &&
        /^[^A-Za-z0-9\u3400-\u9fff]*(?:节点选择|節點選擇)\s*$/.test(candidate.name || "")) {
      primary.push(candidate.name);
    }
  }
  var referenced = groups.some(function (entry) {
    return (entry.proxies || []).indexOf(group) !== -1;
  });
  if (primary.length === 1 && !referenced && choices.indexOf(primary[0]) < 0) choices.push(primary[0]);
  // Keep REJECT last so it never becomes the initial selection.
  choices.push("REJECT");
  groups.push({name: group, type: "select", proxies: choices});
  config["proxy-groups"] = groups;

  // Preserve the provider's leading UDP 443 restriction.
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
