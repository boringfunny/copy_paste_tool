"""Virtualized, asynchronously loaded clipboard-history tab."""

from collections import OrderedDict
from datetime import datetime
import tkinter as tk
from tkinter import ttk
import uuid

from PIL import Image, ImageTk


HISTORY_TAB_ID = "__clipboard_history__"


class HistoryView(ttk.Frame):
    def __init__(self, app, service, layout_factory):
        super().__init__(app.notebook)
        self.app, self.service, self.layout_factory = app, service, layout_factory
        self.rows, self.metrics, self.rendered = [], {}, {}
        self.heights = layout_factory(0)
        self.photos, self.pending_photos = OrderedDict(), set()
        self.query_token = 0
        self.loading, self.has_more, self.active = False, True, False
        self.total, self.width = 0, None
        self.render_after = self.search_after = None
        self.loaded = False
        self.preview_windows = {}
        self.region = None

        controls = ttk.Frame(self, padding=(8, 8))
        controls.pack(fill="x")
        self.enabled = tk.BooleanVar(value=app.clipboard_history_enabled)
        ttk.Checkbutton(controls, text="启用剪切板记录", variable=self.enabled,
                        command=self.toggle).pack(side="left")
        ttk.Button(controls, text="清空记录", command=self.clear).pack(side="right")
        search_frame = ttk.Frame(self, padding=(8, 0, 8, 6))
        search_frame.pack(fill="x")
        ttk.Label(search_frame, text="搜索文本：").pack(side="left")
        self.search = tk.StringVar()
        ttk.Entry(search_frame, textvariable=self.search).pack(side="left", fill="x", expand=True)
        ttk.Button(search_frame, text="清除", command=lambda: self.search.set("")).pack(side="left", padx=(6, 0))
        self.search.trace_add("write", self.on_search)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(body, highlightthickness=0, yscrollincrement=24)
        self.scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.scroll)
        self.canvas.configure(yscrollcommand=self.on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.bind("<Configure>", lambda event: self.schedule_render())
        self.canvas.bind("<Button-1>", self.click)
        self.status = ttk.Label(self, padding=(8, 5), foreground="#6b7280")
        self.status.pack(fill="x")
        self.update_status()

    def toggle(self):
        self.app.set_clipboard_history_enabled(self.enabled.get())
        self.update_status()

    def activate(self):
        self.active = True
        if not self.loaded:
            self.reload()
        self.schedule_render()

    def on_search(self, *args):
        # Immediately invalidate old responses, even during the debounce interval.
        self.query_token += 1
        if self.search_after is not None:
            self.after_cancel(self.search_after)
        self.search_after = self.after(200, self.reload)

    def reload(self):
        if self.search_after is not None:
            self.after_cancel(self.search_after)
            self.search_after = None
        self.query_token += 1
        self.rows, self.metrics, self.rendered = [], {}, {}
        self.heights = self.layout_factory(0)
        self.canvas.delete("all")
        self.canvas.yview_moveto(0)
        self.region = None
        self.pending_photos.clear()
        self.loading, self.has_more, self.loaded = False, True, True
        self.load_more()

    def load_more(self):
        if self.loading or not self.has_more:
            return
        self.loading = True
        before = (self.rows[-1]["copied_ns"], self.rows[-1]["id"]) if self.rows else None
        self.service.request("page", token=self.query_token, search=self.search.get(), before=before)
        self.update_status()

    def handle(self, event):
        kind = event["type"]
        if kind == "page":
            if event["token"] != self.query_token:
                return
            self.loading = False
            self.total = event["total"]
            self.rows.extend(event["rows"])
            self.heights.extend(len(event["rows"]))
            self.has_more = len(event["rows"]) == 200 and len(self.rows) < self.total
            self.update_status()
            self.schedule_render()
        elif kind == "thumbnail":
            if event["token"] != self.query_token:
                return
            record_id = event["record_id"]
            self.pending_photos.discard(record_id)
            self.photos[record_id] = ImageTk.PhotoImage(event["image"], master=self)
            self.photos.move_to_end(record_id)
            while len(self.photos) > 64:
                self.photos.popitem(last=False)
            for index in list(self.rendered):
                if self.rows[index]["id"] == record_id:
                    self.canvas.delete(f"history:{index}")
                    self.rendered.pop(index)
            self.schedule_render()
        elif kind == "preview":
            preview = self.preview_windows.get(event["session"])
            if preview:
                preview.receive(event)
        elif kind == "warning":
            if event.get("operation") == "thumbnail":
                self.pending_photos.discard(event.get("record_id"))
            self.status.configure(text="无法完成操作：" + event["message"])
        elif kind == "fatal":
            self.loading = False
            self.enabled.set(False)
            self.status.configure(text="记录已暂停：" + event["message"])

    def update_status(self):
        state = "记录中" if self.enabled.get() else "已暂停记录"
        loading = " · 正在加载…" if self.loading else ""
        self.status.configure(text=f"{state} · 共 {self.total} 条{loading}")

    def on_scroll(self, first, last):
        self.scrollbar.set(first, last)
        self.schedule_render()

    def scroll(self, *args):
        self.canvas.yview(*args)
        self.schedule_render()

    def schedule_render(self):
        if self.active and self.render_after is None:
            self.render_after = self.after(16, self.render)

    def _measure(self, index, y, width):
        record = self.rows[index]
        text_width = max(width - 164, 1)
        if record["kind"] == "image":
            scale = min(320 / record["width"], 180 / record["height"], 1)
            body_height = max(1, round(record["height"] * scale))
            return 30 + body_height + 34 + 10, None
        text = self.canvas.create_text(17, y + 12, text=record["content"], width=text_width,
                                       anchor="nw", font=self.app.content_font, fill="#111827",
                                       tags=(f"history:{index}",))
        box = self.canvas.bbox(text)
        return max(42, box[3] - box[1] + 24) + 24 + 10, text

    def render(self):
        self.render_after = None
        if not self.active:
            return
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width <= 1:
            return
        top = max(0, self.canvas.canvasy(0))
        was_at_bottom = top > 0 and self.canvas.yview()[1] >= .999999
        anchor = self.heights.index_at(top)
        offset = top - self.heights.prefix(anchor)
        if width != self.width:
            self.canvas.delete("all")
            self.rendered.clear()
            self.metrics.clear()
            self.heights = self.layout_factory(len(self.rows))
            self.width = width
            offset = 0
        if not self.rows:
            self.canvas.delete("empty")
            message = "正在加载…" if self.loading else ("没有匹配的文本" if self.search.get() else "暂无记录，启用后复制文本或图片即可")
            self.canvas.create_text(width / 2, 40, text=message, fill="#6b7280", tags=("empty",))
            region = (0, 0, width, height)
            if region != self.region:
                self.region = region
                self.canvas.configure(scrollregion=region)
            return
        self.canvas.delete("empty")
        needed, texts = [], {}
        index = max(0, anchor - 1)
        while index < len(self.rows):
            y = self.heights.prefix(index) + 5
            if index not in self.metrics:
                row_height, text = self._measure(index, y, width)
                self.metrics[index] = row_height
                self.heights.set(index, row_height)
                texts[index] = text
            needed.append(index)
            bottom = self.heights.prefix(anchor) + offset + height + 172
            if self.heights.prefix(index + 1) >= bottom:
                break
            index += 1
        total_height = max(height, self.heights.prefix(len(self.rows)))
        region = (0, 0, width, total_height)
        if region != self.region:
            self.region = region
            self.canvas.configure(scrollregion=region)
        target = self.heights.prefix(anchor) + min(offset, self.heights.values[anchor] - 1)
        if was_at_bottom:
            target = max(total_height - height, 0)
        if abs(self.canvas.canvasy(0) - target) >= 1:
            self.canvas.yview_moveto(target / total_height)
        for old_index in list(self.rendered):
            if old_index not in needed:
                self.canvas.delete(f"history:{old_index}")
                self.rendered.pop(old_index)
        for index in needed:
            y = self.heights.prefix(index) + 5
            if index in self.rendered:
                self.canvas.move(f"history:{index}", 0, y - self.rendered[index])
            else:
                self.draw(index, y, width, texts.get(index))
            self.rendered[index] = y
        if needed[-1] >= len(self.rows) - 3:
            self.load_more()

    def draw(self, index, y, width, measured_text=None):
        canvas, record = self.canvas, self.rows[index]
        tag = f"history:{index}"
        bottom = y + self.metrics[index] - 10
        background = canvas.create_rectangle(5, y, width - 7, bottom, fill="white", outline="#d1d5db", tags=(tag,))
        if record["kind"] == "text":
            if measured_text is None:
                measured_text = canvas.create_text(17, y + 12, text=record["content"], anchor="nw",
                                                   width=max(width - 164, 1), font=self.app.content_font,
                                                   fill="#111827", tags=(tag,))
            canvas.tag_lower(background, measured_text)
        else:
            view_tag = f"view:{index}"
            canvas.create_text(17, y + 10, text=f"图片 {record['width']} × {record['height']}",
                               anchor="nw", font=self.app.description_font, tags=(tag, view_tag))
            photo = self.photos.get(record["id"])
            if photo is not None:
                canvas.create_image(17, y + 34, anchor="nw", image=photo, tags=(tag, view_tag))
                self.photos.move_to_end(record["id"])
            else:
                canvas.create_text(17, y + 45, text="载入图片…", anchor="nw", fill="#6b7280", tags=(tag, view_tag))
                if record["id"] not in self.pending_photos:
                    self.pending_photos.add(record["id"])
                    self.service.request("thumbnail", record_id=record["id"], token=self.query_token)
        for offset, (action, label, color) in enumerate((("copy", "复制", "#16a34a"), ("delete", "删除", "#ef4444"))):
            x = width - 143 + offset * 62
            tags = (tag, f"{action}:{index}")
            canvas.create_rectangle(x, y + 12, x + 54, y + 42, fill=color, outline=color, tags=tags)
            canvas.create_text(x + 27, y + 27, text=label, fill="white", font=self.app.action_font, tags=tags)
        date = datetime.fromtimestamp(record["copied_ns"] / 1_000_000_000).strftime("%Y年%m月%d日")
        canvas.create_text(width - 18, bottom - 7, text=date, anchor="se", fill="#6b7280",
                           font=(self.app.font_name, 8), tags=(tag,))

    def click(self, event):
        current = self.canvas.find_withtag("current")
        if not current:
            return
        for tag in self.canvas.gettags(current[0]):
            action, _, suffix = tag.partition(":")
            if action not in ("copy", "delete", "view"):
                continue
            index = int(suffix)
            if index >= len(self.rows):
                return
            record = self.rows[index]
            if action == "copy":
                self.service.request("copy", record_id=record["id"])
            elif action == "delete" and self.app.ask_yes_no("删除记录", "确定删除这条剪切板记录吗？"):
                self.service.request("delete", record_id=record["id"])
            elif action == "view":
                preview = ImagePreview(self, record)
                self.preview_windows[preview.session] = preview
            return

    def clear(self):
        if self.app.ask_yes_no("清空记录", "确定清空全部剪切板记录及保存的图片吗？此操作无法撤销。"):
            self.service.request("clear")

    def shutdown(self):
        for after_id in (self.render_after, self.search_after):
            if after_id is not None:
                self.after_cancel(after_id)
        for preview in list(self.preview_windows.values()):
            preview.close()


class ImagePreview:
    def __init__(self, view, record):
        self.view, self.record = view, record
        self.session = uuid.uuid4().hex
        self.token, self.after_id, self.photo = 0, None, None
        self.mode = "fit"
        self.window = tk.Toplevel(view)
        self.window.title(f"图片预览 · {record['width']} × {record['height']}")
        self.window.geometry("900x650")
        view.app.apply_window_icon(self.window)
        toolbar = ttk.Frame(self.window, padding=6)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="适应窗口", command=lambda: self.set_mode("fit")).pack(side="left")
        ttk.Button(toolbar, text="原尺寸 100%", command=lambda: self.set_mode("actual")).pack(side="left", padx=6)
        ttk.Button(toolbar, text="复制图片", command=lambda: view.service.request("copy", record_id=record["id"])).pack(side="right")
        body = ttk.Frame(self.window)
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, highlightthickness=0, background="#e5e7eb")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=self.canvas.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.canvas.bind("<Configure>", self.resize)
        self.canvas.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta / 120), "units"))
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda event: self.close())
        self.request()

    def set_mode(self, mode):
        self.mode = mode
        self.request()

    def resize(self, event):
        if self.mode == "fit":
            if self.after_id is not None:
                self.window.after_cancel(self.after_id)
            self.after_id = self.window.after(120, self.request)

    def request(self):
        self.after_id = None
        self.token += 1
        size = (max(self.canvas.winfo_width(), 100), max(self.canvas.winfo_height(), 100)) if self.mode == "fit" else None
        self.view.service.request("preview", record_id=self.record["id"], session=self.session,
                                  token=self.token, size=size)

    def receive(self, event):
        if event["token"] != self.token:
            return
        self.photo = ImageTk.PhotoImage(event["image"], master=self.window)
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.configure(scrollregion=(0, 0, self.photo.width(), self.photo.height()))
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(0)

    def close(self):
        if self.after_id is not None:
            self.window.after_cancel(self.after_id)
        self.view.preview_windows.pop(self.session, None)
        self.window.destroy()
