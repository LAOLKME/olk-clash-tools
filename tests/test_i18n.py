"""Offline catalog coverage and preference persistence."""
from contextlib import closing
from datetime import date
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest

from meter.i18n import CATALOGS, Message, localize
from meter.model import Store
from meter.service import LocalServer, Monitor
from tests.test_guard import Fake, NODE

ROOT = Path(__file__).resolve().parents[1]


class LocaleTests(unittest.TestCase):
    def test_english_documentation_and_interface(self):
        # Provider labels belong in matching rules and fixtures, outside English copy.
        han = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
        for key, value in CATALOGS["en"].items():
            self.assertNotRegex(value, han, key)
        for pattern in ("*.md", "docs/**/*.md", "web/*.html", "web/*.js",
                        "cleanup/*.cs", "Start.cmd", "app.pyw"):
            for path in ROOT.glob(pattern):
                self.assertNotRegex(path.read_text(encoding="utf8"), han, str(path))
        self.assertEqual(CATALOGS["en"]["page.chinese"], "Chinese")
        self.assertIn("简体中文", CATALOGS["zh-CN"]["page.chinese"])

    def test_catalog_keys_and_placeholders(self):
        en, zh = CATALOGS["en"], CATALOGS["zh-CN"]
        self.assertEqual(en.keys(), zh.keys())
        for key in en:
            self.assertTrue(en[key].strip() and zh[key].strip(), key)
            self.assertEqual(sorted(re.findall(r"\{\w+\}", en[key])),
                             sorted(re.findall(r"\{\w+\}", zh[key])), key)
        for folder, pattern in (("web", "*.html"), ("web", "*.js"), ("cleanup", "*.cs"), ("meter", "*.py")):
            for path in (ROOT / folder).glob(pattern):
                text = path.read_text(encoding="utf8")
                for key in re.findall(r'"([a-z]+\.[a-zA-Z]+)"', text):
                    if key.split(".")[0] in {k.split(".")[0] for k in en}:
                        self.assertIn(key, en, path)
        for key in ("name", "default", "manual"):
            self.assertIn("rate." + key, en)

    def test_nested_notifications_can_change_language(self):
        text = Message("notify.error", reason=Message("error.reject"))
        self.assertIn("Copy full script", localize(text, "en"))
        self.assertIn("一键复制完整脚本", localize(text, "zh-CN"))

    def test_language_survives_clear_restart_and_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.sqlite3"
            with closing(Store(path)) as db:
                self.assertEqual(db.language, "en")
                db.set_language("zh-CN")
                for invalid in (None, True, 0, "", "cn", "../../unknown"):
                    with self.assertRaises(ValueError):
                        db.set_language(invalid)
                db.clear_history()
                backup = db.backup_dir / db.backup()
            for file in (path, backup):
                with closing(Store(file)) as restored:
                    self.assertEqual(restored.language, "zh-CN")

    def test_api_and_tray_share_preference_without_control_writes(self):
        events, reader = [], Fake()
        monitor = Monitor(":memory:", events.append, reader)
        server = LocalServer(0)
        server.monitor = monitor
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(monitor.close)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(path, language=None, token=None):
            headers = {"Origin": server.url, "Content-Type": "application/json",
                       "X-Meter-Token": token or server.token}
            body = json.dumps(dict(language=language)) if language else None
            with closing(http.client.HTTPConnection(*server.server_address, timeout=3)) as conn:
                conn.request("POST" if body else "GET", "/api/" + path, body, headers)
                response = conn.getresponse()
                return response.status, json.loads(response.read())

        self.assertEqual(request("locales"), (200, CATALOGS))
        self.assertEqual(request("status")[1]["language"], "en")
        self.assertEqual(request("language", "zh-CN", "invalid")[0], 403)
        self.assertEqual(request("language", "unsupported")[0], 400)
        monitor.db.configure(120, {NODE: 3}, True)
        today = date.today().isoformat()
        monitor.db.guard_update(today, paused=True, extra=25)
        monitor.guard.message = Message("error.reject")
        self.assertEqual(request("language", "zh-CN")[0], 200)
        state = request("status")[1]
        self.assertEqual(state["language"], "zh-CN")
        self.assertIn("一键复制完整脚本", state["guard"]["message"])
        self.assertIn("正在连接", state["error"])
        self.assertEqual((state["limit"], state["rates"]), (120, {NODE: 3}))
        self.assertTrue(state["guard"]["enabled"] and state["guard"]["paused"])
        self.assertEqual(state["guard"]["extra"], 25)
        monitor.notify(Message("notify.restored"))
        self.assertIn("已解除", events[-1])
        self.assertEqual(request("language", "en")[0], 200)
        self.assertIn("Connecting", request("status")[1]["error"])
        self.assertEqual((reader.checks, reader.writes), (0, []))
