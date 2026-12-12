"""任务状态的唯一写入者：用例、调度、结果合并和保存。"""

import queue
import threading
import uuid
import math
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Callable

from config import logger, DEFAULT_CONFIG, STATUS_IDLE, STATUS_RUNNING, STATUS_SUCCESS
from models.task import Task
from models.task_group import TaskGroup
from scheduler.engine import Scheduler
from scheduler.executor import RunRequest, RunResult


class Application:
    """在创建它的线程使用；工作线程只接收快照和返回结果。"""

    def __init__(self, store, executor, results: queue.Queue,
                 clock: Callable[[], datetime] = datetime.now):
        self.store = store
        self.executor = executor
        self.results = results
        self.clock = clock
        self.scheduler = Scheduler()
        self._owner = threading.get_ident()
        self._closed = False
        self._revisions: dict[tuple[str, str], int] = {}
        self._pending: dict[tuple[str, str], RunRequest] = {}
        self._active: RunRequest | None = None
        self.config = store.load_config()
        self.groups = store.load_groups()
        self._recovery_messages = store.recovery_messages
        self._saved_groups = deepcopy(self._serialize_groups())
        self._saved_config = deepcopy(self.config)
        self.status = "就绪"
        self.next_poll = self.clock()
        now = self.clock()
        for group in self.groups:
            for task in group.tasks:
                if task.last_status == STATUS_RUNNING:
                    task.last_status = STATUS_IDLE
                decision = self.scheduler.inspect(task, now)
                task.next_run = decision.next_run.isoformat() if decision.next_run else None
        self.save_state()

    def _check_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("任务状态只能在应用主线程中修改")

    def _serialize_groups(self):
        return [group.to_dict() for group in self.groups]

    def save_state(self) -> bool:
        self._check_owner()
        snapshot = self._serialize_groups()
        if snapshot == self._saved_groups:
            return True
        try:
            self.store.save_groups(self.groups)
        except OSError:
            logger.exception("保存任务失败，下次保存时重试")
            return False
        self._saved_groups = deepcopy(snapshot)
        return True

    def save_config(self) -> bool:
        self._check_owner()
        if self.config == self._saved_config:
            return True
        try:
            self.store.save_config(self.config)
        except OSError:
            logger.exception("保存配置失败，下次保存时重试")
            return False
        self._saved_config = deepcopy(self.config)
        return True

    def get_recovery_messages(self) -> list[str]:
        self._check_owner()
        messages, self._recovery_messages = self._recovery_messages, []
        return messages

    def _group(self, group_id: str) -> TaskGroup:
        return next(group for group in self.groups if group.group_id == group_id)

    def _task(self, key: tuple[str, str]) -> Task | None:
        for group in self.groups:
            if group.group_id == key[0]:
                return group.get_task_by_id(key[1])
        return None

    def _changed(self):
        self.next_poll = self.clock()
        self.save_state()

    def add_group(self, name: str) -> TaskGroup:
        self._check_owner()
        group = TaskGroup(name=name)
        self.groups.append(group)
        self._changed()
        return group

    def rename_group(self, group_id: str, name: str):
        self._check_owner()
        self._group(group_id).name = name
        self._changed()

    def delete_group(self, group_id: str):
        self._check_owner()
        group = self._group(group_id)
        for task in group.tasks:
            self._invalidate((group_id, task.task_id))
        self.groups.remove(group)
        self._changed()

    def add_task(self, group_id: str, task: Task):
        self._check_owner()
        self._validate(task)
        group = self._group(group_id)
        if group.get_task_by_id(task.task_id):
            raise ValueError("任务 ID 已存在")
        task = deepcopy(task)
        self._reschedule(task)
        group.add_task(task)
        self._changed()
        return task

    @staticmethod
    def _validate(task: Task):
        errors = task.validate()
        if errors:
            raise ValueError("\n".join(errors))

    def _reschedule(self, task: Task):
        task.next_run = None
        decision = self.scheduler.inspect(task, self.clock())
        task.next_run = decision.next_run.isoformat() if decision.next_run else None

    def _invalidate(self, key: tuple[str, str]):
        self._revisions[key] = self._revisions.get(key, 0) + 1
        self._pending.pop(key, None)
        task = self._task(key)
        if task and task.last_status == STATUS_RUNNING:
            task.last_status = STATUS_IDLE

    def update_task(self, group_id: str, updated: Task):
        self._check_owner()
        self._validate(updated)
        group = self._group(group_id)
        current = group.get_task_by_id(updated.task_id)
        if current is None:
            raise ValueError("任务已不存在")
        self._invalidate((group_id, current.task_id))
        # 对话框可能在运行完成之前打开；运行历史以当前应用状态为准。
        task = deepcopy(updated)
        task.last_run, task.last_status = current.last_run, current.last_status
        self._reschedule(task)
        group.tasks[group.tasks.index(current)] = task
        self._changed()
        return task

    def delete_task(self, group_id: str, task_id: str):
        self._check_owner()
        self._invalidate((group_id, task_id))
        self._group(group_id).remove_task(task_id)
        self._changed()

    def toggle_task(self, group_id: str, task_id: str):
        self._check_owner()
        task = self._task((group_id, task_id))
        if task is None:
            raise ValueError("任务已不存在")
        self._invalidate((group_id, task_id))
        task.enabled = not task.enabled
        self._reschedule(task)
        self._changed()

    def update_config(self, config: dict):
        self._check_owner()
        self.config.update(config)
        self.next_poll = self.clock()
        return self.save_config()

    def _is_busy(self, key: tuple[str, str]) -> bool:
        return ((self._active is not None and self._active.key == key)
                or key in self._pending)

    def is_queued(self, group_id: str, task_id: str) -> bool:
        """Whether a task is waiting for the worker, rather than copying now."""
        return (group_id, task_id) in self._pending

    def run_task(self, group_id: str, task_id: str, *, manual: bool = True) -> bool:
        self._check_owner()
        accepted = self._queue_task(group_id, task_id, manual=manual)
        self.save_state()
        return accepted

    def _queue_task(self, group_id: str, task_id: str, *, manual: bool) -> bool:
        if self._closed:
            return False
        task = self._task((group_id, task_id))
        if task is None or (not manual and not task.enabled) or self._is_busy((group_id, task_id)):
            return False
        errors = task.validate()
        if errors:
            self.status = "任务无效: " + "; ".join(errors)
            return False
        key = group_id, task_id
        request = RunRequest(uuid.uuid4().hex, group_id, task_id,
                             self._revisions.get(key, 0), task.name,
                             tuple(task.sources), tuple(task.dests), tuple(task.source_modes))
        self._pending[key] = request
        task.last_status = STATUS_RUNNING
        self._dispatch()
        return True

    def run_group(self, group_id: str) -> int:
        self._check_owner()
        count = sum(self._queue_task(group_id, task.task_id, manual=False)
                    for task in self._group(group_id).tasks if task.enabled)
        self.save_state()
        return count

    def run_all(self) -> int:
        self._check_owner()
        count = sum(self._queue_task(group.group_id, task.task_id, manual=False)
                    for group in self.groups for task in group.tasks if task.enabled)
        self.save_state()
        return count

    def _dispatch(self):
        if self._closed or self._active is not None or not self._pending:
            return
        request = self._pending.pop(next(iter(self._pending)))
        if self.executor.submit(request):
            self._active = request
        else:
            task = self._task(request.key)
            if task:
                task.last_status = STATUS_IDLE

    def poll_results(self) -> list[tuple[Task, TaskGroup, bool, str]]:
        self._check_owner()
        notifications = []
        if self._closed:
            return notifications
        while True:
            try:
                result = self.results.get_nowait()
            except queue.Empty:
                break
            if not isinstance(result, RunResult) or result.request != self._active:
                continue
            request = result.request
            self._active = None
            task = self._task(request.key)
            if task and self._revisions.get(request.key, 0) == request.revision:
                task.last_run = result.finished_at.isoformat()
                task.last_status = STATUS_SUCCESS if result.success else f"error: {result.message}"
                self._reschedule(task)
                notifications.append((task, self._group(request.group_id),
                                      result.success, result.message))
            self._dispatch()
            self.next_poll = self.clock()
            self.save_state()
        return notifications

    def tick(self) -> float:
        """执行一次无等待轮询，返回下次轮询最多等待的秒数。"""
        self._check_owner()
        if self._closed:
            return 1.0
        now = self.clock()
        try:
            interval = float(self.config.get("poll_interval_seconds"))
        except (TypeError, ValueError):
            interval = DEFAULT_CONFIG["poll_interval_seconds"]
        if not math.isfinite(interval) or interval <= 0:
            interval = DEFAULT_CONFIG["poll_interval_seconds"]
        interval = max(1.0, interval)
        delay = interval
        closest = None
        status = "无待执行任务"
        for group in self.groups:
            for task in group.tasks:
                if self._is_busy((group.group_id, task.task_id)):
                    continue
                decision = self.scheduler.inspect(task, now)
                task.next_run = decision.next_run.isoformat() if decision.next_run else None
                if decision.error:
                    task.last_status = "error: " + decision.error
                    continue
                if decision.due:
                    self._queue_task(group.group_id, task.task_id, manual=False)
                elif decision.next_run is not None:
                    delay = min(delay, max(0.1, (decision.next_run - now).total_seconds()))
                    if closest is None or decision.next_run < closest:
                        closest = decision.next_run
                        status = self.scheduler.describe(task, group.name, closest)
        if self._active:
            status = f"正在运行: {self._active.task_name}..."
        self.status = status
        self.next_poll = now + timedelta(seconds=delay)
        self.save_state()
        self.save_config()
        return delay

    def close(self):
        self._check_owner()
        if self._closed:
            return
        self._closed = True
        for group in self.groups:
            for task in group.tasks:
                if task.last_status == STATUS_RUNNING:
                    task.last_status = STATUS_IDLE
        self._pending.clear()
        self._active = None
        self.save_state()
        self.save_config()
