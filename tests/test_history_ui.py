import io
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from clipboard_history import HistoryService
from history_ui import HISTORY_TAB_ID, ImagePreview
from main import CopyPasteTool, RowHeights
from windows_clipboard import ClipboardSnapshot
from fakes import FakeMonitor


class HistoryViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = HistoryService(Path(self.temp.name) / "data", monitor_factory=FakeMonitor)
        self.root = tk.Tk()
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, tb: self.errors.append(value)
        with patch.object(CopyPasteTool, "get_application_path", return_value=self.temp.name):
            self.app = CopyPasteTool(self.root, history_service=self.service)
        self.view = self.app.history_view
        self.wait(lambda: self.view.loaded and not self.view.loading)

    def tearDown(self):
        try:
            self.assertEqual(self.errors, [])
        finally:
            self.app.close()
            self.temp.cleanup()

    def wait(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                self.root.update_idletasks()
                return
            time.sleep(.01)
        self.fail("UI condition timed out")

    def capture(self, kind, content, stamp=None):
        stamp = stamp or time.time_ns()
        self.service.capture(ClipboardSnapshot(kind, content, stamp, stamp), self.service.monitor.generation)

    def rendered(self):
        return not self.view.loading and bool(self.view.rendered)

    def test_fixed_tab_is_protected_and_switch_setting_is_persisted_without_data_folder(self):
        self.assertEqual(self.app.get_selected_tab_id(), HISTORY_TAB_ID)
        self.assertEqual(self.app.notebook.tabs()[0], str(self.view))
        self.assertFalse(any(button.enabled for button in self.app.normal_tab_buttons))
        self.app.rename_tab()
        self.app.delete_tab()
        self.app.open_create_window()
        self.assertEqual(len(self.app.tabs), 1)
        self.assertFalse((Path(self.temp.name) / "data").exists())
        self.view.enabled.set(False)
        self.view.toggle()
        saved = json.loads(Path(self.app.data_file).read_text(encoding="utf-8"))
        self.assertFalse(saved["settings"]["clipboard_history_enabled"])
        self.assertEqual(len(saved["tabs"]), 1)
        self.assertFalse((Path(self.temp.name) / "data").exists())
        self.app.notebook.select(self.app.tab_frames[self.app.tabs[0]["id"]])
        self.wait(lambda: all(button.enabled for button in self.app.normal_tab_buttons))

    def test_text_dates_wrapping_dedupe_and_search_staleness(self):
        first = "长文本🙂\n" * 40
        self.capture("text", first, 1_700_000_000_000_000_000)
        self.wait(lambda: self.view.total == 1 and self.rendered())
        self.capture("text", "second", 1_800_000_000_000_000_000)
        self.wait(lambda: self.view.total == 2 and self.rendered())
        self.capture("text", first, 1_900_000_000_000_000_000)
        self.wait(lambda: self.rendered() and self.view.rows[0]["copied_ns"] == 1_900_000_000_000_000_000)
        canvas = self.view.canvas
        objects = canvas.find_withtag("history:0")
        card = canvas.bbox(objects[0])
        text_objects = [obj for obj in objects if canvas.type(obj) == "text"]
        content, date = canvas.bbox(text_objects[0]), canvas.bbox(text_objects[-1])
        self.assertLess(content[3], date[1])
        self.assertLessEqual(date[2], card[2])
        self.assertLessEqual(date[3], card[3])
        self.view.search.set("second")
        self.wait(lambda: self.view.total == 1 and self.rendered() and self.view.rows[0]["content"] == "second")
        token = self.view.query_token
        self.view.search.set("no-match")
        self.view.handle({"type": "page", "token": token, "rows": [], "total": 999})
        self.assertNotEqual(self.view.total, 999)
        self.wait(lambda: self.view.total == 0 and not self.view.loading)
        self.view.search.set("")
        self.wait(lambda: self.view.total == 2 and self.rendered())

    def test_image_thumbnail_preview_and_delete(self):
        image = Image.new("RGBA", (1200, 2400), (40, 80, 120, 150))
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        self.capture("png", stream.getvalue())
        self.wait(lambda: self.view.total == 1 and bool(self.view.photos) and self.rendered())
        photo = next(iter(self.view.photos.values()))
        self.assertLessEqual(photo.width(), 320)
        self.assertLessEqual(photo.height(), 180)
        preview = ImagePreview(self.view, self.view.rows[0])
        self.view.preview_windows[preview.session] = preview
        self.wait(lambda: preview.photo is not None)
        self.assertLessEqual(preview.photo.width(), preview.canvas.winfo_width())
        preview.set_mode("actual")
        self.wait(lambda: preview.photo.width() == 1200)
        self.assertEqual(preview.photo.height(), 2400)
        preview.close()
        self.service.request("delete", record_id=self.view.rows[0]["id"])
        self.wait(lambda: self.view.total == 0 and not self.view.loading)
        self.assertFalse(list((Path(self.temp.name) / "data" / "images").glob("*.png")))

    def test_pagination_keeps_render_count_small(self):
        for index in range(230):
            self.capture("text", f"Record {index}", index + 1)
        self.wait(lambda: self.view.total == 230 and self.rendered())
        self.assertEqual(len(self.view.rows), 200)
        self.assertLess(len(self.view.rendered), 25)
        self.view.canvas.yview_moveto(1)
        self.wait(lambda: len(self.view.rows) == 230 and not self.view.loading)
        self.assertEqual(len({row["id"] for row in self.view.rows}), 230)


class GrowingLayoutTests(unittest.TestCase):
    def test_extending_keeps_measured_heights_and_prefixes(self):
        heights = RowHeights(3)
        heights.set(1, 450)
        heights.extend(200)
        total = 0
        for index, value in enumerate(heights.values):
            self.assertEqual(heights.prefix(index), total)
            total += value
        self.assertEqual(heights.prefix(203), total)
        self.assertEqual(heights.values[1], 450)


if __name__ == "__main__":
    unittest.main()
