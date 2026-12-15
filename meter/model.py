"""Count deltas in memory; only local-day aggregates are persisted."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import math
import re
import sqlite3

GPT_GROUP = "GPT 专用"
RATE = re.compile(r"(?<![\d.])(\d{1,4}(?:\.\d+)?)\s*倍率")
DAY_MB = 1000  # decimal MB of estimated GPT quota
DIRECT = {"DIRECT", "COMPATIBLE", "REJECT", "REJECT-DROP", "PASS"}


def multiplier(name, overrides):
    if name in overrides:
        return overrides[name], "手动"
    match = RATE.search(name)
    if match:
        return float(match[1]), "节点名称"
    return 1.0, "默认"


def category(chains):
    if not chains or not isinstance(chains, list) or not isinstance(chains[0], str):
        return None
    node = chains[0].strip()
    if node.upper() in DIRECT:
        return ("direct", "DIRECT")
    if not node or len(node) > 512:
        return None
    return ("gpt" if GPT_GROUP in chains else "proxy", node)


class CounterDelta:
    """One snapshot is a baseline, never assume an existing connection started today."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = {}
        self.totals = None
        self.last = None

    def step(self, data, now):
        totals = (int(data["uploadTotal"]), int(data["downloadTotal"]))
        old = self.totals
        baseline = (old is None or now - self.last > 5 or now <= self.last
                    or any(current < past for current, past in zip(totals, old)))
        elapsed = 0.0 if baseline else now - self.last
        delta = defaultdict(lambda: [0, 0])
        live = Counter()
        current = {}
        for item in data["connections"] or ():
            key = category(item.get("chains"))
            uid = item.get("id")
            if not key or not uid or uid in current:
                continue
            values = (int(item["upload"]), int(item["download"]))
            current[uid] = values
            live[key] += 1
            if baseline:
                continue
            before = self.previous.get(uid, (0, 0))
            for index, value in enumerate(values):
                if value > before[index]:
                    delta[key][index] += value - before[index]
        self.previous, self.totals, self.last = current, totals, now
        totals_delta = (0, 0) if baseline else tuple(a - b for a, b in zip(totals, old))
        return elapsed, totals_delta, dict(delta), live


