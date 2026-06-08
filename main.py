import tkinter as tk
from tkinter import messagebox, ttk
import json
import os
from datetime import datetime
import uuid
import sys


class CopyPasteTool:
    def __init__(self, root):
        self.root = root
        self.root.title("快速复制文本工具")
        self.root.geometry("800x600")
        
        self.font_name = "Microsoft YaHei UI"
        self.font_size_normal = 10
        self.font_size_small = 9
        self.font_size_large = 11
        
        if getattr(sys, 'frozen', False):
            application_path = os.path.dirname(sys.executable)
        else:
            application_path = os.path.dirname(os.path.abspath(__file__))
        
        self.data_file = os.path.join(application_path, "data.json")
        self.tabs = []
        self.current_tab_index = 0
        self.mousewheel_bound = False
        
        self.load_data()
        self.create_widgets()
        
    def load_data(self):
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.tabs = data.get('tabs', [])
                    if not self.tabs:
                        self.tabs = [{'id': str(uuid.uuid4()), 'name': '默认', 'items': []}]
            except Exception as e:
                print(f"加载数据失败: {e}")
                self.tabs = [{'id': str(uuid.uuid4()), 'name': '默认', 'items': []}]
        else:
            self.tabs = [{'id': str(uuid.uuid4()), 'name': '默认', 'items': []}]
    
    def save_data(self):
        try:
            with open(self.data_file, 'w', encoding='utf-8') as f:
                json.dump({'tabs': self.tabs}, f, ensure_ascii=False, indent=2)
        except Exception as e:
            messagebox.showerror("错误", f"保存数据失败: {e}")
    
    def create_widgets(self):
        toolbar_frame = ttk.Frame(self.root, padding="5")
        toolbar_frame.pack(fill='x', padx=10, pady=5)
        
        create_btn = ttk.Button(toolbar_frame, text="新建条目", command=self.open_create_window)
        create_btn.pack(side='left', padx=5)
        
        ttk.Separator(toolbar_frame, orient='vertical').pack(side='left', fill='y', padx=10)
        
        add_tab_btn = ttk.Button(toolbar_frame, text="新建页签", command=self.add_tab)
        add_tab_btn.pack(side='left', padx=5)
        
        rename_tab_btn = ttk.Button(toolbar_frame, text="重命名页签", command=self.rename_tab)
        rename_tab_btn.pack(side='left', padx=5)
        
        delete_tab_btn = ttk.Button(toolbar_frame, text="删除页签", command=self.delete_tab)
        delete_tab_btn.pack(side='left', padx=5)
        
        notebook_frame = ttk.Frame(self.root)
        notebook_frame.pack(fill='both', expand=True, padx=10, pady=5)
        
        self.notebook = ttk.Notebook(notebook_frame)
        self.notebook.pack(fill='both', expand=True)
        self.notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)
        
        self.tab_frames = {}
        self.tab_canvases = {}
        self.tab_scrollable_frames = {}
        
        self.refresh_tabs(initial=True)
        
        log_frame = ttk.Frame(self.root, padding="5")
        log_frame.pack(fill='x', padx=10, pady=5)
        
        self.log_label = ttk.Label(log_frame, text="", 
                                   font=(self.font_name, self.font_size_small), 
                                   foreground='gray')
        self.log_label.pack(anchor='w')
    
    def log_message(self, message):
        timestamp = datetime.now().strftime('%H:%M:%S')
        self.log_label.config(text=f"[{timestamp}] {message}")
    
    def refresh_tabs(self, initial=False):
        existing_tab_ids = set(self.tab_frames.keys())
        current_tab_ids = set(tab['id'] for tab in self.tabs)
        
        tabs_to_remove = existing_tab_ids - current_tab_ids
        for tab_id in tabs_to_remove:
            if tab_id in self.tab_frames:
                idx = None
                for i, tab in enumerate(self.tabs):
                    if tab['id'] == tab_id:
                        idx = i
                        break
                if idx is not None:
                    try:
                        self.notebook.forget(idx)
                    except:
                        pass
                del self.tab_frames[tab_id]
                del self.tab_canvases[tab_id]
                del self.tab_scrollable_frames[tab_id]
        
        for i, tab in enumerate(self.tabs):
            tab_id = tab['id']
            
            if tab_id not in self.tab_frames:
                tab_frame = ttk.Frame(self.notebook)
                self.tab_frames[tab_id] = tab_frame
                
                canvas = tk.Canvas(tab_frame)
                scrollbar = ttk.Scrollbar(tab_frame, orient="vertical", command=canvas.yview)
                scrollable_frame = ttk.Frame(canvas)
                
                scrollable_frame.bind(
                    "<Configure>",
                    lambda e, c=canvas: c.configure(scrollregion=c.bbox("all"))
                )
                
                canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
                canvas.configure(yscrollcommand=scrollbar.set)
                
                canvas.pack(side="left", fill="both", expand=True)
                scrollbar.pack(side="right", fill="y")
                
                if not self.mousewheel_bound:
                    def on_mousewheel(event):
                        try:
                            current_index = self.notebook.index(self.notebook.select())
                            if current_index < len(self.tabs):
                                tab_id = self.tabs[current_index]['id']
                                if tab_id in self.tab_canvases:
                                    self.tab_canvases[tab_id].yview_scroll(int(-1*(event.delta/120)), "units")
                        except:
                            pass
                    
                    self.root.bind_all("<MouseWheel>", on_mousewheel)
                    self.mousewheel_bound = True
                
                self.tab_canvases[tab_id] = canvas
                self.tab_scrollable_frames[tab_id] = scrollable_frame
                
                self.notebook.add(tab_frame, text=f"  {tab['name']}  ")
            else:
                self.notebook.tab(i, text=f"  {tab['name']}  ")
        
        if initial and self.tabs:
            self.notebook.select(0)
        
        self.refresh_current_list()
    
    def refresh_current_list(self):
        try:
            current_index = self.notebook.index(self.notebook.select())
        except:
            return
        
        if current_index >= len(self.tabs):
            return
        
        tab = self.tabs[current_index]
        tab_id = tab['id']
        
        if tab_id not in self.tab_scrollable_frames:
            return
        
        scrollable_frame = self.tab_scrollable_frames[tab_id]
        
        for widget in scrollable_frame.winfo_children():
            widget.destroy()
        
        if not tab['items']:
            empty_label = ttk.Label(scrollable_frame, text="暂无条目，请创建新条目", 
                                   font=(self.font_name, self.font_size_normal))
            empty_label.pack(pady=20)
        else:
            for item in tab['items']:
                self.create_item_widget(item, scrollable_frame)
    
    def create_item_widget(self, item, scrollable_frame):
        item_frame = ttk.Frame(scrollable_frame, relief='solid', borderwidth=1)
        item_frame.pack(fill='x', pady=5, padx=5)
        
        inner_frame = ttk.Frame(item_frame, padding="10")
        inner_frame.pack(fill='x')
        
        inner_frame.columnconfigure(0, weight=1)
        inner_frame.columnconfigure(1, weight=0)
        
        text_frame = ttk.Frame(inner_frame)
        text_frame.grid(row=0, column=0, sticky='w', padx=(0, 10))
        
        desc_label = ttk.Label(text_frame, text=f"描述: {item['description']}", 
                              font=(self.font_name, self.font_size_large, 'bold'))
        desc_label.pack(anchor='w')
        
        content_text = item['content']
        if len(content_text) > 100:
            content_text = content_text[:100] + "..."
        content_label = ttk.Label(text_frame, text=f"内容: {content_text}", 
                                 font=(self.font_name, self.font_size_small),
                                 foreground='red')
        content_label.pack(anchor='w', pady=(5, 0))
        
        btn_frame = ttk.Frame(inner_frame)
        btn_frame.grid(row=0, column=1, sticky='e')
        
        copy_btn = tk.Button(btn_frame, text="复制", width=6,
                            bg='#90EE90', relief='raised',
                            command=lambda c=item['content'], d=item['description']: self.copy_to_clipboard(c, d))
        copy_btn.pack(side='left', padx=2)
        
        edit_btn = tk.Button(btn_frame, text="编辑", width=6,
                            bg='#FFFFE0', relief='raised',
                            command=lambda i=item: self.edit_item(i))
        edit_btn.pack(side='left', padx=2)
        
        delete_btn = tk.Button(btn_frame, text="删除", width=6,
                              bg='#FFB6C1', relief='raised',
                              command=lambda i=item: self.delete_item(i))
        delete_btn.pack(side='left', padx=2)
    
    def on_tab_changed(self, event):
        self.refresh_current_list()
    
    def add_tab(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("新建页签")
        dialog.geometry("400x150")
        dialog.transient(self.root)
        dialog.grab_set()
        
        self.root.update_idletasks()
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_width = self.root.winfo_width()
        
        x = main_x + (main_width - 400) // 2
        y = main_y + 50
        
        dialog.geometry(f"400x150+{x}+{y}")
        
        frame = ttk.Frame(dialog, padding="20")
        frame.pack(fill='both', expand=True)
        
        ttk.Label(frame, text="页签名称:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky='w', pady=5)
        name_entry = ttk.Entry(frame, width=40, font=(self.font_name, self.font_size_normal))
        name_entry.grid(row=0, column=1, padx=5, pady=5)
        name_entry.focus()
        
        def save():
            name = name_entry.get().strip()
            if not name:
                messagebox.showwarning("警告", "请输入页签名称！")
                return
            
            new_tab = {
                'id': str(uuid.uuid4()),
                'name': name,
                'items': []
            }
            
            self.tabs.append(new_tab)
            self.save_data()
            dialog.destroy()
            self.refresh_tabs()
            self.log_message(f"创建页签: {name}")
        
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=1, pady=20, sticky='w')
        
        save_btn = ttk.Button(btn_frame, text="创建", command=save)
        save_btn.pack(side='left', padx=5)
        
        cancel_btn = ttk.Button(btn_frame, text="取消", command=dialog.destroy)
        cancel_btn.pack(side='left', padx=5)
    
    def rename_tab(self):
        current_index = self.notebook.index(self.notebook.select())
        if current_index >= len(self.tabs):
            return
        
        tab = self.tabs[current_index]
        
        dialog = tk.Toplevel(self.root)
        dialog.title("重命名页签")
        dialog.geometry("400x150")
        dialog.transient(self.root)
        dialog.grab_set()
        
        self.root.update_idletasks()
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_width = self.root.winfo_width()
        
        x = main_x + (main_width - 400) // 2
        y = main_y + 50
        
        dialog.geometry(f"400x150+{x}+{y}")
        
        frame = ttk.Frame(dialog, padding="20")
        frame.pack(fill='both', expand=True)
        
        ttk.Label(frame, text="页签名称:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky='w', pady=5)
        name_entry = ttk.Entry(frame, width=40, font=(self.font_name, self.font_size_normal))
        name_entry.insert(0, tab['name'])
        name_entry.grid(row=0, column=1, padx=5, pady=5)
        name_entry.focus()
        
        def save():
            name = name_entry.get().strip()
            if not name:
                messagebox.showwarning("警告", "请输入页签名称！")
                return
            
            old_name = self.tabs[current_index]['name']
            self.tabs[current_index]['name'] = name
            self.save_data()
            
            self.notebook.tab(current_index, text=f"  {name}  ")
            
            dialog.destroy()
            self.log_message(f"重命名页签: {name}")
        
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=1, pady=20, sticky='w')
        
        save_btn = ttk.Button(btn_frame, text="保存", command=save)
        save_btn.pack(side='left', padx=5)
        
        cancel_btn = ttk.Button(btn_frame, text="取消", command=dialog.destroy)
        cancel_btn.pack(side='left', padx=5)
    
    def delete_tab(self):
        current_index = self.notebook.index(self.notebook.select())
        if current_index >= len(self.tabs):
            return
        
        if len(self.tabs) <= 1:
            messagebox.showwarning("警告", "至少需要保留一个页签！")
            return
        
        tab = self.tabs[current_index]
        
        if messagebox.askyesno("确认", f"确定要删除页签 '{tab['name']}' 吗？\n该页签下的所有条目都将被删除！"):
            tab_name = tab['name']
            del self.tabs[current_index]
            self.save_data()
            self.refresh_tabs()
            self.log_message(f"删除页签: {tab_name}")
    
    def open_create_window(self):
        current_index = self.notebook.index(self.notebook.select())
        if current_index >= len(self.tabs):
            return
        
        create_window = tk.Toplevel(self.root)
        create_window.title("创建新条目")
        create_window.geometry("600x300")
        create_window.transient(self.root)
        create_window.grab_set()
        
        self.root.update_idletasks()
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_width = self.root.winfo_width()
        
        window_width = 600
        window_height = 300
        
        x = main_x + (main_width - window_width) // 2
        y = main_y - window_height - 10
        
        if y < 0:
            y = main_y + 50
        
        create_window.geometry(f"{window_width}x{window_height}+{x}+{y}")
        
        frame = ttk.Frame(create_window, padding="20")
        frame.pack(fill='both', expand=True)
        
        ttk.Label(frame, text="描述:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky='w', pady=5)
        desc_entry = ttk.Entry(frame, width=60, font=(self.font_name, self.font_size_normal))
        desc_entry.grid(row=0, column=1, padx=5, pady=5, sticky='w')
        
        ttk.Label(frame, text="复制项:", font=(self.font_name, self.font_size_normal)).grid(row=1, column=0, sticky='nw', pady=5)
        content_entry = tk.Text(frame, width=60, height=4, font=(self.font_name, self.font_size_normal))
        content_entry.grid(row=1, column=1, padx=5, pady=5, sticky='w')
        
        def save_create():
            description = desc_entry.get().strip()
            content = content_entry.get("1.0", "end-1c")
            
            if not description or not content:
                messagebox.showwarning("警告", "请填写描述和复制项！")
                return
            
            item = {
                'id': str(uuid.uuid4()),
                'description': description,
                'content': content,
                'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }
            
            self.tabs[current_index]['items'].append(item)
            self.save_data()
            self.refresh_current_list()
            create_window.destroy()
            self.log_message(f"创建成功: {description}")
        
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=2, column=1, pady=20, sticky='w')
        
        save_btn = ttk.Button(btn_frame, text="创建", command=save_create)
        save_btn.pack(side='left', padx=5)
        
        cancel_btn = ttk.Button(btn_frame, text="取消", command=create_window.destroy)
        cancel_btn.pack(side='left', padx=5)
    
    def copy_to_clipboard(self, content, description):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self.log_message(f"复制成功: {description}")
        except Exception as e:
            self.log_message(f"复制失败: {e}")
    
    def edit_item(self, item):
        current_index = self.notebook.index(self.notebook.select())
        if current_index >= len(self.tabs):
            return
        
        edit_window = tk.Toplevel(self.root)
        edit_window.title("编辑条目")
        edit_window.geometry("600x300")
        edit_window.transient(self.root)
        edit_window.grab_set()
        
        self.root.update_idletasks()
        main_x = self.root.winfo_x()
        main_y = self.root.winfo_y()
        main_width = self.root.winfo_width()
        
        window_width = 600
        window_height = 300
        
        x = main_x + (main_width - window_width) // 2
        y = main_y - window_height - 10
        
        if y < 0:
            y = main_y + 50
        
        edit_window.geometry(f"{window_width}x{window_height}+{x}+{y}")
        
        frame = ttk.Frame(edit_window, padding="20")
        frame.pack(fill='both', expand=True)
        
        ttk.Label(frame, text="描述:", font=(self.font_name, self.font_size_normal)).grid(row=0, column=0, sticky='w', pady=5)
        desc_entry = ttk.Entry(frame, width=60, font=(self.font_name, self.font_size_normal))
        desc_entry.insert(0, item['description'])
        desc_entry.grid(row=0, column=1, padx=5, pady=5, sticky='w')
        
        ttk.Label(frame, text="复制项:", font=(self.font_name, self.font_size_normal)).grid(row=1, column=0, sticky='nw', pady=5)
        content_entry = tk.Text(frame, width=60, height=4, font=(self.font_name, self.font_size_normal))
        content_entry.insert("1.0", item['content'])
        content_entry.grid(row=1, column=1, padx=5, pady=5, sticky='w')
        
        def save_edit():
            new_desc = desc_entry.get().strip()
            new_content = content_entry.get("1.0", "end-1c")
            
            if not new_desc or not new_content:
                messagebox.showwarning("警告", "请填写描述和复制项！")
                return
            
            for i, it in enumerate(self.tabs[current_index]['items']):
                if it['id'] == item['id']:
                    self.tabs[current_index]['items'][i]['description'] = new_desc
                    self.tabs[current_index]['items'][i]['content'] = new_content
                    break
            
            self.save_data()
            self.refresh_current_list()
            edit_window.destroy()
            self.log_message(f"更新成功: {new_desc}")
        
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=2, column=1, pady=20, sticky='w')
        
        save_btn = ttk.Button(btn_frame, text="保存", command=save_edit)
        save_btn.pack(side='left', padx=5)
        
        cancel_btn = ttk.Button(btn_frame, text="取消", command=edit_window.destroy)
        cancel_btn.pack(side='left', padx=5)
    
    def delete_item(self, item):
        current_index = self.notebook.index(self.notebook.select())
        if current_index >= len(self.tabs):
            return
        
        if messagebox.askyesno("确认", "确定要删除这个条目吗？"):
            description = item['description']
            self.tabs[current_index]['items'] = [it for it in self.tabs[current_index]['items'] if it['id'] != item['id']]
            self.save_data()
            self.refresh_current_list()
            self.log_message(f"已删除: {description}")


if __name__ == "__main__":
    root = tk.Tk()
    app = CopyPasteTool(root)
    root.mainloop()
