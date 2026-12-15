"""Launch with pythonw on Windows. Reopening the launcher reuses the local instance."""
import sys

sys.dont_write_bytecode = True

import ctypes
import http.client
import os
from pathlib import Path
import threading

# The official embeddable runtime starts with an isolated module path.
if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from meter.service import HOST, PORT, WEB, Monitor, LocalServer


def show():
    os.startfile(f"http://{HOST}:{PORT}/")


def running():
    conn = http.client.HTTPConnection(HOST, PORT, timeout=2)
    try:
        conn.request("GET", "/")
        r = conn.getresponse()
        return r.status == 200 and b'clash-tools-local-meter' in r.read(8192)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def run():
    from meter.tray import Tray
    quiet = "--background" in sys.argv
    try:
        server = LocalServer()
    except OSError:
        if running():
            if not quiet:
                show()
            return
        raise RuntimeError(f"本机端口 {PORT} 被占用，未启动监控。")
    folder = Path(os.environ["LOCALAPPDATA"]) / "ClashTools"
    folder.mkdir(parents=True, exist_ok=True)
    monitor = Monitor(folder / "meter.sqlite3", lambda s: tray.alerts.put(s))
    server.monitor = monitor
    tray = Tray(WEB / "icon.ico", show, monitor.stop)
    worker = threading.Thread(target=server.serve_forever, name="dashboard", daemon=True)
    worker.start()
    monitor.worker.start()
    try:
        if not quiet:
            show()
        tray.run()
    finally:
        monitor.stop.set()
        server.shutdown()
        server.server_close()
        monitor.close()
        tray.close()


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        if sys.stderr:
            raise
        ctypes.windll.user32.MessageBoxW(None, "流量簿启动失败\n" + str(error), "Clash Tools", 0x10)
