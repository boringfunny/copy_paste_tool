"""Lazy local storage and background jobs for clipboard history."""

from collections import OrderedDict
import hashlib
import io
import os
from pathlib import Path
import queue
import sqlite3
import struct
import threading
import uuid

from PIL import Image, ImageOps, BmpImagePlugin

from windows_clipboard import ClipboardMonitor


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".dib", ".gif", ".tif", ".tiff", ".webp", ".ico", ".avif", ".apng"}


class SnapshotDecodeError(ValueError):
    pass


def canonical_image(image):
    image.seek(0)
    result = ImageOps.exif_transpose(image).convert("RGBA")
    result.load()
    result.info.clear()
    return result


def snapshot_contents(snapshot):
    if snapshot.kind == "text":
        return [("text", snapshot.payload)] if snapshot.payload else []
    if snapshot.kind == "files":
        if not snapshot.payload or any(Path(path).suffix.lower() not in IMAGE_EXTENSIONS for path in snapshot.payload):
            return []
        images = []
        # Decode the complete list first: a mixed/broken list must not partially enter history.
        for path in snapshot.payload:
            with Image.open(path) as image:
                images.append(("image", canonical_image(image)))
        return images
    with io.BytesIO(snapshot.payload) as buffer:
        image = BmpImagePlugin.DibImageFile(buffer) if snapshot.kind == "dib" else Image.open(buffer)
        with image:
            return [("image", canonical_image(image))]


