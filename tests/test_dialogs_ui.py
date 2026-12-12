from pathlib import Path
import gc
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import ttkbootstrap as ttk
from ttkbootstrap.utility import scale_size

from config import BACKUP_FILE, BACKUP_FOLDER, DEFAULT_CONFIG, SCHEDULE_DAILY, SCHEDULE_MANUAL
from models import Task, TaskGroup
from ui.dialogs import BACKUP_MODE_LABELS, SCHEDULE_LABELS, GroupEditDialog, SettingsDialog, TaskEditDialog
from ui.styles import DANGER, FIELD, TEXT


class DialogUITests(unittest.TestCase):
    def setUp(self):
        style_patch = patch.object(ttk.Style, "instance", None)
        style_patch.start()
        self.addCleanup(style_patch.stop)
        self.root = ttk.Window(themename="darkly")
        self.root.withdraw()
        self.addCleanup(self._destroy_root)

    def _destroy_root(self):
        self.root.update_idletasks()
        self.root.destroy()
        self.root = None

    def open(self, kind=TaskEditDialog, *args):
        with patch.object(kind, "wait_window"), patch("services.autostart.is_enabled", return_value=False):
            dialog = kind(self.root, *args)
        dialog.withdraw()
        self.addCleanup(lambda: dialog.destroy() if dialog.winfo_exists() else None)
        return dialog

    def task(self, **kwargs):
        return Task(name="示例任务", sources=["source"], dests=["dest"], **kwargs)

    def test_pair_layout_uses_one_type_and_two_adjacent_path_rows(self):
        dialog = self.open(TaskEditDialog, self.task())
        editor = dialog._pairs_editor
        row = editor.rows[0]
        self.assertEqual(row.source_entry.grid_info()["row"] + 1, row.dest_entry.grid_info()["row"])
        self.assertEqual(row.source_entry.master, row.dest_entry.master)
        self.assertEqual(row.remove_btn.cget("text"), "移除")
        self.assertIn("disabled", row.remove_btn.state())
        self.assertEqual(editor.get_sources(), ["source"])
        self.assertEqual(editor.get_dests(), ["dest"])

    def test_add_remove_updates_both_sides_and_numbering(self):
        dialog = self.open(TaskEditDialog, self.task())
        editor = dialog._pairs_editor
        editor._add_btn.invoke()
        second = editor.rows[1]
        second.source_var.set("中文 file.txt")
        second.dest_var.set("中文 backup")
        self.assertNotIn("disabled", editor.rows[0].remove_btn.state())
        editor.rows[0].remove_btn.invoke()
        self.assertEqual(editor.get_sources(), ["中文 file.txt"])
        self.assertEqual(editor.get_dests(), ["中文 backup"])
        self.assertEqual(editor.rows[0].number_label.cget("text"), "配对 01")
        self.assertIn("disabled", editor.rows[0].remove_btn.state())

    def test_browse_uses_each_pairs_mode_and_cancel_preserves_text(self):
        dialog = self.open(TaskEditDialog, self.task())
        row = dialog._pairs_editor.rows[0]
        with patch("ui.dialogs.filedialog.askopenfilename", return_value="picked.txt") as file, \
                patch("ui.dialogs.filedialog.askdirectory", return_value="") as directory:
            row.browse()
            row.browse(source=False)
        file.assert_called_once()
        directory.assert_called_once()
        self.assertEqual(row.source_var.get(), "picked.txt")
        self.assertEqual(row.dest_var.get(), "dest")
        row.mode_var.set(BACKUP_MODE_LABELS[BACKUP_FOLDER])
        with patch("ui.dialogs.filedialog.askdirectory", return_value="folder") as directory:
            row.browse()
        directory.assert_called_once()
        self.assertEqual(row.source_var.get(), "folder")

    def test_old_unbalanced_lists_keep_all_paths_and_target_missing_field(self):
        task = Task(sources=["a", "b"], dests=["dest"], schedule_type=SCHEDULE_MANUAL)
        dialog = self.open(TaskEditDialog, task)
        self.assertEqual(dialog._pairs_editor.get_sources(), ["a", "b"])
        self.assertEqual(dialog._pairs_editor.get_dests(), ["dest", ""])
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.assertIn("第 2 组", dialog._error_var.get())
        self.assertIn("invalid", dialog._pairs_editor.rows[1].dest_entry.state())

    def test_schedule_selection_is_chinese_but_saved_value_is_canonical(self):
        dialog = self.open(TaskEditDialog, self.task())
        self.assertEqual(tuple(dialog._schedule_combo.cget("values")), tuple(SCHEDULE_LABELS.values()))
        dialog._type_var.set(SCHEDULE_LABELS[SCHEDULE_DAILY])
        dialog._hour_var.set("8")
        dialog._min_var.set("5")
        dialog._on_save()
        self.assertEqual(dialog.result.schedule_type, SCHEDULE_DAILY)
        self.assertEqual(dialog.result.schedule_value, "08:05")

    def test_daily_bad_input_shows_inline_error_then_can_be_corrected(self):
        dialog = self.open(TaskEditDialog, self.task(schedule_type=SCHEDULE_DAILY, schedule_value=None))
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.assertIn("每日时间", dialog._error_var.get())
        self.assertIn("invalid", dialog._hour_spin.state())
        dialog._hour_var.set("23")
        dialog._min_var.set("oops")
        dialog._on_save()
        self.assertIn("invalid", dialog._min_spin.state())
        dialog._min_var.set("71")
        dialog._on_save()
        self.assertIn("invalid", dialog._min_spin.state())
        dialog._min_var.set("59")
        dialog._on_save()
        self.assertEqual(dialog.result.schedule_value, "23:59")

    def test_shared_controls_keep_dark_fields_and_visible_error_state(self):
        dialog = self.open(TaskEditDialog, self.task())
        style = ttk.Style()
        for widget, expected in ((dialog._name_entry, "FG.TEntry"),
                                 (dialog._schedule_combo, "FG.TCombobox"),
                                 (dialog._int_spin, "FG.TSpinbox")):
            with self.subTest(control=expected):
                self.assertEqual(widget.cget("style"), expected)
                self.assertEqual(style.lookup(expected, "fieldbackground", ("readonly",)), FIELD)
                self.assertEqual(style.lookup(expected, "foreground", ("readonly",)), TEXT)
                self.assertEqual(style.lookup(expected, "bordercolor", ("focus", "invalid")), DANGER)

    def test_unknown_schedule_is_recoverable_instead_of_silently_changing_it(self):
        dialog = self.open(TaskEditDialog, self.task(schedule_type="unknown"))
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.assertIn("invalid", dialog._schedule_combo.state())
        dialog._type_var.set(SCHEDULE_LABELS[SCHEDULE_MANUAL])
        dialog._on_save()
        self.assertEqual(dialog.result.schedule_type, SCHEDULE_MANUAL)

    def test_unknown_copy_type_shows_error_without_opening_wrong_browser(self):
        dialog = self.open(TaskEditDialog, self.task(source_modes=["unknown"]))
        row = dialog._pairs_editor.rows[0]
        with patch("ui.dialogs.filedialog.askopenfilename") as file, \
                patch("ui.dialogs.filedialog.askdirectory") as directory:
            row.browse()
        file.assert_not_called()
        directory.assert_not_called()
        self.assertIn("复制类型", dialog._error_var.get())
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.assertIn("invalid", row.mode_combo.state())
        row.mode_var.set(BACKUP_MODE_LABELS[BACKUP_FILE])
        dialog._on_save()
        self.assertEqual(dialog.result.source_modes, [BACKUP_FILE])

    def test_blank_name_and_invalid_interval_do_not_close_dialog(self):
        dialog = self.open(TaskEditDialog, self.task())
        dialog._name_var.set(" ")
        dialog._on_save()
        self.assertIn("任务名称", dialog._error_var.get())
        self.assertIn("invalid", dialog._name_entry.state())
        dialog._name_var.set("valid")
        dialog._interval_var.set("0")
        dialog._on_save()
        self.assertIsNone(dialog.result)
        self.assertIn("invalid", dialog._int_spin.state())
        dialog._interval_var.set("10")
        dialog._on_save()
        self.assertEqual(dialog.result.schedule_value, "10")

    def test_blank_extra_pair_is_skipped_and_does_not_steal_schedule_error(self):
        dialog = self.open(TaskEditDialog, self.task())
        dialog._pairs_editor._add_btn.invoke()
        dialog._interval_var.set("0")
        dialog._on_save()
        self.assertIn("invalid", dialog._int_spin.state())
        self.assertNotIn("invalid", dialog._pairs_editor.rows[1].source_entry.state())

    def test_long_pair_list_keeps_footer_outside_scroll_area(self):
        task = Task(name="长任务", sources=[f"source {i}" for i in range(25)],
                    dests=[f"dest {i}" for i in range(25)])
        dialog = self.open(TaskEditDialog, task)
        dialog.geometry(f"{scale_size(dialog, 620)}x{scale_size(dialog, 520)}")
        dialog.update_idletasks()
        self.assertLessEqual(dialog.winfo_reqwidth(), scale_size(dialog, 680))
        self.assertLessEqual(dialog.winfo_reqheight(), scale_size(dialog, 650))
        self.assertFalse(str(dialog._save_btn).startswith(str(dialog._body) + "."))
        dialog._body.yview()
        self.assertLess(dialog._body.vscroll.get()[1], 1)
        dialog._pairs_editor._add_btn.invoke()
        dialog.update_idletasks()
        dialog._body.yview_moveto(1)
        self.assertGreater(dialog._body.vscroll.get()[0], 0)
        self.assertEqual(len(dialog._pairs_editor.rows), 26)

    def test_focus_follow_only_scrolls_clipped_body_control_by_required_distance(self):
        dialog = self.open(TaskEditDialog, self.task())
        widget = dialog._name_entry
        body = dialog._body
        viewport = body.container
        with patch.object(dialog, "focus_get", return_value=widget), \
                patch.object(viewport, "winfo_rooty", return_value=100), \
                patch.object(viewport, "winfo_height", return_value=200), \
                patch.object(body, "winfo_height", return_value=1000), \
                patch.object(body.vscroll, "get", return_value=(0.3, 0.5)), \
                patch.object(widget, "winfo_height", return_value=30), \
                patch.object(body, "yview_moveto") as scroll:
            with patch.object(widget, "winfo_rooty", return_value=350):
                dialog._follow_body_focus(SimpleNamespace(widget=widget))
            scroll.assert_called_once()
            self.assertAlmostEqual(scroll.call_args.args[0], 0.38)
            scroll.reset_mock()
            with patch.object(widget, "winfo_rooty", return_value=50):
                dialog._follow_body_focus(SimpleNamespace(widget=widget))
            scroll.assert_called_once()
            self.assertAlmostEqual(scroll.call_args.args[0], 0.25)
            scroll.reset_mock()
            with patch.object(widget, "winfo_rooty", return_value=150):
                dialog._follow_body_focus(SimpleNamespace(widget=widget))
            scroll.assert_not_called()
            dialog._follow_body_focus(SimpleNamespace(widget=widget.master))
            scroll.assert_not_called()
        with patch.object(dialog, "focus_get", return_value=dialog._save_btn), \
                patch.object(body, "yview_moveto") as scroll:
            dialog._follow_body_focus(SimpleNamespace(widget=dialog._save_btn))
        scroll.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows 桌面应用的实际焦点验收")
    def test_actual_tab_and_reverse_tab_keep_compact_dialog_controls_visible(self):
        code = ("import sys; sys.path.insert(0, 'tests'); "
                "from test_dialogs_ui import _run_dialog_focus_probe; _run_dialog_focus_probe()")
        result = subprocess.run([sys.executable, "-c", code],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, encoding="utf-8", timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("settings <Tab>: 6 visible fields", result.stdout)
        self.assertIn("settings <Shift-Tab>: 6 visible fields", result.stdout)
        self.assertIn("pairs <Tab>: 83 visible fields", result.stdout)
        self.assertIn("pairs <Shift-Tab>: 83 visible fields", result.stdout)

    @unittest.skipUnless(sys.platform == "win32", "Windows 原生滚动条 DPI 验收")
    def test_native_scrollbar_width_is_reserved_at_150_percent_scaling(self):
        code = ("import sys; sys.path.insert(0, 'tests'); "
                "from test_dialogs_ui import _run_dialog_scale_probe; _run_dialog_scale_probe()")
        result = subprocess.run([sys.executable, "-c", code],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("TaskEditDialog: native scrollbar clearance verified", result.stdout)
        self.assertIn("SettingsDialog: native scrollbar clearance verified", result.stdout)

    def test_keyboard_bindings_are_on_each_dialog_and_save_action_routes_once(self):
        for kind, args in ((TaskEditDialog, (self.task(),)), (GroupEditDialog, (TaskGroup("组"),)),
                           (SettingsDialog, (DEFAULT_CONFIG.copy(), Mock(return_value=False)))):
            with self.subTest(dialog=kind.__name__):
                dialog = self.open(kind, *args)
                self.assertTrue(dialog.bind("<Escape>"))
                self.assertTrue(dialog.bind("<Control-s>"))
                self.assertTrue(dialog.bind("<Control-S>"))
                with patch.object(dialog, "_submit") as submit:
                    self.assertEqual(dialog._submit_event(), "break")
                submit.assert_called_once_with()
                dialog.destroy()

    def test_group_name_validation_then_preserves_trimmed_name(self):
        dialog = self.open(GroupEditDialog)
        dialog._on_ok()
        self.assertIsNone(dialog.result)
        self.assertIn("名称", dialog._error_var.get())
        self.assertIn("invalid", dialog._name_entry.state())
        dialog._name_var.set("  工作资料  ")
        dialog._on_ok()
        self.assertEqual(dialog.result, "工作资料")

    def test_settings_validates_interval_without_calling_save(self):
        save = Mock()
        dialog = self.open(SettingsDialog, DEFAULT_CONFIG.copy(), save)
        for value in ("", "abc", "4", "3601", "5.5"):
            with self.subTest(value=value):
                dialog._poll_var.set(value)
                dialog._on_save_clicked()
                save.assert_not_called()
                self.assertIn("invalid", dialog._poll_spin.state())
                self.assertTrue(dialog.winfo_exists())
        dialog._poll_var.set("30")
        dialog._on_save_clicked()
        self.assertEqual(save.call_args.args[0]["poll_interval_seconds"], 30)

    def test_settings_keeps_failed_save_open_and_never_writes_registry(self):
        save = Mock(side_effect=[False, True])
        dialog = self.open(SettingsDialog, DEFAULT_CONFIG.copy(), save)
        with patch("services.autostart.enable") as enable, patch("services.autostart.disable") as disable:
            dialog._on_save_clicked()
            self.assertTrue(dialog.winfo_exists())
            self.assertIn("未保存", dialog._error_var.get())
            dialog._on_save_clicked()
            self.assertFalse(dialog.winfo_exists())
        enable.assert_not_called()
        disable.assert_not_called()
        self.assertEqual(save.call_count, 2)

    def test_autostart_dependency_disabled_state_and_unknown_settings_are_preserved(self):
        save = Mock()
        dialog = self.open(SettingsDialog, {**DEFAULT_CONFIG, "custom": "kept"}, save)
        self.assertIn("disabled", dialog._autostart_minimized_cb.state())
        dialog._autostart_var.set(True)
        self.assertNotIn("disabled", dialog._autostart_minimized_cb.state())
        dialog._autostart_minimized_var.set(False)
        dialog._notify_success_var.set(True)
        dialog._on_save_clicked()
        data = save.call_args.args[0]
        self.assertEqual(data["custom"], "kept")
        self.assertTrue(data["autostart_enabled"])
        self.assertFalse(data["autostart_minimized"])
        self.assertTrue(data["notify_on_success"])

    def test_closed_dialogs_release_owned_traces_on_same_live_root(self):
        for kind in (TaskEditDialog, SettingsDialog):
            for close in ("save", "cancel", "protocol", "parent"):
                with self.subTest(dialog=kind.__name__, close=close):
                    parent = ttk.Toplevel(self.root) if close == "parent" else self.root
                    args = (self.task(),) if kind is TaskEditDialog else (DEFAULT_CONFIG.copy(), lambda config: None)
                    with patch.object(kind, "wait_window"), \
                            patch("services.autostart.is_enabled", return_value=False):
                        dialog = kind(parent, *args)
                    variable = dialog._type_var if kind is TaskEditDialog else dialog._autostart_var
                    tokens = [token for modes, token in variable.trace_info()]
                    self.assertTrue(tokens)
                    ref = weakref.ref(dialog)
                    if close == "save":
                        dialog._save_btn.invoke()
                    elif close == "cancel":
                        next(widget for widget in dialog._save_btn.master.winfo_children()
                             if isinstance(widget, ttk.Button) and widget.cget("text") == "取消").invoke()
                    elif close == "protocol":
                        dialog.tk.call(dialog.protocol("WM_DELETE_WINDOW"))
                    else:
                        parent.destroy()
                    self.assertEqual(variable.trace_info(), [])
                    for token in tokens:
                        self.assertFalse(self.root.tk.call("info", "commands", token))
                    del variable, dialog
                    if parent is not self.root:
                        del parent
                    self.root.update_idletasks()
                    gc.collect()
                    self.assertIsNone(ref())

    def test_destroy_removes_only_the_dialogs_own_variable_trace(self):
        dialog = self.open(TaskEditDialog, self.task())
        variable = dialog._type_var
        observer = Mock()
        token = variable.trace_add("write", observer)
        try:
            variable.set(SCHEDULE_LABELS[SCHEDULE_MANUAL])
            self.assertTrue(dialog._manual_box.winfo_manager())
            dialog.destroy()
            self.assertEqual([name for modes, name in variable.trace_info()], [token])
            observer.reset_mock()
            variable.set(SCHEDULE_LABELS[SCHEDULE_DAILY])
            observer.assert_called_once()
        finally:
            variable.trace_remove("write", token)


def tearDownModule():
    """所有 Tk fixture 和样式归还后，在创建解释器的线程回收周期。"""
    gc.collect()


def _run_dialog_scale_probe():
    """在独立私有桌面提高 Tk 缩放，检查真实控件不进入原生滚动条。"""
    from scripts import preview_ui

    def probe(output):
        root = ttk.Window(themename="darkly")
        scaling = float(root.tk.call("tk", "scaling"))
        root.tk.call("tk", "scaling", scaling * 1.5)
        root.geometry("1100x800+0+0")
        root.update()
        try:
            for kind, args in ((TaskEditDialog, (Task(sources=["a", "b"], dests=["c", "d"]),)),
                               (SettingsDialog, (DEFAULT_CONFIG.copy(), lambda config: False))):
                with patch.object(kind, "wait_window"), \
                        patch("services.autostart.is_enabled", return_value=False):
                    dialog = kind(root, *args)
                try:
                    dialog.geometry(f"{round(dialog._dialog_width * 1.5)}x750+0+0")
                    dialog.update()
                    body = dialog._body
                    scrollbar = body.vscroll
                    padding = tuple(int(value) for value in body.cget("padding"))
                    assert padding[2] == scrollbar.winfo_reqwidth() + 1
                    assert scrollbar.winfo_ismapped(), "The compact form must require scrolling"
                    controls = []
                    def check(parent):
                        for widget in parent.winfo_children():
                            if not widget.winfo_ismapped():
                                continue
                            if widget.winfo_class() in ("TButton", "TCheckbutton", "TCombobox", "TSpinbox", "TEntry"):
                                controls.append(widget)
                                right = widget.winfo_rootx() + widget.winfo_width()
                                assert right < scrollbar.winfo_rootx(), (
                                    kind.__name__, widget.winfo_class(), right, scrollbar.winfo_rootx())
                            check(widget)
                    check(body)
                    assert len(controls) >= 6
                    print(f"{kind.__name__}: native scrollbar clearance verified", flush=True)
                finally:
                    dialog.update_idletasks()
                    dialog.destroy()
        finally:
            root.update_idletasks()
            root.destroy()

    preview_ui.create_previews = probe
    sys.argv = ["dialog-scale-probe"]
    preview_ui.main()


def _run_dialog_focus_probe():
    """复用预览脚手架，在独立进程的私有桌面验证真实 Tk 焦点。"""
    from scripts import preview_ui

    def probe(output):
        root = ttk.Window(themename="darkly")
        root.geometry("900x720+0+0")
        root.update()
        errors = []
        root.report_callback_exception = lambda *error: errors.append(error)

        def traverse(label, dialog, initial, steps, expected_fields):
            initial.focus_force()
            dialog.update()
            body, viewport = dialog._body, dialog._body.container
            orders = {}
            for key in ("<Tab>", "<Shift-Tab>"):
                fields = set()
                orders[key] = []
                for index in range(steps):
                    widget = dialog.focus_get()
                    assert widget is not None, (label, key, index)
                    orders[key].append(widget)
                    if str(widget).startswith(str(body) + "."):
                        fields.add(str(widget))
                        y = widget.winfo_rooty() - viewport.winfo_rooty()
                        assert widget.winfo_ismapped(), (label, key, index, "not mapped")
                        assert 0 <= y and y + widget.winfo_height() <= viewport.winfo_height(), (
                            label, key, index, widget.winfo_class(), y,
                            widget.winfo_height(), viewport.winfo_height())
                    widget.event_generate(key, when="tail")
                    dialog.update()
                assert len(fields) == expected_fields, (label, key, len(fields))
                print(f"{label} {key}: {len(fields)} visible fields", flush=True)
            return orders

        try:
            with patch.object(TaskEditDialog, "wait_window"), \
                    patch.object(SettingsDialog, "wait_window"), \
                    patch("services.autostart.is_enabled", return_value=False):
                settings = SettingsDialog(root, DEFAULT_CONFIG.copy(), lambda config: False)
                try:
                    settings.geometry("560x488+0+0")
                    settings.update()
                    traverse("settings", settings, settings._poll_spin, 12, 6)
                finally:
                    settings.update_idletasks()
                    settings.destroy()
                task = Task(name="配对焦点", sources=[f"source {i}" for i in range(13)],
                            dests=[f"dest {i}" for i in range(13)])
                dialog = TaskEditDialog(root, task)
                try:
                    dialog.geometry("620x620+0+0")
                    dialog.update()
                    order = traverse("pairs", dialog, dialog._name_entry, 90, 83)["<Tab>"]
                    expected = [dialog._name_entry, dialog._schedule_combo,
                                dialog._int_spin, dialog._pairs_editor._add_btn]
                    for row in dialog._pairs_editor.rows:
                        expected.extend((row.mode_combo, row.source_entry, row.dest_entry))
                    expected.append(dialog._save_btn)
                    indices = [order.index(widget) for widget in expected]
                    assert indices == sorted(indices), "Tab order differs from the visible form order"
                    dialog._type_var.set(SCHEDULE_LABELS[SCHEDULE_DAILY])
                    dialog._name_entry.focus_force()
                    dialog.update()
                    daily_order = []
                    for _ in range(10):
                        widget = dialog.focus_get()
                        daily_order.append(widget)
                        if widget is dialog._pairs_editor._add_btn:
                            break
                        widget.event_generate("<Tab>", when="tail")
                        dialog.update()
                    expected = [dialog._name_entry, dialog._schedule_combo,
                                dialog._hour_spin, dialog._min_spin, dialog._pairs_editor._add_btn]
                    indices = [daily_order.index(widget) for widget in expected]
                    assert indices == sorted(indices), "Daily time fields must precede the path editor"
                    pending = dialog.tk.call("after", "info")
                    assert not pending, pending
                finally:
                    dialog.update_idletasks()
                    dialog.destroy()
            assert not errors, errors
        finally:
            root.update_idletasks()
            root.destroy()

    preview_ui.create_previews = probe
    sys.argv = ["dialog-focus-probe"]
    preview_ui.main()


if __name__ == "__main__":
    unittest.main()
