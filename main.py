import json
import os
import sys
import uuid
import ctypes
from collections import OrderedDict
from datetime import datetime
import tkinter as tk
from tkinter import ttk
from tkinter import font as tkfont
from pathlib import Path
import queue

from clipboard_history import HistoryService
from history_ui import HISTORY_TAB_ID, HistoryView


class RowHeights:
    """Prefix sums for lazily measured rows; scrolling and updates are O(log n)."""

    def __init__(self, count, estimate=86):
        self.values = [estimate] * count
        self.tree = [0] + [(i & -i) * estimate for i in range(1, count + 1)]

    def prefix(self, end):
        total = 0
        while end:
            total += self.tree[end]
            end -= end & -end
        return total

    def set(self, index, height):
        delta = height - self.values[index]
        self.values[index] = height
        index += 1
        while index < len(self.tree):
            self.tree[index] += delta
            index += index & -index

    def index_at(self, y):
        index = 0
        bit = 1 << (len(self.values).bit_length() - 1) if self.values else 0
        while bit:
            candidate = index + bit
            if candidate < len(self.tree) and self.tree[candidate] <= y:
                index = candidate
                y -= self.tree[candidate]
            bit >>= 1
        return min(index, max(len(self.values) - 1, 0))

    def extend(self, count, estimate=86):
        for _ in range(count):
            index = len(self.values) + 1
            weight = self.prefix(index - 1) - self.prefix(index - (index & -index)) + estimate
            self.values.append(estimate)
            self.tree.append(weight)