class Store:
    """Use under a single application lock. WAL commits are batched by the owner."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS usage (
              day TEXT, kind TEXT, node TEXT, up INTEGER, down INTEGER,
              PRIMARY KEY(day,kind,node)
            );
            CREATE TABLE IF NOT EXISTS days (
              day TEXT PRIMARY KEY, up INTEGER, down INTEGER, seconds REAL, warned INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS rates (node TEXT PRIMARY KEY, rate REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS prefs (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
        """)
        self.limit = dict(self.db.execute("SELECT key,value FROM prefs")).get("limit", DAY_MB)
        self.rates = dict(self.db.execute("SELECT node,rate FROM rates"))
        self.pending = defaultdict(Counter)
        self.coverage = defaultdict(Counter)

    def add(self, day, elapsed, totals, delta):
        if elapsed <= 0:
            return
        self.coverage[day].update(up=totals[0], down=totals[1], seconds=elapsed)
        for (kind, node), (up, down) in delta.items():
            if up or down:
                self.pending[day, kind, node].update(up=up, down=down)

    def flush(self):
        with self.db:
            self.db.executemany(
                """INSERT INTO usage VALUES(?,?,?,?,?) ON CONFLICT(day,kind,node) DO UPDATE SET
                    up=up+excluded.up, down=down+excluded.down""",
                [(*key, v["up"], v["down"]) for key, v in self.pending.items()])
            self.db.executemany(
                """INSERT INTO days(day,up,down,seconds) VALUES(?,?,?,?) ON CONFLICT(day) DO UPDATE SET
                    up=up+excluded.up, down=down+excluded.down, seconds=seconds+excluded.seconds""",
                [(day, v["up"], v["down"], v["seconds"]) for day, v in self.coverage.items()])
        self.pending.clear()
        self.coverage.clear()

    def close(self):
        self.flush()
        self.db.close()

    def configure(self, limit, rates):
        if type(limit) is not int or not 0 <= limit <= 1_000_000:
            raise ValueError("提醒值必须是 0 至 1000000 之间的整数")
        if not isinstance(rates, dict) or len(rates) > 2000:
            raise ValueError("倍率设置无效")
        for key, rate in rates.items():
            if (not isinstance(key, str) or not 1 <= len(key) <= 512 or
                    type(rate) not in (float, int) or not math.isfinite(rate) or not 0 <= rate <= 1000):
                raise ValueError("倍率应在 0 到 1000 之间")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO prefs VALUES ('limit',?)", (limit,))
            self.db.execute("DELETE FROM rates")
            self.db.executemany("INSERT INTO rates VALUES(?,?)", rates.items())
        self.limit, self.rates = limit, dict(rates)

    def rows(self, start, end):
        values = {}
        sql = "SELECT day,kind,node,up,down FROM usage WHERE day BETWEEN ? AND ?"
        for day, kind, node, up, down in self.db.execute(sql, (start, end)):
            values[day, kind, node] = [up, down]
        for key, pending in self.pending.items():
            if start <= key[0] <= end:
                row = values.setdefault(key, [0, 0])
                row[0] += pending["up"]
                row[1] += pending["down"]
        for (day, kind, node), (up, down) in sorted(values.items()):
            rate, source = (0, "直连") if kind == "direct" else multiplier(node, self.rates)
            yield dict(day=day, kind=kind, node=node, up=up, down=down, rate=rate,
                       source=source, cost=round((up + down) * rate))

    def warning(self, day):
        if not self.limit:
            return None
        row = self.db.execute("SELECT warned FROM days WHERE day=?", (day,)).fetchone()
        if row and row[0]:
            return None
        charge = sum(r["cost"] for r in self.rows(day, day) if r["kind"] == "gpt")
        if charge < self.limit * 1_000_000:
            return None
        self.flush()
        with self.db:
            self.db.execute("UPDATE days SET warned=1 WHERE day=?", (day,))
        return f"今日 GPT 预估已扣 {charge / 1_000_000:,.1f} MB，已达到 {self.limit:,} MB 提醒值。"

    def report(self, selected, period, live):
        end = selected.isoformat()
        start = (selected - timedelta(days=period-1)).isoformat()
        month = selected.replace(day=1).isoformat()
        days = {}
        for offset in reversed(range(period)):
            d = (selected - timedelta(days=offset)).isoformat()
            days[d] = dict(day=d, gpt=0, proxy=0, direct=0, cost=0, otherCost=0,
                           seconds=0, total=0, up=0, down=0, unassigned=0)
        for d, up, down, seconds in self.db.execute(
                "SELECT day,up,down,seconds FROM days WHERE day BETWEEN ? AND ?", (start,end)):
            days[d].update(seconds=seconds, total=up+down)
        for d, rec in self.coverage.items():
            if d in days:
                days[d]["total"] += rec["up"] + rec["down"]
                days[d]["seconds"] += rec["seconds"]
        month_cost = month_bytes = 0
        nodes = []
        remaining = dict(live)
        for r in self.rows(min(month, start), end):
            d, kind = r["day"], r["kind"]
            size = r["up"] + r["down"]
            if d >= month and kind == "gpt":
                month_cost += r["cost"]
                month_bytes += size
            if d in days:
                day = days[d]
                day[kind] += size
                if kind == "gpt":
                    day["cost"] += r["cost"]
                    day["up"] += r["up"]
                    day["down"] += r["down"]
                elif kind == "proxy":
                    day["otherCost"] += r["cost"]
            if d == end:
                r["active"] = remaining.pop((kind, r["node"]), 0)
                nodes.append(r)
        for (kind, node), active in remaining.items():
            rate, source = (0, "直连") if kind == "direct" else multiplier(node, self.rates)
            nodes.append(dict(day=end, kind=kind, node=node, up=0, down=0, cost=0, active=active,
                              rate=rate, source=source))
        for day in days.values():
            day["unassigned"] = max(0, day["total"] - day["gpt"] - day["proxy"] - day["direct"])
        nodes.sort(key=lambda v: (v["kind"] != "gpt", -v["cost"], -v["active"]))
        return dict(days=list(days.values()), nodes=nodes, monthCost=month_cost,
                    monthBytes=month_bytes, limit=self.limit, rates=self.rates)
