import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import DEFAULT_CONFIG
from models.task import Task
from models.task_group import TaskGroup
from persistence.store import MAX_BACKUPS, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.store = Store(self.directory / "profile")

    def test_new_profile_returns_defaults_without_recovery_warning(self):
        self.assertEqual(self.store.load_groups(), [])
        self.assertEqual(self.store.load_config(), DEFAULT_CONFIG)
        self.assertEqual(self.store.recovery_messages, [])
        self.assertEqual(list(self.store.data_dir.iterdir()), [])

    def test_store_instances_have_independent_paths_and_data(self):
        other = Store(self.directory / "other")
        group = TaskGroup(name="备份", tasks=[Task(name="文件", sources=["a"], dests=["b"])])
        self.store.save_groups([group])
        self.store.save_config({"poll_interval_seconds": 42})
        other.save_config({"poll_interval_seconds": 10})
        self.assertEqual(self.store.load_groups()[0].to_dict(), group.to_dict())
        self.assertEqual(other.load_groups(), [])
        self.assertEqual(self.store.load_config()["poll_interval_seconds"], 42)
        self.assertEqual(other.load_config()["poll_interval_seconds"], 10)
        self.assertEqual(json.loads(self.store.tasks_file.read_text(encoding="utf-8"))["schema_version"], 1)
        self.assertEqual(self.store.recovery_messages, [])
        self.assertEqual(other.recovery_messages, [])

    def test_config_preserves_unknown_fields_and_merges_defaults(self):
        self.store.save_config({"theme": "light", "future_option": [1, 2]})
        result = self.store.load_config()
        self.assertEqual(result["theme"], "light")
        self.assertEqual(result["future_option"], [1, 2])
        self.assertEqual(result["close_to_tray"], DEFAULT_CONFIG["close_to_tray"])

    def test_legacy_task_formats_still_load(self):
        data = {"schema_version": 1, "groups": [{"name": "旧数据", "tasks": [
            {"name": "单文件", "source": "a", "dest": "b"},
            {"name": "路径对", "pairs": [{"source": "c", "dest": "d"}]},
        ]}]}
        self.store.tasks_file.write_text(json.dumps(data), encoding="utf-8")
        tasks = self.store.load_groups()[0].tasks
        self.assertEqual([task.sources for task in tasks], [["a"], ["c"]])
        self.assertEqual([task.dests for task in tasks], [["b"], ["d"]])

    def test_backups_rotate_and_keep_latest_five_previous_versions(self):
        for version in range(MAX_BACKUPS + 3):
            self.store.save_config({"version": version})
        self.assertEqual(self.store.load_config()["version"], MAX_BACKUPS + 2)
        for backup in range(1, MAX_BACKUPS + 1):
            path = Path(f"{self.store.config_file}.{backup}.bak")
            self.assertEqual(json.loads(path.read_text())["version"], MAX_BACKUPS + 2 - backup)
        self.assertFalse(Path(f"{self.store.config_file}.{MAX_BACKUPS + 1}.bak").exists())
        self.assertFalse(self.store.config_file.with_suffix(".json.tmp").exists())

    def test_corrupt_main_is_preserved_and_latest_backup_restored(self):
        self.store.save_config({"version": 1})
        self.store.save_config({"version": 2})
        self.store.config_file.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.store.load_config()["version"], 1)
        self.assertEqual(json.loads(self.store.config_file.read_text())["version"], 1)
        corrupt = list(self.store.data_dir.glob("config.json.corrupted_*.bak"))
        self.assertEqual(len(corrupt), 1)
        self.assertEqual(corrupt[0].read_text(), "{broken")
        self.assertEqual(len(self.store.recovery_messages), 1)
        self.assertEqual(self.store.recovery_messages, [])

    def test_missing_main_can_recover_from_older_numbered_backup(self):
        Path(f"{self.store.config_file}.1.bak").write_text("broken", encoding="utf-8")
        Path(f"{self.store.config_file}.2.bak").write_text('{"version": 2}', encoding="utf-8")
        self.assertEqual(self.store.load_config()["version"], 2)
        self.assertTrue(self.store.config_file.exists())
        self.assertEqual(len(self.store.recovery_messages), 1)

    def test_missing_main_can_recover_from_legacy_backup(self):
        Path(f"{self.store.tasks_file}.bak").write_text('{"groups": [{"name": "恢复"}]}', encoding="utf-8")
        self.assertEqual(self.store.load_groups()[0].name, "恢复")
        self.assertTrue(self.store.tasks_file.exists())
        self.assertEqual(len(self.store.recovery_messages), 1)

    def test_corrupt_root_structure_falls_back_to_backup(self):
        self.store.save_config({"version": 1})
        self.store.save_config({"version": 2})
        self.store.config_file.write_text("[]", encoding="utf-8")
        self.assertEqual(self.store.load_config()["version"], 1)
        self.assertEqual(len(self.store.recovery_messages), 1)

    def test_unrecoverable_existing_data_warns_and_uses_defaults(self):
        self.store.tasks_file.write_bytes(b"\xff")
        self.assertEqual(self.store.load_groups(), [])
        self.assertEqual(len(self.store.recovery_messages), 1)
        self.assertEqual(self.store.tasks_file.read_bytes(), b"\xff")

    def test_invalid_task_collection_structure_recovers_from_backup(self):
        invalid_data = [
            {"groups": None}, {"groups": {}}, {"groups": "not-a-list"},
            {"groups": [{"tasks": None}]}, {"groups": [{"tasks": {}}]},
            {"groups": [{"tasks": "not-a-list"}]}, {"groups": [None]},
            {"groups": [{"tasks": [None]}]}, {"groups": [{"tasks": ["not-an-object"]}]},
            {"groups": [{"tasks": [{"pairs": [None]}]}]},
            {"groups": [{"tasks": [{"pairs": ["not-an-object"]}]}]},
            {"groups": [{"tasks": [{"pairs": None}]}]},
        ]
        for index, invalid in enumerate(invalid_data):
            with self.subTest(data=invalid):
                store = Store(self.directory / f"invalid-main-{index}")
                store.save_groups([TaskGroup(name="good-backup", tasks=[Task(name="good-task")])])
                store.save_groups([TaskGroup(name="newer")])
                store.tasks_file.write_text(json.dumps(invalid), encoding="utf-8")
                groups = store.load_groups()
                self.assertEqual([group.name for group in groups], ["good-backup"])
                self.assertEqual([task.name for task in groups[0].tasks], ["good-task"])
                restored = json.loads(store.tasks_file.read_text(encoding="utf-8"))
                self.assertEqual(restored["groups"][0]["name"], "good-backup")
                self.assertEqual(len(store.recovery_messages), 1)

    def test_invalid_task_collection_structure_is_rejected_in_each_backup_format(self):
        for suffix in (".1.bak", ".bak"):
            invalid_data = (
                {"groups": None}, {"groups": [{"tasks": None}]},
                {"groups": [{"tasks": [None]}]},
                {"groups": [{"tasks": [{"pairs": [None]}]}]},
            )
            for index, invalid in enumerate(invalid_data):
                with self.subTest(suffix=suffix, data=invalid):
                    store = Store(self.directory / f"invalid-backup-{suffix}-{index}")
                    backup = Path(f"{store.tasks_file}{suffix}")
                    backup.write_text(json.dumps(invalid), encoding="utf-8")
                    self.assertEqual(store.load_groups(), [])
                    messages = store.recovery_messages
                    self.assertEqual(len(messages), 1)
                    self.assertIn("无法恢复", messages[0])
                    self.assertFalse(store.tasks_file.exists())
                    self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), invalid)

    def test_bad_numbered_task_backups_are_skipped_for_valid_legacy_backup(self):
        self.store.tasks_file.write_text("{broken", encoding="utf-8")
        Path(f"{self.store.tasks_file}.1.bak").write_text('{"groups": null}', encoding="utf-8")
        Path(f"{self.store.tasks_file}.2.bak").write_text('{"groups": [{"tasks": null}]}', encoding="utf-8")
        legacy = {"groups": [{"name": "legacy", "tasks": [
            {"source": "a", "dest": "b"}, {"pairs": [{"source": "c", "dest": "d"}]},
        ]}]}
        Path(f"{self.store.tasks_file}.bak").write_text(json.dumps(legacy), encoding="utf-8")
        group = self.store.load_groups()[0]
        self.assertEqual(group.name, "legacy")
        self.assertEqual([task.sources for task in group.tasks], [["a"], ["c"]])
        self.assertEqual(json.loads(self.store.tasks_file.read_text(encoding="utf-8")), legacy)
        self.assertEqual(len(self.store.recovery_messages), 1)

    def test_task_files_can_omit_optional_collection_fields(self):
        for data, expected_names in (({}, []), ({"groups": []}, []),
                                      ({"schema_version": 1, "groups": [{"name": "empty"}]}, ["empty"])):
            with self.subTest(data=data):
                self.store.tasks_file.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual([group.name for group in self.store.load_groups()], expected_names)
                self.assertEqual(self.store.recovery_messages, [])

    def test_bad_task_rows_in_numbered_backups_are_skipped_for_valid_older_backup(self):
        self.store.save_groups([TaskGroup(name="good-backup", tasks=[Task(name="good-task")])])
        good_data = self.store.tasks_file.read_text(encoding="utf-8")
        self.store.tasks_file.write_text("{broken", encoding="utf-8")
        Path(f"{self.store.tasks_file}.1.bak").write_text('{"groups": [{"tasks": [null]}]}', encoding="utf-8")
        Path(f"{self.store.tasks_file}.2.bak").write_text(
            '{"groups": [{"tasks": [{"pairs": [null]}]}]}', encoding="utf-8")
        Path(f"{self.store.tasks_file}.3.bak").write_text(good_data, encoding="utf-8")
        groups = self.store.load_groups()
        self.assertEqual([task.name for task in groups[0].tasks], ["good-task"])
        self.assertEqual(json.loads(self.store.tasks_file.read_text(encoding="utf-8")), json.loads(good_data))
        self.assertEqual(len(self.store.recovery_messages), 1)

    def test_empty_legacy_pairs_and_unused_legacy_data_remain_compatible(self):
        tasks = [{}, {"pairs": []}, {"pairs": [{}]}, {"source": "a", "dest": "b"},
                 {"sources": ["c"], "dests": ["d"], "pairs": [None]},
                 {"pairs": [{"source": "e", "dest": "f"}]}]
        data = {"schema_version": 1, "groups": [{"tasks": tasks}]}
        self.store.tasks_file.write_text(json.dumps(data), encoding="utf-8")
        loaded = self.store.load_groups()[0].tasks
        self.assertEqual(len(loaded), len(tasks))
        self.assertEqual([task.sources for task in loaded], [[""], [""], [""], ["a"], ["c"], ["e"]])
        self.assertEqual(self.store.recovery_messages, [])

    def test_backup_writeback_failure_keeps_latest_readable_data_in_memory(self):
        for filename in ("tasks.json", "config.json"):
            for suffix in (".1.bak", ".bak"):
                with self.subTest(filename=filename, suffix=suffix):
                    store = Store(self.directory / f"writeback-{filename}-{suffix}")
                    path = store.data_dir / filename
                    data = ({"groups": [{"name": "good-backup"}]} if filename == "tasks.json"
                            else {"poll_interval_seconds": 42})
                    path.write_text("{broken", encoding="utf-8")
                    backup = Path(f"{path}{suffix}")
                    backup.write_text(json.dumps(data), encoding="utf-8")
                    if suffix == ".1.bak":
                        Path(f"{path}.2.bak").write_text("{}", encoding="utf-8")
                    with patch.object(store, "_write_atomic", side_effect=PermissionError("exercise-writeback")) as write:
                        result = store.load_groups() if filename == "tasks.json" else store.load_config()
                    if filename == "tasks.json":
                        self.assertEqual([group.name for group in result], ["good-backup"])
                    else:
                        self.assertEqual(result["poll_interval_seconds"], 42)
                    write.assert_called_once_with(path, data)
                    self.assertEqual(path.read_text(encoding="utf-8"), "{broken")
                    self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), data)
                    messages = store.recovery_messages
                    self.assertEqual(len(messages), 1)
                    self.assertIn("内存", messages[0])
                    self.assertIn("未修复", messages[0])
                    self.assertNotIn("无法恢复", messages[0])
                    self.assertNotIn("默认", messages[0])

    def test_atomic_replace_failure_preserves_old_main_and_cleans_temp(self):
        self.store.save_config({"version": 1})
        original = self.store.config_file.read_bytes()
        replace = Path.replace

        def fail_temp(path, target):
            if path.suffix == ".tmp":
                raise PermissionError("target locked")
            return replace(path, target)

        with patch.object(Path, "replace", fail_temp):
            with self.assertRaises(PermissionError):
                self.store.save_config({"version": 2})
        self.assertEqual(self.store.config_file.read_bytes(), original)
        self.assertFalse(self.store.config_file.with_suffix(".json.tmp").exists())
        self.store.save_config({"version": 2})
        self.assertEqual(self.store.load_config()["version"], 2)


if __name__ == "__main__":
    unittest.main()
