"""No external network access. Use fake Mihomo records and HTTPS responses."""
from contextlib import closing
import http.client
import json
import threading
import unittest
from unittest.mock import patch

from meter.egress import ExitChecks, MAX_BODY, TARGETS, _observed, _probe, _verify, parse_result
from meter.geo import MARKER, _Database
from meter.model import GPT_GROUP
from meter.pipe import Unavailable, Verge, _open_when_ready
from meter.service import LocalServer, Monitor
from tests.test_guard import Fake, NEW, NODE, PRIMARY

PORT = 7897
CHAINS = {"domestic": ["DIRECT", "Domestic"], "primary": [NEW, PRIMARY], "gpt": [NODE, GPT_GROUP]}
BODIES = {
    "domestic": "当前 IP：1.1.1.1  来自于：中国 广东 深圳 电信\n",
    "primary": '{"ip":"8.8.8.8","country_code":"US","city":"Austin","isp":"Example","asn":123}',
    "gpt": "h=chatgpt.com\nip=2606:4700:4700::1111\nloc=US\ncolo=HKG\n",
}


def row(route, **changes):
    meta = dict(network="tcp", host=TARGETS[route][0], sourceIP="127.0.0.1",
                sourcePort="45678", inboundPort=PORT, destinationPort="443")
    return dict(metadata=meta | changes, chains=CHAINS[route])


class Reader(Fake):
    def __init__(self):
        super().__init__()
        self.rows = [row(r) for r in TARGETS]
        self.extra = [row("gpt", sourcePort=12345, host="api.openai.com")]

    def probe_reader(self):
        return self

    def http_port(self):
        return PORT

    def active_connections(self):
        return self.rows + self.extra


