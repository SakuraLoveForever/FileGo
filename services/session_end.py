"""Save application state on Windows session-end messages without replacing Tk's WNDPROC."""

import ctypes
from ctypes import wintypes
import sys

from config import logger


WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_NCDESTROY = 0x0082


class SessionHook:
    """Keep this object alive until its Tk top-level window has been destroyed."""

    def __init__(self, root, on_save):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND,
            wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, ctypes.c_size_t, ctypes.c_size_t)
        self.callback = callback_type(self._on_message)
        self.subclass_id = id(self)
        self._on_save = on_save
        self.active = False
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        self._comctl32.SetWindowSubclass.argtypes = [wintypes.HWND, callback_type,
                                                    ctypes.c_size_t, ctypes.c_size_t]
        self._comctl32.SetWindowSubclass.restype = wintypes.BOOL
        self._comctl32.RemoveWindowSubclass.argtypes = [wintypes.HWND, callback_type, ctypes.c_size_t]
        self._comctl32.RemoveWindowSubclass.restype = wintypes.BOOL
        self._comctl32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT,
                                                  wintypes.WPARAM, wintypes.LPARAM]
        self._comctl32.DefSubclassProc.restype = ctypes.c_ssize_t
        root.update_idletasks()
        self.hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT: Tk's native wrapper
        if not self.hwnd or not self._comctl32.SetWindowSubclass(
                self.hwnd, self.callback, self.subclass_id, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        self.active = True

    def _on_message(self, hwnd, message, wparam, lparam, subclass_id, reference):
        if message == WM_QUERYENDSESSION or (message == WM_ENDSESSION and wparam):
            try:
                self._on_save()
            except Exception:
                logger.exception("保存 Windows 会话结束状态失败")
            # Do not let a failed save block logoff or let a synthetic query close Tk.
            return 1 if message == WM_QUERYENDSESSION else 0
        if message == WM_NCDESTROY:
            self.close()
        return self._comctl32.DefSubclassProc(hwnd, message, wparam, lparam)

    def close(self):
        """Detach once, on the window's owner thread; WM_NCDESTROY calls this too."""
        if self.active:
            self._comctl32.RemoveWindowSubclass(self.hwnd, self.callback, self.subclass_id)
            self.active = False


def install_session_hook(root, on_save):
    """Return a retained native hook, or None when this optional feature is unavailable."""
    if sys.platform != "win32":
        return None
    try:
        return SessionHook(root, on_save)
    except (OSError, AttributeError):
        logger.warning("无法注册 Windows 会话保存钩子", exc_info=True)
        return None
