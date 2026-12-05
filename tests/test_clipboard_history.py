import io
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from clipboard_history import HistoryService, HistoryStore, canonical_image, snapshot_contents
from windows_clipboard import ClipboardSnapshot
from fakes import FakeMonitor


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "data"
        self.store = HistoryStore(self.directory)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_storage_is_lazy_and_text_dedupe_is_exact(self):
        self.assertEqual(self.store.query(), ([], 0))
        self.assertFalse(self.directory.exists())
        for text, stamp in [("a", 1), ("a ", 2), ("A", 3), ("a\n", 4), (" ", 5), ("a", 6)]:
            self.store.upsert("text", text, stamp)
        rows, total = self.store.query()
        self.assertEqual(total, 5)
        self.assertEqual(rows[0]["content"], "a")
        self.assertEqual(rows[0]["copied_ns"], 6)
        self.store.close()
        self.assertEqual(self.store.query()[1], 5)

    def test_images_dedupe_by_pixels_and_survive_source_deletion(self):
        image = Image.new("RGB", (123, 67), (10, 20, 30))
        paths = [Path(self.temp.name) / "one.bmp", Path(self.temp.name) / "two.png"]
        for index, path in enumerate(paths):
            image.save(path)
            snapshot = ClipboardSnapshot("files", (str(path),), index, 100 + index)
            kind, content = snapshot_contents(snapshot)[0]
            self.store.upsert(kind, content, snapshot.captured_ns)
            path.unlink()
        rows, total = self.store.query()
        self.assertEqual(total, 1)
        self.assertEqual(rows[0]["copied_ns"], 101)
        saved = self.store.image(rows[0])
        self.assertEqual(saved.size, image.size)
        self.assertEqual(saved.tobytes(), image.convert("RGBA").tobytes())
        self.assertEqual(len(list((self.directory / "images").glob("*.png"))), 1)
        self.store.delete(rows[0]["id"])
        self.assertFalse(list((self.directory / "images").glob("*.png")))
        self.assertFalse(list((self.directory / "thumbnails").glob("*.png")))

    def test_files_are_all_or_nothing_and_animation_uses_first_frame(self):
        path = Path(self.temp.name) / "image.png"
        Image.new("RGB", (10, 10), "red").save(path)
        mixed = ClipboardSnapshot("files", (str(path), str(Path(self.temp.name) / "document.pdf")), 1, 1)
        self.assertEqual(snapshot_contents(mixed), [])
        bad = Path(self.temp.name) / "bad.png"
        bad.write_bytes(b"not an image")
        with self.assertRaises(OSError):
            snapshot_contents(ClipboardSnapshot("files", (str(path), str(bad)), 1, 1))
        gif = Path(self.temp.name) / "animation.gif"
        Image.new("RGB", (10, 10), "red").save(gif, save_all=True,
            append_images=[Image.new("RGB", (10, 10), "blue")], duration=100, loop=0)
        result = snapshot_contents(ClipboardSnapshot("files", (str(gif),), 1, 1))[0][1]
        self.assertEqual(result.getpixel((0, 0)), (255, 0, 0, 255))

    def test_search_is_literal_and_keyset_pages_do_not_duplicate_equal_dates(self):
        for index in range(415):
            self.store.upsert("text", f"Record {index} %_ 中文", 1_700_000_000_000_000_000)
        first, total = self.store.query()
        second, _ = self.store.query(before=(first[-1]["copied_ns"], first[-1]["id"]))
        third, _ = self.store.query(before=(second[-1]["copied_ns"], second[-1]["id"]))
        self.assertEqual(total, 415)
        self.assertEqual([len(first), len(second), len(third)], [200, 200, 15])
        self.assertEqual(len({r["id"] for r in first + second + third}), 415)
        self.assertEqual(self.store.query(search="%_")[1], 415)
        self.assertEqual(self.store.query(search="RECORD 414")[1], 1)
        self.assertEqual(self.store.query(search="missing")[1], 0)
        self.store.delete()
        self.assertEqual(self.store.query(), ([], 0))

    def test_image_write_failure_does_not_insert_record(self):
        with patch.object(self.store, "_atomic_image", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.store.upsert("image", Image.new("RGBA", (3, 3)), 1)
        self.assertEqual(self.store.query()[1], 0)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name) / "data"
        self.service = HistoryService(self.directory, monitor_factory=FakeMonitor)
        self.service.start(True)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def event(self, kind):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            event = self.service.events.get(timeout=max(.01, deadline - time.monotonic()))
            if event["type"] == kind:
                return event
            if event["type"] == "fatal":
                self.fail(event["message"])
        self.fail("Timed out waiting for " + kind)

    def capture(self, text, stamp=1):
        self.service.capture(ClipboardSnapshot("text", text, stamp, stamp), self.service.monitor.generation)

    def test_pause_invalidates_pending_capture_and_resume_records_new_changes(self):
        self.service.set_enabled(False)
        self.capture("paused")
        self.service.request("page", token=1, search="")
        self.assertEqual(self.event("page")["total"], 0)
        self.assertFalse(self.directory.exists())
        self.service.set_enabled(True)
        self.capture("new", 2)
        self.event("changed")
        self.service.request("page", token=2, search="")
        self.assertEqual(self.event("page")["rows"][0]["content"], "new")

    def test_copy_text_and_image_use_full_saved_content(self):
        self.capture("full\ntext", 1)
        image = Image.new("RGBA", (800, 600), (20, 30, 40, 100))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        self.service.capture(ClipboardSnapshot("png", buffer.getvalue(), 2, 2), self.service.monitor.generation)
        self.event("changed")
        self.event("changed")
        self.service.request("page", token=1, search="")
        records = self.event("page")["rows"]
        for record in records:
            self.service.request("copy", record_id=record["id"])
            self.event("copied")
        copies = self.service.monitor.clipboard.copied
        self.assertEqual(copies[0][0], "image")
        self.assertEqual(copies[0][1].size, (800, 600))
        self.assertEqual(copies[0][1].getpixel((0, 0)), (20, 30, 40, 100))
        self.assertEqual(copies[1], ("text", "full\ntext"))

    def test_shutdown_flushes_accepted_captures(self):
        for index in range(30):
            self.capture(str(index), index)
        self.service.close()
        store = HistoryStore(self.directory)
        try:
            self.assertEqual(store.query()[1], 30)
        finally:
            store.close()

    def test_storage_error_pauses_recording_and_does_not_reset_database(self):
        with patch.object(self.service.store, "upsert", side_effect=OSError("disk full")):
            self.capture("not saved")
            event = self.service.events.get(timeout=3)
        self.assertEqual(event["type"], "fatal")
        self.assertFalse(self.service.enabled)
        self.assertFalse(self.service.monitor.enabled)


if __name__ == "__main__":
    unittest.main()
