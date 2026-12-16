"""Data management tests operate entirely in disposable local folders."""
from contextlib import closing
from datetime import date, timedelta
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from meter.model import GPT_GROUP, Store
from meter.service import LocalServer, Monitor

KEY = ("gpt", "Test 2倍率")
TODAY = date(2028, 3, 2)


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "meter.sqlite3"
        self.monitor = Monitor(self.path, lambda message: None)
        self.store = self.monitor.db

    def tearDown(self):
        self.monitor.close()
        self.tmp.cleanup()

    def push(self, age=0, size=5, today=TODAY):
        day = (today - timedelta(days=age)).isoformat()
        self.store.add(day, 1, (size, size), {KEY:(size, size)})
        return day

    def test_boundary_across_month_and_leap_day(self):
        s = self.store
        for age in (0, 6, 7, 29, 30, 89, 90, 364, 365):
            self.push(age)
        info = s.storage(TODAY)
        self.assertEqual(info["keep"], 90)
        self.assertEqual(info["count"], 9)
        self.assertEqual([r["expired"] for r in info["options"]], [7, 5, 3, 1])
        self.assertEqual(info["options"][0]["start"], "2028-02-25")
        self.assertEqual(s.prune(TODAY), 3)
        self.assertEqual(s.storage(TODAY)["count"], 6)
        self.assertEqual(s.db.execute("select count(*) from usage").fetchone()[0], 6)
        self.assertEqual(s.prune(TODAY), 0)
        self.assertEqual(s.prune(TODAY, 30, confirmed=True), 2)
        self.assertEqual(s.storage(TODAY)["keep"], 30)
        self.assertEqual(s.storage(TODAY)["count"], 4)

    def test_invalid_policy_or_missing_confirmation_keeps_rows(self):
        s = self.store
        self.push(18)
        self.push(1)
        for n in [7.0, True, -1, 1, 0, "7", 400]:
            with self.assertRaises(ValueError):
                s.prune(TODAY, n, confirmed=True)
        for confirm in [False, "true", 1]:
            with self.assertRaises(ValueError):
                s.prune(TODAY, 7, confirmed=confirm)
        self.assertEqual(len(s.history_dates()), 2)
        self.assertEqual(s.keep, 90)

    def test_startup_and_rollover_even_without_data_source(self):
        self.push(90)
        self.push(89)
        self.push(0)
        self.store.flush()
        self.monitor.maintain(TODAY)
        self.assertEqual(len(self.store.history_dates()), 2)
        self.monitor.maintain(TODAY + timedelta(days=1))
        self.assertEqual(self.store.history_dates(), {TODAY.isoformat()})

    def test_standalone_backup_contains_wal_pending_and_prefs(self):
        s = self.store
        s.configure(75, {KEY[1]: 0.5})
        s.prune(TODAY, 365)
        self.push(1)
        s.flush()
        self.push(0)
        before = s.report(TODAY,7,{})
        name = s.backup()
        file = s.backup_dir / name
        self.assertTrue(file.is_file())
        self.assertEqual(list(s.backup_dir.iterdir()), [file])
        s.clear_history()
        self.assertEqual(s.storage(TODAY)["backupBytes"], file.stat().st_size)
        with closing(sqlite3.connect(file.as_uri()+"?mode=ro",uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0],"delete")
        with closing(Store(file)) as restored:
            self.assertEqual(restored.report(TODAY,7,{}),before)
            self.assertEqual(restored.keep,365)

    def test_interrupted_backup_does_not_leave_incomplete_file(self):
        s = self.store
        self.push()
        with patch("meter.model.sqlite3.connect",side_effect=sqlite3.OperationalError()):
            with self.assertRaises(sqlite3.OperationalError):
                s.backup()
        self.assertEqual(list(s.backup_dir.iterdir()), [])
        self.assertEqual(s.storage(TODAY)["count"],1)

    def test_compaction_preserves_active_and_pending_measurements(self):
        s = self.store
        for age in range(35):
            self.push(age)
            s.flush()
        self.push()
        before = s.report(TODAY,30,{})
        result = s.compact()
        self.assertFalse(result["busy"])
        self.assertGreater(result["before"], result["after"])
        self.assertEqual(before,s.report(TODAY,30,{}))
        info=s.storage(TODAY)
        self.assertEqual(info["total"], sum(f.stat().st_size for f in self.path.parent.glob("meter.sqlite3*")))
        self.assertEqual(info["files"]["wal"],0)

    def test_clear_and_restart_keep_prefs_without_replayed_data(self):
        m,s=self.monitor,self.store
        s.configure(500,{KEY[1]:0.5})
        s.prune(TODAY,30)
        self.push(3)
        s.flush()
        self.push()
        m.timeline.append([100,2,2])
        m.speeds.append((1,2,2))
        m.live = {KEY:2}
        with self.assertRaises(ValueError):
            m.manage("clear",{})
        self.assertEqual(len(s.history_dates()),2)
        m.manage("clear",{"confirm":"CLEAR_HISTORY"})
        self.assertEqual(m.history_epoch,1)
        self.assertFalse(m.timeline or m.speeds or m.live)
        self.assertEqual(s.history_dates(),set())
        s.flush()
        with closing(Store(self.path)) as reopened:
            self.assertEqual(reopened.history_dates(),set())
            self.assertEqual((reopened.keep,reopened.limit,reopened.rates),(30,500,{KEY[1]:0.5}))
        self.push(0,3)
        self.assertEqual(s.report(TODAY,7,{})["monthBytes"],6)

    def test_clear_during_inflight_snapshot_resets_counter_baseline(self):
        m=self.monitor
        entered=threading.Event()
        resume=threading.Event()
        done=threading.Event()
        samples=iter([10,20,200,201])
        class Reader:
            def read(self):
                amount=next(samples, None)
                if amount == 20:
                    entered.set()
                    resume.wait(2)
                if amount is None:
                    done.set()
                    m.stop.set()
                    amount=201
                return dict(uploadTotal=amount,downloadTotal=0,
                            connections=[dict(id="one",chains=[KEY[1], GPT_GROUP],upload=amount,download=0)])
        m.reader=Reader()
        with patch("meter.service.SAMPLE",.05):
            m.worker.start()
            try:
                self.assertTrue(entered.wait(2))
                m.manage("clear",{"confirm":"CLEAR_HISTORY"})
            finally:
                resume.set()
            self.assertTrue(done.wait(3))
            m.worker.join(1)
        self.assertEqual(m.status()["days"][-1]["gpt"],1)

    def test_local_api_and_confirmation(self):
        self.push(14,today=date.today())
        self.push(today=date.today())
        server=LocalServer(0)
        server.monitor=self.monitor
        thread=threading.Thread(target=server.serve_forever,args=(.025,),daemon=True)
        thread.start()
        def call(action,body=None,authorized=True):
            method="GET" if body is None else "POST"
            headers={"Origin":server.url, "Content-Type":"application/json"}
            if authorized:
                headers["X-Meter-Token"]=server.token
            with closing(http.client.HTTPConnection(*server.server_address,timeout=5)) as c:
                c.request(method,"/api/"+action,None if body is None else json.dumps(body),headers)
                response=c.getresponse()
                return response.status,json.loads(response.read())
        try:
            for action in ["retention","backup","compact","clear","folder"]:
                self.assertEqual(call(action)[0],404)
                self.assertEqual(call(action,{},False)[0],403)
            self.assertEqual(call("storage")[1]["count"],2)
            self.assertEqual(call("retention",{"keep":7})[0],400)
            self.assertEqual(call("backup",{})[0],200)
            self.assertEqual(call("retention",{"keep":7,"confirm":True})[1]["removed"],1)
            self.assertEqual(call("compact",{})[0],200)
            self.assertEqual(call("clear",{"confirm":True})[0],400)
            self.assertEqual(call("storage")[1]["count"],1)
            self.assertEqual(call("clear",{"confirm":"CLEAR_HISTORY"})[0],200)
            state=call("storage")[1]
            self.assertEqual((state["count"],state["backupCount"],state["keep"]),(0,1,7))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)
