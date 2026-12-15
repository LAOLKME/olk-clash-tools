"""Local service and sampling loop. No request from the UI is forwarded to Clash."""
from collections import deque
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit, parse_qs

from .model import Store, CounterDelta
from .pipe import Verge, Unavailable

WEB = Path(__file__).resolve().parent.parent / "web"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/icon.ico": ("icon.ico", "image/x-icon")}
HOST = "127.0.0.1"
PORT = 18761
SAMPLE = 0.5


class Monitor:
    def __init__(self, path, notify, reader=None):
        self.db = Store(path)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.notify = notify
        self.reader = reader or Verge()
        self.live = {}
        self.error = "正在连接 Clash Verge"
        self.last = 0
        self.last_day = None
        self.cleaned_on = None
        self.history_epoch = 0
        self.speeds = deque(maxlen=6)
        self.timeline = deque(maxlen=60)
        self.worker = threading.Thread(target=self.run, name="sampler", daemon=True)

    def maintain(self, today):
        # Maintenance also runs while Clash is disconnected.
        with self.lock:
            if today != self.cleaned_on:
                self.db.prune(today)
                self.cleaned_on = today

    def manage(self, action, obj):
        with self.lock:
            if self.stop.is_set():
                raise ValueError()
            result = {}
            today = date.today()
            if action == "retention":
                result["removed"] = self.db.prune(today, obj["keep"], confirmed=obj.get("confirm"))
                self.cleaned_on = today
            elif action == "backup":
                result["filename"] = self.db.backup()
            elif action == "folder":
                directory = self.db.backup_dir
                if not directory.is_dir() or os.name != "nt":
                    raise ValueError()
                os.startfile(str(directory), "explore")
            elif action == "compact":
                result = self.db.compact()
            elif action == "clear":
                if obj.get("confirm") != "CLEAR_HISTORY":
                    raise ValueError()
                self.db.clear_history()
                self.history_epoch += 1
                self.timeline.clear()
                self.speeds.clear()
                self.live = {}
            else:
                raise ValueError()
            return dict(ok=True, **result)

    def run(self):
        tracker = CounterDelta()
        epoch = self.history_epoch
        next_flush = next_alert = 0
        while not self.stop.is_set():
            started = time.monotonic()
            delay = SAMPLE
            try:
                self.maintain(date.today())
                snap = self.reader.read()
                now = time.monotonic()
                warning = None
                with self.lock:
                    if self.stop.is_set():
                        break
                    if epoch != self.history_epoch:
                        # The read may have started before history was cleared.
                        tracker.reset()
                        epoch = self.history_epoch
                        continue
                    elapsed, totals, increments, live = tracker.step(snap, now)
                    del snap
                    day = date.today().isoformat()
                    if day != self.last_day or not elapsed:
                        self.speeds.clear()
                        next_alert = 0
                    self.db.add(day, elapsed, totals, increments)
                    if elapsed:
                        up = sum(v[0] for k,v in increments.items() if k[0] == "gpt")
                        down = sum(v[1] for k,v in increments.items() if k[0] == "gpt")
                        self.speeds.append((elapsed, up, down))
                        second = int(time.time())
                        if not self.timeline or self.timeline[-1][0] != second:
                            self.timeline.append([second, 0, 0])
                        self.timeline[-1][1] += up
                        self.timeline[-1][2] += down
                    self.live, self.error, self.last, self.last_day = live, "", now, day
                    if now >= next_flush:
                        self.db.flush()
                        next_flush = now + 10
                    if now >= next_alert:
                        warning = self.db.warning(day)
                        next_alert = now + 3
                if warning:
                    self.notify(warning)
            except Exception as exc:
                tracker.reset()
                delay = 3
                with self.lock:
                    if self.stop.is_set():
                        break
                    self.live = {}
                    self.speeds.clear()
                    if isinstance(exc, Unavailable):
                        self.error = str(exc)
                    elif isinstance(exc, PermissionError):
                        self.error = "无法读取本机管道，请检查 Clash 是否与工具在同一用户下运行"
                    elif isinstance(exc, OSError):
                        self.error = "本机管道暂不可用，正在重连"
                    else:
                        self.error = "采集暂时中断，正在重试 · " + type(exc).__name__
                    try:
                        self.db.flush()
                    except Exception:
                        self.error = "无法写入本地统计库，请检查可用磁盘空间"
            self.stop.wait(max(.05, delay-(time.monotonic()-started)))

    def status(self, selected=None, period=7):
        today = date.today()
        selected = selected or today
        if period not in (7, 30) or selected.year < 2000 or selected > today:
            raise ValueError("日期或范围无效")
        with self.lock:
            error = self.error
            if not error and time.monotonic() - self.last > 6:
                error = "等待内核响应"
            actual_live = self.live if not error else {}
            live = actual_live if selected == today else {}
            report = self.db.report(selected, period, live)
            report["retentionStart"] = self.db.cutoff(today, self.db.keep)
            interval = sum(t for t, _, _ in self.speeds) or 1
            epoch = int(time.time())
            points = {t: (up, down) for t, up, down in self.timeline}
            report["timeline"] = [points.get(t) for t in range(epoch-60,epoch)]
            report["liveNodes"] = [n for k,n in actual_live if k == "gpt"]
            report.update(today=today.isoformat(), error=error, active=sum(n for (k, _),n in actual_live.items() if k=="gpt"),
                          upSpeed=round(sum(u for _,u,_ in self.speeds)/interval) if not error else 0,
                          downSpeed=round(sum(d for _,_,d in self.speeds)/interval) if not error else 0)
            return report

    def close(self):
        self.stop.set()
        if self.worker.is_alive():
            self.worker.join(2)
        with self.lock:
            self.db.close()


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, port=PORT):
        self.token = secrets.token_urlsafe(24)
        super().__init__((HOST, port), Handler)
        self.host = f"{HOST}:{self.server_port}"
        self.url = "http://" + self.host

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        # Browser closing a keep-alive socket must not emit a log with request data.
        pass


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        pass

    def send(self, code, data, mime="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def valid(self):
        origin = self.headers.get("Origin")
        return (self.headers.get("Host") == self.server.host and
                (origin is None or origin == self.server.url) and
                self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none", "same-site"))

    def do_GET(self):
        if not self.valid():
            return self.send(403, {})
        url = urlsplit(self.path)
        if url.path in ASSETS:
            name, mime = ASSETS[url.path]
            return self.send(200, (WEB / name).read_bytes(), mime)
        if url.path == "/api/storage":
            try:
                with self.server.monitor.lock:
                    info = self.server.monitor.db.storage(date.today())
                return self.send(200, info)
            except Exception:
                return self.send(500, {"error": "无法读取本地数据占用"})
        if url.path == "/api/status":
            try:
                args = parse_qs(url.query)
                selected = date.fromisoformat(args["date"][0]) if args.get("date") else None
                data = self.server.monitor.status(selected, int(args.get("period", ["7"])[0]))
                data["token"] = self.server.token
                return self.send(200, data)
            except (ValueError, OverflowError):
                return self.send(400, {"error": "日期或范围无效"})
            except Exception:
                return self.send(500, {"error": "本地统计不可用"})
        return self.send(404, {})

    def do_POST(self):
        # Drain a bounded body before replying, including on rejected requests.
        # Windows can reset the connection if it closes with unread client data.
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send(400, {})
        if not 0 <= size <= 131072:
            return self.send(413, {})
        payload = self.rfile.read(size)
        if (not self.valid() or self.headers.get("Origin") != self.server.url or
            self.headers.get("X-Meter-Token") != self.server.token or
            self.headers.get_content_type() != "application/json"):
            return self.send(403, {})
        storage_actions = ("/api/retention", "/api/backup", "/api/folder", "/api/compact", "/api/clear")
        if self.path not in ("/api/settings", "/api/quit", *storage_actions):
            return self.send(404, {})
        try:
            obj = json.loads(payload)
            if not isinstance(obj, dict):
                raise ValueError()
            if self.path in storage_actions:
                result = self.server.monitor.manage(self.path[5:], obj)
                return self.send(200, result)
            if self.path == "/api/quit":
                self.send(200, {"ok": True})
                self.server.monitor.stop.set()
                return
            with self.server.monitor.lock:
                self.server.monitor.db.configure(obj["limit"], obj["rates"])
            self.send(200, {"ok": True})
        except (ValueError, KeyError, TypeError, OverflowError):
            self.send(400, {"error": "选项无效或需要重新确认，请刷新后再试"})
        except Exception:
            self.send(500, {"error": "操作失败，请检查本地磁盘空间、权限或数据库占用"})
