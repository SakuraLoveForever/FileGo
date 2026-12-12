import ctypes
import gc
from ctypes import wintypes
import sys
import threading
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from services.session_end import install_session_hook, WM_QUERYENDSESSION, WM_ENDSESSION


def tearDownModule():
    # Tcl interpreters must be finalized on the thread that created them.
    gc.collect()


@unittest.skipUnless(sys.platform == "win32", "Windows session hooks")
class SessionEndTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()

        def destroy_root():
            root, self.root = self.root, None
            try:
                root.destroy()
            except tk.TclError:
                pass

        self.addCleanup(destroy_root)

    def test_installed_subclass_saves_own_hidden_window_on_owner_thread(self):
        calls = []
        hook = install_session_hook(self.root, lambda: calls.append(threading.get_ident()))
        self.assertIsNotNone(hook)
        self.addCleanup(hook.close)
        self.assertTrue(hook.active)
        self.assertNotEqual(hook.hwnd, self.root.winfo_id())
        comctl = ctypes.WinDLL("comctl32")
        comctl.GetWindowSubclass.argtypes = [wintypes.HWND, type(hook.callback),
                                            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        comctl.GetWindowSubclass.restype = wintypes.BOOL
        reference = ctypes.c_size_t()
        self.assertTrue(comctl.GetWindowSubclass(hook.hwnd, hook.callback,
                                                hook.subclass_id, ctypes.byref(reference)))
        user32 = ctypes.WinDLL("user32")
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SendMessageW.restype = ctypes.c_ssize_t
        # Target only our own temporary, hidden HWND. This does not request OS shutdown.
        self.assertEqual(user32.SendMessageW(hook.hwnd, WM_QUERYENDSESSION, 0, 0), 1)
        self.assertEqual(calls, [threading.get_ident()])
        self.assertTrue(self.root.winfo_exists())
        self.root.destroy()
        self.assertFalse(hook.active)
        hook.close()

    def test_cancelled_session_does_not_save_and_errors_do_not_escape_callback(self):
        save = Mock(side_effect=OSError("disk unavailable"))
        hook = install_session_hook(self.root, save)
        self.assertIsNotNone(hook)
        self.addCleanup(hook.close)
        # Exercise message logic without broadcasting or posting a real end-session event.
        hook._on_message(hook.hwnd, WM_ENDSESSION, 0, 0, hook.subclass_id, 0)
        save.assert_not_called()
        with self.assertLogs("FileGo", level="ERROR"):
            self.assertEqual(hook._on_message(hook.hwnd, WM_ENDSESSION, 1, 0,
                                              hook.subclass_id, 0), 0)
        save.assert_called_once_with()
        # An exception traceback held by Mock otherwise retains this Tk fixture.
        save.side_effect = None
        save.reset_mock()

    def test_optional_install_failure_is_logged_without_raising(self):
        with patch("services.session_end.SessionHook", side_effect=OSError("unsupported")) as failed_install:
            with self.assertLogs("FileGo", level="WARNING"):
                self.assertIsNone(install_session_hook(self.root, lambda: None))
        failed_install.side_effect = None
        failed_install.reset_mock()


if __name__ == "__main__":
    unittest.main()