class RoundedButton(tk.Canvas):
    def __init__(
        self,
        master,
        text,
        command=None,
        bg="#2563eb",
        hover_bg="#1d4ed8",
        active_bg="#1e40af",
        fg="#ffffff",
        width=92,
        height=32,
        radius=9,
        font=None,
        **kwargs,
    ):
        try:
            canvas_bg = master.cget("background")
        except tk.TclError:
            canvas_bg = "#f0f0f0"

        super().__init__(
            master,
            width=width,
            height=height,
            highlightthickness=0,
            bd=0,
            bg=canvas_bg,
            **kwargs,
        )
        self.command = command
        self.normal_bg = bg
        self.hover_bg = hover_bg
        self.active_bg = active_bg
        self.fg = fg
        self.radius = radius
        self.font = font
        self.text = text
        self.current_bg = bg
        self.enabled = True
        self.shape_id = None
        self.text_id = None
        self.configure(cursor="hand2")
        self.draw()
        self.bind("<Enter>", lambda event: self.set_color(self.hover_bg))
        self.bind("<Leave>", lambda event: self.set_color(self.normal_bg))
        self.bind("<ButtonPress-1>", lambda event: self.set_color(self.active_bg))
        self.bind("<ButtonRelease-1>", self.on_release)

    def draw(self):
        width = int(self.cget("width"))
        height = int(self.cget("height"))
        r = self.radius
        points = [
            r, 0,
            width - r, 0,
            width, 0,
            width, r,
            width, height - r,
            width, height,
            width - r, height,
            r, height,
            0, height,
            0, height - r,
            0, r,
            0, 0,
        ]
        self.shape_id = self.create_polygon(
            points,
            smooth=True,
            splinesteps=8,
            fill=self.current_bg,
            outline=self.current_bg,
        )
        self.text_id = self.create_text(width // 2, height // 2, text=self.text, fill=self.fg, font=self.font)

    def set_color(self, color):
        if not self.enabled:
            color = "#d1d5db"
        if self.current_bg == color:
            return
        self.current_bg = color
        self.itemconfigure(self.shape_id, fill=color, outline=color)

    def on_release(self, event):
        if not self.enabled:
            return
        self.set_color(self.hover_bg)
        if self.command:
            self.command()

    def set_enabled(self, enabled):
        self.enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self.itemconfigure(self.text_id, fill=self.fg if enabled else "#6b7280")
        self.set_color(self.normal_bg)


class CopyPasteTool:
    def __init__(self, root, history_service=None):
        self.root = root
        self.root.title("快速复制文本工具")
        self.root.geometry("640x750")
        self.root.minsize(640, 750)

        self.font_name = "Microsoft YaHei UI"
        self.font_size_normal = 10
        self.font_size_small = 9
        self.font_size_large = 11
        self.description_font = tkfont.Font(root=root, family=self.font_name, size=self.font_size_large, weight="bold")
        self.content_font = tkfont.Font(root=root, family=self.font_name, size=self.font_size_small)
        self.action_font = tkfont.Font(root=root, family=self.font_name, size=self.font_size_small, weight="bold")

        self.data_file = os.path.join(self.get_application_path(), "data.json")
        self.icon_file = self.resource_path("zhandie.ico")
        self.tabs = []
        self.tab_frames = {}
        self.tab_canvases = {}
        self.tab_scrollbars = {}
        self.tabs_by_id = {}
        self.tab_ids_by_frame = {}
        self.tab_layouts = OrderedDict()
        self.virtual_item_actions = {}
        self.current_tab_id = None
        self._refresh_after_id = None
        self._render_after_ids = {}
        self.max_cached_tabs = 4
        self.settings = {}
        self._data_extra = {}
        self.clipboard_history_enabled = True
        self._history_after_id = None
        self._closing = False
        self._history_error_shown = False

        self.load_data()
        self.history_service = history_service or HistoryService(Path(self.get_application_path()) / "data")
        self.apply_window_icon(self.root)
        self.create_widgets()
        self.history_service.start(self.clipboard_history_enabled)
        self._history_after_id = self.root.after(50, self.poll_history)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Destroy>", lambda event: self.close(destroy=False) if event.widget == self.root else None, add="+")

    def resource_path(self, relative_path):
        base_path = getattr(sys, "_MEIPASS", self.get_application_path())
        return os.path.join(base_path, relative_path)

    def apply_window_icon(self, window):
        if not os.path.exists(self.icon_file):
            return
        try:
            window.iconbitmap(default=self.icon_file)
            window.wm_iconbitmap(self.icon_file)
        except tk.TclError:
            pass

    def make_button(self, master, text, command, role="primary", width=92):
        colors = {
            "primary": ("#2563eb", "#1d4ed8", "#1e40af", "#ffffff"),
            "success": ("#16a34a", "#15803d", "#166534", "#ffffff"),
            "warning": ("#f59e0b", "#d97706", "#b45309", "#111827"),
            "danger": ("#ef4444", "#dc2626", "#b91c1c", "#ffffff"),
            "neutral": ("#e5e7eb", "#d1d5db", "#9ca3af", "#111827"),
        }
        bg, hover_bg, active_bg, fg = colors[role]
        return RoundedButton(
            master,
            text=text,
            command=command,
            bg=bg,
            hover_bg=hover_bg,
            active_bg=active_bg,
            fg=fg,
            width=width,
            height=32,
            radius=10,
            font=(self.font_name, self.font_size_small, "bold"),
        )

    def get_application_path(self):
        if getattr(sys, "frozen", False):
            return os.path.dirname(sys.executable)
        return os.path.dirname(os.path.abspath(__file__))

    def get_default_tab(self):
        return {"id": str(uuid.uuid4()), "name": "默认", "items": []}

    def load_data(self):
        if not os.path.exists(self.data_file):
            self.tabs = [self.get_default_tab()]
            return

        try:
            with open(self.data_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print(f"加载数据失败: {e}")
            self.tabs = [self.get_default_tab()]
            return

        tabs = data.get("tabs", [])
        self._data_extra = {key: value for key, value in data.items() if key != "tabs"}
        settings = data.get("settings", {})
        self.settings = settings if isinstance(settings, dict) else {}
        enabled = self.settings.get("clipboard_history_enabled", True)
        self.clipboard_history_enabled = enabled if isinstance(enabled, bool) else True
        self.tabs = tabs if isinstance(tabs, list) and tabs else [self.get_default_tab()]
        for tab in self.tabs:
            tab.setdefault("id", str(uuid.uuid4()))
            tab.setdefault("name", "未命名")
            tab.setdefault("items", [])

    def save_data(self):
        try:
            payload = {**self._data_extra, "tabs": self.tabs,
                       "settings": {**self.settings, "clipboard_history_enabled": self.clipboard_history_enabled}}
            temporary = self.data_file + ".tmp"
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(temporary, self.data_file)
        except Exception as e:
            self.show_error("错误", f"保存数据失败: {e}")

    def set_clipboard_history_enabled(self, enabled):
        self.clipboard_history_enabled = bool(enabled)
        self.history_service.set_enabled(self.clipboard_history_enabled)
        self.history_view.enabled.set(self.clipboard_history_enabled)
        self._history_error_shown = False
        self.save_data()

    def poll_history(self):
        self._history_after_id = None
        changed = False
        for _ in range(20):
            try:
                event = self.history_service.events.get_nowait()
            except queue.Empty:
                break
            if event["type"] == "changed":
                changed = True
            elif event["type"] == "copied":
                self.log_message("已复制剪切板记录")
            else:
                self.history_view.handle(event)
                if event["type"] == "fatal":
                    self.clipboard_history_enabled = False
                    self.save_data()
                    if not self._history_error_shown:
                        self._history_error_shown = True
                        self.show_error("剪切板记录已暂停", event["message"])
        if changed:
            if self.history_view.active:
                self.history_view.reload()
            else:
                self.history_view.loaded = False
        if not self._closing:
            self._history_after_id = self.root.after(50, self.poll_history)

    def close(self, destroy=True):
        if self._closing:
            return
        self._closing = True
        for after_id in [self._history_after_id, self._refresh_after_id, *self._render_after_ids.values()]:
            if after_id is not None:
                self.root.after_cancel(after_id)
        self.history_view.shutdown()
        self.history_service.close()
        if destroy:
            self.root.destroy()

    def show_modal_message(self, title, message, kind="info", buttons=("确定",)):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        self.apply_window_icon(dialog)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        width = 420
        height = 180
        self.center_window(dialog, width, height)

        result = {"value": None}
        frame = ttk.Frame(dialog, padding="22")
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        colors = {
            "info": ("#2563eb", "i"),
            "warning": ("#f59e0b", "!"),
            "error": ("#ef4444", "!"),
            "confirm": ("#2563eb", "?"),
        }
        color, symbol = colors.get(kind, colors["info"])
        icon = tk.Canvas(frame, width=34, height=34, highlightthickness=0, bg="#f0f0f0")
        icon.grid(row=0, column=0, sticky="n", padx=(0, 14))
        icon.create_oval(2, 2, 32, 32, fill=color, outline=color)
        icon.create_text(17, 17, text=symbol, fill="#ffffff", font=(self.font_name, 14, "bold"))

        ttk.Label(
            frame,
            text=message,
            justify="left",
            wraplength=320,
            font=(self.font_name, self.font_size_normal),
        ).grid(row=0, column=1, sticky="w")

        button_frame = ttk.Frame(frame)
        button_frame.grid(row=1, column=1, sticky="e", pady=(22, 0))

        def close(value):
            result["value"] = value
            dialog.destroy()

        for text in reversed(buttons):
            role = "primary" if text in ("确定", "是") else "neutral"
            if text in ("删除", "是"):
                role = "danger"
            self.make_button(button_frame, text, lambda v=text: close(v), role, 78).pack(side="right", padx=(8, 0))

        dialog.bind("<Escape>", lambda event: close("取消" if "取消" in buttons else buttons[-1]))
        dialog.protocol("WM_DELETE_WINDOW", lambda: close("取消" if "取消" in buttons else buttons[-1]))
        dialog.wait_window()
        return result["value"]

    def show_warning(self, title, message):
        self.show_modal_message(title, message, kind="warning")

    def show_error(self, title, message):
        self.show_modal_message(title, message, kind="error")

    def ask_yes_no(self, title, message):
        return self.show_modal_message(title, message, kind="confirm", buttons=("是", "取消")) == "是"

    def create_widgets(self):
        toolbar_frame = ttk.Frame(self.root, padding="5")
        toolbar_frame.pack(fill="x", padx=10, pady=5)

        create_btn = self.make_button(toolbar_frame, "新建条目", self.open_create_window, "primary", 96)
        create_btn.pack(side="left", padx=5)

        ttk.Separator(toolbar_frame, orient="vertical").pack(side="left", fill="y", padx=10)

        add_tab_btn = self.make_button(toolbar_frame, "新建页签", self.add_tab, "neutral", 105)
        add_tab_btn.pack(side="left", padx=5)

        rename_tab_btn = self.make_button(toolbar_frame, "重命名页签", self.rename_tab, "warning", 118)
        rename_tab_btn.pack(side="left", padx=5)

        delete_tab_btn = self.make_button(toolbar_frame, "删除页签", self.delete_tab, "danger", 105)
        delete_tab_btn.pack(side="left", padx=5)
        self.normal_tab_buttons = (create_btn, rename_tab_btn, delete_tab_btn)

        notebook_frame = ttk.Frame(self.root)
        notebook_frame.pack(fill="both", expand=True, padx=10, pady=5)

        self.notebook = ttk.Notebook(notebook_frame)
        self.notebook.pack(fill="both", expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)

        self.history_view = HistoryView(self, self.history_service, RowHeights)
        self.notebook.add(self.history_view, text="  剪切板记录  ")
        self.tab_ids_by_frame[str(self.history_view)] = HISTORY_TAB_ID

        self.refresh_tabs(initial=True)
        self.root.bind_all("<MouseWheel>", self.on_mousewheel)

        log_frame = ttk.Frame(self.root, padding="5")
        log_frame.pack(fill="x", padx=10, pady=5)

        self.log_label = ttk.Label(
            log_frame,
            text="",
            font=(self.font_name, self.font_size_small),
            foreground="gray",
        )
        self.log_label.pack(anchor="w")

    def log_message(self, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_label.config(text=f"[{timestamp}] {message}")

    def refresh_tabs(self, initial=False):
        self.tabs_by_id = {tab["id"]: tab for tab in self.tabs}
        for tab_id in list(self.tab_frames):
            if tab_id not in self.tabs_by_id:
                self.clear_tab_content(tab_id)
                frame = self.tab_frames.pop(tab_id)
                self.tab_ids_by_frame.pop(str(frame), None)
                self.notebook.forget(frame)
                frame.destroy()

        for tab in self.tabs:
            tab_id = tab["id"]
            if tab_id not in self.tab_frames:
                frame = ttk.Frame(self.notebook)
                self.tab_frames[tab_id] = frame
                self.tab_ids_by_frame[str(frame)] = tab_id
                self.notebook.add(frame, text=f"  {tab['name']}  ")
            else:
                self.notebook.tab(self.tab_frames[tab_id], text=f"  {tab['name']}  ")

        if initial:
            self.notebook.select(self.history_view)
        self.refresh_current_list()

    def create_tab_container(self, tab):
        """Create the list only when a tab is first visited."""
        tab_id = tab["id"]
        frame = self.tab_frames[tab_id]
        canvas = tk.Canvas(frame, highlightthickness=0, yscrollincrement=24)
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=lambda *args: self.scroll_canvas(tab_id, *args))

        def on_scroll(first, last):
            scrollbar.set(first, last)
            self.schedule_render(tab_id)

        canvas.configure(yscrollcommand=on_scroll)
        canvas.bind("<Configure>", lambda event: self.schedule_render(tab_id))
        canvas.bind("<Button-1>", lambda event: self.on_item_canvas_click(tab_id, event))
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tab_canvases[tab_id] = canvas
        self.tab_scrollbars[tab_id] = scrollbar
        self.virtual_item_actions[tab_id] = {}

    def schedule_refresh_current_list(self, force=False):
        if self._refresh_after_id is not None:
            self.root.after_cancel(self._refresh_after_id)
        self._refresh_after_id = self.root.after_idle(lambda: self.refresh_current_list(force=force))

    def schedule_render(self, tab_id):
        if tab_id != self.get_selected_tab_id() or tab_id in self._render_after_ids:
            return
        self._render_after_ids[tab_id] = self.root.after(16, lambda: self.render_visible_items(tab_id))

    def clear_tab_content(self, tab_id):
        after_id = self._render_after_ids.pop(tab_id, None)
        if after_id is not None:
            self.root.after_cancel(after_id)
        self.tab_layouts.pop(tab_id, None)
        self.virtual_item_actions.pop(tab_id, None)
        canvas = self.tab_canvases.pop(tab_id, None)
        if canvas is not None:
            canvas.destroy()
        scrollbar = self.tab_scrollbars.pop(tab_id, None)
        if scrollbar is not None:
            scrollbar.destroy()

    def clear_virtual_windows(self, tab_id):
        canvas = self.tab_canvases.get(tab_id)
        if canvas is not None:
            canvas.delete("virtual_item")
        self.virtual_item_actions[tab_id] = {}
        layout = self.tab_layouts.get(tab_id)
        if layout is not None:
            layout["rendered"].clear()

    def refresh_current_list(self, force=False):
        if self._refresh_after_id is not None:
            self.root.after_cancel(self._refresh_after_id)
            self._refresh_after_id = None
        tab = self.get_current_tab()
        if tab is None:
            return
        tab_id = tab["id"]
        if tab_id not in self.tab_canvases:
            self.create_tab_container(tab)
        if force:
            self.mark_tab_dirty(tab_id)
        if tab_id not in self.tab_layouts:
            self.tab_layouts[tab_id] = {
                "items": tab["items"], "width": None,
                "heights": RowHeights(len(tab["items"])),
                "measured": {}, "rendered": {},
            }
        self.tab_layouts.move_to_end(tab_id)
        while len(self.tab_layouts) > self.max_cached_tabs:
            self.clear_tab_content(next(iter(self.tab_layouts)))
        self.schedule_render(tab_id)

    def update_virtual_scrollregion(self, tab_id):
        canvas = self.tab_canvases.get(tab_id)
        layout = self.tab_layouts.get(tab_id)
        if canvas is None or layout is None:
            return
        height = max(layout["heights"].prefix(len(layout["items"])), canvas.winfo_height())
        region = (0, 0, canvas.winfo_width(), height)
        if layout.get("scrollregion") != region:
            layout["scrollregion"] = region
            canvas.configure(scrollregion=region)

    def scroll_canvas(self, tab_id, *args):
        canvas = self.tab_canvases.get(tab_id)
        if canvas is not None:
            canvas.yview(*args)
            self.schedule_render(tab_id)

    def measure_item_row(self, canvas, item, text_width, index, y):
        """Use Tk's own wrapping metrics, including explicit newlines and wide glyphs."""
        heights = []
        text_ids = []
        tags = ("virtual_item", f"row:{index}")
        text_y = y + 12
        for text, font, color in (
            (f"描述: {item.get('description', '')}", self.description_font, "#111827"),
            (f"内容: {item.get('content', '')}", self.content_font, "#dc2626"),
        ):
            text_id = canvas.create_text(17, text_y, text=text, anchor="nw", width=text_width,
                                         font=font, fill=color, tags=tags)
            bbox = canvas.bbox(text_id)
            heights.append(bbox[3] - bbox[1])
            text_ids.append(text_id)
            text_y += heights[-1] + 6
        return (max(76, 24 + heights[0] + 6 + heights[1]) + 10, heights[0]), text_ids

    def render_visible_items(self, tab_id):
        after_id = self._render_after_ids.pop(tab_id, None)
        if after_id is not None:
            self.root.after_cancel(after_id)
        canvas = self.tab_canvases.get(tab_id)
        layout = self.tab_layouts.get(tab_id)
        if canvas is None or layout is None or tab_id != self.get_selected_tab_id():
            return
        width = canvas.winfo_width()
        if width <= 1:
            return  # Wait for the first Configure event; do not measure at a fake width.
        items = layout["items"]
        heights = layout["heights"]
        top = max(canvas.canvasy(0), 0)
        was_at_bottom = top > 0 and canvas.yview()[1] >= 0.999999
        anchor = heights.index_at(top)
        anchor_offset = top - heights.prefix(anchor)
        if layout["width"] != width:
            self.clear_virtual_windows(tab_id)
            if layout["width"] is not None:
                layout["heights"] = heights = RowHeights(len(items))
            layout["width"] = width
            layout["measured"].clear()
            anchor_offset = 0

        if not items:
            if not canvas.find_withtag("empty"):
                canvas.create_text(width / 2, 30, text="暂无条目，请创建新条目",
                                   font=(self.font_name, self.font_size_normal), tags=("empty",))
            else:
                canvas.coords("empty", width / 2, 30)
            self.update_virtual_scrollregion(tab_id)
            return
        canvas.delete("empty")
        row_width = max(width - 12, 1)
        text_width = max(row_width - 218, 1)
        # Measure just the viewport plus a small buffer. Unseen rows retain estimated heights.
        first = max(anchor - 1, 0)
        needed = []
        measured_texts = {}
        index = first
        bottom = heights.prefix(anchor) + anchor_offset + canvas.winfo_height() + 172
        while index < len(items):
            if index not in layout["measured"]:
                metrics, text_ids = self.measure_item_row(canvas, items[index], text_width, index,
                                                         heights.prefix(index) + 5)
                layout["measured"][index] = metrics
                measured_texts[index] = text_ids
                heights.set(index, metrics[0])
                bottom = heights.prefix(anchor) + anchor_offset + canvas.winfo_height() + 172
            needed.append(index)
            if heights.prefix(index + 1) >= bottom:
                break
            index += 1

        self.update_virtual_scrollregion(tab_id)
        total = max(heights.prefix(len(items)), canvas.winfo_height())
        new_top = heights.prefix(anchor) + min(anchor_offset, heights.values[anchor] - 1)
        if was_at_bottom:
            new_top = max(total - canvas.winfo_height(), 0)
        if abs(canvas.canvasy(0) - new_top) >= 1:
            # Keep the same row at the top while estimates above it are corrected.
            canvas.yview_moveto(new_top / total)

        needed_set = set(needed)
        for index in list(layout["rendered"]):
            if index not in needed_set:
                canvas.delete(layout["rendered"].pop(index)["tag"])
                for action in ("copy", "edit", "delete"):
                    self.virtual_item_actions[tab_id].pop(f"{tab_id}:{index}:{action}", None)
        for index in needed:
            y = heights.prefix(index) + 5
            if index in layout["rendered"]:
                row = layout["rendered"][index]
                if row["y"] != y:
                    canvas.move(row["tag"], 0, y - row["y"])
                    row["y"] = y
            else:
                tag = self.draw_item_row(canvas, tab_id, items[index], index, row_width, measured_texts.get(index))
                layout["rendered"][index] = {"tag": tag, "y": y}

    def draw_item_row(self, canvas, tab_id, item, index, row_width, text_ids=None):
        layout = self.tab_layouts[tab_id]
        y = layout["heights"].prefix(index) + 5
        row_height, description_height = layout["measured"][index]
        tag = f"row:{index}"
        tags = ("virtual_item", tag)
        x = 5
        background = canvas.create_rectangle(x, y, x + row_width, y + row_height - 10,
                                             fill="#ffffff", outline="#d1d5db", tags=tags)
        text_width = max(row_width - 218, 1)
        if text_ids is None:
            text_ids = [
                canvas.create_text(x + 12, y + 12, text=f"描述: {item.get('description', '')}", anchor="nw",
                                   fill="#111827", font=self.description_font, width=text_width, tags=tags),
                canvas.create_text(x + 12, y + 12 + description_height + 6,
                                   text=f"内容: {item.get('content', '')}", anchor="nw",
                                   fill="#dc2626", font=self.content_font, width=text_width, tags=tags),
            ]
        canvas.tag_lower(background, text_ids[0])

        button_specs = (("copy", "复制", "#16a34a", "#ffffff"),
                        ("edit", "编辑", "#f59e0b", "#111827"),
                        ("delete", "删除", "#ef4444", "#ffffff"))
        start_x = x + row_width - 186
        for offset, (action, text, fill, fg) in enumerate(button_specs):
            bx = start_x + offset * 60
            by = y + 12
            action_id = f"{tab_id}:{index}:{action}"
            self.virtual_item_actions[tab_id][action_id] = (action, item)
            canvas.create_rectangle(bx, by, bx + 54, by + 30, fill=fill, outline=fill,
                                    tags=(*tags, action_id))
            canvas.create_text(bx + 27, by + 15, text=text, fill=fg,
                               font=self.action_font, tags=(*tags, action_id))
        return tag

    def on_item_canvas_click(self, tab_id, event):
        canvas = self.tab_canvases.get(tab_id)
        if canvas is None:
            return
        current = canvas.find_withtag("current")
        if not current:
            return
        actions = self.virtual_item_actions.get(tab_id, {})
        for tag in canvas.gettags(current[0]):
            action_data = actions.get(tag)
            if action_data is None:
                continue
            action, item = action_data
            if action == "copy":
                self.copy_to_clipboard(item)
            elif action == "edit":
                self.edit_item(item)
            elif action == "delete":
                self.delete_item(item)
            return

    def on_tab_changed(self, event=None):
        selected_tab_id = self.get_selected_tab_id()
        if selected_tab_id is not None:
            self.current_tab_id = selected_tab_id
            is_history = selected_tab_id == HISTORY_TAB_ID
            self.history_view.active = is_history
            for button in self.normal_tab_buttons:
                button.set_enabled(not is_history)
            if is_history:
                self.history_view.activate()
            else:
                self.schedule_refresh_current_list()

    def on_mousewheel(self, event):
        tab_id = self.get_selected_tab_id()
        if tab_id == HISTORY_TAB_ID and event.widget.winfo_toplevel() == self.root:
            units = -int(event.delta / 120)
            if units:
                self.history_view.scroll("scroll", units, "units")
                return "break"
            return
        canvas = self.tab_canvases.get(tab_id)
        # A modal editor's text field must keep its own wheel events.
        if canvas is None or event.widget.winfo_toplevel() != self.root:
            return
        units = -int(event.delta / 120)
        if units:
            canvas.yview_scroll(units, "units")
            self.schedule_render(tab_id)
            return "break"

    def get_selected_tab_id(self):
        return self.tab_ids_by_frame.get(self.notebook.select())

    def get_current_tab(self):
        selected_id = self.get_selected_tab_id() or self.current_tab_id
        if selected_id == HISTORY_TAB_ID:
            return None
        tab = self.tabs_by_id.get(selected_id)
        if tab is not None:
            self.current_tab_id = selected_id
            return tab
        return self.tabs[0] if self.tabs else None

    def get_current_tab_index(self):
        current = self.get_current_tab()
        if current is not None:
            return next((i for i, tab in enumerate(self.tabs) if tab["id"] == current["id"]), -1)
        return -1

    def mark_tab_dirty(self, tab_id):
        self.clear_virtual_windows(tab_id)
        self.tab_layouts.pop(tab_id, None)
        canvas = self.tab_canvases.get(tab_id)
        if canvas is not None:
            canvas.delete("empty")

    def center_window(self, window, width, height):
        self.root.update_idletasks()
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_width = self.root.winfo_width()
        main_height = self.root.winfo_height()
        x = main_x + (main_width - width) // 2
        y = main_y + (main_height - height) // 2
        window.geometry(f"{width}x{height}+{x}+{y}")

    def add_tab(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("新建页签")
        self.apply_window_icon(dialog)
        dialog.transient(self.root)
        dialog.grab_set()
        self.center_window(dialog, 440, 170)

        frame = ttk.Frame(dialog, padding="20")
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="页签名称:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky="w", pady=5)
        name_entry = ttk.Entry(frame, width=40, font=(self.font_name, self.font_size_normal))
        name_entry.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        name_entry.focus()

        def save():
            name = name_entry.get().strip()
            if not name:
                self.show_warning("警告", "请输入页签名称！")
                return

            new_tab = {"id": str(uuid.uuid4()), "name": name, "items": []}
            self.tabs.append(new_tab)
            self.save_data()
            self.refresh_tabs()
            self.notebook.select(self.tab_frames[new_tab["id"]])
            dialog.destroy()
            self.log_message(f"创建页签: {name}")

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=1, pady=20, sticky="w")
        self.make_button(btn_frame, "创建", save, "primary", 78).pack(side="left", padx=5)
        self.make_button(btn_frame, "取消", dialog.destroy, "neutral", 78).pack(side="left", padx=5)
        dialog.bind("<Return>", lambda event: save())
        dialog.bind("<Escape>", lambda event: dialog.destroy())

    def rename_tab(self):
        current_index = self.get_current_tab_index()
        if current_index < 0:
            return

        tab = self.tabs[current_index]
        dialog = tk.Toplevel(self.root)
        dialog.title("重命名页签")
        self.apply_window_icon(dialog)
        dialog.transient(self.root)
        dialog.grab_set()
        self.center_window(dialog, 440, 170)

        frame = ttk.Frame(dialog, padding="20")
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="页签名称:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky="w", pady=5)
        name_entry = ttk.Entry(frame, width=40, font=(self.font_name, self.font_size_normal))
        name_entry.insert(0, tab["name"])
        name_entry.grid(row=0, column=1, padx=5, pady=5, sticky="ew")
        name_entry.select_range(0, tk.END)
        name_entry.focus()

        def save():
            name = name_entry.get().strip()
            if not name:
                self.show_warning("警告", "请输入页签名称！")
                return

            self.tabs[current_index]["name"] = name
            self.save_data()
            self.notebook.tab(self.tab_frames[tab["id"]], text=f"  {name}  ")
            dialog.destroy()
            self.log_message(f"重命名页签: {name}")

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=1, pady=20, sticky="w")
        self.make_button(btn_frame, "保存", save, "primary", 78).pack(side="left", padx=5)
        self.make_button(btn_frame, "取消", dialog.destroy, "neutral", 78).pack(side="left", padx=5)
        dialog.bind("<Return>", lambda event: save())
        dialog.bind("<Escape>", lambda event: dialog.destroy())

    def delete_tab(self):
        current_index = self.get_current_tab_index()
        if current_index < 0:
            return

        if len(self.tabs) <= 1:
            self.show_warning("警告", "至少需要保留一个页签！")
            return

        tab = self.tabs[current_index]
        if not self.ask_yes_no("确认", f"确定要删除页签 '{tab['name']}' 吗？\n该页签下的所有条目都将被删除！"):
            return

        tab_name = tab["name"]
        del self.tabs[current_index]
        self.save_data()
        self.refresh_tabs()
        select_index = min(current_index, len(self.tabs) - 1)
        self.notebook.select(self.tab_frames[self.tabs[select_index]["id"]])
        self.log_message(f"删除页签: {tab_name}")

    def open_create_window(self):
        current_tab = self.get_current_tab()
        if not current_tab:
            return

        create_window = tk.Toplevel(self.root)
        create_window.title("创建新条目")
        self.apply_window_icon(create_window)
        create_window.transient(self.root)
        create_window.grab_set()
        self.center_item_window(create_window)

        frame, desc_entry, content_entry = self.create_item_form(create_window)

        def save_create():
            description = desc_entry.get().strip()
            content = content_entry.get("1.0", "end-1c")
            if not description or not content:
                self.show_warning("警告", "请填写描述和复制项！")
                return

            item = {
                "id": str(uuid.uuid4()),
                "description": description,
                "content": content,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            current_tab["items"].append(item)
            self.save_data()
            self.mark_tab_dirty(current_tab["id"])
            self.refresh_current_list(force=True)
            create_window.destroy()
            self.log_message(f"创建成功: {description}")

        self.create_form_buttons(frame, save_create, create_window.destroy, "创建")
        create_window.bind("<Control-Return>", lambda event: save_create())
        create_window.bind("<Escape>", lambda event: create_window.destroy())

    def center_item_window(self, window):
        width = 680
        height = 360
        self.center_window(window, width, height)

    def create_item_form(self, window):
        frame = ttk.Frame(window, padding="20")
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(1, weight=1)

        ttk.Label(frame, text="描述:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky="w", pady=5)
        desc_entry = ttk.Entry(frame, width=60, font=(self.font_name, self.font_size_normal))
        desc_entry.grid(row=0, column=1, padx=5, pady=5, sticky="ew")

        ttk.Label(frame, text="复制项:", font=(self.font_name, self.font_size_normal)).grid(row=1, column=0, sticky="nw", pady=5)
        content_entry = tk.Text(frame, width=60, height=6, font=(self.font_name, self.font_size_normal), undo=True)
        content_entry.grid(row=1, column=1, padx=5, pady=5, sticky="nsew")
        desc_entry.focus()
        return frame, desc_entry, content_entry

    def create_form_buttons(self, frame, save_command, cancel_command, save_text):
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=2, column=1, pady=20, sticky="w")
        self.make_button(btn_frame, save_text, save_command, "primary", 78).pack(side="left", padx=5)
        self.make_button(btn_frame, "取消", cancel_command, "neutral", 78).pack(side="left", padx=5)

    def copy_to_clipboard(self, item):
        content = item.get("content", "")
        description = item.get("description", "")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self.root.update()
            self.log_message(f"复制成功: {description}")
        except Exception as e:
            self.log_message(f"复制失败: {e}")

    def edit_item(self, item):
        current_tab = self.get_current_tab()
        if not current_tab:
            return

        edit_window = tk.Toplevel(self.root)
        edit_window.title("编辑条目")
        self.apply_window_icon(edit_window)
        edit_window.transient(self.root)
        edit_window.grab_set()
        self.center_item_window(edit_window)

        frame, desc_entry, content_entry = self.create_item_form(edit_window)
        desc_entry.insert(0, item.get("description", ""))
        desc_entry.select_range(0, tk.END)
        content_entry.insert("1.0", item.get("content", ""))

        def save_edit():
            new_desc = desc_entry.get().strip()
            new_content = content_entry.get("1.0", "end-1c")
            if not new_desc or not new_content:
                self.show_warning("警告", "请填写描述和复制项！")
                return

            for existing in current_tab["items"]:
                if existing.get("id") == item.get("id"):
                    existing["description"] = new_desc
                    existing["content"] = new_content
                    break

            self.save_data()
            self.mark_tab_dirty(current_tab["id"])
            self.refresh_current_list(force=True)
            edit_window.destroy()
            self.log_message(f"更新成功: {new_desc}")

        self.create_form_buttons(frame, save_edit, edit_window.destroy, "保存")
        edit_window.bind("<Control-Return>", lambda event: save_edit())
        edit_window.bind("<Escape>", lambda event: edit_window.destroy())

    def delete_item(self, item):
        current_tab = self.get_current_tab()
        if not current_tab:
            return

        if not self.ask_yes_no("确认", "确定要删除这个条目吗？"):
            return

        description = item.get("description", "")
        current_tab["items"] = [existing for existing in current_tab["items"] if existing.get("id") != item.get("id")]
        self.save_data()
        self.mark_tab_dirty(current_tab["id"])
        self.refresh_current_list(force=True)
        self.log_message(f"已删除: {description}")


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("copy_paste_tool.zhandie")
        except Exception:
            pass
    root = tk.Tk()
    app = CopyPasteTool(root)
    root.mainloop()