class HistoryStore:
    def __init__(self, data_dir):
        self.directory = Path(data_dir)
        self.path = self.directory / "clipboard_history.sqlite3"
        self.connection = None

    def _connect(self, create=False):
        if self.connection is not None:
            return self.connection
        if not create and not self.path.exists():
            return None
        if create:
            self.directory.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=3)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS entries (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, fingerprint TEXT UNIQUE NOT NULL,
                    content TEXT, image_name TEXT, width INTEGER, height INTEGER,
                    copied_ns INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS entries_recency ON entries(copied_ns DESC, id DESC);
                PRAGMA user_version=1;
            """)
        except Exception:
            connection.close()
            raise
        self.connection = connection
        return connection

    def _image_path(self, name, thumbnail=False):
        if len(name) != 68 or not name.endswith(".png") or any(c not in "0123456789abcdef" for c in name[:-4]):
            raise ValueError("图片记录路径无效")
        return self.directory / ("thumbnails" if thumbnail else "images") / name

    def _atomic_image(self, image, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            image.save(temporary, format="PNG")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def upsert(self, kind, content, copied_ns):
        connection = self._connect(create=True)
        created_paths = []
        if kind == "text":
            fingerprint = hashlib.sha256(b"text\0" + content.encode("utf-8")).hexdigest()
            text, name, width, height = content, None, None, None
        else:
            width, height = content.size
            fingerprint = hashlib.sha256(b"image\0" + struct.pack("<II", width, height) + content.tobytes()).hexdigest()
            text, name = None, fingerprint + ".png"
        try:
            if name:
                image_path = self._image_path(name)
                thumb_path = self._image_path(name, thumbnail=True)
                if not image_path.exists():
                    self._atomic_image(content, image_path)
                    created_paths.append(image_path)
                if not thumb_path.exists():
                    thumbnail = content.copy()
                    thumbnail.thumbnail((320, 180), Image.Resampling.LANCZOS)
                    self._atomic_image(thumbnail, thumb_path)
                    created_paths.append(thumb_path)
            with connection:
                connection.execute("""
                    INSERT INTO entries(id,kind,fingerprint,content,image_name,width,height,copied_ns)
                    VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(fingerprint) DO UPDATE SET copied_ns=MAX(entries.copied_ns,excluded.copied_ns)
                """, (uuid.uuid4().hex, kind, fingerprint, text, name, width, height, copied_ns))
        except Exception:
            for path in created_paths:
                path.unlink(missing_ok=True)
            raise

    def query(self, search="", before=None, limit=200):
        connection = self._connect()
        if connection is None:
            return [], 0
        where, parameters = [], []
        if search:
            where.append("kind='text' AND instr(lower(content),lower(?))>0")
            parameters.append(search)
        clause = " WHERE " + " AND ".join(where) if where else ""
        total = connection.execute("SELECT count(*) FROM entries" + clause, parameters).fetchone()[0]
        if before:
            where.append("(copied_ns < ? OR (copied_ns = ? AND id < ?))")
            parameters.extend((before[0], before[0], before[1]))
        clause = " WHERE " + " AND ".join(where) if where else ""
        rows = connection.execute("SELECT * FROM entries" + clause + " ORDER BY copied_ns DESC,id DESC LIMIT ?",
                                  [*parameters, limit]).fetchall()
        return [dict(row) for row in rows], total

    def get(self, record_id):
        connection = self._connect()
        row = connection.execute("SELECT * FROM entries WHERE id=?", (record_id,)).fetchone() if connection else None
        if row is None:
            raise ValueError("该记录已被删除，请刷新后重试")
        return dict(row)

    def image(self, record, size=None, thumbnail=False):
        path = self._image_path(record["image_name"], thumbnail=thumbnail)
        with Image.open(path) as image:
            result = image.convert("RGBA")
            if size:
                result.thumbnail(size, Image.Resampling.LANCZOS)
            return result

    def delete(self, record_id=None):
        connection = self._connect()
        if connection is None:
            return
        where, args = (" WHERE id=?", (record_id,)) if record_id else ("", ())
        rows = connection.execute("SELECT image_name FROM entries" + where, args).fetchall()
        with connection:
            connection.execute("DELETE FROM entries" + where, args)
        for row in rows:
            if row[0]:
                for thumbnail in (False, True):
                    self._image_path(row[0], thumbnail).unlink(missing_ok=True)

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None


class HistoryService:
    """One storage/decoding worker; no Tk calls and no database work on the UI thread."""

    def __init__(self, data_dir, monitor_factory=ClipboardMonitor):
        self.store = HistoryStore(data_dir)
        self.jobs = queue.Queue()
        self.events = queue.Queue()
        self.monitor = monitor_factory(self.capture, lambda message: self.events.put({"type": "warning", "message": message}))
        self.enabled = False
        self.closing = False
        self.image_cache = OrderedDict()
        self.thread = threading.Thread(target=self._work, name="clipboard-storage", daemon=False)

    def start(self, enabled=True):
        self.thread.start()
        try:
            self.monitor.start(enabled)
            self.enabled = enabled
        except Exception as exc:
            self.events.put({"type": "fatal", "message": str(exc)})

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.monitor.set_enabled(enabled)

    def capture(self, snapshot, generation):
        if not self.closing and self.enabled:
            self.jobs.put(("capture", (snapshot, generation)))

    def request(self, operation, **arguments):
        if not self.closing:
            self.jobs.put((operation, arguments))

    def _work(self):
        try:
            while True:
                job = self.jobs.get()
                if job is None:
                    break
                operation, args = job
                if self.closing and operation in ("page", "thumbnail", "preview"):
                    continue
                try:
                    self._execute(operation, args)
                except (sqlite3.Error, OSError) as exc:
                    if operation in ("capture", "page", "delete", "clear"):
                        self.enabled = False
                        self.monitor.set_enabled(False)
                        self.events.put({"type": "fatal", "message": f"记录存储失败：{exc}"})
                    else:
                        self.events.put({"type": "warning", "message": str(exc), "operation": operation, **args})
                except Exception as exc:
                    self.events.put({"type": "warning", "message": str(exc), "operation": operation,
                                     **(args if isinstance(args, dict) else {})})
        finally:
            self.store.close()

    def _execute(self, operation, args):
        if operation == "capture":
            snapshot, generation = args
            if not self.enabled or generation != self.monitor.generation:
                return
            try:
                contents = snapshot_contents(snapshot)
            except (OSError, ValueError, Image.DecompressionBombError) as exc:
                raise SnapshotDecodeError(f"无法读取本次复制的图片：{exc}") from exc
            for index, (kind, content) in enumerate(contents):
                if not self.enabled or generation != self.monitor.generation:
                    return
                self.store.upsert(kind, content, snapshot.captured_ns + index)
            if contents:
                self.events.put({"type": "changed"})
        elif operation == "page":
            rows, total = self.store.query(args["search"], args.get("before"))
            self.events.put({"type": "page", **args, "rows": rows, "total": total})
        elif operation in ("delete", "clear"):
            self.store.delete(args.get("record_id"))
            self.image_cache.clear()
            self.events.put({"type": "changed"})
        elif operation == "copy":
            record = self.store.get(args["record_id"])
            if record["kind"] == "text":
                self.monitor.clipboard.write_text(record["content"], self.monitor.hwnd)
            else:
                self.monitor.clipboard.write_image(self.store.image(record), self.monitor.hwnd)
            self.events.put({"type": "copied"})
        elif operation in ("thumbnail", "preview"):
            record = self.store.get(args["record_id"])
            cache_key = record["id"]
            image = self.image_cache.get(cache_key) if operation == "thumbnail" else None
            if image is None:
                image = self.store.image(record, args.get("size"), thumbnail=operation == "thumbnail")
            if operation == "thumbnail":
                self.image_cache[cache_key] = image
                self.image_cache.move_to_end(cache_key)
                while len(self.image_cache) > 64:
                    self.image_cache.popitem(last=False)
            self.events.put({"type": operation, **args, "image": image})

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.monitor.stop()
        self.jobs.put(None)
        if self.thread.is_alive():
            self.thread.join(3)
