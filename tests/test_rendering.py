import bisect
import random
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from main import CopyPasteTool, RoundedButton, RowHeights
from fakes import NullHistoryService


class RowHeightsTests(unittest.TestCase):
    def test_prefix_and_lookup_match_variable_height_rows(self):
        rng = random.Random(27)
        heights = RowHeights(1000)
        for _ in range(400):
            heights.set(rng.randrange(1000), rng.randrange(76, 1800))
        offsets = [0]
        for height in heights.values:
            offsets.append(offsets[-1] + height)
        for index, expected in enumerate(offsets):
            self.assertEqual(heights.prefix(index), expected)
        for y in [0, *offsets, *(rng.randrange(offsets[-1]) for _ in range(500))]:
            expected = min(bisect.bisect_right(offsets, y) - 1, 999)
            self.assertEqual(heights.index_at(y), expected)
        self.assertEqual(RowHeights(0).prefix(0), 0)
        self.assertEqual(RowHeights(0).index_at(0), 0)


class RenderingTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, tb: self.errors.append(value)
        self.tabs = [
            {"id": str(t), "name": f"Tab {t}", "items": [
                {"id": f"{t}-{i}", "description": f"条目 {i}", "content": f"Text {i}"}
                for i in range(2000)
            ]}
            for t in range(30)
        ]
        with patch.object(CopyPasteTool, "load_data", lambda app: setattr(app, "tabs", self.tabs)):
            self.app = CopyPasteTool(self.root, history_service=NullHistoryService())
        self.temp = tempfile.TemporaryDirectory()
        self.app.data_file = str(Path(self.temp.name) / "data.json")
        self.app.notebook.select(self.app.tab_frames["0"])
        self.settle()

    def tearDown(self):
        try:
            self.assertEqual(self.errors, [], f"Tk callback failures: {self.errors}")
        finally:
            self.app.close()
            self.temp.cleanup()

    def settle(self):
        for _ in range(3):
            self.root.update()
            tab_id = self.app.get_selected_tab_id()
            if tab_id is not None:
                self.app.render_visible_items(tab_id)
        self.root.update()

    def select(self, tab_id):
        self.app.notebook.select(self.app.tab_frames[tab_id])
        self.settle()

    def test_large_dataset_uses_lazy_bounded_tab_and_row_caches(self):
        self.assertEqual(len(self.app.tab_frames), 30)
        self.assertEqual(len(self.app.tab_canvases), 1)
        for tab_id in map(str, range(30)):
            self.select(tab_id)
            self.assertLessEqual(len(self.app.tab_canvases), self.app.max_cached_tabs)
            layout = self.app.tab_layouts[tab_id]
            self.assertLess(len(layout["measured"]), 25)
            self.assertLess(len(layout["rendered"]), 25)
        self.assertEqual(len(self.app.tab_layouts), 4)
        self.assertEqual(sum(len(frame.winfo_children()) for frame in self.app.tab_frames.values()), 8)

    def test_scroll_reuses_rows_and_returning_tab_keeps_position(self):
        canvas = self.app.tab_canvases["0"]
        before = set(canvas.find_withtag("row:3"))
        canvas.yview_scroll(1, "units")
        self.settle()
        self.assertTrue(before)
        self.assertEqual(before, set(canvas.find_withtag("row:3")))
        canvas.yview_moveto(.45)
        self.settle()
        top = canvas.canvasy(0)
        visible = tuple(canvas.find_all())
        self.select("1")
        self.select("0")
        self.assertEqual(canvas.canvasy(0), top)
        self.assertEqual(tuple(canvas.find_all()), visible)
        self.assertLess(len(self.app.virtual_item_actions["0"]), 75)

    def assert_row_contains_text(self, tab_id, index):
        canvas = self.app.tab_canvases[tab_id]
        objects = canvas.find_withtag(f"row:{index}")
        row_box = canvas.bbox(objects[0])
        texts = [obj for obj in objects if canvas.type(obj) == "text"][:2]
        desc, content = [canvas.bbox(obj) for obj in texts]
        for box in (desc, content):
            self.assertGreaterEqual(box[0], row_box[0])
            self.assertLessEqual(box[2], row_box[2])
            self.assertGreaterEqual(box[1], row_box[1])
            self.assertLessEqual(box[3], row_box[3])
        self.assertLess(desc[3], content[1])
        copy_box = canvas.bbox(f"{tab_id}:{index}:copy")
        self.assertLess(max(desc[2], content[2]), copy_box[0])
        return row_box[3] - row_box[1]

    def test_multiline_unicode_long_words_and_resize_fit_cards(self):
        items = self.tabs[0]["items"]
        items[0].update(description="很长的描述🙂 " * 40,
                        content="第一行\n\n带制表符\t的内容\n" + "LongUnbrokenWord" * 35)
        self.app.refresh_current_list(force=True)
        self.settle()
        narrow_height = self.assert_row_contains_text("0", 0)
        self.assertGreater(narrow_height, 86)
        canvas = self.app.tab_canvases["0"]
        content_obj = canvas.find_withtag("row:0")[2]
        self.assertEqual(canvas.itemcget(content_obj, "text"), "内容: " + items[0]["content"])
        self.root.geometry("1100x750")
        self.settle()
        wide_height = self.assert_row_contains_text("0", 0)
        self.assertLess(wide_height, narrow_height)
        self.root.geometry("640x750")
        self.settle()
        self.assertEqual(self.assert_row_contains_text("0", 0), narrow_height)

    def test_reaching_last_row_and_invalidating_edits_and_empty_list(self):
        canvas = self.app.tab_canvases["0"]
        canvas.yview_moveto(1)
        self.settle()
        self.assertIn(1999, self.app.tab_layouts["0"]["rendered"])
        self.assert_row_contains_text("0", 1999)
        self.tabs[0]["items"] = []
        self.app.refresh_current_list(force=True)
        self.settle()
        self.assertTrue(canvas.find_withtag("empty"))
        self.assertFalse(canvas.find_withtag("virtual_item"))
        self.assertFalse(self.app.virtual_item_actions["0"])
        self.tabs[0]["items"] = [{"id": "new", "description": "New", "content": "a\nb\nc"}]
        self.app.refresh_current_list(force=True)
        self.settle()
        self.assertFalse(canvas.find_withtag("empty"))
        self.assertEqual(len(self.app.virtual_item_actions["0"]), 3)
        self.assert_row_contains_text("0", 0)

    def test_scroll_to_bottom_reveals_last_lines_of_a_tall_final_row(self):
        self.tabs[0]["items"][-1]["content"] = "Last row line\n" * 120
        self.app.refresh_current_list(force=True)
        self.settle()
        canvas = self.app.tab_canvases["0"]
        canvas.yview_moveto(1)
        self.settle()
        self.assertIn(1999, self.app.tab_layouts["0"]["rendered"])
        self.assert_row_contains_text("0", 1999)
        content = canvas.find_withtag("row:1999")[2]
        self.assertLessEqual(canvas.bbox(content)[3], canvas.canvasy(canvas.winfo_height()))

    def test_deleting_tab_destroys_its_widgets_and_callbacks(self):
        self.select("1")
        canvas = self.app.tab_canvases["1"]
        frame = self.app.tab_frames["1"]
        self.app.schedule_render("1")
        self.app.ask_yes_no = lambda *args: True
        self.app.delete_tab()
        self.settle()
        self.assertFalse(canvas.winfo_exists())
        self.assertFalse(frame.winfo_exists())
        self.assertNotIn("1", self.app.tab_layouts)
        self.assertNotIn("1", self.app._render_after_ids)
        self.assertEqual(len(self.app.tabs), 29)

    def test_action_hit_target_dispatches_after_scrolling(self):
        canvas = self.app.tab_canvases["0"]
        canvas.yview_moveto(.4)
        self.settle()
        top = canvas.canvasy(0)
        index = self.app.tab_layouts["0"]["heights"].index_at(top) + 1
        copied = []
        self.app.copy_to_clipboard = lambda item: copied.append(item["id"])
        box = canvas.bbox(f"0:{index}:copy")
        x = int((box[0] + box[2]) / 2)
        y = int((box[1] + box[3]) / 2 - top)
        canvas.event_generate("<Motion>", x=x, y=y)
        canvas.event_generate("<Button-1>", x=x, y=y)
        self.settle()
        self.assertEqual(copied, [f"0-{index}"])

    def test_idle_rendering_does_not_schedule_itself_forever(self):
        self.settle()
        self.assertFalse(self.app._render_after_ids)
        self.root.update()
        self.assertFalse(self.app._render_after_ids)


if __name__ == "__main__":
    unittest.main()
