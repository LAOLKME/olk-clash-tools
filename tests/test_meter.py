from datetime import date
import http.client
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest

from meter.model import GPT_GROUP, CounterDelta, Store, category, multiplier
from meter.pipe import parse, Unavailable, REQUEST
from meter.service import LocalServer, Monitor

NODE = "10倍率-A"
GPT = ("gpt", NODE)
OTHER = ("proxy", NODE)
DAY = "2026-02-01"


def sample(up, down, *connections):
    return dict(uploadTotal=up, downloadTotal=down,
                connections=[dict(id=i, upload=u, download=d, chains=chain,
                                  metadata={"host": "example.invalid"})
                             for i,u,d,chain in connections])


class CountTest(unittest.TestCase):
    def test_first_snapshot_and_counters(self):
        counter = CounterDelta()
        chain = [NODE, GPT_GROUP]
        a = sample(50, 150, ("a", 32, 120, chain))
        self.assertEqual(counter.step(a, 1)[2], {})
        self.assertEqual(counter.step(a, 2)[2], {})
        b = sample(80, 170, ("a", 42, 131, chain), ("b", 10, 2, [NODE,"Primary"]))
        elapsed, total, delta, live = counter.step(b, 2.5)
        self.assertEqual((elapsed, total), (0.5, (30, 20)))
        self.assertEqual(delta, {GPT:[10, 11], OTHER:[10, 2]})
        self.assertEqual(live, {GPT:1, OTHER:1})
        self.assertEqual(counter.step(sample(90,200), 3)[2], {})

    def test_restart_disconnect_long_sleep(self):
        meter = CounterDelta()
        old = sample(20,40, ("a",20,40,[NODE]))
        new = sample(1,1, ("a",1,1,[NODE]))
        meter.step(old, 1)
        self.assertEqual(meter.step(new, 2)[0],0)
        self.assertEqual(meter.step(old, 300)[0],0)
        meter.reset()
        self.assertEqual(meter.step(old, 304)[2],{})
        self.assertEqual(meter.step(sample(21,42, ("a",21,42,[NODE])), 305)[2],{OTHER:[1,2]})

    def test_no_duplicate_or_negative_counters(self):
        m = CounterDelta()
        m.step(sample(0,0),0)
        conn=("abc",10,30,[NODE])
        self.assertEqual(m.step(sample(10,30,conn,conn),1)[2],{OTHER:[10,30]})
        self.assertEqual(m.step(sample(20,50,("abc",5,50,[NODE])),2)[2],{OTHER:[0,20]})

    def test_identification(self):
        self.assertEqual(multiplier("0.5倍率",{}),(0.5,"name"))
        self.assertEqual(multiplier("1.1倍率-Singapore",{})[0],1.1)
        self.assertEqual(multiplier(NODE,{NODE:3})[0],3)
        self.assertEqual(multiplier("Standard",{}),(1,"default"))
        self.assertEqual(category(["DIRECT","Direct"]),("direct","DIRECT"))
        self.assertEqual(category([NODE,"Primary",GPT_GROUP]),GPT)
        self.assertIsNone(category([]))


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.path=Path(self.dir.name)/"test.sqlite3"
        self.store=Store(self.path)

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def report(self):
        return self.store.report(date.fromisoformat(DAY), 7, {})

    def test_month_rollover_pending_and_restart(self):
        s=self.store
        s.add("2026-01-31", 1, (20,0), {GPT:(20,0)})
        s.add(DAY, 1, (1000,30), {GPT:(200,0), OTHER:(300,0), ("direct","DIRECT"):(100,30)})
        s.flush()
        s.add(DAY, 0.5, (50,0), {GPT:(50,0)})
        report=self.report()
        self.assertEqual(report["days"][-2]["cost"],200)
        self.assertEqual(report["monthCost"],2500)
        self.assertEqual(report["days"][-1]["otherCost"],3000)
        self.assertEqual(report["days"][-1]["unassigned"],400)
        self.assertEqual(report["days"][-1]["seconds"],1.5)
        self.assertEqual(len(report["nodes"]),3)
        s.close()
        self.store=Store(self.path)
        self.assertEqual(report,self.report())

    def test_notify_once_per_day_including_restart(self):
        s=self.store
        s.configure(1,{})
        s.add(DAY, 1, (99999,0), {GPT:(99999,0)})
        self.assertIsNone(s.warning(DAY))
        s.add(DAY, 1, (1,0), {GPT:(1,0)})
        self.assertTrue(s.warning(DAY))
        self.assertIsNone(s.warning(DAY))
        s.close()
        self.store=s=Store(self.path)
        self.assertIsNone(s.warning(DAY))
        s.add("2026-02-02", 1, (100000,0), {GPT:(100000,0)})
        self.assertTrue(s.warning("2026-02-02"))
        s.configure(0,{})
        self.assertIsNone(s.warning("2026-02-03"))

    def test_override_recalculates_only_cost(self):
        s=self.store
        s.add(DAY,1,(10,30),{GPT:(10,30)})
        s.configure(5,{NODE:0.25})
        self.assertEqual(self.report()["monthCost"],10)
        s.configure(5,{})
        self.assertEqual(self.report()["monthCost"],400)
        self.assertEqual(self.report()["monthBytes"],40)
        for bad in [float("nan"),-1,1001,"bad",True]:
            with self.assertRaises(ValueError):
                s.configure(5,{NODE:bad})

    def test_unassigned_traffic_never_billed(self):
        self.store.add(DAY,2,(100,50),{})
        d=self.report()["days"][-1]
        self.assertEqual((d["total"],d["unassigned"],d["cost"]),(150,150,0))


