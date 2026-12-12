import gc
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import ttkbootstrap as ttk

from config import DEFAULT_CONFIG
from models.task import Task
from models.task_group import TaskGroup
from ui.dialogs import GroupEditDialog, SettingsDialog, TaskEditDialog
from ui.main_window import MainWindow


def tearDownModule():
    # Window destruction does not itself collect Python/Tcl reference cycles.
    gc.collect()


class DarkThemeTests(unittest.TestCase):
    def setUp(self):
        style_patch = patch.object(ttk.Style, "instance", None)
        style_patch.start()
        self.addCleanup(style_patch.stop)

    def make_window(self, config):
        app = SimpleNamespace(
            config=config,
            groups=[TaskGroup(name="示例", tasks=[Task(name="备份", sources=["source"], dests=["dest"])])],
            save_state=lambda: None,
        )
        # Do not install a native shutdown hook or leave recurring timers in tests.
        with patch.object(MainWindow, "_hook_shutdown"), \
                patch.object(MainWindow, "_schedule_refresh"), \
                patch.object(MainWindow, "_schedule_autosave"):
            window = MainWindow(app)
        window.root.withdraw()
        self.addCleanup(window.destroy)
        return window

    def test_first_run_uses_dark_theme(self):
        window = self.make_window(DEFAULT_CONFIG.copy())
        self.assertEqual(window.root.style.theme.type, "dark")

    def test_saved_light_preference_does_not_enable_light_theme(self):
        window = self.make_window({**DEFAULT_CONFIG, "theme": "light"})
        self.assertEqual(window.root.style.theme.type, "dark")

    def test_task_canvas_uses_dark_background(self):
        window = self.make_window(DEFAULT_CONFIG.copy())
        panel = next(iter(window._panels.values()))
        self.assertEqual(panel._canvas.cget("background"), "#222222")

    def test_labels_and_text_buttons_have_readable_dark_contrast(self):
        window = self.make_window(DEFAULT_CONFIG.copy())
        with patch.object(TaskEditDialog, "wait_window"):
            dialog = TaskEditDialog(window.root)
        self.addCleanup(lambda: dialog.destroy() if dialog.winfo_exists() else None)

        def luminance(color):
            channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
            linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
                      for value in channels]
            return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

        for style in ("primary.TLabel", "secondary.TLabel", "primary.Outline.TButton",
                      "secondary.Outline.TButton", "secondary.Link.TButton"):
            with self.subTest(style=style):
                foreground = window.root.style.lookup(style, "foreground")
                background = window.root.style.lookup(style, "background")
                light, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
                self.assertGreaterEqual((light + 0.05) / (dark + 0.05), 4.5)

    def test_application_dialogs_share_dark_background(self):
        window = self.make_window(DEFAULT_CONFIG.copy())
        for dialog_type, args in (
            (TaskEditDialog, ()),
            (GroupEditDialog, ()),
            (SettingsDialog, (DEFAULT_CONFIG.copy(), lambda config: None)),
        ):
            with self.subTest(dialog=dialog_type.__name__), \
                    patch.object(dialog_type, "wait_window"), \
                    patch("services.autostart.is_enabled", return_value=False):
                dialog = dialog_type(window.root, *args)
                try:
                    self.assertEqual(dialog.cget("background"), "#222222")
                finally:
                    dialog.destroy()

    def test_settings_has_no_theme_switch_and_preserves_other_options(self):
        window = self.make_window(DEFAULT_CONFIG.copy())
        saved = []
        with patch.object(SettingsDialog, "wait_window"), \
                patch("services.autostart.is_enabled", return_value=False):
            dialog = SettingsDialog(window.root, DEFAULT_CONFIG.copy(), saved.append)
        self.addCleanup(lambda: dialog.destroy() if dialog.winfo_exists() else None)

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        switches = [widget for widget in descendants(dialog) if isinstance(widget, ttk.Radiobutton)]
        self.assertEqual(switches, [])
        dialog._poll_var.set(30)
        dialog._close_tray_var.set(False)
        dialog._start_minimized_var.set(True)
        dialog._notify_success_var.set(True)
        dialog._notify_failure_var.set(False)
        dialog._autostart_minimized_var.set(False)
        with patch("services.autostart.disable"):
            dialog._on_save_clicked()
        self.assertEqual(len(saved), 1)
        for key, expected in {
            "poll_interval_seconds": 30,
            "close_to_tray": False,
            "start_minimized": True,
            "notify_on_success": True,
            "notify_on_failure": False,
            "autostart_enabled": False,
            "autostart_minimized": False,
        }.items():
            self.assertEqual(saved[0][key], expected)
        self.assertEqual(window.root.style.theme.type, "dark")


if __name__ == "__main__":
    unittest.main()
