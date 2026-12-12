"""原生桌面对话框：成对路径编辑、执行计划、任务组和应用设置。"""

import tkinter as tk
from tkinter import filedialog
from typing import Callable

import ttkbootstrap as ttk
from ttkbootstrap.utility import scale_size
try:
    from ttkbootstrap.widgets.scrolled import ScrolledFrame
except ImportError:
    from ttkbootstrap.scrolled import ScrolledFrame

from config import (
    BACKUP_FILE, BACKUP_FOLDER, DEFAULT_CONFIG,
    SCHEDULE_INTERVAL, SCHEDULE_DAILY, SCHEDULE_MANUAL,
)
from models.task import Task
from models.task_group import TaskGroup
from ui.styles import BG, DANGER, FONT_FAMILY, install_styles


BACKUP_MODE_LABELS = {
    BACKUP_FILE: "单文件复制",
    BACKUP_FOLDER: "整体备份(文件夹)",
}
BACKUP_MODE_VALUES = {label: value for value, label in BACKUP_MODE_LABELS.items()}
SCHEDULE_LABELS = {
    SCHEDULE_INTERVAL: "按间隔执行",
    SCHEDULE_DAILY: "每天定时",
    SCHEDULE_MANUAL: "仅手动执行",
}
SCHEDULE_VALUES = {label: value for value, label in SCHEDULE_LABELS.items()}


class _ScrolledBody(ScrolledFrame):
    """内容完全可见时不保留无效滚动条，长内容仍保留明确滚动入口。"""

    def yview(self, *args):
        super().yview(*args)
        if self.winfo_reqheight() > self.container.winfo_height():
            self.show_scrollbars()
        else:
            self.hide_scrollbars()


