import gc
import tempfile
import subprocess
import sys
import textwrap
import tkinter as tk
import tkinter.font as tkfont
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import ttkbootstrap as ttk

from app import App
from config import DEFAULT_CONFIG
from models import Task, TaskGroup
from persistence import Store
from ui.main_window import MainWindow
from ui.styles import ACCENT, BG, SURFACE, TEXT, install_styles


def tearDownModule():
    # No destroyed Tk fixture may be finalized by the next module's worker.
    gc.collect()


class WorkspaceUITests(unittest.TestCase):
    def setUp(self):
        style = patch.object(ttk.Style, "instance", None)
        style.start()
        self.addCleanup(style.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        self.task = Task(name="资料与项目配置", sources=[r"D:\Work\Documents"],
                         dests=[r"E:\Backup\Documents"], schedule_type="manual")
        self.group = TaskGroup(name="日常备份", tasks=[self.task])

    def make_window(self, groups=None):
        self.store.save_groups([self.group] if groups is None else groups)
        self.app = App(self.store)
        real_window = ttk.Window

        def hidden_window(*args, **kwargs):
            root = real_window(*args, **kwargs)
            root.withdraw()
            return root

        with patch("ui.main_window.ttk.Window", side_effect=hidden_window), \
                patch.object(MainWindow, "_hook_shutdown"), \
                patch.object(MainWindow, "_schedule_refresh"), \
                patch.object(MainWindow, "_schedule_autosave"):
            window = MainWindow(self.app)
        self.app.main_window = window
        self.addCleanup(self.app.shutdown)
        self.window = window
        return window

    def panel(self):
        return self.window._panels[self.group.group_id]

    def test_custom_styles_survive_bootstrap_widget_construction(self):
        window = self.make_window()
        style = install_styles(window.root)
        for name in ("FG.Primary.TButton", "FG.Secondary.TButton", "FG.Link.TButton", "FG.Danger.TButton"):
            button = ttk.Button(window.root, text="操作", style=name)
            self.addCleanup(button.destroy)
            self.assertEqual(button.cget("style"), name)
            self.assertEqual(style.lookup(name, "bordercolor", ("focus",)), ACCENT)
            self.assertNotEqual(style.lookup(name, "background", ("active",)), "")
            self.assertNotEqual(style.lookup(name, "foreground", ("disabled",)), "")
        primary = "FG.Primary.TButton"
        self.assertEqual(style.lookup(primary, "background"), ACCENT)
        self.assertEqual(style.lookup("FG.Surface.TFrame", "background"), SURFACE)
        self.assertEqual(int(style.lookup("FG.Surface.TFrame", "borderwidth")), 0)
        self.assertEqual(style.lookup("FG.TEntry", "foreground", ("readonly",)), TEXT)
        for kind, name in ((ttk.Combobox, "FG.TCombobox"), (ttk.Spinbox, "FG.TSpinbox")):
            field = kind(window.root, style=name)
            self.addCleanup(field.destroy)
            self.assertEqual(field.cget("style"), name)
            self.assertEqual(style.lookup(name, "foreground", ("readonly",)), TEXT)
        self.assertEqual(style.lookup("FG.Title.TLabel", "background"), BG)
        title_font = tkfont.Font(window.root, font=style.lookup("FG.Title.TLabel", "font"))
        body_font = tkfont.Font(window.root, font=style.lookup("TLabel", "font"))
        self.assertGreater(title_font.cget("size"), body_font.cget("size"))
        self.assertEqual(title_font.cget("weight"), "bold")
        self.assertEqual(self.panel()._title.cget("font"), "")

    def test_switching_and_syncing_groups_preserves_log_and_panel(self):
        second = TaskGroup(name="项目归档")
        window = self.make_window([self.group, second])
        panel = self.panel()
        self.assertEqual(window._navigation.focus(), self.group.group_id)
        panel.add_log("已完成第一份备份")
        window._navigation.selection_set(second.group_id)
        window._navigation.event_generate("<<TreeviewSelect>>")
        self.assertEqual(window._selected_group_id, second.group_id)
        self.assertEqual(window._navigation.focus(), second.group_id)
        window.show_group(self.group.group_id)
        window.refresh_all()
        self.assertIs(window._panels[self.group.group_id], panel)
        self.assertIn("已完成第一份备份", panel._log_text.get("1.0", "end"))
        self.assertEqual(window._navigation.selection(), (self.group.group_id,))
        self.assertEqual(window._navigation.focus(), self.group.group_id)
        self.assertEqual(len(window._navigation.get_children()), 2)

    def test_running_and_queued_rows_disable_duplicate_and_update_counts(self):
        second = Task(name="第二份", sources=["source"], dests=["target"], schedule_type="manual")
        self.group.tasks.append(second)
        window = self.make_window()
        current = self.app.groups[0]
        self.panel()._run_all_button.invoke()
        panel = self.panel()
        self.assertEqual(panel._task_rows[current.tasks[0].task_id]._status_var.get(), "正在复制")
        self.assertEqual(panel._task_rows[current.tasks[1].task_id]._status_var.get(), "排队中")
        self.assertTrue(all(row._run_button.instate(["disabled"]) for row in panel._task_rows.values()))
        self.assertTrue(panel._run_all_button.instate(["disabled"]))
        self.assertTrue(window._run_all_button.instate(["disabled"]))

    def test_toggle_changes_live_count_without_ui_mutating_model(self):
        window = self.make_window()
        group = self.app.groups[0]
        task = group.tasks[0]
        with patch.object(self.app.controller, "toggle_task", wraps=self.app.controller.toggle_task) as toggle:
            self.panel()._task_rows[task.task_id]._enabled_check.invoke()
        toggle.assert_called_once_with(group.group_id, task.task_id)
        self.assertFalse(task.enabled)
        self.assertIn("0 个已启用", self.panel()._count_var.get())
        self.assertTrue(self.panel()._run_all_button.instate(["disabled"]))
        self.assertTrue(self.panel()._task_rows[task.task_id]._run_button.instate(["!disabled"]))

    def test_batch_refresh_recounts_each_group_once(self):
        self.group.tasks = [Task(name=str(i), sources=["source"], dests=["target"], schedule_type="manual")
                            for i in range(20)]
        window = self.make_window()
        panel = self.panel()
        with patch.object(panel, "_update_count", wraps=panel._update_count) as count:
            window.refresh_task_rows()
        count.assert_called_once_with()

    def test_empty_group_and_no_groups_show_direct_actions(self):
        window = self.make_window([])
        self.assertEqual(window._panels, {})
        self.assertEqual(window._welcome_frame.winfo_manager(), "pack")
        self.assertTrue(window._run_all_button.instate(["disabled"]))
        group = self.app.controller.add_group("新任务组")
        window.refresh_all()
        self.assertEqual(window._selected_group_id, group.group_id)
        panel = window._panels[group.group_id]
        self.assertEqual(panel._task_rows, {})
        self.assertTrue(panel._add_button.instate(["!disabled"]))
        self.assertTrue(panel._run_all_button.instate(["disabled"]))

    def test_log_can_collapse_and_keeps_latest_message(self):
        self.make_window()
        panel = self.panel()
        panel.add_log("失败：目标不可写")
        self.assertEqual(panel._latest_log.get(), "失败：目标不可写")
        panel._log_toggle.invoke()
        self.assertEqual(panel._log_body.winfo_manager(), "pack")
        panel._log_toggle.invoke()
        self.assertEqual(panel._log_body.winfo_manager(), "")
        self.assertIn("失败：目标不可写", panel._log_text.get("1.0", "end"))

    def test_failed_config_write_is_not_reported_saved(self):
        window = self.make_window()
        self.app.update_config = Mock(return_value=False)
        results = []

        def settings(root, config, on_save):
            results.append(on_save(config))

        with patch("ui.main_window.SettingsDialog", side_effect=settings), \
                patch("ui.main_window.messagebox.showwarning") as warning:
            window._on_settings()
        self.assertEqual(results, [False])
        warning.assert_called_once()
        self.assertIn("暂未写入磁盘", window._status_var.get())

    def test_group_keyboard_shortcuts_target_current_group(self):
        window = self.make_window()
        self.assertTrue(window.root.bind("<Control-n>"))
        self.assertTrue(window.root.bind("<Control-Shift-N>"))
        self.assertTrue(window.root.bind("<F5>"))
        self.assertTrue(window.root.bind("<Control-comma>"))
        with patch.object(self.panel(), "_on_add_task") as add:
            window._add_to_selected_group()
        add.assert_called_once_with()
        with patch.object(window, "_on_run_group") as run:
            window._run_selected_group()
        run.assert_called_once_with(self.app.groups[0])

    def test_error_summary_is_bounded_and_full_message_is_retained(self):
        self.task.last_status = "error: " + "long path / " * 100
        window = self.make_window()
        task = self.app.groups[0].tasks[0]
        row = self.panel()._task_rows[task.task_id]
        self.assertEqual(row._status_var.get(), "执行失败")
        self.assertLessEqual(len(row._error_var.get()), 160)
        self.assertEqual(row._error_tooltip.text, task.last_status.partition(":")[2].strip())
        task.last_status = "success"
        window.refresh_task_rows()
        self.assertEqual(row._error_label.winfo_manager(), "")
        self.assertTrue(row._run_button.instate(["!disabled"]))

    def test_mode_is_visible_and_manual_label_is_not_duplicated(self):
        self.task.sources = ["file.txt", "folder"]
        self.task.dests = ["target.txt", "folder-target"]
        self.task.source_modes = ["file", "folder"]
        self.make_window()
        row = self.panel()._task_rows[self.task.task_id]
        self.assertIn("混合复制", row._schedule_var.get())
        self.assertIn("仅手动执行", row._schedule_var.get())
        self.assertEqual(row._next_run_var.get(), "")
        entries = [widget for widget in row._paths_frame.winfo_children() if isinstance(widget, ttk.Entry)]
        self.assertTrue(all(widget.instate(["readonly"]) for widget in entries))
        original = entries[0].get()
        entries[0].insert(0, "cannot edit")
        self.assertEqual(entries[0].get(), original)

    @unittest.skipUnless(sys.platform == "win32", "mapped focus probe uses a private Windows desktop")
    def test_tab_focus_remains_visible_and_bindings_do_not_leak(self):
        code = textwrap.dedent('''
            import os
            from pathlib import Path
            import sys
            from unittest.mock import patch
            from scripts import preview_ui

            def probe(output):
                from app import App
                from models import Task, TaskGroup
                from persistence import Store
                from ui.main_window import MainWindow
                store = Store(Path(os.environ['USERPROFILE']) / 'focus-test')
                groups = [TaskGroup(name='group-' + str(g), tasks=[
                    Task(name='task-' + str(i), sources=['source-' + str(i)],
                         dests=['target-' + str(i)], schedule_type='manual')
                    for i in range(8 if g == 0 else 2)]) for g in range(2)]
                store.save_groups(groups)
                app = App(store)
                with patch.object(MainWindow, '_hook_shutdown'), \\
                        patch.object(MainWindow, '_schedule_refresh'), \\
                        patch.object(MainWindow, '_schedule_autosave'):
                    window = MainWindow(app)
                app.main_window = window
                root = window.root
                errors = []
                root.report_callback_exception = lambda *args: errors.append(repr(args))
                try:
                    root.geometry('900x620+0+0')
                    root.deiconify()
                    root.update()
                    panel = window._panels[groups[0].group_id]
                    rows = list(panel._task_rows.values())
                    forward = rows[-1]._enabled_check
                    reverse = rows[0]._paths_frame.winfo_children()[-1]
                    for target, event, adjacent in (
                            (forward, '<Tab>', forward.tk_focusPrev()),
                            (reverse, '<Shift-Tab>', reverse.tk_focusNext())):
                        adjacent.focus_force()
                        root.update()
                        # 模拟已有焦点时滚轮造成的边缘裁切，再用一次 Tab 跨入该控件。
                        top = target.winfo_rooty() - panel._canvas.winfo_rooty()
                        desired = (panel._canvas.winfo_height() - target.winfo_height() / 2
                                   if event == '<Tab>' else -target.winfo_height() / 2)
                        panel._canvas.yview_moveto((panel._canvas.canvasy(0) + top - desired)
                                                   / panel._scroll_frame.winfo_height())
                        root.update()
                        top = target.winfo_rooty() - panel._canvas.winfo_rooty()
                        bottom = top + target.winfo_height()
                        assert top < 0 or bottom > panel._canvas.winfo_height(), (event, top, bottom)
                        adjacent.event_generate(event, when='tail')
                        root.update()
                        assert root.focus_get() is target
                        top = target.winfo_rooty() - panel._canvas.winfo_rooty()
                        bottom = top + target.winfo_height()
                        assert top >= 0 and bottom <= panel._canvas.winfo_height(), (event, top, bottom)
                    panel._canvas.yview_moveto(0.5)
                    root.update()
                    position = panel._canvas.yview()
                    panel._add_button.focus_force()
                    root.update()
                    assert panel._canvas.yview() == position
                    root.event_generate('<MouseWheel>', delta=-120)
                    root.update()
                    assert panel._canvas.yview() == position
                    window.show_group(groups[1].group_id)
                    root.update()
                    other = window._panels[groups[1].group_id]
                    next(iter(other._task_rows.values()))._run_button.focus_force()
                    root.update()
                    assert panel._canvas.yview() == position
                    first_binding, second_binding = panel._focus_binding, other._focus_binding
                    app.controller.delete_group(groups[0].group_id)
                    window.refresh_all()
                    root.update()
                    binding_script = root.bind('<FocusIn>')
                    assert first_binding not in binding_script
                    assert second_binding in binding_script
                    assert not errors, errors
                    print('PASS: forward/reverse focus visibility, isolation, and binding cleanup')
                finally:
                    app.shutdown()

            preview_ui.create_previews = probe
            sys.argv = ['focus-test']
            preview_ui.main()
        ''')
        result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: forward/reverse focus visibility", result.stdout)


if __name__ == "__main__":
    unittest.main()
