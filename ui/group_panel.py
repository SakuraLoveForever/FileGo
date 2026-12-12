"""当前任务组工作区：卡片列表和按组保留的运行日志。"""

from datetime import datetime
import tkinter as tk
import ttkbootstrap as ttk
from ttkbootstrap.tooltip import ToolTip
from ttkbootstrap.utility import scale_size

from models.task import Task
from models.task_group import TaskGroup
from ui.dialogs import TaskEditDialog
from ui.styles import install_styles, BG, SURFACE, TEXT, MUTED, BORDER, FONT_FAMILY, NAV
from ui.symbols import symbol
from ui.task_row import TaskRow


class GroupPanel(ttk.Frame):
    """组切换仅隐藏面板，不丢失日志或滚动位置。"""

    def __init__(self, parent, group: TaskGroup, callbacks: dict):
        install_styles(parent)
        super().__init__(parent)
        self.group = group
        self._callbacks = callbacks
        self._task_rows: dict[str, TaskRow] = {}
        self._log_open = False
        self._log_limit = 500
        self._build()
        self.refresh()

    def _build(self):
        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        self._title = ttk.Label(header, text=self.group.name, style="FG.Title.TLabel",
                                 width=1, anchor="w")
        self._title.grid(row=0, column=0, sticky="ew")
        self._title_tooltip = ToolTip(self._title, text=self.group.name)
        group_actions = ttk.Frame(header)
        group_actions.grid(row=0, column=1, sticky="e", padx=(12, 0))
        ttk.Button(group_actions, text="重命名", style="FG.Link.TButton",
                   command=lambda: self._callbacks.get("on_rename", lambda: None)()).pack(side="left")
        ttk.Button(group_actions, text="删除组", style="FG.Link.TButton",
                   command=lambda: self._callbacks.get("on_delete_group", lambda: None)()).pack(side="left")
        self._count_var = tk.StringVar(master=self)
        ttk.Label(header, textvariable=self._count_var, style="FG.Muted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(12, 0))
        task_actions = ttk.Frame(header)
        task_actions.grid(row=1, column=1, sticky="e", pady=(12, 0))
        self._run_all_button = ttk.Button(task_actions, text="运行本组", style="FG.Secondary.TButton",
                                          image=symbol(self, "run", TEXT), compound="left",
                                          command=self._on_run_all)
        self._run_all_button.pack(side="left", padx=(0, 8))
        self._add_button = ttk.Button(task_actions, text="添加任务", style="FG.Primary.TButton",
                                      image=symbol(self, "add", NAV), compound="left",
                                      command=self._on_add_task)
        self._add_button.pack(side="left")

        canvas_frame = ttk.Frame(self)
        canvas_frame.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(canvas_frame, highlightthickness=0, bg=BG, borderwidth=0)
        self._scrollbar = ttk.Scrollbar(canvas_frame, orient="vertical", command=self._canvas.yview)
        self._scroll_frame = ttk.Frame(self._canvas)
        self._canvas_window = self._canvas.create_window((0, 0), window=self._scroll_frame, anchor="nw")
        self._scroll_frame.bind("<Configure>", self._on_content_resize)
        self._canvas.bind("<Configure>", self._on_canvas_resize)
        self._canvas.configure(yscrollcommand=self._set_scroll)
        self._canvas.pack(side="left", fill="both", expand=True)
        # 只处理本面板内的滚轮，不覆盖其他面板或对话框的全局绑定。
        self._wheel_root = self.winfo_toplevel()
        self._wheel_binding = self._wheel_root.bind("<MouseWheel>", self._on_mousewheel, add="+")
        self._focus_binding = self._wheel_root.bind("<FocusIn>", self._on_focus_in, add="+")

        self._log_header = ttk.Frame(self)
        self._log_header.pack(fill="x", pady=(16, 0))
        self._log_toggle = ttk.Button(self._log_header, text="运行日志", style="FG.Link.TButton",
                                      image=symbol(self, "expand", MUTED), compound="left",
                                      command=self.toggle_log, padding=(0, 6))
        self._log_toggle.pack(side="left")
        self._latest_log = tk.StringVar(master=self, value="尚无运行记录")
        latest = ttk.Label(self._log_header, textvariable=self._latest_log,
                            style="FG.Muted.TLabel", width=1, anchor="e")
        latest.pack(side="left", fill="x", expand=True, padx=(16, 0))
        self._log_body = ttk.Frame(self)
        self._log_text = tk.Text(self._log_body, height=5, state="disabled", font=(FONT_FAMILY, 9),
                                 wrap="word", bg="#1B1E23", fg=MUTED, insertbackground=TEXT,
                                 relief="flat", borderwidth=0, padx=12, pady=8,
                                 highlightthickness=1, highlightbackground=BORDER,
                                 highlightcolor=BORDER, takefocus=True)
        scroll = ttk.Scrollbar(self._log_body, command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=scroll.set)
        self._log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._log_text.tag_configure("failure", foreground="#FFAAA3")

    def _on_content_resize(self, event=None):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _set_scroll(self, first, last):
        self._scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self._scrollbar.pack_forget()
        elif not self._scrollbar.winfo_manager():
            self._scrollbar.pack(side="right", fill="y", padx=(8, 0))

    def _on_canvas_resize(self, event):
        self._canvas.itemconfigure(self._canvas_window, width=event.width)

    def _on_mousewheel(self, event):
        if not self.winfo_ismapped():
            return
        widget = event.widget
        while widget is not None:
            if widget is self._scroll_frame or widget is self._canvas:
                if self._canvas.yview() != (0.0, 1.0):
                    self._canvas.yview_scroll(-int(event.delta / 120) or (-1 if event.delta > 0 else 1), "units")
                    return "break"
                return
            widget = getattr(widget, "master", None)

    def _on_focus_in(self, event):
        """仅将本组任务列表内被裁切的聚焦控件滚动到可见区域。"""
        if not self.winfo_ismapped():
            return
        widget = event.widget
        ancestor = widget
        while ancestor is not None and ancestor is not self._scroll_frame:
            ancestor = getattr(ancestor, "master", None)
        if ancestor is None:
            return
        self._canvas.update_idletasks()
        top = widget.winfo_rooty() - self._canvas.winfo_rooty()
        bottom = top + widget.winfo_height()
        height = self._canvas.winfo_height()
        if top >= 0 and bottom <= height:
            return
        offset = top if top < 0 else bottom - height
        content_height = self._scroll_frame.winfo_height()
        self._canvas.yview_moveto((self._canvas.canvasy(0) + offset) / content_height)

    def refresh(self):
        """编辑任务时重建卡片，保留日志与面板本身。"""
        for row in self._scroll_frame.winfo_children():
            row.destroy()
        self._task_rows.clear()
        row_callbacks = {
            "on_run": self._on_run_task, "on_edit": self._on_edit_task,
            "on_delete": self._on_delete_task, "on_toggle": self._on_toggle_task,
            "is_queued": self._callbacks.get("is_queued", lambda task: False),
        }
        for task in self.group.tasks:
            row = TaskRow(self._scroll_frame, task, row_callbacks)
            row.pack(fill="x", pady=(0, 10))
            self._task_rows[task.task_id] = row
        if not self.group.tasks:
            empty = ttk.Frame(self._scroll_frame, padding=scale_size(self, (24, 64)))
            empty.pack(fill="x")
            ttk.Label(empty, text="为这个组添加第一个任务", font=(FONT_FAMILY, 14, "bold")).pack()
            ttk.Label(empty, text="选择来源与目标，设置计划，文件复制就会自动进行。",
                       style="FG.Muted.TLabel").pack(pady=(8, 20))
            ttk.Button(empty, text="添加任务", style="FG.Primary.TButton",
                        image=symbol(self, "add", NAV), compound="left",
                        command=self._on_add_task).pack()
        self._title.configure(text=self.group.name)
        self._title_tooltip.text = self.group.name
        self._update_count()

    def _update_count(self):
        enabled = len(self.group.get_enabled_tasks())
        total = len(self.group.tasks)
        busy = sum(task.last_status == "running" for task in self.group.tasks)
        self._count_var.set(f"{total} 个任务 · {enabled} 个已启用" + (f" · {busy} 个处理中" if busy else ""))
        runnable = any(task.enabled and task.is_valid() and task.last_status != "running"
                       for task in self.group.tasks)
        self._run_all_button.configure(state="normal" if runnable else "disabled")

    def update_task_row(self, task: Task):
        if task.task_id in self._task_rows:
            self._task_rows[task.task_id].update_display(task)
        self._update_count()

    def refresh_task_rows(self):
        """批量刷新只重算一次组计数，避免逐行扫描整个任务组。"""
        for task in self.group.tasks:
            if task.task_id in self._task_rows:
                self._task_rows[task.task_id].update_display(task)
        self._update_count()

    def toggle_log(self):
        self._log_open = not self._log_open
        if self._log_open:
            self._log_body.pack(fill="x", pady=(4, 0))
            self._log_toggle.configure(text="收起运行日志", image=symbol(self, "collapse", MUTED))
        else:
            self._log_body.pack_forget()
            self._log_toggle.configure(text="运行日志", image=symbol(self, "expand", MUTED))

    def add_log(self, message: str):
        self._log_text.configure(state="normal")
        ts = datetime.now().strftime("%H:%M:%S")
        tag = "failure" if "失败" in message else ""
        self._log_text.insert("end", f"[{ts}] {message}\n", tag)
        lines = int(self._log_text.index("end-1c").split(".")[0])
        if lines > self._log_limit:
            self._log_text.delete("1.0", f"{lines - self._log_limit}.0")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")
        self._latest_log.set(message.replace("\n", " "))

    def _on_add_task(self):
        dialog = TaskEditDialog(self.winfo_toplevel())
        if dialog.result:
            self._callbacks.get("on_add", lambda t: None)(dialog.result)

    def _on_run_all(self):
        self._callbacks.get("on_run_all", lambda: None)()

    def _on_run_task(self, task: Task):
        self._callbacks.get("on_run", lambda t: None)(task)

    def _on_edit_task(self, task: Task):
        dialog = TaskEditDialog(self.winfo_toplevel(), task)
        if dialog.result:
            self._callbacks.get("on_edit", lambda t: None)(dialog.result)

    def _on_delete_task(self, task: Task):
        self._callbacks.get("on_delete", lambda t: None)(task)

    def _on_toggle_task(self, task: Task):
        self._callbacks.get("on_toggle", lambda t: None)(task)

    def destroy(self):
        if self._focus_binding:
            self._wheel_root.unbind("<FocusIn>", self._focus_binding)
            self._focus_binding = None
        if self._wheel_binding:
            self._wheel_root.unbind("<MouseWheel>", self._wheel_binding)
            self._wheel_binding = None
        super().destroy()
