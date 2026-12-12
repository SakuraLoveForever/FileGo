import queue
import tempfile
import threading
import unittest
from copy import deepcopy
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

from application import Application
from config import DEFAULT_CONFIG, STATUS_IDLE, STATUS_RUNNING, STATUS_SUCCESS
from models import Task, TaskGroup
from persistence import Store
from scheduler.engine import Scheduler
from scheduler.executor import RunResult


class MemoryStore:
    def __init__(self, groups=()):
        self.groups = deepcopy(list(groups))
        self.config = DEFAULT_CONFIG.copy()
        self.recovery_messages = []
        self.group_writes = 0
        self.config_writes = 0
        self.fail = False

    def load_groups(self):
        return deepcopy(self.groups)

    def load_config(self):
        return self.config.copy()

    def save_groups(self, groups):
        self.group_writes += 1
        if self.fail:
            raise OSError("disk unavailable")
        self.groups = deepcopy(groups)

    def save_config(self, config):
        self.config_writes += 1
        self.config = config.copy()


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 12, 10, 0)
        self.results = queue.Queue()
        self.submitted = []
        self.executor = Mock()
        self.executor.submit.side_effect = lambda request: self.submitted.append(request) or True

    def task(self, **kwargs):
        return Task(sources=["source"], dests=["destination"], schedule_type="manual", **kwargs)

    def service(self, tasks=(), groups=None):
        self.store = MemoryStore(groups or [TaskGroup(name="备份", group_id="group", tasks=list(tasks))])
        service = Application(self.store, self.executor, self.results, clock=lambda: self.now)
        self.service_instance = service
        return service

    def finish(self, service, success=True, message="copied", request=None):
        self.results.put(RunResult(request or self.submitted[-1], success, message, self.now))
        return service.poll_results()

    def test_none_ids_receive_unique_stable_ids(self):
        first, second = self.task(task_id=None), self.task(task_id=None)
        self.assertTrue(first.task_id)
        self.assertNotEqual(first.task_id, second.task_id)
        self.assertEqual(Task.from_dict(first.to_dict()).task_id, first.task_id)

    def test_startup_recovers_running_and_saves_only_change(self):
        service = self.service([self.task(last_status=STATUS_RUNNING)])
        self.assertEqual(service.groups[0].tasks[0].last_status, STATUS_IDLE)
        self.assertEqual(self.store.group_writes, 1)
        for _ in range(3):
            service.save_state()
            service.tick()
        self.assertEqual(self.store.group_writes, 1)

    def test_task_and_group_operations_save_through_application(self):
        service = self.service()
        group = service.add_group("新组")
        service.rename_group(group.group_id, "重命名")
        task = service.add_task(group.group_id, self.task())
        task_definition = deepcopy(task)
        task_definition.name = "新名称"
        task_definition.sources[0] = "different-source"
        updated = service.update_task(group.group_id, task_definition)
        self.assertEqual(updated.name, "新名称")
        self.assertEqual(task.sources, ["source"])
        self.assertIsNot(updated, task_definition)
        service.delete_task(group.group_id, task.task_id)
        self.assertEqual(group.tasks, [])
        service.delete_group(group.group_id)
        self.assertEqual([g.group_id for g in service.groups], ["group"])
        self.assertEqual(self.store.groups, service.groups)

    def test_duplicate_active_and_pending_requests_are_rejected(self):
        service = self.service([self.task(name="a"), self.task(name="b")])
        first, second = service.groups[0].tasks
        self.assertTrue(service.run_task("group", first.task_id))
        self.assertFalse(service.is_queued("group", first.task_id))
        self.assertFalse(service.run_task("group", first.task_id))
        self.assertTrue(service.run_task("group", second.task_id))
        self.assertTrue(service.is_queued("group", second.task_id))
        self.assertFalse(service.run_task("group", second.task_id))
        self.assertEqual(len(self.submitted), 1)
        self.finish(service)
        self.assertEqual(len(self.submitted), 2)
        self.assertFalse(service.is_queued("group", first.task_id))
        self.assertFalse(service.is_queued("group", second.task_id))
        self.assertTrue(service.run_task("group", first.task_id))
        self.assertTrue(service.is_queued("group", first.task_id))

    def test_request_is_immutable_and_independent_of_ui_model(self):
        service = self.service([self.task()])
        task = service.groups[0].tasks[0]
        service.run_task("group", task.task_id)
        request = self.submitted[0]
        self.assertEqual(request.sources, ("source",))
        task.sources[0] = "not-the-request"
        self.assertEqual(request.sources, ("source",))
        with self.assertRaises(FrozenInstanceError):
            request.task_name = "changed"

    def test_overdue_interval_runs_once_until_completion_then_reschedules(self):
        task = Task(sources=["source"], dests=["destination"], schedule_value="1",
                    last_run=(self.now - timedelta(minutes=5)).isoformat())
        service = self.service([task])
        live = service.groups[0].tasks[0]
        service.tick()
        self.now += timedelta(minutes=3)
        service.tick()
        self.assertEqual(len(self.submitted), 1)
        notifications = self.finish(service)
        self.assertEqual(live.last_status, STATUS_SUCCESS)
        self.assertEqual(live.last_run, self.now.isoformat())
        self.assertEqual(live.next_run, (self.now + timedelta(minutes=1)).isoformat())
        self.assertEqual(len(notifications), 1)
        service.tick()
        self.assertEqual(len(self.submitted), 1)

    def test_daily_and_manual_plans_and_near_deadline_delay(self):
        service = self.service([Task(sources=["source"], dests=["dest"],
                                    schedule_type="daily", schedule_value="10:01"),
                                self.task(next_run=self.now.isoformat())])
        daily, manual = service.groups[0].tasks
        self.assertIsNone(manual.next_run)
        service.update_config({"poll_interval_seconds": 30})
        self.now += timedelta(seconds=58)
        self.assertEqual(service.tick(), 2)
        self.now += timedelta(seconds=2)
        service.tick()
        self.assertEqual(len(self.submitted), 1)
        self.finish(service)
        self.assertEqual(daily.next_run, "2026-12-13T10:01:00")

    def test_invalid_daily_values_do_not_break_startup_or_other_tasks(self):
        for value in (None, 900, "25:00"):
            with self.subTest(value=value):
                invalid = Task(sources=["source"], dests=["dest"], schedule_type="daily", schedule_value=value)
                valid = Task(sources=["source"], dests=["dest"], next_run=self.now.isoformat())
                service = self.service([invalid, valid])
                self.assertTrue(invalid.validate())
                service.tick()
                self.assertTrue(service.groups[0].tasks[0].last_status.startswith("error:"))
                self.assertEqual(self.submitted[-1].task_id, valid.task_id)

    def test_manual_disabled_is_allowed_but_bulk_skips_it(self):
        service = self.service([self.task(enabled=False), self.task()])
        disabled, enabled = service.groups[0].tasks
        self.assertEqual(service.run_all(), 1)
        self.assertEqual(self.submitted[0].task_id, enabled.task_id)
        self.assertTrue(service.run_task("group", disabled.task_id))
        self.finish(service)
        self.assertEqual(self.submitted[-1].task_id, disabled.task_id)

    def test_bulk_and_scheduled_submissions_write_once_per_batch(self):
        for operation in ("all", "group", "tick"):
            with self.subTest(operation=operation):
                tasks = [self.task(name=str(index)) for index in range(50)]
                if operation == "tick":
                    for task in tasks:
                        task.schedule_type = "interval"
                        task.next_run = self.now.isoformat()
                service = self.service(tasks)
                self.store.group_writes = 0
                if operation == "all":
                    self.assertEqual(service.run_all(), 50)
                elif operation == "group":
                    self.assertEqual(service.run_group("group"), 50)
                else:
                    service.tick()
                self.assertEqual(self.store.group_writes, 1)
                self.assertEqual(sum(task.last_status == STATUS_RUNNING for task in service.groups[0].tasks), 50)

    def test_pending_edit_delete_disable_cancel_old_requests(self):
        for action in ("edit", "delete", "disable"):
            with self.subTest(action=action):
                service = self.service([self.task(name="first"), self.task(name="pending")])
                first, pending = service.groups[0].tasks
                service.run_all()
                active = self.submitted[-1]
                if action == "edit":
                    definition = deepcopy(pending)
                    definition.sources = ["new-path"]
                    pending = service.update_task("group", definition)
                    self.assertEqual(pending.last_status, STATUS_IDLE)
                elif action == "delete":
                    service.delete_task("group", pending.task_id)
                else:
                    service.toggle_task("group", pending.task_id)
                    self.assertFalse(pending.enabled)
                    self.assertEqual(pending.last_status, STATUS_IDLE)
                before = len(self.submitted)
                self.finish(service, request=active)
                self.assertEqual(len(self.submitted), before)

    def test_active_edit_discards_late_result_without_stuck_running(self):
        service = self.service([self.task()])
        original = service.groups[0].tasks[0]
        service.run_task("group", original.task_id)
        old_request = self.submitted[-1]
        definition = deepcopy(original)
        definition.sources = ["edited-source"]
        updated = service.update_task("group", definition)
        self.assertEqual(updated.last_status, STATUS_IDLE)
        self.assertFalse(service.run_task("group", updated.task_id))
        self.assertEqual(self.finish(service, request=old_request), [])
        self.assertIsNone(updated.last_run)
        self.assertEqual(updated.last_status, STATUS_IDLE)
        self.assertTrue(service.run_task("group", updated.task_id))
        self.assertEqual(self.submitted[-1].sources, ("edited-source",))

    def test_deleting_task_or_group_cannot_be_undone_by_late_result(self):
        for whole_group in (False, True):
            service = self.service([self.task()])
            task = service.groups[0].tasks[0]
            service.run_task("group", task.task_id)
            if whole_group:
                service.delete_group("group")
            else:
                service.delete_task("group", task.task_id)
            self.assertEqual(self.finish(service), [])
            self.assertEqual(sum(len(group.tasks) for group in service.groups), 0)
            self.assertEqual(self.store.groups, service.groups)

    def test_disabling_active_task_discards_result_and_clears_plan(self):
        service = self.service([self.task()])
        task = service.groups[0].tasks[0]
        service.run_task("group", task.task_id)
        service.toggle_task("group", task.task_id)
        self.assertIsNone(task.next_run)
        self.assertEqual(self.finish(service), [])
        self.assertEqual(task.last_status, STATUS_IDLE)
        self.assertIsNone(task.last_run)

    def test_plan_edit_recomputes_next_run_and_stale_dialog_keeps_history(self):
        service = self.service([self.task()])
        task = service.groups[0].tasks[0]
        dialog_copy = deepcopy(task)
        service.run_task("group", task.task_id)
        self.finish(service)
        dialog_copy.schedule_type = "daily"
        dialog_copy.schedule_value = "11:00"
        dialog_copy.next_run = "1999-01-01T00:00:00"
        updated = service.update_task("group", dialog_copy)
        self.assertEqual(updated.last_run, self.now.isoformat())
        self.assertEqual(updated.last_status, STATUS_SUCCESS)
        self.assertEqual(updated.next_run, "2026-12-12T11:00:00")

    def test_failed_result_does_not_block_following_task(self):
        service = self.service([self.task(), self.task()])
        service.run_all()
        failed = service.groups[0].tasks[0]
        notices = self.finish(service, False, "permission denied")
        self.assertEqual(failed.last_status, "error: permission denied")
        self.assertFalse(notices[0][2])
        self.assertEqual(len(self.submitted), 2)

    def test_save_failure_is_retried_and_unchanged_state_does_not_rotate(self):
        service = self.service()
        self.store.fail = True
        with self.assertLogs("FileGo", level="ERROR"):
            service.add_task("group", self.task())
        self.assertEqual(self.store.group_writes, 1)
        self.store.fail = False
        self.assertTrue(service.save_state())
        self.assertEqual(self.store.group_writes, 2)
        service.save_state()
        self.assertEqual(self.store.group_writes, 2)

    def test_close_is_idempotent_and_drops_late_result(self):
        service = self.service([self.task(), self.task()])
        service.run_all()
        service.close()
        writes = self.store.group_writes
        service.close()
        self.assertEqual(self.finish(service), [])
        self.assertFalse(service.run_task("group", service.groups[0].tasks[0].task_id))
        self.assertEqual(self.store.group_writes, writes)
        self.assertTrue(all(task.last_status == STATUS_IDLE for task in service.groups[0].tasks))

    def test_mutations_reject_background_threads(self):
        service = self.service()
        failures = []
        def mutate():
            try:
                service.add_group("forbidden")
            except RuntimeError as error:
                failures.append(str(error))
        thread = threading.Thread(target=mutate)
        thread.start()
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertEqual(len(service.groups), 1)

    def test_real_store_roundtrip_and_idle_poll_preserves_backup_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(data_dir=Path(directory))
            service = Application(store, self.executor, self.results, clock=lambda: self.now)
            group = service.add_group("备份")
            task = service.add_task(group.group_id, self.task())
            before = {path.name: path.read_bytes() for path in Path(directory).glob("tasks.json*")}
            for _ in range(3):
                service.tick()
                service.save_state()
            after = {path.name: path.read_bytes() for path in Path(directory).glob("tasks.json*")}
            self.assertEqual(before, after)
            reloaded = Application(Store(data_dir=Path(directory)), self.executor,
                                   self.results, clock=lambda: self.now)
            self.assertEqual(reloaded.groups[0].tasks[0].task_id, task.task_id)


class SchedulerTests(unittest.TestCase):
    def test_inspection_does_not_mutate_task(self):
        task = Task(sources=["source"], dests=["dest"])
        before = task.to_dict()
        result = Scheduler().inspect(task, datetime(2026, 12, 12, 10, 0))
        self.assertEqual(result.next_run, datetime(2026, 12, 12, 11, 0))
        self.assertFalse(result.due)
        self.assertEqual(task.to_dict(), before)


if __name__ == "__main__":
    unittest.main()
