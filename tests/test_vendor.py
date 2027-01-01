from pathlib import Path
import shutil
import subprocess
from unittest import mock

import support
from harness_run import vendor
from harness_run.errors import HarnessError
from harness_run.frontmatter import parse_document


class VendorTest(support.RootCase):
    def setUp(self):
        super().setUp()
        self.source = Path(self.tmp) / "source"
        self.target = Path(self.tmp) / "host #1"
        for root in (self.source, self.target):
            subprocess.run(["git", "init", "-q", root], check=True)
        for folder in ("bin", "lib", "templates", "types"):
            shutil.copytree(Path(support.REPO) / folder, self.source / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("AGENTS.md", "CLAUDE.md"):
            (self.target / name).write_text("host")
            (self.source / name).write_text("source")
        vendor.git(self.source, "add", ".")
        vendor.git(self.source, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                   "-c", "commit.gpgsign=false", "commit", "-qm", "snapshot")

    @mock.patch("harness_run.initroot.temp_directories", return_value=[])
    def test_install_and_resolve(self, _):
        (self.source / "types/worker.md").write_text("uncommitted")
        revision = vendor.install(self.source, self.target, ["demo", "web"])
        self.assertIn(revision, (self.target / "HARNESS.md").read_text())
        snapshot = self.target / "workhorse"
        for name in ("AGENTS.md", "CLAUDE.md"):
            self.assertEqual((self.target / name).read_text(), "host")
            self.assertFalse((snapshot / name).exists())
        self.assertFalse((snapshot / ".git").exists())
        data = self.target / "harness"
        config = parse_document((data / "config.md").read_bytes())
        self.assertEqual(config["harness_path"], str(snapshot))
        self.assertEqual(config["defaults"]["review_provider"], "same")
        self.assertEqual(config["allowed_workspace_roots"], [])
        self.assertIn(str(snapshot), (data / "projects/AGENTS.md").read_text())
        vendor.git(self.target, "check-ignore", "harness/runtime/private")
        for name in ("demo", "web"):
            project = data / "projects" / name
            ws, = parse_document((project / "project.md").read_bytes())["workspaces"]
            self.assertEqual((ws["name"], ws["path"], ws["kind"]), (name, str(self.target), "git"))
            for folder in ("context", "types", "jobs"):
                self.assertTrue((project / folder / ".gitkeep").exists())
        job = data / "projects/demo/jobs" / Path(self.job).name
        shutil.copytree(self.job, job)
        result = subprocess.check_output([
            snapshot / "bin/harness-run", "resolve", "--data-root", data,
            "--job", job, "--task", self.task_id, "--kind", "work", "--orchestrator", "claude"])
        settings = dict(line.split(": ", 1) for line in result.decode().splitlines())
        self.assertEqual((settings["provider"], settings["launch"]), ("claude", "native"))
        with self.assertRaisesRegex(HarnessError, "overwrite"):
            vendor.install(self.source, self.target, ["demo"])

    def test_refusals_leave_target_alone(self):
        for names in (["../bad"], ["demo", "demo"], ["_default"]):
            with self.assertRaisesRegex(HarnessError, "slug"):
                vendor.install(self.source, self.target, names)
        with self.assertRaisesRegex(HarnessError, "temporary"):
            vendor.install(self.source, self.target, ["demo"])
        (self.target / "harness").symlink_to(self.source)
        with self.assertRaisesRegex(HarnessError, "overwrite"):
            vendor.install(self.source, self.target, ["demo"])
        self.assertFalse((self.target / "workhorse").exists())
        self.assertFalse((self.target / "HARNESS.md").exists())
        self.assertFalse((self.source / "config.md").exists())
