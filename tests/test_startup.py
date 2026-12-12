import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


class StartupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.environment = {**os.environ, "USERPROFILE": str(self.directory)}
        self.project = Path(__file__).resolve().parents[1]

    def run_python(self, *args):
        return subprocess.run([sys.executable, *args], cwd=self.project,
                              env=self.environment, capture_output=True,
                              text=True, encoding="utf-8", timeout=10)

    def test_config_and_main_import_do_not_create_files_or_handlers(self):
        result = self.run_python("-c", "import config, main; assert config.logger.handlers == []; "
                                 "assert not config.DATA_DIR.exists()")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_help_has_no_application_side_effects(self):
        result = self.run_python("main.py", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--hidden", result.stdout)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_logging_setup_is_explicit_and_idempotent(self):
        code = ("import config, logging; "
                "first=config.setup_logging(); handlers=first.handlers.copy(); "
                "second=config.setup_logging(); assert first is second; "
                "assert second.handlers == handlers; assert len(handlers)==2; "
                "first.info('one marker'); logging.shutdown(); "
                "assert config.LOG_FILE.read_text(encoding='utf-8').count('one marker')==1")
        result = self.run_python("-c", code)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.directory / ".filego" / "filego.log").is_file())

    def test_main_keeps_hidden_startup_contract_and_closes_lock(self):
        import main

        app_module = ModuleType("app")
        app_module.App = Mock()
        lock = Mock()
        with patch.dict(sys.modules, {"app": app_module}), \
                patch.object(sys, "argv", ["main.py", "--hidden"]), \
                patch.object(main, "setup_logging") as setup_logging, \
                patch.object(main, "set_dpi_awareness"), \
                patch.object(main, "try_acquire", return_value=(True, lock)):
            main.main()
        setup_logging.assert_called_once_with()
        app_module.App.assert_called_once_with()
        app_module.App.return_value.set_lock_socket.assert_called_once_with(lock)
        app_module.App.return_value.run.assert_called_once_with(start_hidden=True)
        lock.close.assert_called_once_with()

    def test_second_instance_only_notifies_existing_process(self):
        import main

        with patch.object(sys, "argv", ["main.py"]), \
                patch.object(main, "setup_logging"), \
                patch.object(main, "set_dpi_awareness"), \
                patch.object(main, "try_acquire", return_value=(False, None)), \
                patch.object(main, "notify_existing", return_value=True) as notify:
            main.main()
        notify.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
