"""FileGo 深色工作台：任务组导航与当前组工作区。"""

import base64
from io import BytesIO
import tkinter as tk
from tkinter import messagebox

from PIL import Image, ImageTk
import ttkbootstrap as ttk
from ttkbootstrap.tooltip import ToolTip
from ttkbootstrap.utility import scale_size

from config import logger, APP_NAME, APP_VERSION, APP_THEME
from models.task import Task
from models.task_group import TaskGroup
from ui.dialogs import GroupEditDialog, SettingsDialog
from ui.group_panel import GroupPanel
from ui.icons import APP_ICON_BASE64
from ui.styles import install_styles, BG, NAV, TEXT, MUTED, ACCENT, FONT_FAMILY
from ui.symbols import symbol
from ui.log_view import LogView

try:
    from ui.tray import TrayIcon
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False


class MainWindow:
    """界面只调用应用用例，不持有任务写入或后台线程。"""

    def __init__(self, app: "App"):  # noqa: F821
        self.app = app
        self.root = ttk.Window(title=f"{APP_NAME} · 文件复制工作台", themename=APP_THEME,
                               size=(1160, 780), iconphoto=None)
        install_styles(self.root)
        self._center_window(1160, 780)
        self._panels: dict[str, GroupPanel] = {}
        self._logs: dict[str, LogView] = {}
        self._view = "tasks"
        self._selected_group_id = None
        self._status_var = tk.StringVar(master=self.root, value="就绪")
        self._destroyed = False
        self._refresh_id = self._autosave_id = self._recovery_id = None
        self._session_hook = None
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 保留窗口内虚拟事件；后台托盘和单实例消息由 App 队列桥接。
        self.root.bind("<<TrayShow>>", lambda e: self.restore_from_tray())
        self.root.bind("<<TrayRunAll>>", lambda e: self._on_run_all())
        self.root.bind("<<TrayExit>>", lambda e: self.app.shutdown())
        self._build()
        self.refresh_all()
        self._bind_shortcuts()
        self._schedule_refresh()
        self._schedule_autosave()
        self._hook_shutdown()

    def _center_window(self, width, height):
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        width = min(scale_size(self.root, width), sw - 48)
        height = min(scale_size(self.root, height), sh - 100)
        self.root.minsize(min(scale_size(self.root, 900), width),
                           min(scale_size(self.root, 580), height))
        self.root.geometry(f"{width}x{height}+{max(0, (sw-width)//2)}+{max(0, (sh-height)//2-20)}")

    def _build(self):
        self.root.rowconfigure(0, weight=1)
        self.root.columnconfigure(1, weight=1)
        sidebar = ttk.Frame(self.root, style="FG.Nav.TFrame", padding=scale_size(self.root, (16, 24)))
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.configure(width=scale_size(self.root, 216))
        sidebar.grid_propagate(False)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(3, weight=1)
        brand = ttk.Frame(sidebar, style="FG.Nav.TFrame")
        brand.grid(row=0, column=0, sticky="ew", pady=(0, 30))
        icon = Image.open(BytesIO(base64.b64decode(APP_ICON_BASE64))).convert("RGBA")
        source_icon = icon
        icon = icon.resize((scale_size(self.root, 40), scale_size(self.root, 40)), Image.Resampling.LANCZOS)
        self._brand_image = ImageTk.PhotoImage(icon, master=self.root)
        self._welcome_image = ImageTk.PhotoImage(source_icon.resize(
            (scale_size(self.root, 64), scale_size(self.root, 64)), Image.Resampling.LANCZOS), master=self.root)
        ttk.Label(brand, image=self._brand_image, background=NAV).pack(side="left", padx=(0, 10))
        ttk.Label(brand, text="FileGo", style="FG.Brand.TLabel").pack(side="left")
        ttk.Label(sidebar, text="任务组", style="FG.Nav.TLabel").grid(row=1, column=0, sticky="w")
        self._new_group_button = ttk.Button(sidebar, text="新建任务组", style="FG.Nav.TButton",
                                             image=symbol(self.root, "add", MUTED), compound="left",
                                             command=self._on_add_group)
        self._new_group_button.grid(row=2, column=0, sticky="ew", pady=(8, 8))
        nav_frame = ttk.Frame(sidebar, style="FG.Nav.TFrame")
        nav_frame.grid(row=3, column=0, sticky="nsew")
        nav_frame.columnconfigure(0, weight=1)
        nav_frame.rowconfigure(0, weight=1)
        style = self.root.style
        style.configure("FG.Nav.Treeview", background=NAV, fieldbackground=NAV, foreground=MUTED,
                        borderwidth=0, relief="flat", font=(FONT_FAMILY, 10),
                        rowheight=scale_size(self.root, 42), indent=0)
        style.map("FG.Nav.Treeview", background=[("selected", "#2D405B")],
                  foreground=[("selected", TEXT)], bordercolor=[("focus", ACCENT)])
        self._navigation = ttk.Treeview(nav_frame, columns=("count",), show="tree", selectmode="browse",
                                        style="FG.Nav.Treeview", height=5, takefocus=True)
        self._navigation.column("#0", width=scale_size(self.root, 142), minwidth=50, stretch=True)
        self._navigation.column("count", width=scale_size(self.root, 28), minwidth=20, stretch=False, anchor="e")
        self._navigation.grid(row=0, column=0, sticky="nsew")
        self._nav_scrollbar = ttk.Scrollbar(nav_frame, orient="vertical", command=self._navigation.yview)
        self._navigation.configure(yscrollcommand=self._set_navigation_scroll)
        self._navigation.bind("<<TreeviewSelect>>", self._on_navigation_select)
        self._navigation.bind("<Return>", self._on_navigation_select)
        self._navigation.bind("<Button-3>", self._on_navigation_menu)
        bottom = ttk.Frame(sidebar, style="FG.Nav.TFrame")
        bottom.grid(row=4, column=0, sticky="ew", pady=(24, 0))
        self._log_button = ttk.Button(bottom, text="运行日志", style="FG.Nav.TButton",
                                      image=symbol(self.root, "log", MUTED), compound="left",
                                      command=self.show_logs)
        self._log_button.pack(fill="x", pady=(0, 8))
        ToolTip(self._log_button, text="查看当前任务组运行日志 · Ctrl+L")
        self._run_all_button = ttk.Button(bottom, text="运行全部任务", style="FG.Nav.TButton",
                                          image=symbol(self.root, "run", MUTED), compound="left",
                                          command=self._on_run_all)
        self._run_all_button.pack(fill="x", pady=(0, 4))
        ttk.Button(bottom, text="应用设置", style="FG.Nav.TButton", image=symbol(self.root, "settings", MUTED),
                    compound="left", command=self._on_settings).pack(fill="x")
        version = ttk.Label(bottom, text=f"FileGo  {APP_VERSION}", style="FG.Nav.TLabel")
        version.pack(anchor="w", padx=12, pady=(16, 0))
        ToolTip(version, text="任务与设置保存在 %USERPROFILE%\\.filego")
        self._workspace = ttk.Frame(self.root, padding=scale_size(self.root, (24, 24, 20, 20)))
        self._workspace.grid(row=0, column=1, sticky="nsew")
        self._build_log_page()
        self._welcome_frame = ttk.Frame(self._workspace)
        self._build_welcome()
        status = ttk.Frame(self.root, padding=scale_size(self.root, (16, 8)))
        status.grid(row=1, column=0, columnspan=2, sticky="ew")
        status.columnconfigure(0, weight=1)
        self._status_label = ttk.Label(status, textvariable=self._status_var,
                                        style="FG.Muted.TLabel", anchor="w", width=1)
        self._status_label.grid(row=0, column=0, sticky="ew")
        ttk.Label(status, text="自动保存 · 本机运行", style="FG.Muted.TLabel").grid(
            row=0, column=1, padx=(16, 0))

    def _build_log_page(self):
        self._log_page = ttk.Frame(self._workspace)
        header = ttk.Frame(self._log_page)
        header.pack(fill="x", pady=(0, 16))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="运行日志", style="FG.Title.TLabel").grid(row=0, column=0, sticky="w")
        self._log_back_button = ttk.Button(header, text="返回任务", style="FG.Secondary.TButton",
                                           command=lambda: self.show_group(self._selected_group_id))
        self._log_back_button.grid(row=0, column=1, sticky="e")
        chooser = ttk.Frame(self._log_page)
        chooser.pack(fill="x", pady=(0, 16))
        ttk.Label(chooser, text="任务组", style="FG.Muted.TLabel").pack(side="left", padx=(0, 12))
        self._log_group_selector = ttk.Combobox(chooser, state="readonly", style="FG.TCombobox", width=1)
        self._log_group_selector.pack(side="left", fill="x", expand=True)
        self._log_group_selector.bind("<<ComboboxSelected>>", self._on_log_group_select)
        ttk.Label(chooser, text="本次会话 · 每组最多 500 条", style="FG.Muted.TLabel").pack(
            side="right", padx=(16, 0))
        self._log_host = ttk.Frame(self._log_page)
        self._log_host.pack(fill="both", expand=True)
        self._log_host.pack_propagate(False)
        self._log_empty = ttk.Frame(self._log_host)
        ttk.Label(self._log_empty, text="暂无任务组", style="FG.Title.TLabel").pack(pady=(48, 12))
        ttk.Label(self._log_empty, text="创建任务组并运行任务后，可在这里查看记录。",
                   style="FG.Muted.TLabel").pack(pady=(0, 20))
        ttk.Button(self._log_empty, text="新建任务组", style="FG.Primary.TButton",
                    command=self._on_add_group).pack()

    def _build_welcome(self):
        inner = ttk.Frame(self._welcome_frame)
        inner.place(relx=0.5, rely=0.42, anchor="center")
        ttk.Label(inner, image=self._welcome_image).pack(pady=(0, 20))
        ttk.Label(inner, text="让文件复制按计划进行", style="FG.Title.TLabel").pack()
        ttk.Label(inner, text="按用途建立任务组，再添加来源、目标和执行计划。\n"
                              "支持单文件复制、文件夹备份与混合配对。",
                   style="FG.Muted.TLabel", justify="center").pack(pady=(12, 24))
        ttk.Button(inner, text="创建第一个任务组", style="FG.Primary.TButton",
                    image=symbol(self.root, "add", NAV), compound="left",
                    command=self._on_add_group).pack()

    def _bind_shortcuts(self):
        for sequence, action in (("<Control-n>", self._on_add_group),
                                 ("<Control-Shift-N>", self._add_to_selected_group),
                                 ("<F5>", self._run_selected_group),
                                 ("<Control-l>", self._toggle_log_page),
                                 ("<Control-comma>", self._on_settings)):
            self.root.bind(sequence, lambda event, fn=action: self._shortcut(fn))

    @staticmethod
    def _shortcut(action):
        action()
        return "break"

    def _add_to_selected_group(self):
        if self._selected_group_id in self._panels:
            self._panels[self._selected_group_id]._on_add_task()

    def _run_selected_group(self):
        if self._selected_group_id in self._panels:
            self._on_run_group(self._panels[self._selected_group_id].group)

    def _toggle_log_page(self):
        if self._view == "logs":
            self.show_group(self._selected_group_id)
        else:
            self.show_logs()

    def _on_log_group_select(self, event=None):
        index = self._log_group_selector.current()
        if 0 <= index < len(self.app.groups):
            self.show_logs(self.app.groups[index].group_id)
            # Showing another group repacks the page and moves focus away.
            # Return it to the chooser so keyboard users can select again.
            if event is not None:
                self._log_group_selector.focus_set()

    def show_logs(self, group_id=None):
        if group_id not in self._panels:
            group_id = self._selected_group_id
        if group_id not in self._panels:
            group_id = next(iter(self._panels), None)
        self._hide_workspace_views()
        self._view = "logs"
        self._selected_group_id = group_id
        selected = self._navigation.selection()
        if selected:
            self._navigation.selection_remove(*selected)
        self._log_button.configure(style="FG.NavSelected.TButton")
        self._log_group_selector.configure(values=[group.name for group in self.app.groups],
                                            state="readonly" if self.app.groups else "disabled")
        if group_id in self._logs:
            index = next(i for i, group in enumerate(self.app.groups) if group.group_id == group_id)
            self._log_group_selector.current(index)
            self._logs[group_id].pack(fill="both", expand=True)
        else:
            self._log_group_selector.set("")
            self._log_empty.pack(fill="both", expand=True)
        self._log_page.pack(fill="both", expand=True)

    def _hide_workspace_views(self):
        # 原生 Combobox 的 Tcl popdown 没有 Python 对象，不能使用 focus_get 解析它。
        focus = str(self.root.tk.call("focus"))
        if focus == str(self._workspace) or focus.startswith(str(self._workspace) + "."):
            self._log_button.focus_set()
        for panel in self._panels.values():
            panel.pack_forget()
        for view in self._logs.values():
            view.remember_tail()
            view.pack_forget()
        self._log_empty.pack_forget()
        self._log_page.pack_forget()
        self._welcome_frame.pack_forget()

    def _create_panel(self, group: TaskGroup):
        self._logs[group.group_id] = LogView(self._log_host)
        callbacks = {
            "on_log": self._logs[group.group_id].add_log,
            "on_add": lambda task: self._on_add_task(group, task),
            "on_run_all": lambda: self._on_run_group(group),
            "on_run": lambda task: self._on_run_task(group, task),
            "on_edit": lambda task: self._on_edit_task(group, task),
            "on_delete": lambda task: self._on_delete_task(group, task),
            "on_toggle": lambda task: self._on_toggle_task(group, task),
            "on_rename": lambda: self._on_rename_group(group),
            "on_delete_group": lambda: self._on_delete_group(group),
            "is_queued": lambda task: self.app.controller.is_queued(group.group_id, task.task_id),
        }
        panel = GroupPanel(self._workspace, group, callbacks)
        self._panels[group.group_id] = panel
        return panel

    def refresh_all(self):
        """同步任务组；保留现有组的日志、滚动位置和控件。"""
        groups = {group.group_id: group for group in self.app.groups}
        for group_id in list(self._panels):
            if group_id not in groups:
                self._panels.pop(group_id).destroy()
                self._logs.pop(group_id).destroy()
        for group in self.app.groups:
            if group.group_id not in self._panels:
                self._create_panel(group)
        self._refresh_navigation()
        selected = self._selected_group_id if self._selected_group_id in groups else next(iter(groups), None)
        if self._view == "logs":
            self.show_logs(selected)
        else:
            self.show_group(selected)

    def _refresh_navigation(self):
        current = set(self._navigation.get_children())
        wanted = {group.group_id for group in self.app.groups}
        for group_id in current - wanted:
            self._navigation.delete(group_id)
        for i, group in enumerate(self.app.groups):
            if group.group_id not in current:
                self._navigation.insert("", "end", iid=group.group_id)
            self._navigation.item(group.group_id, text=group.name, values=(len(group.tasks),))
            self._navigation.move(group.group_id, "", i)
        runnable = any(task.enabled and task.is_valid() and task.last_status != "running"
                       for group in self.app.groups for task in group.tasks)
        self._run_all_button.configure(state="normal" if runnable else "disabled")

    def show_group(self, group_id):
        self._hide_workspace_views()
        self._view = "tasks"
        self._log_button.configure(style="FG.Nav.TButton")
        self._selected_group_id = group_id
        if group_id in self._panels:
            self._panels[group_id].pack(fill="both", expand=True)
            if self._navigation.selection() != (group_id,):
                self._navigation.selection_set(group_id)
            self._navigation.focus(group_id)
            self._navigation.see(group_id)
        else:
            self._welcome_frame.pack(fill="both", expand=True)

    def _on_navigation_select(self, event=None):
        selected = self._navigation.selection()
        if selected and (selected[0] != self._selected_group_id or self._view == "logs"):
            self.show_group(selected[0])
        elif event is not None and getattr(event, "keysym", "") == "Return":
            group_id = self._navigation.focus()
            if group_id in self._panels:
                self.show_group(group_id)

    def _set_navigation_scroll(self, first, last):
        self._nav_scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self._nav_scrollbar.grid_remove()
        else:
            self._nav_scrollbar.grid(row=0, column=1, sticky="ns", padx=(4, 0))

    def _on_navigation_menu(self, event):
        group_id = self._navigation.identify_row(event.y)
        if group_id not in self._panels:
            return
        self.show_group(group_id)
        group = self._panels[group_id].group
        menu = tk.Menu(self.root, tearoff=0, background=NAV, foreground=TEXT,
                        activebackground="#2D405B", activeforeground=TEXT)
        menu.add_command(label="重命名组", command=lambda: self._on_rename_group(group))
        menu.add_command(label="删除组", command=lambda: self._on_delete_group(group))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def refresh_task_rows(self):
        """主线程状态变化后立即刷新卡片与计数。"""
        for panel in self._panels.values():
            panel.refresh_task_rows()
        self._refresh_navigation()

    def _schedule_refresh(self):
        self.refresh_task_rows()
        self._refresh_id = self.root.after(30000, self._schedule_refresh)

    def _schedule_autosave(self):
        """定期保存只作为失败重试，无变化时应用层不会轮转备份。"""
        self.app.save_state()
        self._autosave_id = self.root.after(30000, self._schedule_autosave)

    def _save_for_session_end(self):
        self.app.save_state()
        self.app.save_config()

    def _hook_shutdown(self):
        """Windows 会话结束由平台适配器处理，回调仍通过应用保存。"""
        from services.session_end import install_session_hook
        self._session_hook = install_session_hook(self.root, self._save_for_session_end)

    def _after_task_change(self, group):
        self._panels[group.group_id].refresh()
        self._refresh_navigation()

    def _on_add_task(self, group: TaskGroup, task: Task):
        task = self.app.controller.add_task(group.group_id, task)
        self._after_task_change(group)
        self._panels[group.group_id].add_log(f"已添加任务「{task.name}」")

    def _on_edit_task(self, group: TaskGroup, updated_task: Task):
        updated_task = self.app.controller.update_task(group.group_id, updated_task)
        self._after_task_change(group)
        self._panels[group.group_id].add_log(f"已更新任务「{updated_task.name}」")

    def _on_delete_task(self, group: TaskGroup, task: Task):
        self.app.controller.delete_task(group.group_id, task.task_id)
        self._after_task_change(group)
        self._panels[group.group_id].add_log(f"已删除任务「{task.name}」")

    def _on_toggle_task(self, group: TaskGroup, task: Task):
        self.app.controller.toggle_task(group.group_id, task.task_id)
        self.refresh_task_rows()

    def _on_run_task(self, group: TaskGroup, task: Task):
        if not self.app.controller.run_task(group.group_id, task.task_id):
            self._set_status("任务已在队列中，或配置需要修正")
            return
        self.refresh_task_rows()
        self._panels[group.group_id].add_log(f"手动执行「{task.name}」")
        self._set_status(f"已提交任务：{task.name}")

    def _on_run_group(self, group: TaskGroup):
        count = self.app.controller.run_group(group.group_id)
        self.refresh_task_rows()
        self._panels[group.group_id].add_log(f"运行本组：已提交 {count} 个任务")
        self._set_status(f"已将 {count} 个任务加入执行队列")

    def _on_run_all(self):
        total = self.app.controller.run_all()
        self.refresh_task_rows()
        self._set_status(f"已将 {total} 个任务加入执行队列")

    def _on_add_group(self):
        dialog = GroupEditDialog(self.root)
        if dialog.result:
            group = self.app.controller.add_group(dialog.result)
            self.refresh_all()
            self.show_group(group.group_id)
            self._set_status(f"已创建任务组：{group.name}")

    def _on_rename_group(self, group: TaskGroup):
        dialog = GroupEditDialog(self.root, group)
        if dialog.result:
            self.app.controller.rename_group(group.group_id, dialog.result)
            self._panels[group.group_id]._title.configure(text=group.name)
            self._panels[group.group_id]._title_tooltip.text = group.name
            self._refresh_navigation()
            self._set_status(f"已重命名任务组：{group.name}")

    def _on_delete_group(self, group: TaskGroup):
        if not messagebox.askyesno("删除任务组", f"确定删除「{group.name}」及其中 {len(group.tasks)} 个任务吗？\n\n"
                                   "仅删除任务定义，不删除源文件或目标文件。", parent=self.root):
            return
        self.app.controller.delete_group(group.group_id)
        self.refresh_all()
        self._set_status(f"已删除任务组：{group.name}")

    def _on_settings(self):
        def on_save(config):
            try:
                saved = self.app.update_config(config)
            except OSError as error:
                messagebox.showwarning("自启动设置失败", str(error), parent=self.root)
                return False
            if saved is False:
                messagebox.showwarning("设置尚未保存", "设置已在本次运行生效，但暂时无法写入磁盘。将自动重试。",
                                       parent=self.root)
                self._set_status("设置暂未写入磁盘，将自动重试")
                return False
            self._set_status("设置已保存")
            return True
        SettingsDialog(self.root, self.app.config, on_save)

    def _on_close(self):
        self.app.save_state()
        if self.app.config.get("close_to_tray", True) and HAS_TRAY:
            self.root.withdraw()
            self.app.show_tray()
            self._set_status("已最小化到系统托盘")
        else:
            self._on_exit()

    def _on_exit(self):
        if messagebox.askyesno("退出 FileGo", "确定退出吗？退出后计划任务将停止运行。", parent=self.root):
            self.app.shutdown()

    def on_task_result(self, task: Task, group: TaskGroup, success: bool, message: str):
        if task is None or group is None:
            return
        panel = self._panels.get(group.group_id)
        if panel:
            panel.add_log(f"执行中 · {task.name}" if message == "running" else
                          f"{'成功' if success else '失败'} · {task.name}：{message}")
            panel.update_task_row(task)
        self._refresh_navigation()
        if message == "running":
            self._set_status(f"正在执行：{task.name}")
            return
        if success and self.app.config.get("notify_on_success", False):
            self._notify("复制成功", f"{task.name}: {message}")
        elif not success and self.app.config.get("notify_on_failure", True):
            self._notify("复制失败", f"{task.name}: {message}")
        self._set_status(message)

    def _notify(self, title: str, message: str):
        if HAS_TRAY and self.app.tray_icon:
            self.app.tray_icon.show_notification(title, message)

    def _set_status(self, text: str):
        self._status_var.set(text)

    def restore_from_tray(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.app.hide_tray()
        self._set_status("窗口已恢复")

    def show(self, start_hidden: bool = False):
        recovery_msgs = self.app.get_recovery_messages()
        if recovery_msgs:
            def show_recovery():
                self._recovery_id = None
                for message in recovery_msgs:
                    messagebox.showwarning("FileGo · 数据恢复", message, parent=self.root)
            self._recovery_id = self.root.after(500, show_recovery)
        if start_hidden:
            self.root.withdraw()
            self.app.show_tray()
        else:
            self.root.deiconify()
        self.root.mainloop()

    def destroy(self):
        """关闭所有本窗口定时回调，避免销毁后访问 Tk。"""
        if self._destroyed:
            return
        self._destroyed = True
        for timer in (self._refresh_id, self._autosave_id, self._recovery_id):
            if timer:
                self.root.after_cancel(timer)
        # 先完成待处理的 ttk 样式绘制；不运行新的交互/业务事件。
        self.root.update_idletasks()
        self.root.quit()
        self.root.destroy()
