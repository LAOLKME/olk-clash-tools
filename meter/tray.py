"""Windows notification area. A window only for receiving native messages."""
import ctypes as C
from ctypes import wintypes as W
import queue

from .extension import ExtensionError
from .i18n import localize, translate

user = C.WinDLL("user32", use_last_error=True)
shell = C.WinDLL("shell32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
MSG_TRAY = 0x8000 + 19
WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WindowClass(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("cls", C.c_int), ("wnd", C.c_int),
                ("instance", W.HINSTANCE), ("icon", W.HICON), ("cursor", W.HANDLE),
                ("background", W.HANDLE), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class IconData(C.Structure):
    _fields_ = [("size",W.DWORD), ("window",W.HWND), ("id",W.UINT), ("flags",W.UINT),
                ("message",W.UINT), ("icon",W.HICON), ("tip",W.WCHAR*128),
                ("state",W.DWORD), ("mask",W.DWORD), ("info",W.WCHAR*256),
                ("timeout",W.UINT), ("title",W.WCHAR*64), ("infoFlags",W.DWORD),
                ("guid",W.BYTE*16), ("balloon",W.HICON)]


def fn(dll, name, restype, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = restype, args
    return f


getmodule = fn(kernel, "GetModuleHandleW", W.HINSTANCE, W.LPCWSTR)
register = fn(user, "RegisterClassW", W.ATOM, C.POINTER(WindowClass))
create = fn(user, "CreateWindowExW", W.HWND, W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,
            C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,W.LPVOID)
default = fn(user,"DefWindowProcW",C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
load = fn(user,"LoadImageW",W.HANDLE,W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT)
notify = fn(shell,"Shell_NotifyIconW",W.BOOL,W.DWORD,C.POINTER(IconData))
newmenu = fn(user,"CreatePopupMenu",W.HMENU)
append = fn(user,"AppendMenuW",W.BOOL,W.HMENU,W.UINT,C.c_size_t,W.LPCWSTR)
activate = fn(user,"SetForegroundWindow",W.BOOL,W.HWND)
track = fn(user,"TrackPopupMenu",W.UINT,W.HMENU,W.UINT,C.c_int,C.c_int,C.c_int,W.HWND,W.LPVOID)
destroy_menu = fn(user,"DestroyMenu",W.BOOL,W.HMENU)
destroy_window = fn(user,"DestroyWindow",W.BOOL,W.HWND)
destroy_icon = fn(user,"DestroyIcon",W.BOOL,W.HICON)
dialog = fn(user,"MessageBoxW",C.c_int,W.HWND,W.LPCWSTR,W.LPCWSTR,W.UINT)


class Tray:
    def __init__(self, icon_path, show, stop, language, change_extension):
        self.language = language
        self.change_extension = change_extension
        self.dialog_open = False
        self.locale = language()
        self.show, self.stop = show, stop
        self.alerts = queue.SimpleQueue()
        self.recreate = user.RegisterWindowMessageW("TaskbarCreated")
        self.proc = WNDPROC(self.window_proc)
        self.cls = WindowClass()
        self.cls.instance = getmodule(None)
        self.cls.name = "ClashToolsLocalMeter"
        self.cls.proc = self.proc
        if not register(C.byref(self.cls)):
            raise C.WinError(C.get_last_error())
        self.window = create(0,self.cls.name,"Traffic Meter",0,0,0,0,0,None,None,self.cls.instance,None)
        if not self.window:
            raise C.WinError(C.get_last_error())
        self.data = IconData()
        n = self.data
        n.size, n.window, n.id, n.message = C.sizeof(n), self.window, 1, MSG_TRAY
        n.icon = load(None, str(icon_path), 1, 32, 32, 0x10)
        n.tip = translate(self.locale, "tray.tip")
        self.add()

    def add(self):
        self.data.flags = 1 | 2 | 4
        notify(0, C.byref(self.data))

    def extension_dialog(self, restore):
        title = translate(self.locale, "tray.restore" if restore else "tray.enable")

        def confirm(message):
            # Yes / No, warning, default to No.
            return dialog(self.window, localize(message, self.locale), title, 0x134) == 6

        self.dialog_open = True
        try:
            try:
                result = self.change_extension(restore, confirm)
            except ExtensionError as exc:
                dialog(self.window, localize(exc.args[0], self.locale), title, 0x40)
            except (OSError, ValueError):
                dialog(self.window, translate(self.locale, "extension.io"), title, 0x30)
            else:
                if result:
                    dialog(self.window, localize(result, self.locale), title, 0x40)
        finally:
            self.dialog_open = False

    def window_proc(self, hwnd, msg, w, l):
        if msg == MSG_TRAY:
            if l in (0x203, 0x405):  # double click or click the warning
                self.show()
            if l == 0x205 and not self.dialog_open:
                menu = newmenu()
                append(menu, 0, 1, translate(self.locale, "tray.open"))
                append(menu, 0x800, 0, None)
                append(menu, 0, 3, translate(self.locale, "tray.enable"))
                append(menu, 0, 4, translate(self.locale, "tray.restore"))
                append(menu, 0x800, 0, None)
                append(menu, 0, 2, translate(self.locale, "tray.quit"))
                p = W.POINT()
                user.GetCursorPos(C.byref(p))
                activate(hwnd)
                cmd = track(menu, 0x102, p.x, p.y, 0, hwnd, None)
                destroy_menu(menu)
                if cmd == 1:
                    self.show()
                elif cmd == 2:
                    self.stop.set()
                elif cmd in (3, 4):
                    self.extension_dialog(restore=cmd == 4)
            return 0
        if msg == self.recreate and hasattr(self,"data"):
            self.add()
            return 0
        if msg == 0x10 or (msg == 0x16 and w):
            self.stop.set()
            return 0
        return default(hwnd,msg,w,l)

    def run(self):
        msg = W.MSG()
        while not self.stop.wait(.15):
            if self.locale != self.language():
                self.locale = self.language()
                self.data.tip = translate(self.locale, "tray.tip")
                self.data.flags = 4
                notify(1, C.byref(self.data))
            while user.PeekMessageW(C.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(C.byref(msg))
                user.DispatchMessageW(C.byref(msg))
            if not self.alerts.empty():
                self.data.flags = 0x10
                self.data.info = self.alerts.get()[:255]
                self.data.title = translate(self.locale, "tray.title")
                self.data.infoFlags = 2
                notify(1,C.byref(self.data))

    def close(self):
        notify(2,C.byref(self.data))
        destroy_window(self.window)
        destroy_icon(self.data.icon)
