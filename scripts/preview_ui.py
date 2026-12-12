"""Render FileGo's own Tk windows on a private, non-visible Windows desktop.

The preview never starts the scheduler/executor, reads the user's profile, or
captures the desktop. Windows PrintWindow renders only this process's HWND.
"""

import argparse
from contextlib import ExitStack
import ctypes
from datetime import datetime
from ctypes import wintypes
import os
from pathlib import Path
import sys
import tempfile
import uuid
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))


class BitmapInfoHeader(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG),
                ("height", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                ("image_size", wintypes.DWORD), ("xppm", wintypes.LONG),
                ("yppm", wintypes.LONG), ("used", wintypes.DWORD),
                ("important", wintypes.DWORD)]


def render_window(window, path, size=None):
    """Ask our own Tk window to paint into a bitmap, without desktop capture."""
    from PIL import Image

    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.HANDLE, wintypes.UINT]
    user32.RedrawWindow.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi32.SelectObject.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    window.overrideredirect(True)
    if size:
        window.geometry(f"{size[0]}x{size[1]}+0+0")
    else:
        window.geometry("+0+0")
    window.update_idletasks()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)  # GA_ROOT, never another process
    user32.SetWindowLongPtrW(hwnd, -20,
        user32.GetWindowLongPtrW(hwnd, -20) | 0x08000080)  # no activation/taskbar item
    window.deiconify()
    window.update()
    hwnd = user32.GetAncestor(window.winfo_id(), 2)
    user32.RedrawWindow(hwnd, None, None, 0x0585)  # invalidate/erase/frame/all children/update now
    window.update()
    width, height = window.winfo_width(), window.winfo_height()
    dc = user32.GetDC(hwnd)
    memory = gdi32.CreateCompatibleDC(dc)
    pixels = ctypes.c_void_p()
    header = BitmapInfoHeader(ctypes.sizeof(BitmapInfoHeader), width, -height, 1, 32)
    bitmap = gdi32.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(pixels), None, 0)
    if not memory or not bitmap or not pixels:
        raise OSError("Unable to allocate preview bitmap")
    previous = gdi32.SelectObject(memory, bitmap)
    try:
        if not user32.PrintWindow(hwnd, memory, 2):  # PW_RENDERFULLCONTENT
            raise OSError("PrintWindow failed for the preview window")
        image = Image.frombytes("RGB", (width, height),
            ctypes.string_at(pixels, width * height * 4), "raw", "BGRX")
        if all(low == high for low, high in image.getextrema()):
            raise OSError("Tk returned a blank preview; no desktop fallback is permitted")
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        print(f"{path}: {width}x{height}")
    finally:
        gdi32.SelectObject(memory, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(hwnd, dc)


def example_groups():
    from config import BACKUP_FILE, BACKUP_FOLDER
    from models import Task, TaskGroup

    return [
        TaskGroup("日常备份", group_id="daily", tasks=[
            Task(name="工作资料与项目配置", sources=[r"D:\Work\Documents", r"D:\Work\settings.json"],
                 dests=[r"E:\Backup\Documents", r"E:\Backup\settings.json"],
                 source_modes=[BACKUP_FOLDER, BACKUP_FILE], schedule_value="60",
                 last_status="success", last_run="2026-12-12T09:30:00", next_run="2026-12-12T10:30:00"),
            Task(name="每日照片归档", sources=[r"D:\Photos"], dests=[r"E:\Backup\Photos"],
                 source_modes=[BACKUP_FOLDER], schedule_type="daily", schedule_value="23:30",
                 next_run="2026-12-12T23:30:00"),
            Task(name="手动导出报表", sources=[r"D:\Reports\*.xlsx"], dests=[r"E:\Backup\Reports"],
                 schedule_type="manual"),
        ]),
        TaskGroup("项目归档", group_id="projects", tasks=[
            Task(name="设计稿归档", sources=[r"D:\Projects\Design"], dests=[r"E:\Archive\Design"],
                 source_modes=[BACKUP_FOLDER], schedule_type="manual", enabled=False),
        ]),
    ]


def create_previews(output):
    from config import DEFAULT_CONFIG
    from ui.dialogs import SettingsDialog, TaskEditDialog
    from ui.main_window import MainWindow
    import tkinter as tk
    import ttkbootstrap as ttk

    class PreviewApp:
        def __init__(self, groups):
            self.groups = groups
            self.config = DEFAULT_CONFIG.copy()
            self.tray_icon = None

        def save_state(self):
            return True

        def save_config(self):
            return True

        def get_recovery_messages(self):
            return []

    original_window = ttk.Window

    def hidden_window(*args, **kwargs):
        root = original_window(*args, **kwargs)
        root.withdraw()
        return root

    with ExitStack() as stack:
        stack.enter_context(patch.object(ttk.Style, "instance", None))
        stack.enter_context(patch("ui.main_window.ttk.Window", side_effect=hidden_window))
        for name in ("_hook_shutdown", "_schedule_refresh", "_schedule_autosave"):
            stack.enter_context(patch.object(MainWindow, name))
        stack.enter_context(patch.object(tk.Toplevel, "wait_window"))
        stack.enter_context(patch.object(tk.Toplevel, "grab_set"))
        stack.enter_context(patch.object(tk.Misc, "focus_set"))
        stack.enter_context(patch("services.autostart.is_enabled", return_value=False))
        groups = example_groups()
        main = MainWindow(PreviewApp(groups))
        try:
            panel = main._panels[groups[0].group_id]
            examples = [("09:30:02", "成功 · 工作资料与项目配置：全部成功，2 组配对。"),
                        ("09:32:00", "执行中 · 手动导出报表"),
                        ("09:32:01", "失败 · 手动导出报表：示例目标不可写，请检查目录权限。")]
            with patch("ui.log_view.datetime") as clock:
                for timestamp, message in examples:
                    clock.now.return_value = datetime.strptime(timestamp, "%H:%M:%S")
                    panel.add_log(message)
            groups[0].tasks[2].last_status = "error: 示例目标不可写，请检查目录权限。"
            groups[0].tasks[2].last_run = "2026-12-12T09:32:01"
            panel.update_task_row(groups[0].tasks[2])
            render_window(main.root, output / "main.png", (1120, 780))
            main.show_logs()
            main.root.update()
            render_window(main.root, output / "log.png")
            main.show_group(groups[0].group_id)
            main.root.geometry("900x620+0+0")
            main.root.update()
            render_window(main.root, output / "main-compact.png")
            main.show_logs()
            main.root.update()
            render_window(main.root, output / "log-compact.png")
            main.show_group(groups[0].group_id)
            main.root.geometry("1120x780+0+0")
            main.root.update()
            task = TaskEditDialog(main.root, groups[0].tasks[0])
            try:
                render_window(task, output / "task.png")
            finally:
                task.destroy()
            settings = SettingsDialog(main.root, DEFAULT_CONFIG.copy(), lambda config: None)
            try:
                render_window(settings, output / "settings.png")
            finally:
                settings.destroy()
        finally:
            main.destroy()
        # Construct a real first-run window rather than repainting a withdrawn
        # post-dialog window. Native ttk controls can otherwise retain stale
        # off-desktop buffers when PrintWindow is used repeatedly.
        with patch.object(ttk.Style, "instance", None):
            empty = MainWindow(PreviewApp([]))
            try:
                render_window(empty.root, output / "empty.png", (1120, 780))
            finally:
                empty.destroy()


def main():
    parser = argparse.ArgumentParser(description="生成仅含示例数据的 FileGo 原生窗口预览。")
    parser.add_argument("--output", type=Path, default=PROJECT / "build" / "ui-preview")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("原生 HWND 预览仅支持 Windows，不会退回整屏截图。")
    user32 = ctypes.windll.user32
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                      wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.GetThreadDesktop.argtypes = [wintypes.DWORD]
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    user32.SetThreadDesktop.restype = wintypes.BOOL
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    original = user32.GetThreadDesktop(ctypes.windll.kernel32.GetCurrentThreadId())
    desktop = user32.CreateDesktopW("FileGo-preview-" + uuid.uuid4().hex,
                                    None, None, 0, 0x01FF, None)
    if not desktop or not user32.SetThreadDesktop(desktop):
        if desktop:
            user32.CloseDesktop(desktop)
        raise OSError("Unable to create an isolated, non-visible preview desktop")
    try:
        with tempfile.TemporaryDirectory(prefix="FileGo-preview-") as profile:
            # Configure the profile before importing application modules.
            os.environ["USERPROFILE"] = profile
            create_previews(args.output.resolve())
    finally:
        user32.SetThreadDesktop(original)
        user32.CloseDesktop(desktop)


if __name__ == "__main__":
    main()