class _Dialog(tk.Toplevel):
    """共享模态结构；底部操作始终位于滚动区域之外。"""

    def __init__(self, parent, title: str, subtitle: str, *, width=620, scroll=False):
        super().__init__(parent)
        self._variable_traces: list[tuple[tk.Variable, str]] = []
        install_styles(self)
        self.configure(background=BG)
        self.title(title)
        self.transient(parent)
        self.resizable(True, True)
        self._dialog_width = width
        shell = ttk.Frame(self, padding=scale_size(self, 24))
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text=title, style="FG.Title.TLabel").pack(anchor="w")
        ttk.Label(shell, text=subtitle, style="FG.Muted.TLabel",
                  wraplength=scale_size(self, width - 64)).pack(anchor="w", pady=(6, 18))

        footer = ttk.Frame(shell)
        footer.pack(side="bottom", fill="x", pady=(18, 0))
        self._error_var = tk.StringVar(master=self)
        self._error_label = ttk.Label(footer, textvariable=self._error_var,
                                      foreground=DANGER, wraplength=scale_size(self, width - 56))
        self._error_label.pack(fill="x", pady=(0, 10))
        self._error_label.pack_forget()
        self._footer_separator = ttk.Separator(footer)
        self._footer_separator.pack(fill="x", pady=(0, 14))
        actions = ttk.Frame(footer)
        actions.pack(fill="x")
        self._save_btn = ttk.Button(actions, text="保存", style="FG.Primary.TButton", width=8,
                                    command=self._submit)
        self._save_btn.pack(side="right")
        ttk.Button(actions, text="取消", style="FG.Link.TButton", width=6,
                   command=self.destroy).pack(side="right", padx=(0, 8))
        if scroll:
            self._body = _ScrolledBody(shell, autohide=False, padding=0,
                                       width=scale_size(self, width - 48),
                                       height=scale_size(self, 450))
            self._body.configure(padding=(0, 0, self._body.vscroll.winfo_reqwidth() + 1, 0))
        else:
            self._body = ttk.Frame(shell)
        self._body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda event: self.destroy())
        self.bind("<Control-s>", self._submit_event)
        self.bind("<Control-S>", self._submit_event)
        self.bind("<FocusIn>", self._follow_body_focus, add="+")
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _submit_event(self, event=None):
        self._submit()
        return "break"

    def _submit(self):
        raise NotImplementedError

    def _watch_variable(self, variable, callback):
        token = variable.trace_add("write", callback)
        self._variable_traces.append((variable, token))

    def destroy(self):
        """解除本弹窗的变量回调，再销毁控件；父窗口关闭也走同一路径。"""
        traces, self._variable_traces = self._variable_traces, []
        for variable, token in traces:
            variable.trace_remove("write", token)
        super().destroy()

    def _follow_body_focus(self, event):
        """Tab/Shift-Tab 只在本弹窗正文控件被裁切时做最小位移。"""
        body = self._body
        widget = event.widget
        if (not isinstance(body, ScrolledFrame) or widget is not self.focus_get()
                or not str(widget).startswith(str(body) + ".")):
            return
        viewport = body.container
        top = widget.winfo_rooty() - viewport.winfo_rooty()
        bottom = top + widget.winfo_height()
        if top < 0:
            delta = top
        elif bottom > viewport.winfo_height():
            delta = bottom - viewport.winfo_height()
        else:
            return
        first = body.vscroll.get()[0]
        body.yview_moveto(first + delta / max(1, body.winfo_height()))

    def _show_error(self, message: str, widget=None):
        self._error_var.set(message)
        self._error_label.pack(before=self._footer_separator,
                               fill="x", pady=(0, 10))
        if widget is not None:
            self._reveal_widget(widget)
            widget.focus_set()
            widget.state(["invalid"])
            if isinstance(widget, ttk.Entry):
                widget.selection_range(0, "end")
        self.update_idletasks()

    def _reveal_widget(self, widget):
        if isinstance(self._body, ScrolledFrame):
            self.update_idletasks()
            y = widget.winfo_rooty() - self._body.winfo_rooty()
            self._body.yview_moveto(max(0, y - scale_size(self, 24)) /
                                   max(1, self._body.winfo_height()))

    def _finish_build(self, initial_focus):
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(scale_size(self, self._dialog_width), sw - 40)
        requested = self.winfo_reqheight()
        if isinstance(self._body, ScrolledFrame):
            chrome = requested - self._body.container.winfo_reqheight()
            requested = min(requested + scale_size(self, 100),
                            self._body.winfo_reqheight() + chrome)
        h = min(requested, sh - 100)
        pw, ph = self.master.winfo_width(), self.master.winfo_height()
        x = self.master.winfo_rootx() + (pw - w) // 2
        y = self.master.winfo_rooty() + (ph - h) // 2
        self.geometry(f"{w}x{h}+{max(0, min(x, sw-w-20))}+{max(0, min(y, sh-h-60))}")
        self.minsize(min(scale_size(self, 500), w), min(scale_size(self, 300), h))
        self.maxsize(sw - 40, sh - 80)
        self.grab_set()
        initial_focus.focus_set()
        if isinstance(initial_focus, ttk.Entry):
            initial_focus.selection_range(0, "end")
        self.wait_window()


class PathPairRow(ttk.Frame):
    """一组源和目标就近展示，复制类型只属于本组源路径。"""

    def __init__(self, parent, source: str, dest: str, mode: str):
        super().__init__(parent, style="FG.Surface.TFrame", padding=scale_size(parent, 12))
        self.source_var = tk.StringVar(master=self, value=source)
        self.dest_var = tk.StringVar(master=self, value=dest)
        self.mode_var = tk.StringVar(master=self, value=BACKUP_MODE_LABELS.get(mode, "请选择复制类型"))
        self.columnconfigure(1, weight=1)
        self.number_label = ttk.Label(self, style="FG.CardTitle.TLabel")
        self.number_label.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.mode_combo = ttk.Combobox(self, textvariable=self.mode_var, state="readonly",
                                       values=tuple(BACKUP_MODE_LABELS.values()), width=17,
                                       style="FG.TCombobox")
        self.mode_combo.grid(row=0, column=2, sticky="e", pady=(0, 6), padx=(8, 0))
        self.remove_btn = ttk.Button(self, text="移除", style="FG.Danger.TButton", width=4,
                                     command=lambda: parent.remove_pair(self))
        self.remove_btn.grid(row=0, column=3, sticky="e", padx=(8, 0), pady=(0, 6))
        for index, (label, variable) in enumerate((("源路径", self.source_var), ("目标", self.dest_var)), 1):
            ttk.Label(self, text=label, style="FG.CardMuted.TLabel", width=5).grid(
                row=index, column=0, sticky="w", padx=(0, 8), pady=3)
            entry = ttk.Entry(self, textvariable=variable, style="FG.TEntry", width=1)
            entry.grid(row=index, column=1, columnspan=2, sticky="ew", pady=3)
            entry.bind("<KeyRelease>", lambda event, field=entry: field.state(["!invalid"]))
            button = ttk.Button(self, text="浏览", style="FG.Secondary.TButton", width=4,
                                 command=lambda source=index == 1: self.browse(source))
            button.grid(row=index, column=3, padx=(8, 0), pady=3)
            if index == 1:
                self.source_entry = entry
            else:
                self.dest_entry = entry
        self.mode_combo.bind("<<ComboboxSelected>>", lambda event: self.mode_combo.state(["!invalid"]))

    def browse(self, source=True):
        """目标始终选择目录；源根据本组类型选择文件或目录。"""
        mode = BACKUP_MODE_VALUES.get(self.mode_var.get())
        if source and mode is None:
            self.winfo_toplevel()._show_error("请先选择本组的复制类型。", self.mode_combo)
            return
        select = filedialog.askdirectory if not source or mode == BACKUP_FOLDER else filedialog.askopenfilename
        path = select(title="选择源路径" if source else "选择目标目录", parent=self.winfo_toplevel())
        if path:
            (self.source_var if source else self.dest_var).set(path)
            (self.source_entry if source else self.dest_entry).state(["!invalid"])


