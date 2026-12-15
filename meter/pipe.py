"""Read only GET /connections over the running Windows Verge sidecar's local pipe."""
import ctypes
import http.client
import io
import json
import os
import re
import time

ROOT = "\\\\.\\pipe\\"
NAME = re.compile(r"verge-mihomo-[a-zA-Z0-9._-]{1,180}")
MAX_BODY = 32 * 1024 * 1024
REQUEST = b"GET /connections HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"


class Unavailable(Exception):
    pass


class PipeSocket:
    """Minimal interface required by HTTPResponse. Never supplies credentials."""

    def __init__(self, stream):
        self.stream = stream

    def makefile(self, *args):
        return io.BufferedReader(self.stream, 65536)


def open_local(name):
    import msvcrt
    from ctypes import wintypes as w
    if not NAME.fullmatch(name):
        raise Unavailable("找不到本机 Clash 管道")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    # OPEN_EXISTING, SECURITY_SQOS_PRESENT | SECURITY_ANONYMOUS.
    handle = create(ROOT + name, 0xC0000000, 0, None, 3, 0x100000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "r+b", buffering=0)


def parse(stream):
    with http.client.HTTPResponse(PipeSocket(stream)) as response:
        response.begin()
        if response.status != 200:
            raise Unavailable(f"本机只读接口返回 {response.status}")
        if response.length is not None and response.length > MAX_BODY:
            raise Unavailable("连接快照过大")
        data = response.read(MAX_BODY + 1)
        if len(data) > MAX_BODY:
            raise Unavailable("连接快照过大")
        payload = json.loads(data)
        if not isinstance(payload, dict) or not isinstance(payload.get("connections", []), (list, type(None))):
            raise Unavailable("连接快照格式不兼容")
        if not all(k in payload for k in ("connections", "uploadTotal", "downloadTotal")):
            raise Unavailable("连接快照缺少字段")
        return payload


class Verge:
    def __init__(self):
        self.name = None

    def read(self):
        if not self.name:
            names = [s for s in os.listdir(ROOT) if NAME.fullmatch(s)]
            if not names:
                raise Unavailable("等待 Clash Verge 启动")
            if len(names) != 1:
                raise Unavailable("检测到多个 Clash 内核，暂不混合统计")
            self.name = names[0]
        try:
            with open_local(self.name) as stream:
                stream.write(REQUEST)
                return parse(stream)
        except Exception:
            self.name = None
            raise
