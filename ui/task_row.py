"""任务卡片：配对路径、执行状态与操作。"""

import os
import subprocess
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

import ttkbootstrap as ttk
from ttkbootstrap.tooltip import ToolTip
from ttkbootstrap.utility import scale_size

from config import SCHEDULE_INTERVAL, SCHEDULE_DAILY, SCHEDULE_MANUAL, STATUS_RUNNING
from models.task import Task
from ui.styles import install_styles, SURFACE, FONT_FAMILY


class TaskRow(ttk.Frame):
    """只展示模型；所有业务操作通过应用回调进行。"""

    def __init__(self, parent, task: Task, callbacks: dict):
        install_styles(parent)
        super().__init__(parent, style="FG.Card.TFrame", padding=scale_size(parent, (14, 8)))
        self.task = task
        self._callbacks = callbacks
        self._enabled_var = tk.BooleanVar(master=self, value=task.enabled)
        self._status_var = tk.StringVar(master=self)
        self._next_run_var = tk.StringVar(master=self)
        self._pair_info_var = tk.StringVar(master=self)
        self._schedule_var = tk.StringVar(master=self)
        self._last_run_var = tk.StringVar(master=self)
        self._error_var = tk.StringVar(master=self)
        self._displayed_paths = None
        self._build()
        self.update_display(task)

    def _build(self):
        header = ttk.Frame(self, style="FG.Surface.TFrame")
        header.pack(fill="x")
        header.columnconfigure(1, weight=1)
        self._enabled_check = ttk.Checkbutton(header, variable=self._enabled_var, command=self._on_toggle,
                                               text="启用", style="FG.Surface.Round.Toggle")
        self._enabled_check.grid(row=0, column=0, padx=(0, 12))
        ToolTip(self._enabled_check, text="启用或停用自动执行；停用后仍可手动运行")
        self._name_label = ttk.Label(header, text=self.task.name, style="FG.CardTitle.TLabel",
                                     width=1, anchor="w")
        self._name_label.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        ToolTip(self._name_label, text=self.task.name)
        self._status_badge = ttk.Label(header, textvariable=self._status_var,
                                       style="FG.Idle.TLabel")
        self._status_badge.grid(row=0, column=2, padx=(0, 8))
        self._run_button = ttk.Button(header, text="运行", width=5,
                                      style="FG.Secondary.TButton", command=self._on_run)
        self._run_button.grid(row=0, column=3, padx=(0, 4))
        ttk.Button(header, text="编辑", width=4, style="FG.CardLink.TButton",
                   command=self._on_edit).grid(row=0, column=4, padx=(0, 2))
        ttk.Button(header, text="删除", width=4, style="FG.Danger.TButton",
                   command=self._on_delete).grid(row=0, column=5)

        # 每组复制关系分为来源、目标两行，路径可横向滚动和复制。
        self._paths_frame = ttk.Frame(self, style="FG.Surface.TFrame")
        self._paths_frame.pack(fill="x", pady=(8, 0))
        self._paths_frame.columnconfigure(1, weight=1)

        info = ttk.Frame(self, style="FG.Surface.TFrame")
        info.pack(fill="x", pady=(8, 0))
        info.columnconfigure(1, weight=1)
        ttk.Label(info, textvariable=self._schedule_var, style="FG.CardMuted.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Label(info, textvariable=self._last_run_var, style="FG.CardMuted.TLabel").grid(
            row=0, column=1, sticky="w", padx=(14, 8))
        ttk.Label(info, textvariable=self._next_run_var, style="FG.CardMuted.TLabel").grid(
            row=0, column=2, sticky="e")
        self._error_label = ttk.Label(self, textvariable=self._error_var,
                                      style="FG.Error.TLabel", anchor="w", padding=0)
        self._error_tooltip = ToolTip(self._error_label, text="")
        self.bind("<Configure>", self._on_resize, add="+")

    def _on_resize(self, event):
        self._error_label.configure(wraplength=max(100, event.width - scale_size(self, 36)))

    def update_display(self, task: Task):
        """根据最新任务数据更新显示，不重建未改变的路径控件。"""
        self.task = task
        self._enabled_var.set(task.enabled)
        self._enabled_check.configure(text="启用" if task.enabled else "停用")
        self._name_label.configure(text=task.name)
        srcs, dsts = task.sources, task.dests
        sc = sum(bool(s.strip()) for s in srcs)
        dc = sum(bool(d.strip()) for d in dsts)
        self._pair_info_var.set("未配置配对" if task.pair_count == 0 else
                                f"{sc} 个源 / {dc} 个目标" if sc != dc else
                                f"{task.pair_count} 组配对 · {task.mode_label}")
        paths = (tuple(srcs), tuple(dsts))
        if paths != self._displayed_paths:
            self._displayed_paths = paths
            for widget in self._paths_frame.winfo_children():
                widget.destroy()
            for i in range(max(len(srcs), len(dsts))):
                source = srcs[i] if i < len(srcs) else ""
                dest = dsts[i] if i < len(dsts) else ""
                if not source.strip() and not dest.strip():
                    continue
                for offset, (label, path) in enumerate((("来源", source), ("目标", dest))):
                    row = i * 2 + offset
                    pady = (5 if i and offset == 0 else 1, 1)
                    ttk.Label(self._paths_frame, text=f"{label} {i + 1}", width=6,
                              style="FG.CardMuted.TLabel").grid(
                        row=row, column=0, sticky="w", padx=(0, 8), pady=pady)
                    entry = ttk.Entry(self._paths_frame, width=1, style="FG.Path.TEntry",
                                       font=("Consolas", 10))
                    entry.insert(0, path or "未配置")
                    entry.configure(state="readonly")
                    entry.grid(row=row, column=1, sticky="ew", pady=pady)
                    ToolTip(entry, text=path or "未配置")
                    button = ttk.Button(self._paths_frame, text="打开", width=4,
                                         style="FG.CardLink.TButton", padding=(8, 2),
                                         state="normal" if path.strip() else "disabled",
                                         command=lambda p=path: self._open_location(p))
                    button.grid(row=row, column=2, padx=(6, 0), pady=pady)
                    ToolTip(button, text="在文件资源管理器中打开位置")

        status = task.last_status
        if status == STATUS_RUNNING:
            queued = self._callbacks.get("is_queued", lambda task: False)(task)
            label, kind = ("排队中" if queued else "正在复制"), "Running"
        elif status.startswith("success"):
            label, kind = "已完成", "Success"
        elif status.startswith("error"):
            label, kind = "执行失败", "Error"
        else:
            label, kind = ("就绪" if task.enabled and task.schedule_type == SCHEDULE_MANUAL else
                           "等待计划" if task.enabled else "已停用"), "Idle"
        self._status_var.set(label)
        self._status_badge.configure(style=f"FG.{kind}.TLabel")
        self._run_button.configure(state="disabled" if status == STATUS_RUNNING else "normal")
        if task.schedule_type == SCHEDULE_INTERVAL:
            schedule = f"每 {task.schedule_value} 分钟"
        elif task.schedule_type == SCHEDULE_DAILY:
            schedule = f"每天 {task.schedule_value}"
        else:
            schedule = "仅手动执行"
        self._schedule_var.set(f"{schedule} · {task.mode_label}")
        self._last_run_var.set(f"上次 {task.last_run[5:16].replace('T', ' ')}" if task.last_run
                               else "尚未运行")
        self._next_run_var.set("已停用自动执行" if not task.enabled else
                               "" if task.schedule_type == SCHEDULE_MANUAL else "等待计划")
        if task.enabled and task.next_run and task.schedule_type != SCHEDULE_MANUAL:
            try:
                nr = datetime.fromisoformat(task.next_run)
                self._next_run_var.set(f"下次 {nr.strftime('%m-%d %H:%M')}")
            except (ValueError, TypeError):
                pass
        if status.startswith("error"):
            message = status.partition(":")[2].strip() or "执行失败，请查看运行日志"
            self._error_var.set(message if len(message) <= 160 else message[:157] + "…")
            self._error_tooltip.text = message
            self._error_label.pack(fill="x", pady=(8, 0))
        else:
            self._error_label.pack_forget()

    def _open_location(self, path: str):
        """文件选中定位，文件夹直接打开；通配符定位到所在文件夹。"""
        try:
            location = Path(os.path.abspath(path))
            if "*" in path or "?" in path:
                while "*" in str(location) or "?" in str(location):
                    location = location.parent
            if location.is_dir():
                os.startfile(str(location))
            elif location.is_file():
                subprocess.Popen(["explorer.exe", f"/select,{location}"])
            else:
                messagebox.showwarning("无法打开位置", f"路径不存在：\n{path}", parent=self)
        except OSError as exc:
            messagebox.showwarning("无法打开位置", str(exc), parent=self)

    def _on_toggle(self):
        self._callbacks.get("on_toggle", lambda t: None)(self.task)

    def _on_run(self):
        self._callbacks.get("on_run", lambda t: None)(self.task)

    def _on_edit(self):
        self._callbacks.get("on_edit", lambda t: None)(self.task)

    def _on_delete(self):
        pairs_info = f"{self.task.pair_count} 组配对" if self.task.pair_count else "未配置配对"
        if messagebox.askyesno("删除任务", f"确定删除任务「{self.task.name}」吗？\n\n"
                               f"{pairs_info}。仅删除任务，不删除源文件或目标文件。", parent=self):
            self._callbacks.get("on_delete", lambda t: None)(self.task)
