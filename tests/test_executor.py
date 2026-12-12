import queue
import threading
import unittest
from datetime import datetime

from scheduler.executor import Executor, RunRequest
from services.file_copy import CopyResult


class ExecutorTests(unittest.TestCase):
    def request(self, run_id="run"):
        return RunRequest(run_id, "group", "task", 0, "备份", ("source",), ("dest",), ("file",))

    def test_worker_returns_result_on_queue_and_recovers_from_copy_exception(self):
        results = queue.Queue()
        workers = []
        owner = threading.get_ident()
        def copy(sources, dests, modes):
            workers.append(threading.get_ident())
            self.assertIsInstance(sources, tuple)
            if len(workers) == 1:
                raise OSError("denied")
            return CopyResult(True, "copied")
        now = datetime(2026, 12, 12, 10)
        executor = Executor(results, copy=copy, clock=lambda: now)
        executor.start()
        try:
            with self.assertLogs("FileGo", level="ERROR"):
                executor.submit(self.request())
                first = results.get(timeout=3)
            self.assertFalse(first.success)
            self.assertIn("denied", first.message)
            executor.submit(self.request("second"))
            second = results.get(timeout=3)
            self.assertTrue(second.success)
            self.assertEqual(second.finished_at, now)
            self.assertTrue(all(worker != owner for worker in workers))
        finally:
            executor.stop()
            executor.join(3)
        self.assertFalse(executor.is_alive())

    def test_stop_is_nonblocking_and_suppresses_late_results(self):
        started, release = threading.Event(), threading.Event()
        results = queue.Queue()
        def copy(*args):
            started.set()
            if not release.wait(3):
                raise TimeoutError("test did not release copy")
            return CopyResult(True, "copied")
        executor = Executor(results, copy=copy)
        executor.start()
        executor.submit(self.request())
        try:
            self.assertTrue(started.wait(3))
            executor.stop()
            executor.stop()
            self.assertTrue(executor.is_alive())
            self.assertFalse(executor.submit(self.request("rejected")))
        finally:
            release.set()
            executor.join(3)
        self.assertFalse(executor.is_alive())
        self.assertTrue(results.empty())


if __name__ == "__main__":
    unittest.main()
