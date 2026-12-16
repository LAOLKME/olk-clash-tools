"""Use only fake selectors, synthetic connections and isolated local databases."""
from datetime import date, timedelta
import http.client
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from meter.model import GPT_GROUP, Store
from meter.pipe import ControlReader, GROUP_PATH, REQUEST, Unavailable, Verge
from meter.service import LocalServer, Monitor

NOW = date.today()
DAY = NOW.isoformat()
NEXT = (NOW + timedelta(days=1)).isoformat()
NODE = "US test 2倍率"
NEW = "US secondary"
GPT = dict(id="aec50001-0000-4000-8000-000000000001", chains=[NODE, GPT_GROUP], upload=0, download=0)
OTHER = dict(id="aec50002-0000-4000-8000-000000000002", chains=[NODE, "Primary"])
ENABLE = dict(limit=10, rates={}, guard=True, confirm="ENABLE_GPT_GUARD")
FOLLOW = dict(limit=10, rates={}, guard=True, mode="follow", confirm="ENABLE_GPT_FOLLOW")
PRIMARY = "🔰节点选择"


class Fake:
    follow_choice = Verge.follow_choice
    primary_selection = Verge.primary_selection

    def __init__(self):
        self.current = NODE
        self.primary = NEW
        self.choices = [NODE, NEW, "REJECT"]
        self.writes = []
        self.checks = 0
        self.offline = self.ignore = False

    def _request(self, method, path):
        if method != b"GET" or path != b"/proxies/" + quote(PRIMARY, safe="").encode():
            raise AssertionError("Unexpected primary selector access")
        return dict(type="Selector", name=PRIMARY, now=self.primary, all=[NODE, NEW, self.primary])

    def selector(self, *, require_rule=True, require_reject=True):
        self.checks += 1
        if self.offline:
            raise OSError()
        if require_rule and require_reject and "REJECT" not in self.choices:
            raise Unavailable("Missing REJECT")
        return self.current, self.choices

    def select_gpt(self, choice):
        self.writes.append(choice)
        if not self.ignore:
            self.current = choice

    def close_gpt(self, conn):
        self.writes.append(conn["id"])


class GuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "meter.sqlite3"
        self.events = []
        self.fake = Fake()
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.clock = 100

    def tearDown(self):
        self.monitor.close()

    def tick(self, n=0, day=DAY, connections=()):
        self.clock += 1
        self.db.add(day, .5, (n, 0), {("gpt", NODE): (n, 0)})
        self.monitor.guard.tick(day, self.fake, connections, self.clock)
        return self.monitor.guard.state

    def action(self, action, **fields):
        self.monitor.manage("guard", dict(action=action, day=DAY, **fields))

    def test_default_and_existing_profile_passive(self):
        self.assertEqual(self.db.mode, "alert")
        self.assertFalse(self.db.enabled)
        self.monitor.configure(dict(limit=1, rates={}))
        self.assertEqual(self.tick(9_000_000, connections=[GPT]), "off")
        self.assertTrue(self.db.warning(DAY))
        self.assertEqual((self.fake.checks, self.fake.writes), (0, []))
        with self.assertRaises(ValueError):
            self.action("pause")

    def test_follow_requires_its_own_consent_and_valid_selector(self):
        for opts in (dict(confirm=None), dict(confirm=ENABLE["confirm"]), dict(guard=False),
                     dict(limit=0), dict(mode="automatic"), dict(mode=None)):
            with self.assertRaises(ValueError):
                self.monitor.configure(FOLLOW | opts)
        for primary in ("DIRECT", "REJECT", "", GPT_GROUP, PRIMARY, "Unavailable"):
            self.fake.primary = primary
            with self.assertRaises(Unavailable):
                self.monitor.configure(FOLLOW)
        self.assertEqual(self.db.mode, "alert")
        self.assertFalse(self.fake.writes)

    def test_follow_mirrors_actual_selection_without_disconnects_then_restores(self):
        cheap = "US 0.5倍率"
        self.fake.choices = [cheap, NODE, NEW]
        self.monitor.configure(FOLLOW)
        self.assertEqual(self.tick(4_000_000), "armed")
        self.assertIn("80%", self.events[-1])
        self.assertFalse(self.fake.writes)
        self.assertEqual(self.tick(1_000_000, connections=[GPT, OTHER]), "following")
        self.assertEqual(self.fake.writes, [NEW])
        self.assertEqual(self.monitor.status()["guard"]["followNode"], NEW)
        self.fake.primary = cheap
        self.clock += 5
        self.assertEqual(self.tick(connections=[GPT]), "following")
        self.assertEqual(self.fake.writes, [NEW, cheap])
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.writes, [NEW, cheap, NODE])
        self.assertEqual(self.fake.primary, cheap)
        self.assertFalse(self.db.protection.target)

    def test_follow_primary_link_handles_changes_without_writing_primary(self):
        self.fake.choices.insert(-1, PRIMARY)
        self.fake.primary = "Tokyo"
        self.monitor.configure(FOLLOW)
        self.assertEqual(self.tick(5_000_000, connections=[GPT]), "following")
        self.fake.primary = "London"
        self.clock += 6
        self.assertEqual(self.tick(connections=[GPT]), "following")
        self.assertEqual(self.monitor.status()["guard"]["followNode"], "London")
        self.assertEqual(self.fake.writes, [PRIMARY])
        self.action("extra", amount=1)
        self.assertEqual(self.tick(), "armed")
        self.assertEqual(self.fake.writes, [PRIMARY, NODE])
        self.assertEqual(self.fake.primary, "London")

    def test_follow_missing_target_does_not_block_or_guess(self):
        self.monitor.configure(FOLLOW)
        self.fake.primary = "Tokyo"
        self.assertEqual(self.tick(5_000_000, connections=[GPT]), "error")
        self.assertIn("Copy full script", self.monitor.guard.message)
        self.assertFalse(self.fake.writes)
        self.fake.primary = NEW
        self.clock += 4
        self.fake.ignore = True
        self.assertEqual(self.tick(connections=[GPT]), "error")
        self.assertEqual(self.fake.writes, [NEW])
        self.assertFalse(self.db.protection.previous)

    def test_follow_preserves_manual_selection_and_manual_reject(self):
        self.monitor.configure(FOLLOW)
        self.fake.current = "REJECT"
        self.assertEqual(self.tick(5_000_000, connections=[GPT]), "manual")
        self.assertFalse(self.fake.writes)
        self.fake.current = NODE
        self.assertEqual(self.tick(), "following")
        self.fake.current = NODE
        self.clock += 6
        self.assertEqual(self.tick(), "paused")
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.writes, [NEW])

    def test_follow_restart_action_change_and_pause(self):
        self.monitor.configure(FOLLOW)
        self.tick(5_000_000)
        self.fake.offline = True
        self.monitor.close()
        self.fake.offline = False
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.assertEqual(self.db.mode, "follow")
        self.assertEqual(self.tick(), "following")
        self.assertEqual(self.fake.writes, [NEW])
        self.action("pause")
        self.assertEqual(self.tick(), "paused")
        self.assertEqual(self.fake.current, NODE)
        self.action("resume")
        self.assertEqual(self.tick(), "following")
        with self.assertRaises(ValueError):
            self.monitor.configure(ENABLE | dict(mode="block", confirm=None))
        self.monitor.configure(ENABLE | dict(mode="block"))
        self.assertEqual(self.tick(), "blocked")
        self.monitor.configure(FOLLOW)
        self.assertEqual(self.tick(), "following")
        self.monitor.configure(dict(limit=10, rates={}, mode="alert"))
        self.assertEqual(self.tick(), "off")
        self.assertEqual(self.fake.current, NODE)

    def test_upgrade_preserves_pending_block_restoration(self):
        self.monitor.configure(ENABLE)
        self.monitor.close()
        conn = sqlite3.connect(self.path)
        try:
            with conn:
                conn.execute("DROP TABLE protection")
                conn.execute("CREATE TABLE protection(id INTEGER PRIMARY KEY,day,extra,paused,warned,previous)")
                conn.execute("INSERT INTO protection VALUES(1,?,0,0,0,?)", (DAY, NODE))
        finally:
            conn.close()
        self.fake.current = "REJECT"
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.assertEqual(self.db.mode, "block")
        self.assertEqual(self.db.protection.target, "REJECT")
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.current, NODE)

    def test_opt_in_requires_confirmation_and_compatible_group(self):
        for opts in (dict(confirm=None), dict(guard=1), dict(limit=0), dict(guard="false")):
            with self.assertRaises(ValueError):
                self.monitor.configure(ENABLE | opts)
        self.fake.choices.remove("REJECT")
        with self.assertRaises(Unavailable):
            self.monitor.configure(ENABLE)
        self.assertFalse(self.db.enabled)
        self.assertEqual(self.db.limit, 1000)
        self.assertEqual(self.fake.writes, [])

    def test_weighted_80_100_close_only_gpt_and_midnight(self):
        self.monitor.configure(ENABLE)
        self.db.add(DAY, 1, (0, 20_000_000), {("proxy", NODE): (0, 20_000_000)})
        self.assertEqual(self.tick(3_999_999), "armed")
        self.assertFalse(self.events)
        self.tick(1)
        self.tick(999_999)
        self.assertEqual(len(self.events), 1)
        self.assertIn("80%", self.events[0])
        self.assertFalse(self.fake.writes)
        state = self.tick(1, connections=[GPT, OTHER, dict(id="c", chains=[GPT_GROUP + " 2"])])
        self.assertEqual(state, "blocked")
        self.tick()
        self.assertEqual(self.fake.writes, ["REJECT", GPT["id"]])
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.writes[-1], NODE)
        self.assertFalse(self.db.protection.previous)

    def test_extra_pause_resume_clear_disable_and_restart(self):
        self.monitor.configure(ENABLE)
        self.tick(6_000_000)
        for value in (0, -1, True, 1.5, 1000001):
            with self.assertRaises(ValueError):
                self.action("extra", amount=value)
        with self.assertRaises(ValueError):
            self.monitor.manage("guard", dict(day=NEXT, action="pause"))
        self.action("extra", amount=2)
        self.assertEqual(self.tick(), "blocked")
        self.action("extra", amount=1)
        self.assertEqual(self.tick(), "armed")
        self.assertEqual(self.fake.current, NODE)
        self.assertEqual(self.tick(500_000), "blocked")
        self.action("pause")
        self.assertEqual(self.tick(), "paused")
        self.assertEqual(self.fake.current, NODE)
        self.monitor.close()
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.assertTrue(self.db.enabled)
        self.assertEqual(self.tick(), "paused")
        self.assertEqual(self.db.protection.extra, 3)
        self.action("resume")
        self.assertEqual(self.tick(), "blocked")
        self.monitor.manage("clear", {"confirm": "CLEAR_HISTORY"})
        self.assertEqual(self.tick(), "armed")
        self.assertEqual(self.db.protection.extra, 0)
        self.assertEqual(self.tick(5_000_000), "blocked")
        self.monitor.configure(dict(limit=10, rates={}, guard=False))
        self.assertEqual(self.tick(), "off")
        self.assertEqual(self.fake.current, NODE)

    def test_daily_adjustments_expire_and_rates_recompute(self):
        self.monitor.configure(ENABLE)
        self.action("extra", amount=100)
        self.action("pause")
        self.assertEqual(self.tick(100_000_000), "paused")
        self.assertEqual(self.tick(5_000_000, day=NEXT), "blocked")
        self.assertFalse(self.db.protection.extra)
        self.monitor.configure(ENABLE | {"rates": {NODE: 0.5}})
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.current, NODE)

    def test_manual_reject_and_user_reselection_are_not_overwritten(self):
        self.fake.current = "REJECT"
        self.monitor.configure(ENABLE)
        self.assertEqual(self.tick(6_000_000), "manual")
        self.assertEqual(self.tick(day=NEXT), "manual")
        self.assertFalse(self.fake.writes)
        self.fake.current = NODE
        self.monitor.guard.reset()
        self.assertEqual(self.tick(), "blocked")
        self.fake.current = NEW
        self.action("pause")
        self.tick()
        self.assertEqual(self.fake.current, NEW)
        self.assertFalse(self.db.protection.previous)

    def test_renamed_node_never_selects_random_fallback(self):
        self.monitor.configure(ENABLE)
        self.tick(6_000_000)
        self.fake.choices.remove(NODE)
        self.assertEqual(self.tick(day=NEXT), "error")
        self.assertEqual(self.fake.writes, ["REJECT"])
        self.assertIn("manually", self.monitor.guard.message)
        self.fake.current = NEW
        self.clock += 4
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertFalse(self.db.protection.previous)

    def test_lost_control_and_reloaded_profile(self):
        self.monitor.configure(ENABLE)
        self.fake.choices.remove("REJECT")
        self.assertEqual(self.tick(5_000_000, connections=[GPT]), "error")
        self.assertFalse(self.fake.writes)
        self.fake.choices.append("REJECT")
        self.fake.ignore = True
        self.clock += 4
        self.assertEqual(self.tick(connections=[GPT]), "error")
        self.assertEqual(self.fake.writes, ["REJECT"])
        self.assertFalse(self.db.protection.previous)
        self.fake.ignore = False
        self.clock += 4
        self.assertEqual(self.tick(connections=[GPT]), "blocked")
        self.fake.current = NEW
        self.clock += 4
        self.assertEqual(self.tick(), "blocked")
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.current, NEW)

    def test_control_rejection_does_not_claim_manual_reject(self):
        self.monitor.configure(ENABLE)
        with patch.object(self.fake, "select_gpt", side_effect=Unavailable("refused")):
            self.assertEqual(self.tick(5_000_000, connections=[GPT]), "error")
        self.assertFalse(self.db.protection.previous)
        self.fake.current = "REJECT"
        self.action("pause")
        self.tick()
        self.assertEqual(self.fake.current, "REJECT")
        self.assertFalse(self.fake.writes)

    def test_lost_reply_reconciles_before_closing_connections(self):
        self.monitor.configure(ENABLE)
        def timeout(choice):
            self.fake.current = choice
            raise TimeoutError()
        with patch.object(self.fake, "select_gpt", side_effect=timeout):
            self.assertEqual(self.tick(5_000_000, connections=[GPT]), "error")
        self.assertEqual(self.db.protection.previous, NODE)
        self.assertFalse(self.fake.writes)
        self.clock += 4
        self.assertEqual(self.tick(connections=[OTHER, GPT]), "blocked")
        self.assertEqual(self.fake.writes, [GPT["id"]])
        self.assertEqual(self.tick(day=NEXT), "armed")
        self.assertEqual(self.fake.current, NODE)

    def test_exit_and_pending_restore_after_unavailable_exit(self):
        self.monitor.configure(ENABLE)
        self.tick(6_000_000)
        backup = self.db.backup_dir / self.db.backup()
        copy = Store(backup)
        self.assertFalse(copy.enabled)
        self.assertFalse(copy.protection.previous)
        copy.close()
        self.fake.offline = True
        self.monitor.close()
        self.assertEqual(self.fake.current, "REJECT")
        self.fake.offline = False
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.assertEqual(self.tick(), "blocked")
        self.assertEqual(self.fake.writes, ["REJECT"])
        self.monitor.close()
        self.assertEqual(self.fake.current, NODE)
        self.monitor = Monitor(self.path, self.events.append, self.fake)
        self.db = self.monitor.db
        self.assertEqual(self.tick(day=NEXT), "armed")

    def test_worker_handles_crossing_in_one_sample(self):
        self.monitor.configure(ENABLE)
        completed = threading.Event()
        values = iter([10, 5_000_010])

        def read():
            n = next(values, None)
            if n is None:
                self.monitor.stop.set()
                completed.set()
                n = 5_000_010
            return dict(uploadTotal=0, downloadTotal=n, connections=[dict(GPT, download=n)])
        self.fake.read = read
        with patch("meter.service.SAMPLE", .05):
            self.monitor.worker.start()
            self.assertTrue(completed.wait(3))
        self.assertEqual(self.fake.writes, ["REJECT", GPT["id"]])
        self.assertEqual(self.monitor.status()["guard"]["state"], "blocked")

    def test_dashboard_opt_in_and_no_generic_controls(self):
        server = LocalServer(0)
        server.monitor = self.monitor
        worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()

        def post(name, obj, token=None):
            headers = {"Origin": server.url, "Content-Type": "application/json",
                       "X-Meter-Token": token or server.token}
            c = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                c.request("POST", "/api/"+name, json.dumps(obj), headers)
                r = c.getresponse()
                r.read()
                return r.status
            finally:
                c.close()
        try:
            self.assertEqual(post("settings", ENABLE, "invalid"), 403)
            self.fake.choices.remove("REJECT")
            self.assertEqual(post("settings", ENABLE), 409)
            self.fake.choices.append("REJECT")
            self.assertEqual(post("settings", ENABLE), 200)
            self.assertEqual(post("settings", FOLLOW | dict(confirm=None)), 400)
            self.assertEqual(post("settings", FOLLOW), 200)
            self.assertEqual(self.monitor.status()["guard"]["mode"], "follow")
            self.assertEqual(post("guard", {"action":"pause", "day":DAY}, "invalid"), 403)
            self.assertEqual(post("guard", {"action":"pause", "day":DAY}), 200)
            self.assertEqual(post("guard", {"action":"select", "name":"DIRECT", "day":DAY}), 400)
            self.assertEqual(post("connections", {}), 404)
            self.assertFalse(self.fake.writes)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(1)


class WireTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows pipe reader")
    def test_bounded_control_read(self):
        r, w = os.pipe()
        with os.fdopen(r, "rb", buffering=0) as source, os.fdopen(w, "wb", buffering=0) as dest:
            dest.write(b"OK")
            reader = ControlReader(source)
            buf = bytearray(32)
            self.assertEqual(reader.readinto(buf), 2)
            self.assertEqual(buf[:2], b"OK")
            reader.deadline = 0
            with self.assertRaises(TimeoutError):
                reader.readinto(buf)

    def test_fixed_paths_and_scoped_connection_ids(self):
        sent = []
        data = {"name": GPT_GROUP, "type": "Selector", "all": [NODE, "REJECT"], "now": NODE}

        class Stream(io.BytesIO):
            def write(self, value):
                sent.append(value)
                response = b"HTTP/1.1 204 No Content\r\n\r\n"
                if value.startswith(b"GET "):
                    payload = ({"mode":"rule"} if b"/configs " in value else data)
                    body = json.dumps(payload).encode()
                    response = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body
                super().write(response)
                self.seek(0)
                return len(value)

        v = Verge()
        v.name = "verge-mihomo-test"
        with patch("meter.pipe.os.listdir", return_value=[v.name]), patch("meter.pipe.open_local", side_effect=lambda n: Stream()):
            self.assertEqual(v.selector()[0], NODE)
            v.select_gpt("REJECT")
            v.close_gpt(GPT)
            for value in ("", "../", "x?y", "a\r\n", None, OTHER["id"] + "/.."):
                with self.assertRaises(Unavailable):
                    v.close_gpt(dict(GPT, id=value))
            with self.assertRaises(ValueError):
                v.close_gpt(OTHER)
            with patch("meter.pipe.os.listdir", return_value=[v.name, v.name+"2"]):
                with self.assertRaises(Unavailable):
                    v.selector()
        self.assertEqual([x.split(b" HTTP")[0] for x in sent], [
            b"GET /configs", b"GET "+GROUP_PATH, b"PUT "+GROUP_PATH, b"DELETE /connections/"+GPT["id"].encode()])
        self.assertEqual(json.loads(sent[2].split(b"\r\n\r\n")[1]), {"name":"REJECT"})
        self.assertEqual(REQUEST.splitlines()[0], b"GET /connections HTTP/1.1")

    def test_wrong_mode_or_selector(self):
        v = Verge()
        v.name = "verge-mihomo-test"
        with patch.object(v, "_only_pipe", return_value=v.name), patch.object(v, "_request") as request:
            request.return_value = {"mode": "global"}
            with self.assertRaises(Unavailable):
                v.selector()
            request.side_effect = [{"mode":"rule"}, {"name":GPT_GROUP, "type":"URLTest",
                                   "now":NODE, "all":[NODE,"REJECT"]}]
            with self.assertRaises(Unavailable):
                v.selector()
