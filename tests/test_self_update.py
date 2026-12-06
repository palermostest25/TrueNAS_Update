import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.jobs import Job, JobManager, Runner, UpdateBusy
from app.truenas import CommandError, Result


class FakeNAS:
    target = "admin@truenas"
    use_sudo = True

    def __init__(self, history_path, *, latest="new", fail=False):
        self.history_path = history_path
        self.latest = latest
        self.fail = fail
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def connect(self):
        pass

    def close(self):
        pass

    @staticmethod
    def display_command(argv):
        return " ".join(argv)

    def midclt(self, method, *params, **options):
        self.commands.append((method, params, options.get("job", False)))
        if method == "system.version":
            return "TrueNAS test"
        if method == "app.query":
            return [{"name": "other"}, {"name": "my-dashboard", "state": "RUNNING"}]
        if method == "app.redeploy":
            self.saved_before_redeploy = json.loads(self.history_path.read_text())[0]
            if self.fail:
                raise CommandError("TrueNAS rejected redeploy", 1, "")

    def run(self, argv, **options):
        return Result(0, f"dashboard|image:latest|old|{self.latest}\n", "")


class SelfUpdateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = SimpleNamespace(data_dir=Path(directory.name), get=lambda _: None, snapshot=dict)
        with patch.object(threading.Thread, "start"):
            self.manager = JobManager(config)

    def run_update(self, latest="new", fail=False, app="my-dashboard"):
        nas = FakeNAS(self.manager.history_path, latest=latest, fail=fail)
        self.manager.client = lambda: nas
        job = Job("self", "Update the updater", "manual")
        with patch.dict("os.environ", {"UPDATER_APP_NAME": app}):
            runner = Runner(self.manager, job)
            runner.run()
        self.manager.history.insert(0, job)
        self.manager._complete(job, runner.after)
        return nas, job

    def test_pulls_only_its_image_and_saves_before_restarting(self):
        nas, job = self.run_update()
        self.assertEqual(
            nas.commands[-2:],
            [
                ("app.pull_images", ("my-dashboard", {"redeploy": False}), True),
                ("app.redeploy", ("my-dashboard",), False),
            ],
        )
        self.assertEqual(nas.saved_before_redeploy["id"], job.id)
        self.assertEqual(nas.saved_before_redeploy["results"]["my-dashboard"]["status"], "updated")
        with self.assertRaises(UpdateBusy):
            self.manager.submit("all")

    def test_unchanged_image_does_not_redeploy(self):
        nas, job = self.run_update(latest="old")
        self.assertEqual(nas.commands[-1][0], "app.pull_images")
        self.assertEqual(job.results["my-dashboard"]["status"], "unchanged")

    def test_failed_redeploy_request_is_saved_and_releases_queue(self):
        nas, job = self.run_update(fail=True)
        saved = json.loads(self.manager.history_path.read_text())[0]
        self.assertEqual(saved["status"], "failed")
        self.assertEqual(saved["results"]["my-dashboard"]["detail"], "TrueNAS rejected redeploy")
        self.assertEqual(self.manager.submit("all").kind, "all")

    def test_unidentified_app_does_not_pull_images(self):
        nas, job = self.run_update(app="unknown")
        self.assertEqual(nas.commands[-1][0], "app.query")
        self.assertEqual(job.status, "failed")

    def test_self_update_does_not_interrupt_queued_work(self):
        self.manager.submit("pull", app="other")
        with self.assertRaises(UpdateBusy):
            self.manager.submit("self")
