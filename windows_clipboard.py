"""Windows clipboard notifications and owned, persistent clipboard data."""

import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import io
import struct
import threading
import time
import uuid
import queue


CF_TEXT, CF_DIB, CF_UNICODETEXT, CF_HDROP, CF_DIBV5 = 1, 8, 13, 15, 17
WM_CLIPBOARDUPDATE = 0x031D
_CLIPBOARD_LOCK = threading.RLock()


@dataclass(frozen=True)
class ClipboardSnapshot:
    kind: str
    payload: object
    sequence: int
    captured_ns: int


class ClipboardBusy(OSError):
    pass


class WindowsClipboard:
    def __init__(self):
        self.user = C.WinDLL("user32", use_last_error=True)
        self.kernel = C.WinDLL("kernel32", use_last_error=True)
        self.shell = C.WinDLL("shell32", use_last_error=True)
        signatures = {
            "OpenClipboard": ([W.HWND], W.BOOL),
            "CloseClipboard": ([], W.BOOL),
            "EmptyClipboard": ([], W.BOOL),
            "GetClipboardData": ([W.UINT], W.HANDLE),
            "SetClipboardData": ([W.UINT, W.HANDLE], W.HANDLE),
            "IsClipboardFormatAvailable": ([W.UINT], W.BOOL),
            "GetClipboardSequenceNumber": ([], W.DWORD),
            "RegisterClipboardFormatW": ([W.LPCWSTR], W.UINT),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(self.user, name)
            fn.argtypes, fn.restype = args, result
        for name, args, result in (
            ("GlobalAlloc", [W.UINT, C.c_size_t], W.HGLOBAL),
            ("GlobalLock", [W.HGLOBAL], C.c_void_p),
            ("GlobalUnlock", [W.HGLOBAL], W.BOOL),
            ("GlobalSize", [W.HGLOBAL], C.c_size_t),
            ("GlobalFree", [W.HGLOBAL], W.HGLOBAL),
            ("GetModuleHandleW", [W.LPCWSTR], W.HMODULE),
        ):
            fn = getattr(self.kernel, name)
            fn.argtypes, fn.restype = args, result
        self.shell.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
        self.shell.DragQueryFileW.restype = W.UINT
        self.png_format = self.user.RegisterClipboardFormatW("PNG")

    def _open(self, owner=None):
        _CLIPBOARD_LOCK.acquire()
        for _ in range(6):
            if self.user.OpenClipboard(owner):
                return
            time.sleep(.01)
        _CLIPBOARD_LOCK.release()
        raise ClipboardBusy("剪切板正被其他程序占用，请稍后重试")

    def _close(self):
        try:
            self.user.CloseClipboard()
        finally:
            _CLIPBOARD_LOCK.release()

    def _bytes(self, fmt):
        handle = self.user.GetClipboardData(fmt)
        if not handle:
            raise C.WinError(C.get_last_error())
        pointer = self.kernel.GlobalLock(handle)
        if not pointer:
            raise C.WinError(C.get_last_error())
        try:
            return C.string_at(pointer, self.kernel.GlobalSize(handle))
        finally:
            self.kernel.GlobalUnlock(handle)

    def snapshot(self):
        # Clipboard owners can advertise a format before delayed rendering is ready.
        for attempt in range(8):
            try:
                return self._snapshot_once()
            except OSError:
                if attempt == 7:
                    raise
                time.sleep(.015)

    def _snapshot_once(self):
        self._open()
        try:
            sequence = self.user.GetClipboardSequenceNumber()
            captured_ns = time.time_ns()
            available = self.user.IsClipboardFormatAvailable
            if available(CF_HDROP):
                handle = self.user.GetClipboardData(CF_HDROP)
                count = self.shell.DragQueryFileW(handle, 0xFFFFFFFF, None, 0)
                paths = []
                for index in range(count):
                    length = self.shell.DragQueryFileW(handle, index, None, 0)
                    buffer = C.create_unicode_buffer(length + 1)
                    self.shell.DragQueryFileW(handle, index, buffer, length + 1)
                    paths.append(buffer.value)
                return ClipboardSnapshot("files", tuple(paths), sequence, captured_ns)
            for fmt in (self.png_format, CF_DIBV5, CF_DIB):
                if available(fmt):
                    return ClipboardSnapshot("png" if fmt == self.png_format else "dib",
                                             self._bytes(fmt), sequence, captured_ns)
            if available(CF_UNICODETEXT):
                handle = self.user.GetClipboardData(CF_UNICODETEXT)
                pointer = self.kernel.GlobalLock(handle) if handle else None
                if not pointer:
                    raise C.WinError(C.get_last_error())
                try:
                    text = C.wstring_at(pointer)
                finally:
                    self.kernel.GlobalUnlock(handle)
                if text:
                    return ClipboardSnapshot("text", text, sequence, captured_ns)
            return None
        finally:
            self._close()

    def write_formats(self, formats, owner):
        """Ownership of successfully published HGLOBALs transfers to Windows."""
        allocated = []
        try:
            for fmt, data in formats:
                handle = self.kernel.GlobalAlloc(0x0002, len(data))
                if not handle:
                    raise MemoryError("无法分配剪切板内存")
                allocated.append([fmt, handle])
                pointer = self.kernel.GlobalLock(handle)
                if not pointer:
                    raise C.WinError(C.get_last_error())
                try:
                    C.memmove(pointer, data, len(data))
                finally:
                    self.kernel.GlobalUnlock(handle)
            self._open(owner)
            try:
                if not self.user.EmptyClipboard():
                    raise C.WinError(C.get_last_error())
                for entry in allocated:
                    if not self.user.SetClipboardData(entry[0], entry[1]):
                        raise C.WinError(C.get_last_error())
                    entry[1] = None
            finally:
                self._close()
        finally:
            for _, handle in allocated:
                if handle:
                    self.kernel.GlobalFree(handle)

    def write_text(self, text, owner):
        self.write_formats([(CF_UNICODETEXT, (text + "\0").encode("utf-16le"))], owner)

    def write_image(self, image, owner):
        rgba = image.convert("RGBA")
        png = io.BytesIO()
        rgba.save(png, format="PNG")
        width, height = rgba.size
        # Top-down BITMAPV5HEADER with explicit RGBA masks and sRGB color space.
        header = bytearray(124)
        struct.pack_into("<IiiHHIIiiII", header, 0, 124, width, -height, 1, 32, 3,
                         width * height * 4, 0, 0, 0, 0)
        struct.pack_into("<IIIII", header, 40, 0x00FF0000, 0x0000FF00, 0x000000FF,
                         0xFF000000, 0x73524742)
        dib5 = bytes(header) + rgba.tobytes("raw", "BGRA")
        # A 24-bit fallback for applications that do not understand alpha or PNG.
        rgb = image.convert("RGB")
        bmp = io.BytesIO()
        rgb.save(bmp, format="BMP")
        self.write_formats([(self.png_format, png.getvalue()), (CF_DIBV5, dib5),
                            (CF_DIB, bmp.getvalue()[14:])], owner)


class ClipboardMonitor:
    def __init__(self, on_snapshot, on_error, clipboard=None):
        self.clipboard = clipboard or WindowsClipboard()
        self.on_snapshot, self.on_error = on_snapshot, on_error
        self.enabled = threading.Event()
        self.ready = threading.Event()
        self.hwnd = None
        self.error = None
        self.last_sequence = 0
        self.generation = 0
        self.notifications = queue.Queue()
        self.reader = threading.Thread(target=self._read, name="clipboard-capture", daemon=True)
        self.thread = threading.Thread(target=self._run, name="clipboard-notifications", daemon=True)

    def start(self, enabled=True):
        self.reader.start()
        self.thread.start()
        if not self.ready.wait(3):
            raise RuntimeError("剪切板监听启动超时")
        if self.error:
            raise self.error
        self.set_enabled(enabled)

    def set_enabled(self, enabled):
        self.enabled.clear()
        self.generation += 1
        self.last_sequence = self.clipboard.user.GetClipboardSequenceNumber()
        if enabled:
            self.enabled.set()

    def stop(self):
        self.enabled.clear()
        if self.hwnd:
            self.clipboard.user.PostMessageW(self.hwnd, 0x0010, 0, 0)
        if self.thread.is_alive():
            self.thread.join(1)
        self.notifications.put(None)
        if self.reader.is_alive():
            self.reader.join(1)

    def _read(self):
        last_captured = None
        while True:
            notification = self.notifications.get()
            if notification is None:
                return
            sequence, generation = notification
            if not self.enabled.is_set() or generation != self.generation:
                continue
            try:
                snapshot = self.clipboard.snapshot()
                key = (generation, snapshot.sequence) if snapshot else None
                if snapshot and key != last_captured and self.enabled.is_set() and generation == self.generation:
                    last_captured = key
                    self.on_snapshot(snapshot, generation)
            except Exception as exc:
                self.on_error(str(exc))

    def _run(self):
        user = self.clipboard.user
        callback_type = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

        class WindowClass(C.Structure):
            _fields_ = [("style", W.UINT), ("procedure", callback_type),
                        ("class_extra", C.c_int), ("window_extra", C.c_int),
                        ("instance", W.HINSTANCE), ("icon", W.HICON), ("cursor", W.HANDLE),
                        ("background", W.HBRUSH), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]

        for name, args, result in (
            ("RegisterClassW", [C.POINTER(WindowClass)], W.ATOM),
            ("UnregisterClassW", [W.LPCWSTR, W.HINSTANCE], W.BOOL),
            ("CreateWindowExW", [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int,
                                 C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID], W.HWND),
            ("DefWindowProcW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], C.c_ssize_t),
            ("AddClipboardFormatListener", [W.HWND], W.BOOL),
            ("RemoveClipboardFormatListener", [W.HWND], W.BOOL),
            ("PostMessageW", [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
            ("DestroyWindow", [W.HWND], W.BOOL),
            ("PostQuitMessage", [C.c_int], None),
            ("GetMessageW", [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], C.c_int),
            ("TranslateMessage", [C.POINTER(W.MSG)], W.BOOL),
            ("DispatchMessageW", [C.POINTER(W.MSG)], C.c_ssize_t),
        ):
            fn = getattr(user, name)
            fn.argtypes, fn.restype = args, result

        @callback_type
        def procedure(hwnd, message, wparam, lparam):
            if message == WM_CLIPBOARDUPDATE:
                sequence = user.GetClipboardSequenceNumber()
                if self.enabled.is_set() and sequence != self.last_sequence:
                    self.last_sequence = sequence
                    self.notifications.put((sequence, self.generation))
                return 0
            if message == 0x0010:
                user.RemoveClipboardFormatListener(hwnd)
                user.DestroyWindow(hwnd)
                return 0
            if message == 0x0002:
                user.PostQuitMessage(0)
                return 0
            return user.DefWindowProcW(hwnd, message, wparam, lparam)

        name = "CopyPasteHistory_" + uuid.uuid4().hex
        instance = self.clipboard.kernel.GetModuleHandleW(None)
        window_class = WindowClass(0, procedure, 0, 0, instance, None, None, None, None, name)
        registered = False
        try:
            if not user.RegisterClassW(C.byref(window_class)):
                raise C.WinError(C.get_last_error())
            registered = True
            self.hwnd = user.CreateWindowExW(0, name, name, 0, 0, 0, 0, 0, W.HWND(-3), None, instance, None)
            if not self.hwnd or not user.AddClipboardFormatListener(self.hwnd):
                raise C.WinError(C.get_last_error())
            self.ready.set()
            message = W.MSG()
            while True:
                result = user.GetMessageW(C.byref(message), None, 0, 0)
                if result == 0:
                    break
                if result == -1:
                    raise C.WinError(C.get_last_error())
                user.TranslateMessage(C.byref(message))
                user.DispatchMessageW(C.byref(message))
        except Exception as exc:
            self.error = exc
            self.on_error(str(exc))
        finally:
            if self.hwnd:
                user.RemoveClipboardFormatListener(self.hwnd)
                user.DestroyWindow(self.hwnd)
                self.hwnd = None
            if registered:
                user.UnregisterClassW(name, instance)
            self.ready.set()
