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
        self.target = Path(self.tmp) / "projects/host #1"
        for root in (self.source, self.target):
            subprocess.run(["git", "init", "-q", root], check=True)
        for folder in ("bin", "lib", "templates", "types", "docs"):
            shutil.copytree(Path(support.REPO) / folder, self.source / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        (self.source / "orchestrator.md").touch()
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
        self.assertEqual(revision, (self.target / "workhorse/VERSION").read_text().strip())
        snapshot = self.target / "workhorse"
        for name in ("AGENTS.md", "CLAUDE.md"):
            self.assertTrue((self.target / name).read_text().endswith("host"))
            self.assertFalse((snapshot / name).exists())
        self.assertFalse((snapshot / ".git").exists())
        data = self.target / "harness"
        config = parse_document((data / "config.md").read_bytes())
        self.assertEqual(config["harness_path"], "../workhorse")
        self.assertEqual(config["defaults"]["review_provider"], "same")
        self.assertEqual(config["allowed_workspace_roots"], [])
        self.assertFalse((data / "projects/AGENTS.md").exists())
        self.assertFalse((snapshot / "bin/vendor-workhorse").exists())
        self.assertFalse((snapshot / "lib/harness_run/vendor.py").exists())
        self.assertTrue((data / "context/environment.md").is_file())
        self.assertTrue((self.target / "CLAUDE.md").read_text().startswith("<!-- BEGIN Workhorse"))
        vendor.git(self.target, "check-ignore", "harness/runtime/private")
        for name in ("demo", "web"):
            project = data / "projects" / name
            ws, = parse_document((project / "project.md").read_bytes())["workspaces"]
            self.assertEqual((ws["name"], ws["path"], ws["kind"]), ("repo", "..", "git"))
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
        with mock.patch("harness_run.initroot.temp_directories", return_value=[]):
            with self.assertRaisesRegex(HarnessError, "overwrite"):
                vendor.install(self.source, self.target, ["demo"])
        self.assertFalse((self.target / "workhorse").exists())
        self.assertFalse((self.target / "HARNESS.md").exists())
        self.assertFalse((self.source / "config.md").exists())

    @mock.patch("harness_run.initroot.temp_directories", return_value=[])
    def test_ignored_files_and_rollback(self, _):
        ignore = self.target / ".gitignore"
        for rule in ("lib/", "bin/", "output/", "harness/", "*.json"):
            ignore.write_text(rule + "\n")
            with self.assertRaisesRegex(HarnessError, "Git ignores"):
                vendor.install(self.source, self.target, ["demo"])
            self.assertEqual((self.target / "CLAUDE.md").read_text(), "host")
            for path in vendor.OUTPUTS:
                self.assertFalse((self.target / path).exists())
        ignore.write_text("")
        with mock.patch.object(Path, "replace", side_effect=OSError("last step")):
            with self.assertRaisesRegex(OSError, "last step"):
                vendor.install(self.source, self.target, ["demo"])
        self.assertEqual((self.target / "CLAUDE.md").read_text(), "host")
        vendor.install(self.source, self.target, ["demo"])
        vendor.install(self.source, self.target, ["web"], adding=True, scope="web/")
        self.assertIn("under web/", (self.target / "harness/projects/web/project.md").read_text())

    @mock.patch("harness_run.initroot.temp_directories", return_value=[])
    def test_native_only_and_relocation(self, _):
        vendor.install(self.source, self.target, ["demo"])
        moved = Path(self.tmp) / "second clone"
        shutil.copytree(self.target, moved)
        vendor.smoke_test(moved, "demo")
        launcher = moved / "workhorse/bin/harness-run"
        data = moved / "harness"
        project = data / "projects/demo"
        job = project / "jobs" / Path(self.job).name
        shutil.copytree(self.job, job)
        task = job / "tasks" / self.task_id / "task.md"
        command = [launcher, "resolve", "--data-root", data, "--job", job, "--task",
                   self.task_id, "--kind", "work", "--orchestrator", "claude"]
        for fields in ({"model": "claude-opus-5-6"}, {"launch": "cli"},
                       {"provider": "codex"}, {"effort": "high"}):
            task.write_text(support.document(dict(fields, type="worker")))
            result = subprocess.run(command + ["--no-native-effort"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"native Claude", result.stderr)
        for action in ("start", "run"):
            result = subprocess.run([launcher, action, "--data-root", data,
                                     job / "work.brief.md"], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"native Claude", result.stderr)
        task.write_text(support.document({"type": "worker"}))
        path = project / "project.md"
        path.write_text(path.read_text().replace("role_models: {}", "role_models: {worker: opus}"))
        self.assertIn(b"model: opus", subprocess.check_output(command))
        path.write_text(path.read_text().replace('path: ".."', 'path: "/old/location"'))
        self.assertIn(b"workspace", subprocess.run(command, capture_output=True).stderr)
        path.write_text(path.read_text().replace('path: "/old/location"', 'path: ".."'))
        command[0] = self.target / "workhorse/bin/harness-run"
        self.assertIn(b"this checkout", subprocess.run(command, capture_output=True).stderr)
