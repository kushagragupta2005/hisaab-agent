import json
import plistlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hisaab.config import settings_for
from hisaab.watch import watch

ROOT = Path(__file__).resolve().parents[1]


class WatchTests(unittest.TestCase):
    def test_new_and_changed_files_are_processed_once_across_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            inbox = root / "input"
            inbox.mkdir()
            note = inbox / "note.txt"
            note.write_text("First note")
            settings = settings_for(root, inbox=inbox)
            self.assertEqual(watch(settings, interval=.01, max_cycles=1, monitor_enabled=False), 1)
            self.assertEqual(watch(settings, interval=.01, max_cycles=1, monitor_enabled=False), 0)
            (inbox / "second.txt").write_text("Second note")
            self.assertEqual(watch(settings, interval=.01, max_cycles=1, monitor_enabled=False), 1)
            note.write_text("Changed note")
            self.assertEqual(watch(settings, interval=.01, max_cycles=1, monitor_enabled=False), 1)
            state = json.loads((root / "data/watch-state.json").read_text())
            self.assertEqual(set(state["seen"]), {"note.txt", "second.txt"})
            audits = list((root / "traces").glob("audit-*.jsonl"))
            self.assertEqual(len(audits), 3)
            triggers = [json.loads(path.read_text().splitlines()[0])["outputs"]["documents"] for path in audits]
            self.assertIn(["second.txt"], triggers)

    def test_kill_while_idle_stops_without_creating_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(ROOT / "fixtures", root / "fixtures")
            inbox = root / "input"
            inbox.mkdir()
            settings = settings_for(root, inbox=inbox)
            with patch("hisaab.watch.time.sleep", side_effect=lambda _: settings.kill_path.touch()):
                self.assertEqual(watch(settings, interval=30, max_cycles=2, monitor_enabled=False), 0)
            self.assertFalse((root / "data/watch-state.json").exists())

    def test_launchd_template_schedules_watcher(self):
        with (ROOT / "examples/launchd/com.hisaab.nightly.plist").open("rb") as file:
            config = plistlib.load(file)
        self.assertIn("watch", config["ProgramArguments"])
        self.assertEqual(config["StartCalendarInterval"], {"Hour": 2, "Minute": 0})
