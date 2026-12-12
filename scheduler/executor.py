"""单复制工作线程：只处理不可变快照，通过队列返回结果。"""

import queue
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from config import logger
from services.file_copy import CopyResult, copy_all


@dataclass(frozen=True)
class RunRequest:
    run_id: str
    group_id: str
    task_id: str
    revision: int
    task_name: str
    sources: tuple[str, ...]
    dests: tuple[str, ...]
    source_modes: tuple[str, ...]

    @property
    def key(self) -> tuple[str, str]:
        return self.group_id, self.task_id


@dataclass(frozen=True)
class RunResult:
    request: RunRequest
    success: bool
    message: str
    finished_at: datetime


class Executor(threading.Thread):
    """复制期间不访问可变任务、存储或 Tk；停止不等待文件 I/O。"""

    def __init__(self, results: queue.Queue,
                 copy: Callable[..., CopyResult] = copy_all,
                 clock: Callable[[], datetime] = datetime.now):
        super().__init__(daemon=True, name="FileGo-Executor")
        self._requests: queue.Queue = queue.Queue()
        self._results = results
        self._copy = copy
        self._clock = clock
        self._stop_event = threading.Event()

    def submit(self, request: RunRequest) -> bool:
        if self._stop_event.is_set():
            return False
        self._requests.put(request)
        return True

    def run(self) -> None:
        logger.info("执行器线程已启动")
        while not self._stop_event.is_set():
            request = self._requests.get()
            try:
                if request is None or self._stop_event.is_set():
                    break
                pairs = sum(bool(source.strip() and dest.strip())
                            for source, dest in zip(request.sources, request.dests))
                logger.info("执行: [%s] %d 组 1对1 复制", request.task_name, pairs)
                try:
                    result = self._copy(request.sources, request.dests, request.source_modes)
                    success, message = result.success, result.message
                except Exception as error:
                    logger.exception("复制任务异常: %s", request.task_name)
                    success, message = False, f"异常: {error}"
                logger.log(20 if success else 40, "%s: %s — %s",
                           "成功" if success else "失败", request.task_id[:8], message)
                if not self._stop_event.is_set():
                    self._results.put(RunResult(request, success, message, self._clock()))
            finally:
                self._requests.task_done()
        logger.info("执行器线程已停止")

    def stop(self) -> None:
        """停止接收任务；正在进行的文件操作不阻塞 GUI 退出。"""
        self._stop_event.set()
        self._requests.put(None)
