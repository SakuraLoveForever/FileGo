"""桌面组合根：组装应用用例、后台复制和主线程事件桥。"""

import queue
import socket
import threading

from application import Application
from config import logger
from persistence.store import Store
from scheduler.executor import Executor
from services.single_instance import start_listener
from ui.main_window import MainWindow

try:
    from ui.tray import TrayIcon
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False


class App:
    """不持有业务写入逻辑；Tk 只在创建应用的线程调用。"""

    def __init__(self, store: Store | None = None):
        self._owner = threading.get_ident()
        self._commands: queue.SimpleQueue = queue.SimpleQueue()
        self._results: queue.Queue = queue.Queue()
        self._closed = False
        self._pump_id = None
        self.store = store if store is not None else Store()
        self.executor = Executor(self._results)
        self.controller = Application(self.store, self.executor, self._results)
        self.main_window: MainWindow | None = None
        self.tray_icon: TrayIcon | None = None
        self._lock_socket: socket.socket | None = None
        self._lock_thread = None

    @property
    def groups(self):
        return self.controller.groups

    @property
    def config(self):
        return self.controller.config

    def get_recovery_messages(self):
        return self.controller.get_recovery_messages()

    def save_state(self):
        return self.controller.save_state()

    def save_config(self):
        return self.controller.save_config()

    def update_config(self, config: dict):
        """桌面系统设置通过适配器执行，核心用例不依赖 Windows 注册表。"""
        from services import autostart
        enabled = config.get("autostart_enabled", False)
        if enabled:
            autostart.enable(minimized=config.get("autostart_minimized", True))
        else:
            autostart.disable()
        return self.controller.update_config(config)

    def set_lock_socket(self, sock: socket.socket):
        self._lock_socket = sock

    def post_command(self, command: str):
        """后台回调只写队列；不访问 Tk，不等待事件循环。"""
        if not self._closed:
            self._commands.put(command)

    def run(self, start_hidden: bool = False):
        start_hidden = start_hidden or self.config.get("start_minimized", False)
        logger.info("FileGo 启动中...")
        try:
            # 窗口先就绪，所有后台生产者随后启动。
            self.main_window = MainWindow(self)
            self.executor.start()
            if HAS_TRAY:
                self._setup_tray()
            if self._lock_socket:
                self._lock_thread = start_listener(
                    self._lock_socket, on_show=lambda: self.post_command("show"))
            self._pump_id = self.main_window.root.after(0, self._pump)
            self.main_window.show(start_hidden=start_hidden and HAS_TRAY)
        finally:
            self.shutdown()

    def _setup_tray(self):
        self.tray_icon = TrayIcon()
        self.tray_icon.set_callbacks({
            "on_show": lambda: self.post_command("show"),
            "on_run_all": lambda: self.post_command("run_all"),
            "on_exit": lambda: self.post_command("exit"),
        })
        self.tray_icon.setup()

    def _pump(self):
        self._pump_id = None
        if self._closed:
            return
        try:
            for _ in range(100):
                try:
                    command = self._commands.get_nowait()
                except queue.Empty:
                    break
                if command == "exit":
                    self.shutdown()
                    return
                if command == "show":
                    self.main_window.restore_from_tray()
                elif command == "run_all":
                    self.main_window._on_run_all()
            notifications = self.controller.poll_results()
            for notification in notifications:
                self.main_window.on_task_result(*notification)
            changed = bool(notifications)
            if self.controller.clock() >= self.controller.next_poll:
                self.controller.tick()
                self.main_window._set_status(self.controller.status)
                changed = True
            if changed:
                self.main_window.refresh_task_rows()
        except Exception:
            logger.exception("处理应用事件失败，将在下一次事件轮询重试")
        finally:
            if not self._closed:
                self._pump_id = self.main_window.root.after(100, self._pump)

    def show_tray(self):
        if self.tray_icon:
            self.tray_icon.show_icon()

    def hide_tray(self):
        if self.tray_icon:
            self.tray_icon.hide_icon()

    def shutdown(self):
        """后台退出请求转为主线程命令；重复关闭不访问已销毁的 Tk。"""
        if threading.get_ident() != self._owner:
            self.post_command("exit")
            return
        if self._closed:
            return
        self._closed = True
        logger.info("FileGo 正在关闭...")
        if self.main_window and self._pump_id is not None:
            self.main_window.root.after_cancel(self._pump_id)
            self._pump_id = None
        if self.tray_icon:
            self.tray_icon.stop()
        self.executor.stop()
        self.controller.close()
        if self._lock_socket:
            self._lock_socket.close()
            self._lock_socket = None
        if self.main_window:
            self.main_window.destroy()
        logger.info("FileGo 已关闭")