class PipeTest(unittest.TestCase):
    def test_chunked(self):
        payload=json.dumps(sample(0,10)).encode()
        data=b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n"%(len(payload),payload)
        self.assertEqual(parse(io.BytesIO(data)),sample(0,10))
        self.assertEqual(REQUEST.splitlines()[0],b"GET /connections HTTP/1.1")
        with self.assertRaises(Unavailable):
            parse(io.BytesIO(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n"))


class LocalApiTest(unittest.TestCase):
    def setUp(self):
        self.server=s=LocalServer(0)
        s.monitor=Monitor(":memory:",lambda message:None)
        self.thread=threading.Thread(target=s.serve_forever,args=(.025,),daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.monitor.close()
        self.thread.join(1)

    def call(self, method, path, headers=None, body=None):
        c=http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            c.request(method,path,body,headers or {})
            response=c.getresponse()
            return response.status,response.read()
        finally:
            c.close()

    def test_loopback_only(self):
        self.assertEqual(self.server.server_address[0],"127.0.0.1")
        for headers in ({"Host":"example.org"},{"Origin":"https://example.org"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.call("GET","/api/status",headers)[0],403)
        self.assertEqual(self.call("GET","/app.pyw")[0],404)
        self.assertEqual(self.call("POST","/api/settings")[0],403)
        self.assertEqual(self.call("POST","/api/quit")[0],403)
        self.assertFalse(self.server.monitor.stop.is_set())

    def test_settings_and_assets(self):
        for path in ["/","/app.js","/style.css","/icon.ico"]:
            self.assertEqual(self.call("GET",path)[0],200)
        code, script = self.call("GET", "/gpt-us.js")
        self.assertEqual(code, 200)
        self.assertEqual(script,(Path(__file__).resolve().parents[1] / "extensions/gpt-us.js").read_bytes())
        self.assertIn(b'choices.push("REJECT")',script)
        s=self.server
        data=json.loads(self.call("GET","/api/status?period=30")[1])
        self.assertEqual(len(data["days"]),30)
        headers={"Origin":s.url,"Content-Type":"application/json","X-Meter-Token":data["token"]}
        self.assertEqual(self.call("POST","/api/extension",headers,'{"restore":false}')[0],404)
        self.assertEqual(self.call("POST","/api/settings",headers,'{"limit":100,"rates":{}}')[0],200)
        self.assertEqual(self.call("POST","/api/settings",headers,'{"limit":-1,"rates":{}}')[0],400)
        self.assertEqual(s.monitor.db.limit,100)
        self.assertEqual(self.call("GET","/api/status?period=200")[0],400)
        self.assertEqual(self.call("POST","/api/quit",headers,"{}")[0],200)
        self.assertTrue(s.monitor.stop.is_set())