class PairListEditor(ttk.Frame):
    """统一添加/移除整组路径，旧的不等长列表补空而不丢失数据。"""

    def __init__(self, parent, sources, dests, modes, add_parent, on_add: Callable | None = None):
        super().__init__(parent)
        self.rows: list[PathPairRow] = []
        self._on_add = on_add
        self._add_btn = ttk.Button(add_parent, text="添加一组路径", style="FG.Secondary.TButton",
                                   command=self._add_clicked)
        self._add_btn.pack(side="right")
        for index in range(max(1, len(sources), len(dests))):
            self.add_pair(sources[index] if index < len(sources) else "",
                          dests[index] if index < len(dests) else "",
                          modes[index] if index < len(modes) else BACKUP_FILE)

    def add_pair(self, source="", dest="", mode=BACKUP_FILE):
        row = PathPairRow(self, source, dest, mode)
        row.pack(fill="x", pady=(0, 10))
        self.rows.append(row)
        self._renumber()
        return row

    def _add_clicked(self):
        row = self.add_pair()
        if self._on_add:
            self._on_add(row)
        row.source_entry.focus_set()

    def remove_pair(self, row):
        if len(self.rows) == 1:
            return
        index = self.rows.index(row)
        self.rows.remove(row)
        row.destroy()
        self._renumber()
        self.rows[min(index, len(self.rows) - 1)].source_entry.focus_set()

    def _renumber(self):
        for index, row in enumerate(self.rows, 1):
            row.number_label.configure(text=f"配对 {index:02d}")
            row.remove_btn.state(["disabled"] if len(self.rows) == 1 else ["!disabled"])

    def get_sources(self):
        return [row.source_var.get().strip() for row in self.rows]

    def get_dests(self):
        return [row.dest_var.get().strip() for row in self.rows]

    def get_modes(self):
        return [BACKUP_MODE_VALUES.get(row.mode_var.get(), "") for row in self.rows]


