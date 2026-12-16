"""Mihomo local pipe. Only the opt-in quota guard uses selector and connection controls."""
import ctypes
import http.client
import io
import json
import os
import re
import time
from urllib.parse import quote

from .i18n import Message
from .model import DIRECT, GPT_GROUP

ROOT = "\\\\.\\pipe\\"
NAME = re.compile(r"verge-mihomo-[a-zA-Z0-9._-]{1,180}")
MAX_BODY = 32 * 1024 * 1024
REQUEST = b"GET /connections HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
GROUP_PATH = b"/proxies/" + quote(GPT_GROUP, safe="").encode("ascii")
PRIMARY_LABEL = re.compile(r"[\W_]*(?:节点选择|節點選擇)\s*")
CONNECTION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class Unavailable(Exception):
    pass


class ControlReader(io.RawIOBase):
    """Limit waits for control responses while the sampler holds its state lock."""

    def __init__(self, stream):
        import msvcrt
        from ctypes import wintypes as w
        self.stream = stream
        self.deadline = time.monotonic() + 1.5
        self.handle = w.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
        self.peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe

    def readable(self):
        return True

    def readinto(self, buf):
        available = ctypes.c_ulong()
        while time.monotonic() < self.deadline:
            if not self.peek(self.handle, None, 0, None, ctypes.byref(available), None):
                error = ctypes.get_last_error()
                if error in (109, 233):  # Broken or disconnected pipe.
                    return 0
                raise ctypes.WinError(error)
            if available.value:
                return self.stream.readinto(memoryview(buf)[:available.value])
            time.sleep(.001)
        raise TimeoutError("Timed out waiting for Clash")


class PipeSocket:
    """Minimal interface required by HTTPResponse. Never supplies credentials."""

    def __init__(self, stream):
        self.stream = stream

    def makefile(self, *args):
        return io.BufferedReader(self.stream, 65536)


def _open_when_ready(create):
    # ERROR_PIPE_BUSY can occur when the sampler and an exit check connect
    # together. Retry only the handle acquisition, never a sent command.
    for delay in (.005, .01, .02, .04, .08, .1):
        try:
            return create()
        except OSError as exc:
            if getattr(exc, "winerror", None) != 231:
                raise
            time.sleep(delay)
    return create()


def open_local(name):
    import msvcrt
    from ctypes import wintypes as w
    if not NAME.fullmatch(name):
        raise Unavailable(Message("error.pipe"))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    def acquire():
        # OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS.
        handle = create(ROOT + name, 0xC0000000, 0, None, 3, 0x100000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    handle = _open_when_ready(acquire)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "r+b", buffering=0)


def response_body(stream, *, write=False):
    with http.client.HTTPResponse(PipeSocket(stream)) as response:
        response.begin()
        if write:
            if response.status not in (200, 204):
                raise Unavailable(Message("error.refused", status=response.status))
            return
        if response.status != 200:
            raise Unavailable(Message("error.http", status=response.status))
        if response.length is not None and response.length > MAX_BODY:
            raise Unavailable(Message("error.size"))
        data = response.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            raise Unavailable(Message("error.size"))
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise Unavailable(Message("error.format"))
        return payload


def parse(stream):
    payload = response_body(stream)
    if not isinstance(payload.get("connections", []), (list, type(None))):
        raise Unavailable(Message("error.snapshot"))
    if not all(k in payload for k in ("connections", "uploadTotal", "downloadTotal")):
        raise Unavailable(Message("error.fields"))
    return payload


