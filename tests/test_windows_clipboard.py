"""Opt-in OS integration test. Restores the previous supported clipboard snapshot."""

import io
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import tkinter as tk
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, BmpImagePlugin
from clipboard_history import HistoryService, snapshot_contents
from windows_clipboard import CF_DIB, CF_DIBV5, CF_HDROP, ClipboardMonitor, WindowsClipboard


@unittest.skipUnless(os.environ.get("RUN_CLIPBOARD_INTEGRATION") == "1", "Explicit OS clipboard test opt-in required")
class WindowsClipboardTests(unittest.TestCase):
    def test_real_notifications_text_image_files_pause_and_restore(self):
        clipboard = WindowsClipboard()
        original = clipboard.snapshot()
        temporary = tempfile.TemporaryDirectory()
        service = HistoryService(Path(temporary.name) / "data")
        service.start(True)
        self.assertTrue(service.monitor.hwnd)
        owner = service.monitor.hwnd
        pump = None

        def page():
            if pump is not None:
                pump()
            service.request("page", token=1, search="")
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                event = service.events.get(timeout=4)
                if event["type"] == "fatal":
                    self.fail(event["message"])
                if event["type"] == "page":
                    return event["rows"]
            self.fail("query timeout")

        def wait_count(count):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                rows = page()
                if len(rows) == count:
                    return rows
                time.sleep(.03)
            self.fail(f"Expected {count} records")

        def files(paths):
            payload = struct.pack("<IiiII", 20, 0, 0, 0, 1)
            payload += ("\0".join(map(str, paths)) + "\0\0").encode("utf-16le")
            clipboard.write_formats([(CF_HDROP, payload)], owner)

        try:
            clipboard.write_text("Integration 中文🙂\nText", owner)
            rows = wait_count(1)
            text_id = rows[0]["id"]
            clipboard.write_text("second", owner)
            wait_count(2)
            clipboard.write_text("Integration 中文🙂\nText", owner)
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                rows = page()
                if rows[0]["id"] == text_id:
                    break
                time.sleep(.03)
            self.assertEqual(rows[0]["id"], text_id)
            rgba = Image.new("RGBA", (123, 67), (10, 80, 200, 100))
            clipboard.write_image(rgba, owner)
            wait_count(3)
            returned = snapshot_contents(clipboard.snapshot())[0][1]
            self.assertEqual(returned.tobytes(), rgba.tobytes())
            self.assertEqual(returned.size, rgba.size)
            clipboard._open()
            try:
                dib5 = clipboard._bytes(CF_DIBV5)
                dib = clipboard._bytes(CF_DIB)
            finally:
                clipboard._close()
            decoded = BmpImagePlugin.DibImageFile(io.BytesIO(dib5)).convert("RGBA")
            self.assertEqual(decoded.tobytes(), rgba.tobytes())
            self.assertEqual(BmpImagePlugin.DibImageFile(io.BytesIO(dib)).size, rgba.size)
            a, b = Path(temporary.name) / "a.png", Path(temporary.name) / "b.bmp"
            rgba.save(a)
            Image.new("RGB", (20, 30), "red").save(b)
            files([a, b])
            rows = wait_count(4)
            a.unlink()
            b.unlink()
            pdf = Path(temporary.name) / "document.pdf"
            pdf.write_bytes(b"test")
            files([pdf])
            time.sleep(.15)
            self.assertEqual(len(page()), 4)
            service.set_enabled(False)
            clipboard.write_text("must not be recorded", owner)
            time.sleep(.15)
            self.assertEqual(len(page()), 4)
            service.set_enabled(True)
            time.sleep(.1)
            self.assertEqual(len(page()), 4)
            clipboard.write_text("resumed", owner)
            wait_count(5)
            image_id = next(row["id"] for row in page() if row["kind"] == "image" and row["width"] == 123)
            service.request("copy", record_id=image_id)
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                event = service.events.get(timeout=4)
                if event["type"] == "copied":
                    break
                if event["type"] == "fatal":
                    self.fail(event["message"])
            returned = snapshot_contents(clipboard.snapshot())[0][1]
            self.assertEqual(returned.tobytes(), rgba.tobytes())
            root = tk.Tk()
            root.withdraw()
            pump = root.update
            try:
                root.clipboard_clear()
                root.clipboard_append("Copied from Tk ordinary tab")
                root.update()
                rows = wait_count(6)
                self.assertEqual(rows[0]["content"], "Copied from Tk ordinary tab")
            finally:
                pump = None
                root.destroy()
        finally:
            service.set_enabled(False)
            if original is None:
                clipboard._open(owner)
                try:
                    clipboard.user.EmptyClipboard()
                finally:
                    clipboard._close()
            elif original.kind == "text":
                clipboard.write_text(original.payload, owner)
            elif original.kind == "files":
                files(original.payload)
            else:
                clipboard.write_formats([(clipboard.png_format if original.kind == "png" else CF_DIB,
                                          original.payload)], owner)
            service.close()
            self.assertFalse(service.monitor.thread.is_alive())
            self.assertFalse(service.thread.is_alive())
            temporary.cleanup()


if __name__ == "__main__":
    unittest.main()