class HTTPS:
    status = 200

    def __init__(self, host, port, **kwargs):
        assert host == "127.0.0.1" and port == PORT
        assert kwargs["context"].check_hostname and kwargs["timeout"] > 0
        self.sock = self

    def set_tunnel(self, host, port):
        self.route = next(r for r, target in TARGETS.items() if target[0] == host)
        assert port == 443

    def connect(self):
        pass

    def getsockname(self):
        return "127.0.0.1", 45678

    def request(self, method, path, headers):
        assert method == "GET" and path == TARGETS[self.route][1]
        assert "Authorization" not in headers and "Cookie" not in headers

    def getresponse(self):
        return closing(self)

    def read(self, limit):
        assert limit == MAX_BODY + 1
        return BODIES[self.route].encode()

    def close(self):
        pass


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.patches = [patch("meter.egress.local_record", return_value={}),
                        patch("meter.egress.http.client.HTTPSConnection", HTTPS)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_all_routes_and_no_selection_writes(self):
        checks = ExitChecks()
        result = checks.run({"scope": "all"}, self.reader, lambda: False)
        self.assertEqual([r["state"] for r in result.values()], ["ok"] * 3)
        self.assertEqual(result["domestic"]["area"], "广东 深圳")
        self.assertEqual(result["primary"]["network"], "Example")
        self.assertEqual(result["gpt"]["observed"], "matched")
        self.assertEqual(result["gpt"]["ip"], "2606:4700:4700::1111")
        self.assertEqual(result["gpt"]["area"], "")
        self.assertNotIn(NODE, str(result))
        self.assertFalse(self.reader.writes)
        self.assertNotIn("8.8.8.8", str(vars(checks)))
        with self.assertRaises(Unavailable):
            checks.run({"scope": "all"}, self.reader, lambda: False)

    def test_pipe_retries_only_busy_handles_before_sending(self):
        busy = OSError()
        busy.winerror = 231
        with patch("meter.pipe.time.sleep") as sleep:
            attempts = iter((busy, busy, "ready"))
            def acquire():
                item = next(attempts)
                if isinstance(item, OSError):
                    raise item
                return item
            self.assertEqual(_open_when_ready(acquire), "ready")
            self.assertEqual(sleep.call_count, 2)
            with self.assertRaises(PermissionError):
                _open_when_ready(lambda: (_ for _ in ()).throw(PermissionError()))
            self.assertEqual(sleep.call_count, 2)
            with self.assertRaises(OSError):
                _open_when_ready(lambda: (_ for _ in ()).throw(busy))
            self.assertEqual(sleep.call_count, 8)

    def test_guard_or_manual_block_skips_gpt(self):
        with patch.object(HTTPS, "connect", side_effect=AssertionError("No GPT handshake")):
            for selected, guard in ((NODE, True), ("REJECT", False), ("REJECT-DROP", False)):
                self.reader.current = selected
                self.assertEqual(_probe(self.reader, "gpt", lambda: guard, PORT), {"state": "blocked"})
        self.assertFalse(self.reader.writes)

    def test_no_request_when_route_does_not_match_or_block_activates(self):
        with patch.object(HTTPS, "request", side_effect=AssertionError("No lookup")):
            states = iter((False, True))
            self.assertEqual(_probe(self.reader, "gpt", lambda: next(states), PORT)["state"], "blocked")
            for route, wrong in (("gpt", [NODE, PRIMARY]), ("primary", [NEW, PRIMARY, GPT_GROUP]),
                                 ("domestic", [NEW]), ("gpt", [NEW, GPT_GROUP])):
                self.reader.rows = [row(route) | {"chains": wrong}]
                self.assertEqual(_probe(self.reader, route, lambda: False, PORT), {"state": "mismatch"})

    def test_binding_requires_one_exact_tunnel(self):
        valid = row("gpt")
        for rows in ([], [valid, valid], [row("gpt", host="chatgpt.com.example")],
                     [row("gpt", inboundPort=1234)], [row("gpt", sourcePort=3456)],
                     [row("gpt", sourceIP="10.0.0.1")], [row("gpt", destinationPort=80)],
                     [row("gpt", network="udp")]):
            self.assertEqual(_verify("gpt", rows, PORT, 45678, (GPT_GROUP, NODE)), "unverified")
        linked = valid | {"chains": [NEW, PRIMARY, GPT_GROUP]}
        self.assertEqual(_verify("gpt", [linked], PORT, 45678, (GPT_GROUP, PRIMARY)), "ok")

    def test_live_route_check_excludes_probe_and_unrelated_domains(self):
        rows = [row("gpt"), row("primary", sourcePort=333, host="notchatgpt.com")]
        self.assertEqual(_observed(rows, 45678), "none")
        rows.append(row("gpt", sourcePort=123))
        self.assertEqual(_observed(rows, 45678), "matched")
        rows.append(row("primary", sourcePort=45, host="api.openai.com"))
        self.assertEqual(_observed(rows, 45678), "other")

    def test_invalid_and_non_public_responses(self):
        for value in ("127.0.0.1", "10.0.0.1", "::1", "bad", "224.0.0.1", "198.18.0.1", "fe80::1%3"):
            with self.assertRaises(ValueError):
                parse_result("primary", json.dumps(dict(ip=value)))
        for value in ("ip=8.8.8.8", "h=wrong\nip=8.8.8.8", BODIES["gpt"] + "ip=1.1.1.1"):
            with self.assertRaises(ValueError):
                parse_result("gpt", value)
        for attr, value in (("status", 302), ("read", lambda *_: b"x" * (MAX_BODY+1)),
                            ("connect", lambda *_: (_ for _ in ()).throw(TimeoutError()))):
            with patch.object(HTTPS, attr, value):
                self.assertEqual(_probe(self.reader, "gpt", lambda: False, PORT), {"state": "failed"})

    def test_independent_results_and_missing_port(self):
        self.reader.rows = [row("primary")]
        result = ExitChecks().run({"scope": "all"}, self.reader, lambda: True)
        self.assertEqual(result["domestic"], {"state": "unverified"})
        self.assertEqual(result["primary"]["ip"], "8.8.8.8")
        self.assertEqual(result["gpt"], {"state": "blocked"})
        with patch.object(self.reader, "http_port", side_effect=Verge().http_port):
            self.assertEqual(ExitChecks().run({"scope": "domestic"}, self.reader, lambda: False)["domestic"]["state"], "unverified")
        v = Verge()
        with patch.object(v, "_request") as req:
            for cfg in ({"mode": "global", "port": 123}, {"mode": "rule", "port": -1},
                        {"mode": "rule", "mixed-port": True}, {"mode": "rule", "port": 65536}):
                req.return_value = cfg
                with self.assertRaises(Unavailable):
                    v.http_port()
            req.return_value = {"mode": "rule", "port": PORT}
            self.assertEqual(v.http_port(), PORT)
            req.assert_called_with(b"GET", b"/configs")


class LocalLookupTests(unittest.TestCase):
    def test_tiny_database_and_missing_records(self):
        def string(s):
            return bytes([64 + len(s)]) + s.encode()
        record = b"\xe1" + string("org") + string("Example")
        meta = (b"\xe4" + string("binary_format_major_version") + b"\xa1\x02" +
                string("ip_version") + b"\xa1\x04" + string("record_size") + b"\xa1\x18" +
                string("node_count") + b"\xc1\x01")
        db = _Database(bytes([0, 0, 17, 0, 0, 1]) + bytes(16) + record + MARKER + meta)
        self.assertEqual(db.lookup("1.1.1.1"), {"org": "Example"})
        self.assertEqual(db.lookup("200.0.0.1"), {})
        self.assertEqual(db.lookup("::1"), {})
        with self.assertRaises(ValueError):
            _Database(b"invalid")
        db.data, db.base = b"\x20\x00", 0
        with self.assertRaises(ValueError):
            db._value(0)


class EndpointTests(unittest.TestCase):
    def test_explicit_authenticated_post_only(self):
        monitor = Monitor(":memory:", lambda msg: None, Reader())
        server = LocalServer(0)
        server.monitor = monitor
        worker = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(monitor.close)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def call(method, body, token):
            headers = {"Origin": server.url, "X-Meter-Token": token, "Content-Type": "application/json"}
            with closing(http.client.HTTPConnection(*server.server_address, timeout=2)) as c:
                c.request(method, "/api/egress", json.dumps(body), headers)
                r = c.getresponse()
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                return r.status, json.loads(r.read())

        with patch("meter.egress.http.client.HTTPSConnection", side_effect=AssertionError("No network")):
            monitor.status()
            self.assertEqual(call("GET", {}, server.token)[0], 404)
            self.assertEqual(call("POST", {"scope": "all"}, "wrong")[0], 403)
            for body in ({}, {"scope": "all", "url": "https://example.org"}, {"scope": "anything"}):
                self.assertEqual(call("POST", body, server.token)[0], 400)
            monitor.guard.state = "blocked"
            self.assertEqual(call("POST", {"scope": "gpt"}, server.token), (200, {"gpt": {"state": "blocked"}}))
            self.assertNotIn("egress", monitor.status())
