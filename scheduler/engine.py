"""无线程、无等待的计划计算；应用层负责提交任务和持久化。"""

from dataclasses import dataclass
from datetime import datetime

from config import SCHEDULE_DAILY, SCHEDULE_MANUAL
from models.task import Task


@dataclass(frozen=True)
class ScheduleDecision:
    next_run: datetime | None
    due: bool = False
    error: str | None = None


class Scheduler:
    """在传入的时刻检查计划，不修改任务，也不执行文件操作。"""

    def inspect(self, task: Task, now: datetime) -> ScheduleDecision:
        if not task.enabled or task.schedule_type == SCHEDULE_MANUAL:
            return ScheduleDecision(None)
        errors = task.validate()
        if errors:
            return ScheduleDecision(None, error="; ".join(errors))
        try:
            next_run = datetime.fromisoformat(task.next_run) if task.next_run else None
        except (TypeError, ValueError):
            next_run = None
        try:
            if next_run is None:
                next_run = task.compute_next_run(now)
            return ScheduleDecision(next_run, next_run is not None and next_run <= now)
        except (TypeError, ValueError, OverflowError):
            return ScheduleDecision(None, error="计划时间无效")

    @staticmethod
    def describe(task: Task, group_name: str, next_run: datetime) -> str:
        label = (task.sources[0] if task.sources else "")[:20]
        fmt = "%m-%d %H:%M" if task.schedule_type == SCHEDULE_DAILY else "%H:%M:%S"
        return f"下次: {next_run.strftime(fmt)} ({group_name}/{label})"
