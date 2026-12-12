import gc
import socket
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import ttkbootstrap as ttk

from app import App
from config import DEFAULT_CONFIG
from models import Task, TaskGroup
from persistence import Store
from scheduler.executor import RunResult
from ui.main_window import MainWindow


def tearDownModule():
    # Finalize the hidden integration window on its owner before other workers.
    gc.collect()


class OwnedRoot:
    """A minimal timer host that rejects cross-thread or post-destroy Tk calls."""

    def __init__(self):
        self.owner = threading.get_ident()
        self.destroyed = False
        self.timers = {}
        self.cancelled = []

    def check(self):
        if threading.get_ident() != self.owner or self.destroyed:
            raise AssertionError("Tk called outside its live owner thread")

    def after(self, delay, callback):
        self.check()
        name = f"timer-{len(self.timers)}"
        self.timers[name] = (delay, callback)
        return name

    def after_cancel(self, name):
        self.check()
        self.cancelled.append(name)
        self.timers.pop(name, None)


class OwnedWindow:
    def __init__(self, app):
        self.app = app
        self.root = OwnedRoot()
        self.calls = []

    def record(self, name, *args):
        self.root.check()
        self.calls.append((name, args, threading.get_ident()))

    def restore_from_tray(self):
        self.record("show")

    def _on_run_all(self):
        self.record("run_all")
        self.app.controller.run_all()

    def on_task_result(self, *args):
        self.record("result", *args)

    def _set_status(self, text):
        self.record("status", text)

    def refresh_task_rows(self):
        self.record("refresh")

    def destroy(self):
        self.record("destroy")
        self.root.destroyed = True


class DesktopBridgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        self.app = App(self.store)
        self.app.main_window = OwnedWindow(self.app)
        self.addCleanup(self.app.shutdown)

    def background(self, callback):
        errors = []

        def execute():
            try:
                callback()
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=execute)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])

    def add_task(self):
        group = self.app.controller.add_group("备份")
        task = self.app.controller.add_task(group.group_id,
            Task(sources=["source"], dests=["destination"], schedule_type="manual"))
        return group, task

    def test_background_commands_only_touch_tk_when_owner_pumps(self):
        self.background(lambda: (self.app.post_command("show"),
                                 self.app.post_command("run_all")))
        self.assertEqual(self.app.main_window.calls, [])
        self.app._pump()
        names = [call[0] for call in self.app.main_window.calls]
        self.assertEqual(names[:2], ["show", "run_all"])
        self.assertEqual(len(self.app.main_window.root.timers), 1)
        self.assertTrue(all(call[2] == threading.get_ident()
                            for call in self.app.main_window.calls))

    def test_tray_callbacks_enqueue_without_accessing_tk(self):
        with patch("app.TrayIcon") as tray:
            self.app._setup_tray()
        callbacks = tray.return_value.set_callbacks.call_args.args[0]
        self.background(lambda: (callbacks["on_show"](), callbacks["on_run_all"]()))
        self.assertEqual(self.app.main_window.calls, [])
        self.app._pump()
        self.assertEqual([call[0] for call in self.app.main_window.calls][:2],
                         ["show", "run_all"])

    def test_worker_result_is_merged_and_shown_on_owner_only(self):
        group, task = self.add_task()
        self.app.controller.run_task(group.group_id, task.task_id)
        request = self.app.controller._active
        finished = datetime.now()
        self.background(lambda: self.app._results.put(RunResult(request, True, "copied", finished)))
        self.assertEqual(task.last_status, "running")
        self.assertEqual(self.app.main_window.calls, [])
        self.app._pump()
        self.assertEqual(task.last_status, "success")
        notifications = [call for call in self.app.main_window.calls if call[0] == "result"]
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0][1][2:], (True, "copied"))
        self.assertEqual(notifications[0][2], threading.get_ident())

    def test_pump_failure_keeps_next_timer_and_can_handle_exit(self):
        with patch.object(self.app.controller, "tick", side_effect=RuntimeError("tick failed")):
            with self.assertLogs("FileGo", level="ERROR"):
                self.app._pump()
        self.assertEqual(len(self.app.main_window.root.timers), 1)
        self.background(self.app.shutdown)
        self.assertFalse(self.app._closed)
        self.app._pump()
        self.assertTrue(self.app._closed)
        self.assertTrue(self.app.main_window.root.destroyed)

    def test_shutdown_is_idempotent_and_late_events_do_not_touch_destroyed_tk(self):
        self.app._pump()
        root = self.app.main_window.root
        timer = self.app._pump_id
        self.app.shutdown()
        calls = list(self.app.main_window.calls)
        self.app.shutdown()
        self.background(lambda: (self.app.post_command("show"), self.app.shutdown()))
        self.app._pump()
        self.assertEqual(self.app.main_window.calls, calls)
        self.assertEqual(root.cancelled, [timer])

    def test_saving_autostart_applies_selection_even_when_old_config_matches(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.app.config["autostart_enabled"] = enabled
                config = {**self.app.config, "autostart_enabled": enabled,
                          "autostart_minimized": False}
                with patch("services.autostart.enable") as enable, \
                        patch("services.autostart.disable") as disable:
                    self.app.update_config(config)
                if enabled:
                    enable.assert_called_once_with(minimized=False)
                    disable.assert_not_called()
                else:
                    disable.assert_called_once_with()
                    enable.assert_not_called()

    def test_failed_system_setting_does_not_save_unapplied_config(self):
        before = self.app.config.copy()
        with patch("services.autostart.enable", side_effect=OSError("denied")):
            with self.assertRaisesRegex(OSError, "denied"):
                self.app.update_config({**before, "autostart_enabled": True})
        self.assertEqual(self.app.config, before)
        self.assertFalse(self.store.config_file.exists())

    def test_config_save_failure_is_reported_and_retry_persists_change(self):
        config = {**self.app.config, "poll_interval_seconds": 30}
        with patch("services.autostart.disable"), \
                patch.object(self.store, "save_config", side_effect=PermissionError("read only")):
            with self.assertLogs("FileGo", level="ERROR"):
                self.assertFalse(self.app.update_config(config))
        self.assertFalse(self.store.config_file.exists())
        with patch("services.autostart.disable"):
            self.assertTrue(self.app.update_config(config))
        self.assertEqual(self.store.load_config()["poll_interval_seconds"], 30)

    def test_running_event_is_not_a_success_notification(self):
        task = Task(name="备份", sources=["source"], dests=["destination"])
        group = TaskGroup("组", tasks=[task])
        window = SimpleNamespace(_panels={}, app=SimpleNamespace(
            config={**DEFAULT_CONFIG, "notify_on_success": True}),
            _notify=Mock(), _set_status=Mock(), _refresh_navigation=Mock())
        MainWindow.on_task_result(window, task, group, True, "running")
        window._notify.assert_not_called()
        MainWindow.on_task_result(window, task, group, True, "copied")
        window._notify.assert_called_once_with("复制成功", "备份: copied")


class HiddenDesktopIntegrationTests(unittest.TestCase):
    def test_hidden_tk_timer_real_copy_idle_listener_and_background_exit(self):
        """Real Tk/worker/I/O/loopback; no production data, tray, or activation."""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source, destination = base / "source.txt", base / "dest.txt"
            source.write_text("真实复制", encoding="utf-8")
            now = datetime.now()
            task = Task(name="定时", sources=[str(source)], dests=[str(destination)],
                        schedule_value="60", next_run=(now - timedelta(minutes=1)).isoformat())
            store = Store(base / "data")
            store.save_groups([TaskGroup("联调", tasks=[task])])
            store.save_config({**DEFAULT_CONFIG, "notify_on_success": True})
            application = App(store)
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.bind(("127.0.0.1", 0))
            server.settimeout(0.05)
            server.listen(2)
            application.set_lock_socket(server)
            address = server.getsockname()
            owner = threading.get_ident()
            observed, errors, clients = [], [], []
            original_window = ttk.Window

            def hidden_window(*args, **kwargs):
                root = original_window(*args, **kwargs)
                root.withdraw()
                return root

            def restore(window):
                observed.append(("show", threading.get_ident()))

            def show(window, start_hidden=False):
                self.assertTrue(start_hidden)
                window.root.withdraw()

                def report_error(kind, error, traceback):
                    errors.append(repr(error))
                    application.shutdown()

                window.root.report_callback_exception = report_error

                def notify():
                    try:
                        with socket.create_connection(address, timeout=1) as client:
                            client.sendall(b"show")
                    except Exception as error:
                        errors.append(repr(error))

                def send_show():
                    client = threading.Thread(target=notify)
                    clients.append(client)
                    client.start()

                deadline = time.monotonic() + 6

                def check():
                    if destination.exists() and observed:
                        client = threading.Thread(target=application.shutdown)
                        clients.append(client)
                        client.start()
                    elif time.monotonic() > deadline:
                        errors.append("hidden desktop timed out")
                        application.shutdown()
                    else:
                        window.root.after(25, check)

                window.root.after(200, send_show)  # survive four idle accept timeouts
                window.root.after(25, check)
                window.root.mainloop()

            with patch.object(ttk.Style, "instance", None), \
                    patch("ui.main_window.ttk.Window", side_effect=hidden_window), \
                    patch.object(MainWindow, "_hook_shutdown"), \
                    patch.object(MainWindow, "show", show), \
                    patch.object(MainWindow, "restore_from_tray", restore), \
                    patch("app.TrayIcon") as tray:
                application.run(start_hidden=True)
            for client in clients:
                client.join(2)
                self.assertFalse(client.is_alive())
            application.executor.join(2)
            application._lock_thread.join(2)
            self.assertFalse(application.executor.is_alive())
            self.assertFalse(application._lock_thread.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(observed, [("show", owner)])
            self.assertEqual(destination.read_text(encoding="utf-8"), "真实复制")
            persisted = store.load_groups()[0].tasks[0]
            self.assertEqual(persisted.last_status, "success")
            self.assertEqual(datetime.fromisoformat(persisted.next_run),
                             datetime.fromisoformat(persisted.last_run) + timedelta(minutes=60))
            tray.return_value.show_notification.assert_called_once()
            self.assertEqual(tray.return_value.show_notification.call_args.args[0], "复制成功")


if __name__ == "__main__":
    unittest.main()
