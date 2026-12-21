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

from . import extension
from .egress import ExitChecks
from .guard import Guard
from .i18n import CATALOGS, Message, localize
from .model import GUARD_MODES, Store, CounterDelta
from .pipe import Verge, Unavailable

WEB = Path(__file__).resolve().parent.parent / "web"
ICON = WEB / "traffic-meter.ico"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/gpt-us.js": ("../extensions/gpt-us.js", "text/plain; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8"),
          "/icon.ico": (ICON.name, "image/x-icon")}
HOST = "127.0.0.1"
PORT = 18761
SAMPLE = 0.5


class Monitor:
    def __init__(self, path, notify, reader=None):
        self.db = Store(path)
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.notify = lambda message: notify(localize(message, self.db.language))
        self.reader = reader or Verge()
        self.guard = Guard(self.db, self.notify)
        self.exit_checks = ExitChecks()
        self.live = {}
        self.error = Message("error.starting")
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
                self.guard.reset()
                self.cleaned_on = today

    def configure(self, obj):
        with self.lock:
            if self.stop.is_set():
                raise ValueError()
            mode = obj.get("mode", self.db.mode)
            if "mode" not in obj and "guard" in obj:
                # Boolean settings from clients that predate follow mode.
                mode = (self.db.mode if self.db.enabled else "block") if obj["guard"] else "alert"
            if (mode not in GUARD_MODES or (mode != "alert" and not obj["limit"])
                    or ("guard" in obj and (type(obj["guard"]) is not bool or obj["guard"] != (mode != "alert")))):
                raise ValueError()
            if mode != "alert" and mode != self.db.mode:
                expected = "ENABLE_GPT_FOLLOW" if mode == "follow" else "ENABLE_GPT_GUARD"
                if obj.get("confirm") != expected:
                    raise ValueError()
                try:
                    if mode == "follow":
                        _, choices = self.reader.selector(require_reject=False)
                        self.reader.follow_choice(choices)
                    else:
                        self.reader.selector()
                except Unavailable:
                    raise
                except Exception as exc:
                    raise Unavailable(Message("error.check")) from exc
            self.db.configure(obj["limit"], obj["rates"], mode=mode)
            self.guard.reset()

    def check_exits(self, obj):
        def blocked():
            with self.lock:
                return self.stop.is_set() or self.guard.state in ("blocked", "manual")

        if self.stop.is_set():
            raise ValueError()
        return self.exit_checks.run(obj, self.reader, blocked)

    def change_extension(self, restore, confirm):
        """Native tray only. Never hold the sampler lock across a dialog."""
        def check_guard():
            if self.stop.is_set():
                raise extension.ExtensionError("extension.stopping")
            if restore and (self.db.enabled or self.db.protection.previous):
                raise extension.ExtensionError("extension.guard")

        with self.lock:
            check_guard()
        change = extension.prepare(restore)
        if not confirm(change.prompt):
            return None
        with self.lock:
            check_guard()
            return change.apply()

    def manage(self, action, obj):
        with self.lock:
            if self.stop.is_set():
                raise ValueError()
            result = {}
            today = date.today()
            if action == "language":
                self.db.set_language(obj["language"])
            elif action == "guard":
                self.guard.adjust(today.isoformat(), obj)
            elif action == "retention":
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
                self.guard.reset()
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
                    self.guard.tick(day, self.reader, snap["connections"] or (), now)
                    del snap
                    if now >= next_flush:
                        self.db.flush()
                        next_flush = now + 10
                    if not self.db.enabled and now >= next_alert:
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
                    self.guard.reset()
                    self.speeds.clear()
                    if isinstance(exc, Unavailable):
                        self.error = exc.args[0]
                    elif isinstance(exc, PermissionError):
                        self.error = Message("error.permission")
                    elif isinstance(exc, OSError):
                        self.error = Message("error.pipeLost")
                    else:
                        self.error = Message("error.sampling", kind=type(exc).__name__)
                    try:
                        self.db.flush()
                    except Exception:
                        self.error = Message("error.disk")
            self.stop.wait(max(.05, delay-(time.monotonic()-started)))

    def status(self, selected=None, period=7):
        today = date.today()
        selected = selected or today
        if period not in (7, 30) or selected.year < 2000 or selected > today:
            raise ValueError(Message("error.date"))
        with self.lock:
            error = self.error
            if not error and time.monotonic() - self.last > 6:
                error = Message("error.core")
            actual_live = self.live if not error else {}
            live = actual_live if selected == today else {}
            report = self.db.report(selected, period, live)
            report["guard"] = self.guard.status(today.isoformat())
            report["language"] = self.db.language
            report["guard"]["message"] = localize(report["guard"]["message"], self.db.language)
            error = localize(error, self.db.language)
            if self.db.enabled:
                report["guard"]["used"] = (report["days"][-1]["cost"] if selected == today
                                           else self.db.gpt_cost(today.isoformat()))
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
            try:
                self.guard.restore(self.reader, date.today().isoformat())
            except Exception:
                # If the client is offline, retain the recovery record for restart.
                pass
            finally:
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
        if code >= 400 and isinstance(data, dict) and "error" in data:
            data["error"] = localize(data["error"], self.server.monitor.db.language)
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
        if url.path == "/api/locales":
            return self.send(200, CATALOGS)
        if url.path in ASSETS:
            name, mime = ASSETS[url.path]
            return self.send(200, (WEB / name).read_bytes(), mime)
        if url.path == "/api/storage":
            try:
                with self.server.monitor.lock:
                    info = self.server.monitor.db.storage(date.today())
                return self.send(200, info)
            except Exception:
                return self.send(500, {"error": Message("error.storage")})
        if url.path == "/api/status":
            try:
                args = parse_qs(url.query)
                selected = date.fromisoformat(args["date"][0]) if args.get("date") else None
                data = self.server.monitor.status(selected, int(args.get("period", ["7"])[0]))
                data["token"] = self.server.token
                return self.send(200, data)
            except (ValueError, OverflowError):
                return self.send(400, {"error": Message("error.date")})
            except Exception:
                return self.send(500, {"error": Message("error.stats")})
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
        actions = ("/api/retention", "/api/backup", "/api/folder", "/api/compact", "/api/clear",
                   "/api/guard", "/api/language")
        if self.path not in ("/api/settings", "/api/quit", "/api/egress", *actions):
            return self.send(404, {})
        try:
            obj = json.loads(payload)
            if not isinstance(obj, dict):
                raise ValueError()
            if self.path == "/api/egress":
                return self.send(200, self.server.monitor.check_exits(obj))
            if self.path in actions:
                result = self.server.monitor.manage(self.path[5:], obj)
                return self.send(200, result)
            if self.path == "/api/quit":
                self.send(200, {"ok": True})
                self.server.monitor.stop.set()
                return
            self.server.monitor.configure(obj)
            self.send(200, {"ok": True})
        except Unavailable as exc:
            self.send(409, {"error": exc.args[0]})
        except (ValueError, KeyError, TypeError, OverflowError):
            self.send(400, {"error": Message("error.options")})
        except Exception:
            self.send(500, {"error": Message("error.database")})
