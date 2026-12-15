"""Exercise the .NET cleaner on synthetic data. Never point the cleaner at AppData."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest

from meter.model import Store
from meter.service import LocalServer, Monitor

ROOT = Path(__file__).resolve().parents[1]
DOTNET = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Microsoft.NET"
CSC = next((p for p in (DOTNET / d / "v4.0.30319/csc.exe" for d in ("Framework64","Framework"))
            if p.is_file()), None)


@unittest.skipUnless(os.name == "nt" and CSC, "Requires Windows with .NET Framework 4 compiler")
class CleanerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="olk-cleanup-build-")
        cls.addClassCleanup(cls.build.cleanup)
        cls.exe = Path(cls.build.name) / 'Test.exe'
        subprocess.run([str(CSC), "/nologo", "/codepage:65001", "/target:exe", "/main:OlkCleanup.Fixture",
                        "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                        "/reference:System.Web.Extensions.dll", "/out:" + str(cls.exe),
                        "/resource:locales/en.json,en.json", "/resource:locales/zh-CN.json,zh-CN.json",
                        ROOT / "cleanup/Locale.cs", ROOT / "tests/CleanupFixture.cs", ROOT / "cleanup/Program.cs",
                        ROOT / "cleanup/Storage.cs", ROOT / "cleanup/Monitor.cs"], cwd=ROOT,check=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="olk-cleanup-fixture-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "test-fixture.marker").touch()
        self.tool = self.root / "Test.exe"
        shutil.copyfile(self.exe,self.tool)
        self.data = self.root / 'FakeUser' / 'ClashTools'
        self.data.mkdir(parents=True)
        self.db = self.data / 'meter.sqlite3'
        with closing(Store(self.db)) as store:
            store.add("2026-01-01",1,(10,20),{("gpt","Example"):(10,20)})
            self.backup = store.backup_dir / store.backup()
        self.package = self.root / "FakePackage"
        self.cache = self.package / "meter" / "__pycache__"
        self.cache.mkdir(parents=True)
        self.pyc = self.cache / "service.cpython-315.pyc"
        self.pyc.write_bytes(b"code")
        self.script = self.package / "app.pyw"
        self.script.touch()
        (self.package / "meter/service.py").touch()
        (self.package / "web").mkdir()
        (self.package / "web/index.html").write_text("clash-tools-local-meter")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            self.port = sock.getsockname()[1]

    def execute(self,action="remove",expected=0):
        result=subprocess.run([self.tool,action,str(self.port)],capture_output=True,timeout=20)
        self.assertEqual(result.returncode,expected,result.stdout+result.stderr)
        self.assertTrue(self.script.is_file())

    def test_remove_and_repeat(self):
        self.execute()
        self.assertFalse(self.data.exists())
        self.assertFalse(self.cache.exists())
        self.execute()
        self.assertFalse(self.data.exists())

    def test_bilingual_preview_is_read_only(self):
        for action in ("preview", "preview-zh"):
            self.execute(action)
            self.assertTrue((self.root / "preview.png").is_file())
            self.assertTrue(self.db.is_file() and self.backup.is_file() and self.pyc.is_file())

    def test_keep_backups(self):
        self.execute("keep")
        self.assertTrue(self.backup.is_file())
        self.assertFalse(self.db.exists())
        self.assertFalse(self.cache.exists())

    def test_leave_unknown_files_and_foreign_databases(self):
        keep = [self.data / "private.txt",self.cache / "unrelated.cpython-315.pyc",
                self.data / "backups/other.sqlite3", self.data / "backups/meter-20301212-010101-111111.sqlite3"]
        for item in keep:
            item.write_bytes(b"unrelated")
        self.execute()
        self.assertTrue(all(item.read_bytes() == b"unrelated" for item in keep))
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.db.exists())
        self.assertFalse(self.pyc.exists())

    def test_same_named_unrelated_database(self):
        self.db.write_bytes(b"unrelated db")
        self.execute()
        self.assertEqual(self.db.read_bytes(),b"unrelated db")

    def test_lock_or_new_backup_aborts(self):
        self.execute("locked",10)
        self.assertTrue(self.db.exists() and self.backup.exists() and self.pyc.exists())
        self.execute("race",10)
        self.assertTrue(self.db.exists() and self.backup.exists() and self.pyc.exists())

    def test_do_not_follow_directory_links(self):
        link = self.data / "backups"
        outside = self.root / "External"
        link.rename(outside)
        import _winapi
        _winapi.CreateJunction(str(outside), str(link))
        try:
            self.execute("remove",10)
            self.assertTrue(self.db.is_file())
            self.assertTrue((outside / self.backup.name).is_file())
        finally:
            link.rmdir()

    def test_live_service_graceful_quit(self):
        server = LocalServer(0)
        self.port = server.server_port
        server.monitor = Monitor(self.db,lambda msg:None)
        server.monitor.db.add("2026-01-02",1,(10,20),{("gpt","Example"):(10,20)})
        server.monitor.db.flush()
        def run():
            while not server.monitor.stop.is_set():
                server.handle_request()
            server.server_close()
            server.monitor.close()
        server.timeout = .1
        th=threading.Thread(target=run,daemon=True)
        th.start()
        try:
            self.execute()
            self.assertTrue(server.monitor.stop.is_set())
            self.assertFalse(self.data.exists())
        finally:
            server.monitor.stop.set()
            th.join(timeout=3)

    def test_unrelated_server_not_stopped(self):
        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length","5")
                self.end_headers()
                self.wfile.write(b"other")
            def log_message(self,*args):
                pass
        with HTTPServer(("127.0.0.1",0),Other) as server:
            self.port=server.server_port
            th=threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
            th.start()
            try:
                self.execute(expected=10)
                self.assertTrue(self.db.is_file() and self.backup.is_file())
            finally:
                server.shutdown()
                th.join(timeout=3)