class TaskEditDialog(_Dialog):
    """添加/编辑任务；每组源与目标、复制类型始终一起编辑。"""

    def __init__(self, parent, task: Task | None = None):
        super().__init__(parent, "编辑任务" if task else "新建任务",
                         "每组路径一一对应复制；文件夹备份保留目标额外文件。", scroll=True)
        self.result: Task | None = None
        self._editing = task
        self._name_var = tk.StringVar(master=self, value=task.name if task else "新任务")
        self._enabled_var = tk.BooleanVar(master=self, value=task.enabled if task else True)
        schedule_type = task.schedule_type if task else SCHEDULE_INTERVAL
        self._type_var = tk.StringVar(master=self, value=SCHEDULE_LABELS.get(schedule_type, "请选择计划"))
        self._interval_var = tk.StringVar(master=self, value=(task.schedule_value if task and
            schedule_type == SCHEDULE_INTERVAL else "60"))
        hour, minute = "00", "00"
        if task and schedule_type == SCHEDULE_DAILY:
            try:
                hour, minute = task.schedule_value.split(":")
            except (AttributeError, ValueError):
                hour, minute = "", ""
        self._hour_var = tk.StringVar(master=self, value=hour)
        self._min_var = tk.StringVar(master=self, value=minute)
        self._build(task)
        self._watch_variable(self._type_var, lambda *args: self._on_type_change())
        self._on_type_change()
        self._finish_build(self._name_entry)

    def _build(self, task):
        body = self._body
        name_head = ttk.Frame(body)
        name_head.pack(fill="x", pady=(0, 6))
        ttk.Label(name_head, text="任务名称", font=(FONT_FAMILY, 10, "bold")).pack(side="left")
        ttk.Checkbutton(name_head, text="启用计划", variable=self._enabled_var,
                        bootstyle="primary-round-toggle").pack(side="right")
        self._name_entry = ttk.Entry(body, textvariable=self._name_var, style="FG.TEntry")
        self._name_entry.pack(fill="x", pady=(0, 18))
        self._name_entry.bind("<KeyRelease>", lambda event: self._name_entry.state(["!invalid"]))

        ttk.Label(body, text="执行计划", font=(FONT_FAMILY, 11, "bold")).pack(
            anchor="w", pady=(0, 10))
        schedule = ttk.Frame(body)
        schedule.pack(fill="x")
        self._schedule_combo = ttk.Combobox(schedule, textvariable=self._type_var,
                                            values=tuple(SCHEDULE_LABELS.values()), state="readonly", width=13,
                                            style="FG.TCombobox")
        self._schedule_combo.pack(side="left", padx=(0, 12))
        self._value_frame = ttk.Frame(schedule)
        self._value_frame.pack(side="left")
        self._interval_box = ttk.Frame(self._value_frame)
        self._int_spin = ttk.Spinbox(self._interval_box, textvariable=self._interval_var,
                                     from_=1, to=1440, width=6, style="FG.TSpinbox")
        self._int_spin.pack(side="left")
        ttk.Label(self._interval_box, text=" 分钟").pack(side="left")
        self._daily_box = ttk.Frame(self._value_frame)
        self._hour_spin = ttk.Spinbox(self._daily_box, textvariable=self._hour_var, from_=0, to=23, width=3,
                                     style="FG.TSpinbox")
        self._hour_spin.pack(side="left")
        ttk.Label(self._daily_box, text=" : ").pack(side="left")
        self._min_spin = ttk.Spinbox(self._daily_box, textvariable=self._min_var, from_=0, to=59, width=3,
                                    style="FG.TSpinbox")
        self._min_spin.pack(side="left")
        self._manual_box = ttk.Frame(self._value_frame)
        ttk.Label(self._manual_box, text="点击运行时执行", style="FG.Muted.TLabel").pack()
        for widget in (self._int_spin, self._hour_spin, self._min_spin):
            widget.bind("<KeyRelease>", lambda event, field=widget: field.state(["!invalid"]))
        ttk.Label(body, text="定时执行需要 FileGo 保持运行；停用计划后仍可手动运行。",
                  style="FG.Muted.TLabel", wraplength=scale_size(self, 530)).pack(
            anchor="w", pady=(10, 18))

        paths_heading = ttk.Frame(body)
        paths_heading.pack(fill="x", pady=(0, 10))
        ttk.Label(paths_heading, text="复制路径", font=(FONT_FAMILY, 11, "bold")).pack(side="left")
        # 旧任务源/目标数量可能不一致：补齐空行，保存时由校验提示如何调整。
        self._pairs_editor = PairListEditor(body, task.sources if task else [""],
                                            task.dests if task else [""],
                                            task.source_modes if task else [BACKUP_FILE],
                                            add_parent=paths_heading,
                                            on_add=self._reveal_pair)
        self._pairs_editor.pack(fill="x")
        ttk.Label(body, text="源支持 *、? 通配符。文件夹备份会合并更新，不删除目标中的其他文件。",
                  style="FG.Muted.TLabel", wraplength=scale_size(self, 530)).pack(
            anchor="w", pady=(10, 18))
        if task and task.last_run:
            status = str(task.last_status)
            label = "失败 · 详情见运行日志" if status.startswith("error") else (
                "成功" if status == "success" else "运行中" if status == "running" else "空闲")
            ttk.Label(body, text=f"上次运行 {str(task.last_run)[:19].replace('T', ' ')} · {label}",
                      style="FG.Muted.TLabel", wraplength=scale_size(self, 530)).pack(anchor="w", pady=(10, 0))

    def _reveal_pair(self, row):
        self._reveal_widget(row)

    def _on_type_change(self):
        for box in (self._interval_box, self._daily_box, self._manual_box):
            box.pack_forget()
        schedule_type = SCHEDULE_VALUES.get(self._type_var.get())
        box = {SCHEDULE_INTERVAL: self._interval_box, SCHEDULE_DAILY: self._daily_box,
               SCHEDULE_MANUAL: self._manual_box}.get(schedule_type)
        if box:
            box.pack(side="left")
        self._schedule_combo.state(["!invalid"])

    def _submit(self):
        self._on_save()

    def _on_save(self):
        schedule_type = SCHEDULE_VALUES.get(self._type_var.get(), "")
        schedule_value = ""
        if schedule_type == SCHEDULE_INTERVAL:
            schedule_value = self._interval_var.get().strip()
        elif schedule_type == SCHEDULE_DAILY:
            try:
                hour = int(self._hour_var.get())
            except ValueError:
                self._show_error("每日时间必须填写 0–23 时和 0–59 分。", self._hour_spin)
                return
            try:
                minute = int(self._min_var.get())
            except ValueError:
                self._show_error("每日时间必须填写 0–23 时和 0–59 分。", self._min_spin)
                return
            schedule_value = f"{hour:02d}:{minute:02d}"
        task = Task(task_id=self._editing.task_id if self._editing else None,
                    name=self._name_var.get().strip(), sources=self._pairs_editor.get_sources(),
                    dests=self._pairs_editor.get_dests(), source_modes=self._pairs_editor.get_modes(),
                    enabled=self._enabled_var.get(), schedule_type=schedule_type,
                    schedule_value=schedule_value,
                    backup_mode=self._editing.backup_mode if self._editing else BACKUP_FILE,
                    last_run=self._editing.last_run if self._editing else None,
                    last_status=self._editing.last_status if self._editing else "idle",
                    next_run=self._editing.next_run if self._editing else None)
        errors = task.validate()
        if errors:
            field = self._validation_field(task)
            message = errors[0] + (f"（另有 {len(errors)-1} 项待完善）" if len(errors) > 1 else "")
            self._show_error(message, field)
            return
        self.result = task
        self.destroy()

    def _validation_field(self, task):
        if not task.name:
            return self._name_entry
        for row in self._pairs_editor.rows:
            src, dst = row.source_var.get().strip(), row.dest_var.get().strip()
            if bool(src) != bool(dst):
                return row.source_entry if not src else row.dest_entry
        if not task.pair_count:
            return self._pairs_editor.rows[0].source_entry
        if task.schedule_type not in SCHEDULE_LABELS:
            return self._schedule_combo
        for row in self._pairs_editor.rows:
            if row.mode_var.get() not in BACKUP_MODE_VALUES:
                return row.mode_combo
        if task.schedule_type == SCHEDULE_INTERVAL:
            return self._int_spin
        if task.schedule_type == SCHEDULE_DAILY:
            try:
                hour = int(self._hour_var.get())
            except ValueError:
                return self._hour_spin
            return self._hour_spin if not 0 <= hour <= 23 else self._min_spin
        return self._name_entry


