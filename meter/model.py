"""Count deltas in memory; only local-day aggregates are persisted."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from contextlib import closing
import math
from pathlib import Path
import re
import sqlite3
import tempfile

from .i18n import LANGUAGES, Message

GPT_GROUP = "GPT 专用"
# Keep 0 and 1 compatible with the original reminder / blocking preference.
GUARD_MODES = ("alert", "block", "follow")
RATE = re.compile(r"(?<![\d.])(\d{1,4}(?:\.\d+)?)\s*倍率")
DAY_MB = 1000  # decimal MB of estimated GPT quota
KEEP_DAYS = (7, 30, 90, 365)
DEFAULT_KEEP = 90
DIRECT = {"DIRECT", "COMPATIBLE", "REJECT", "REJECT-DROP", "PASS"}


@dataclass(frozen=True)
class Protection:
    day: str = ""
    extra: int = 0
    paused: bool = False
    warned: bool = False
    previous: str = ""
    target: str = ""

    def for_day(self, day):
        # The restoration record must survive midnight and application restarts.
        return self if day == self.day else Protection(day=day, previous=self.previous, target=self.target)


def multiplier(name, overrides):
    if name in overrides:
        return overrides[name], "manual"
    match = RATE.search(name)
    if match:
        return float(match[1]), "name"
    return 1.0, "default"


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
        self.path = None if str(path) == ":memory:" else Path(path).resolve()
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
            CREATE TABLE IF NOT EXISTS protection (
              id INTEGER PRIMARY KEY CHECK(id=1), day TEXT, extra INTEGER,
              paused INTEGER, warned INTEGER, previous TEXT, target TEXT NOT NULL DEFAULT ''
            );
        """)
        prefs = dict(self.db.execute("SELECT key,value FROM prefs"))
        self.limit = prefs.get("limit", DAY_MB)
        self.language = LANGUAGES[1] if prefs.get("language") == 1 else LANGUAGES[0]
        mode = prefs.get("guard", 0)
        valid_mode = type(mode) is int and mode in range(len(GUARD_MODES))
        self.mode = GUARD_MODES[mode] if self.limit > 0 and valid_mode else "alert"
        if "target" not in {col[1] for col in self.db.execute("PRAGMA table_info(protection)")}:
            with self.db:
                self.db.execute("ALTER TABLE protection ADD COLUMN target TEXT NOT NULL DEFAULT ''")
                self.db.execute("UPDATE protection SET target='REJECT' WHERE previous<>''")
        row = self.db.execute("SELECT day,extra,paused,warned,previous,target FROM protection WHERE id=1").fetchone()
        self.protection = Protection(*row) if row else Protection()
        self.keep = prefs.get("retention", DEFAULT_KEEP)
        if self.keep not in KEEP_DAYS:
            self.keep = DEFAULT_KEEP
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

    @staticmethod
    def cutoff(today, keep):
        if type(keep) is not int or keep not in KEEP_DAYS:
            raise ValueError("Unsupported retention")
        return (today - timedelta(days=keep - 1)).isoformat()

    def history_dates(self):
        dates = {row[0] for row in self.db.execute("SELECT day FROM days UNION SELECT day FROM usage")}
        return dates.union(self.coverage, (k[0] for k in self.pending))

    def prune(self, today, keep=None, *, confirmed=False):
        """Run on startup/day change, or apply a user-selected window atomically."""
        automatic = keep is None
        keep = self.keep if automatic else keep
        cutoff = self.cutoff(today, keep)
        expired = sum(d < cutoff for d in self.history_dates())
        if expired and not automatic and confirmed is not True:
            raise ValueError("Retention change needs confirmation")
        if expired:
            self.flush()
        with self.db:
            if not automatic:
                self.db.execute("INSERT OR REPLACE INTO prefs VALUES ('retention', ?)", (keep,))
            if expired:
                self.db.execute("DELETE FROM usage WHERE day < ?", (cutoff,))
                self.db.execute("DELETE FROM days WHERE day < ?", (cutoff,))
        self.keep = keep
        return expired

    def clear_history(self):
        # Only discard buffered measurements once the deletion commits.
        with self.db:
            self.db.execute("DELETE FROM usage")
            self.db.execute("DELETE FROM days")
            self.db.execute("UPDATE protection SET day='', extra=0, paused=0, warned=0")
        self.protection = Protection(previous=self.protection.previous, target=self.protection.target)
        self.pending.clear()
        self.coverage.clear()

    @property
    def backup_dir(self):
        if self.path is None:
            raise ValueError("No local database file")
        return self.path.parent / "backups"

    def file_sizes(self):
        sizes = {}
        for key, suffix in (("main",""), ("wal","-wal"), ("shm","-shm")):
            try:
                sizes[key] = Path(str(self.path) + suffix).stat().st_size if self.path else 0
            except FileNotFoundError:
                sizes[key] = 0
        return sizes

    def storage(self, today):
        dates = sorted(self.history_dates())
        files = self.file_sizes()
        backups = []
        if self.path:
            for path in self.backup_dir.glob("meter-*.sqlite3"):
                try:
                    backups.append((path.name, path.stat().st_size))
                except FileNotFoundError:
                    continue
        options = []
        for keep in KEEP_DAYS:
            start = self.cutoff(today, keep)
            options.append(dict(keep=keep, start=start, expired=sum(d < start for d in dates)))
        return dict(files=files, total=sum(files.values()), keep=self.keep, options=options,
                    count=len(dates), first=dates[0] if dates else None, last=dates[-1] if dates else None,
                    backupCount=len(backups), backupBytes=sum(size for _,size in backups),
                    latest=max(backups)[0] if backups else None)

    def backup(self):
        """Export a verified SQLite snapshot, including recent WAL and buffered writes."""
        directory = self.backup_dir
        directory.mkdir(exist_ok=True)
        self.flush()
        filename = datetime.now().strftime("meter-%Y%m%d-%H%M%S-%f.sqlite3")
        # Only publish a complete standalone file. Failed snapshots leave no partial backup.
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            partial = Path(temp) / filename
            with closing(sqlite3.connect(partial)) as dest:
                self.db.backup(dest)
                # An exported database must never claim ownership of a live selection.
                with dest:
                    dest.execute("DELETE FROM protection")
                    dest.execute("DELETE FROM prefs WHERE key='guard'")
                dest.execute("PRAGMA journal_mode=DELETE")
                if dest.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("Backup validation failed")
            partial.rename(directory / filename)
        return filename

    def compact(self):
        self.flush()
        before = sum(self.file_sizes().values())
        self.db.execute("VACUUM")
        busy = self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
        after = sum(self.file_sizes().values())
        return dict(before=before, after=after, busy=bool(busy))

    def set_language(self, language):
        if language not in LANGUAGES:
            raise ValueError("Unsupported language")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO prefs VALUES ('language',?)", (LANGUAGES.index(language),))
        self.language = language

    @property
    def enabled(self):
        return self.mode != "alert"

    def configure(self, limit, rates, enabled=None, *, mode=None):
        if type(limit) is not int or not 0 <= limit <= 1_000_000:
            raise ValueError("The limit must be an integer from 0 to 1000000")
        if not isinstance(rates, dict) or len(rates) > 2000:
            raise ValueError("Invalid multiplier settings")
        if mode is None:
            if enabled is None:
                enabled = self.enabled and limit > 0
            mode = (self.mode if self.enabled else "block") if enabled else "alert"
        if mode not in GUARD_MODES or (mode != "alert" and not limit):
            raise ValueError("A quota action requires a positive limit")
        if enabled is not None and (type(enabled) is not bool or enabled != (mode != "alert")):
            raise ValueError("Inconsistent quota action")
        for key, rate in rates.items():
            if (not isinstance(key, str) or not 1 <= len(key) <= 512 or
                    type(rate) not in (float, int) or not math.isfinite(rate) or not 0 <= rate <= 1000):
                raise ValueError("Multipliers must be between 0 and 1000")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO prefs VALUES ('limit',?)", (limit,))
            self.db.execute("INSERT OR REPLACE INTO prefs VALUES ('guard',?)", (GUARD_MODES.index(mode),))
            if mode == "alert":
                self.db.execute("UPDATE protection SET day='', extra=0, paused=0, warned=0")
            self.db.execute("DELETE FROM rates")
            self.db.executemany("INSERT INTO rates VALUES(?,?)", rates.items())
        self.limit, self.rates = limit, dict(rates)
        self.mode = mode
        if not self.enabled:
            self.protection = Protection(previous=self.protection.previous, target=self.protection.target)

    def guard_update(self, day, **changes):
        state = replace(self.protection.for_day(day), **changes)
        if state != self.protection:
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO protection VALUES(1,?,?,?,?,?,?)",
                                (state.day, state.extra, state.paused, state.warned, state.previous, state.target))
            self.protection = state
        return state

    def gpt_cost(self, day):
        return sum(r["cost"] for r in self.rows(day, day, gpt_only=True))

    def rows(self, start, end, *, gpt_only=False):
        values = {}
        sql = "SELECT day,kind,node,up,down FROM usage WHERE day BETWEEN ? AND ?"
        if gpt_only:
            sql += " AND kind='gpt'"
        for day, kind, node, up, down in self.db.execute(sql, (start, end)):
            values[day, kind, node] = [up, down]
        for key, pending in self.pending.items():
            if start <= key[0] <= end and (not gpt_only or key[1] == "gpt"):
                row = values.setdefault(key, [0, 0])
                row[0] += pending["up"]
                row[1] += pending["down"]
        for (day, kind, node), (up, down) in sorted(values.items()):
            rate, source = (0, "direct") if kind == "direct" else multiplier(node, self.rates)
            yield dict(day=day, kind=kind, node=node, up=up, down=down, rate=rate,
                       source=source, cost=round((up + down) * rate))

    def warning(self, day):
        if not self.limit:
            return None
        row = self.db.execute("SELECT warned FROM days WHERE day=?", (day,)).fetchone()
        if row and row[0]:
            return None
        charge = self.gpt_cost(day)
        if charge < self.limit * 1_000_000:
            return None
        self.flush()
        with self.db:
            self.db.execute("UPDATE days SET warned=1 WHERE day=?", (day,))
        return Message("notify.alert", used=f"{charge / 1_000_000:,.1f}", limit=f"{self.limit:,}")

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
            rate, source = (0, "direct") if kind == "direct" else multiplier(node, self.rates)
            nodes.append(dict(day=end, kind=kind, node=node, up=0, down=0, cost=0, active=active,
                              rate=rate, source=source))
        for day in days.values():
            day["unassigned"] = max(0, day["total"] - day["gpt"] - day["proxy"] - day["direct"])
        nodes.sort(key=lambda v: (v["kind"] != "gpt", -v["cost"], -v["active"]))
        return dict(days=list(days.values()), nodes=nodes, monthCost=month_cost,
                    monthBytes=month_bytes, limit=self.limit, rates=self.rates)