class Verge:
    def __init__(self):
        self.name = None

    def _only_pipe(self):
        names = [s for s in os.listdir(ROOT) if NAME.fullmatch(s)]
        if not names:
            raise Unavailable(Message("error.start"))
        if len(names) != 1:
            raise Unavailable(Message("error.multiple"))
        return names[0]

    def read(self):
        if not self.name:
            self.name = self._only_pipe()
        try:
            with open_local(self.name) as stream:
                stream.write(REQUEST)
                return parse(stream)
        except Exception:
            self.name = None
            raise

    def _request(self, method, path, body=b""):
        # Never reconnect to a different core in the middle of an operation.
        name = self.name
        if not name:
            raise Unavailable(Message("error.connect"))
        header = method + b" " + path + b" HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
        if body:
            header += b"Content-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
        with open_local(name) as stream:
            stream.write(header + b"\r\n" + body)
            source = ControlReader(stream) if isinstance(stream, io.FileIO) else stream
            return response_body(source, write=method != b"GET")

    def selector(self, *, require_rule=True, require_reject=True):
        if self._only_pipe() != self.name:
            raise Unavailable(Message("error.reconnect"))
        if require_rule and str(self._request(b"GET", b"/configs").get("mode")).lower() != "rule":
            raise Unavailable(Message("error.rule"))
        try:
            group = self._request(b"GET", GROUP_PATH)
        except Unavailable as exc:
            raise Unavailable(Message("error.group")) from exc
        choices, current = group.get("all"), group.get("now")
        if (group.get("type") != "Selector" or group.get("name") != GPT_GROUP
                or not isinstance(choices, list) or not isinstance(current, str)
                or not current or current not in choices or not all(isinstance(s, str) for s in choices)):
            raise Unavailable(Message("error.selector"))
        if require_rule and require_reject and "REJECT" not in choices:
            raise Unavailable(Message("error.reject"))
        return current, choices

    def primary_selection(self, choices=()):
        linked = [s for s in choices if PRIMARY_LABEL.fullmatch(s)]
        if len(linked) > 1:
            raise Unavailable(Message("error.primary"))
        name = linked[0] if linked else "🔰节点选择"
        try:
            group = self._request(b"GET", b"/proxies/" + quote(name, safe="").encode("ascii"))
        except Unavailable as exc:
            raise Unavailable(Message("error.primary")) from exc
        active = group.get("now")
        members = group.get("all")
        if (group.get("type") != "Selector" or group.get("name") != name
                or not isinstance(members, list) or not isinstance(active, str)
                or not active.strip() or active not in members or GPT_GROUP in members
                or active == name or active.strip().upper() in DIRECT):
            raise Unavailable(Message("error.primary"))
        return name, active

    def follow_choice(self, choices):
        # Use the selector itself when linked by the extension. Without that
        # link we can mirror its current node only if it is a GPT member.
        name, active = self.primary_selection(choices)
        if name not in choices and active not in choices:
            raise Unavailable(Message("error.unlinked"))
        return (name if name in choices else active), active

    def probe_reader(self):
        # Keep sampling and quota control independent of HTTPS timeouts.
        clone = Verge()
        if not self.name or self._only_pipe() != self.name:
            raise Unavailable(Message("error.reconnect"))
        clone.name = self.name
        return clone

    def http_port(self):
        config = self._request(b"GET", b"/configs")
        if str(config.get("mode")).lower() != "rule":
            raise Unavailable(Message("error.rule"))
        for key in ("mixed-port", "port"):
            port = config.get(key)
            if type(port) is int and 1 <= port <= 65535:
                return port
        raise Unavailable(Message("ip.port"))

    def active_connections(self):
        return self._request(b"GET", b"/connections")["connections"] or []

    def select_gpt(self, choice):
        body = json.dumps({"name": choice}, ensure_ascii=False).encode("utf-8")
        self._request(b"PUT", GROUP_PATH, body)

    def close_gpt(self, connection):
        uid, chain = connection.get("id"), connection.get("chains")
        if not isinstance(chain, list) or GPT_GROUP not in chain:
            raise ValueError("Not a GPT connection")
        if not isinstance(uid, str) or not CONNECTION_ID.fullmatch(uid):
            raise Unavailable(Message("error.id"))
        self._request(b"DELETE", b"/connections/" + uid.encode("ascii"))
