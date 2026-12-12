"""运行日志页面中的按组只读视图。"""

from collections import deque
from datetime import datetime
import tkinter as tk
import ttkbootstrap as ttk

from ui.styles import SURFACE, TEXT, MUTED, BORDER, ACCENT, SUCCESS, DANGER, FONT_FAMILY


class LogView(ttk.Frame):
    """每组一个视图；隐藏不销毁，也不丢失历史阅读位置。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.latest = "尚无运行记录"
        self._entries = deque()
        self._needs_tail = False
        self.text = tk.Text(self, width=1, height=1, font=(FONT_FAMILY, 9),
                            wrap="char", bg=SURFACE, fg=TEXT, insertbackground=TEXT,
                            relief="flat", borderwidth=0, padx=8, pady=8, spacing1=2, spacing2=2,
                            highlightthickness=1, highlightbackground=BORDER,
                            highlightcolor=ACCENT, takefocus=True)
        scroll = ttk.Scrollbar(self, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.text.tag_configure("failure", foreground=DANGER)
        self.text.tag_configure("success", foreground=SUCCESS)
        self.text.tag_configure("time", foreground=MUTED, spacing1=10)
        self.text.tag_configure("empty", foreground=MUTED)
        self.text.insert("end", "尚无运行记录\n\n运行任务后可在这里查看结果。", "empty")
        self.text.configure(state="disabled")
        self.text.bind("<Control-a>", self._select_all)
        self.text.bind("<Map>", self._follow_tail)
        self.text.bind("<Configure>", self._follow_tail)

    def _select_all(self, event):
        self.text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _follow_tail(self, event=None):
        if self._needs_tail and self.text.winfo_ismapped() and self.text.winfo_height() > 1:
            self.text.see("end")
            self._needs_tail = False

    def remember_tail(self):
        """隐藏前保留跟随意图，避免再次打开时尺寸变化丢失尾部。"""
        if self.text.winfo_ismapped() and self.text.yview()[1] >= 0.995:
            self._needs_tail = True

    def add_log(self, message):
        follow = self._needs_tail or not self._entries or self.text.yview()[1] >= 0.995
        self.text.configure(state="normal")
        if not self._entries:
            self.text.delete("1.0", "end")
        tag = "failure" if message.startswith("失败") else "success" if message.startswith("成功") else ""
        self.text.insert("end", datetime.now().strftime("%H:%M:%S") + "\n", "time")
        self.text.insert("end", message + "\n", tag)
        self._entries.append(message.count("\n") + 2)
        while len(self._entries) > 500:
            lines = self._entries.popleft()
            self.text.delete("1.0", f"1.0+{lines}lines")
        if follow:
            self._needs_tail = True
            self._follow_tail()
        self.text.configure(state="disabled")
        self.latest = message.replace("\n", " ")