class GroupEditDialog(_Dialog):
    """添加/重命名任务组。"""

    def __init__(self, parent, group: TaskGroup | None = None):
        super().__init__(parent, "重命名任务组" if group else "新建任务组",
                         "按用途组织任务，例如工作资料、照片或项目归档。", width=560)
        self.result: str | None = None
        self._name_var = tk.StringVar(master=self, value=group.name if group else "")
        ttk.Label(self._body, text="任务组名称", font=(FONT_FAMILY, 10, "bold")).pack(anchor="w", pady=(0, 8))
        self._name_entry = ttk.Entry(self._body, textvariable=self._name_var, style="FG.TEntry")
        self._name_entry.pack(fill="x", pady=(0, 12))
        self._name_entry.bind("<KeyRelease>", lambda event: self._name_entry.state(["!invalid"]))
        self._name_entry.bind("<Return>", self._submit_event)
        self._finish_build(self._name_entry)

    def _submit(self):
        self._on_ok()

    def _on_ok(self):
        name = self._name_var.get().strip()
        if not name:
            self._show_error("请填写任务组名称。", self._name_entry)
            return
        self.result = name
        self.destroy()


class SettingsDialog(_Dialog):
    """设置只收集用户输入，系统写入和持久化交给应用。"""

    def __init__(self, parent, config: dict, on_save):
        super().__init__(parent, "设置", "调整后台运行、执行频率和通知。", width=580, scroll=True)
        self._config = config.copy()
        self._on_save = on_save
        self._poll_var = tk.StringVar(master=self, value=config.get(
            "poll_interval_seconds", DEFAULT_CONFIG["poll_interval_seconds"]))
        self._close_tray_var = tk.BooleanVar(master=self, value=config.get("close_to_tray", True))
        self._start_minimized_var = tk.BooleanVar(master=self, value=config.get("start_minimized", False))
        self._notify_success_var = tk.BooleanVar(master=self, value=config.get("notify_on_success", False))
        self._notify_failure_var = tk.BooleanVar(master=self, value=config.get("notify_on_failure", True))
        from services.autostart import is_enabled
        self._autostart_var = tk.BooleanVar(master=self, value=is_enabled())
        self._autostart_minimized_var = tk.BooleanVar(master=self, value=config.get("autostart_minimized", True))
        self._build()
        self._finish_build(self._poll_spin)

    def _section(self, text):
        ttk.Label(self._body, text=text, font=(FONT_FAMILY, 11, "bold")).pack(anchor="w", pady=(0, 10))
        frame = ttk.Frame(self._body, style="FG.Surface.TFrame", padding=scale_size(self, 14))
        frame.pack(fill="x", pady=(0, 18))
        return frame

    def _switch(self, parent, text, variable):
        button = ttk.Checkbutton(parent, text=text, variable=variable, style="FG.Surface.TCheckbutton")
        button.pack(anchor="w", fill="x", pady=5)
        return button

    def _build(self):
        schedule = self._section("执行频率")
        ttk.Label(schedule, text="检查待执行任务", style="FG.Surface.TLabel").pack(side="left")
        self._poll_spin = ttk.Spinbox(schedule, textvariable=self._poll_var, from_=5, to=3600, width=7,
                                     style="FG.TSpinbox")
        self._poll_spin.pack(side="left", padx=(18, 8))
        ttk.Label(schedule, text="秒", style="FG.CardMuted.TLabel").pack(side="left")
        behavior = self._section("窗口与启动")
        self._switch(behavior, "关闭窗口时最小化到系统托盘", self._close_tray_var)
        self._switch(behavior, "正常启动时最小化到系统托盘", self._start_minimized_var)
        self._switch(behavior, "随 Windows 开机启动", self._autostart_var)
        # 自启动时最小化到托盘（仅自启动开启时可选）。
        self._autostart_minimized_cb = self._switch(behavior, "开机启动时最小化到托盘", self._autostart_minimized_var)
        self._autostart_minimized_cb.pack_configure(padx=(20, 0))
        def set_autostart_state(*args):
            self._autostart_minimized_cb.state(["!disabled"] if self._autostart_var.get() else ["disabled"])
        self._watch_variable(self._autostart_var, set_autostart_state)
        set_autostart_state()
        notifications = self._section("任务通知")
        self._switch(notifications, "复制成功时通知", self._notify_success_var)
        self._switch(notifications, "复制失败时通知", self._notify_failure_var)

    def _submit(self):
        self._on_save_clicked()

    def _on_save_clicked(self):
        try:
            interval = int(self._poll_var.get())
            if not 5 <= interval <= 3600:
                raise ValueError
        except ValueError:
            self._show_error("检查间隔必须是 5–3600 之间的整数秒。", self._poll_spin)
            return
        self._poll_spin.state(["!invalid"])
        self._config.update({
            "poll_interval_seconds": interval,
            "close_to_tray": self._close_tray_var.get(),
            "start_minimized": self._start_minimized_var.get(),
            "notify_on_success": self._notify_success_var.get(),
            "notify_on_failure": self._notify_failure_var.get(),
            "autostart_enabled": self._autostart_var.get(),
            "autostart_minimized": self._autostart_minimized_var.get(),
        })
        # 系统设置由桌面组合根应用；对话框只收集用户输入。
        if self._on_save(self._config.copy()) is False:
            self._show_error("设置未保存，请检查提示后重试。")
            return
        self.destroy()
