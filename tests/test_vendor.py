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
        for rule in ("lib/", "bin/", "output/", "reviews/", "harness/", "*.json"):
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

    @mock.patch("harness_run.initroot.temp_directories", return_value=[])
    def test_linked_instructions_and_version(self, _):
        path = self.target / "CLAUDE.md"
        path.unlink()
        path.symlink_to("AGENTS.md")
        with self.assertRaisesRegex(HarnessError, "BEGIN Workhorse"):
            vendor.install(self.source, self.target, ["demo"])
        path.write_bytes((self.source / "templates/vendor/claude.md").read_bytes())
        vendor.install(self.source, self.target, ["demo"])
        self.assertTrue(path.is_symlink())
        snapshot = self.target / "workhorse"
        (snapshot / "VERSION").write_text("0" * 40)
        with self.assertRaisesRegex(HarnessError, "source revision"):
            vendor.install(self.source, self.target, ["web"], adding=True)
        (self.target / ".vendor-leftover").mkdir()
        with self.assertRaisesRegex(HarnessError, "interrupted install"):
            vendor.install(self.source, self.target, ["demo"])

    @mock.patch("harness_run.initroot.temp_directories", return_value=[])
    def test_role_typo(self, _):
        vendor.install(self.source, self.target, ["demo"])
        path = self.target / "harness/projects/demo/project.md"
        path.write_text(path.read_text().replace("role_models: {}", "role_models: {wroker: opus}"))
        with self.assertRaisesRegex(HarnessError, "wroker"):
            vendor.smoke_test(self.target, "demo")

    def test_term_rolls_back(self):
        import os
        import signal

        def terminate(*args):
            os.kill(os.getpid(), signal.SIGTERM)

        with mock.patch("harness_run.initroot.temp_directories", return_value=[]), \
                mock.patch.object(vendor.locations, "HARNESS_REPO", str(self.source)), \
                mock.patch.object(vendor, "smoke_test", side_effect=terminate), \
                mock.patch("sys.stderr"):
            self.assertEqual(vendor.main(self.target, ["demo"]), 1)
        self.assertEqual((self.target / "CLAUDE.md").read_text(), "host")
        self.assertFalse(list(self.target.glob(".vendor-*")))
        for item in vendor.OUTPUTS:
            self.assertFalse((self.target / item).exists())


class CheckpointTest(support.RootCase):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.tmp) / "app"
        self.remote = Path(self.tmp) / "remote.git"
        subprocess.run(["git", "init", "-q", "-b", "job-demo", self.repo], check=True)
        subprocess.run(["git", "init", "-q", "--bare", self.remote], check=True)
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", self.remote)
        snap = self.repo / "workhorse"
        for folder in ("bin", "lib"):
            shutil.copytree(Path(support.REPO) / folder, snap / folder)
        (snap / "VENDORED").touch()
        (snap / "VERSION").write_text("0" * 40)
        self.policy = self.repo / "HARNESS.md"
        self.policy.write_text("Checkpoint policy: push\n")
        data = self.repo / "harness"
        self.project = data / "projects/demo"
        self.job_path = self.project / "jobs/20260101-0000-demo"
        self.job_path.mkdir(parents=True)
        (self.project / "context").mkdir()
        templates = Path(support.REPO) / "templates/vendor"
        shutil.copyfile(templates / "config.md", data / "config.md")
        shutil.copyfile(templates / "project.md", self.project / "project.md")
        (self.repo / ".gitignore").write_text("*.csv\n")
        self.git("add", ".")
        self.git("commit", "-qm", "install")
        (self.job_path / "job.md").write_text(support.document({
            "id": self.job_path.name, "project": "demo", "branch": "job-demo"}))
        (self.job_path / "request.md").write_text("start")
        self.cmd = [snap / "bin/harness-run", "checkpoint", "--job", self.job_path,
                    "--branch", "job-demo"]

    def git(self, *args):
        return vendor.git(self.repo, *args)

    def save(self, error=None, push=True):
        result = subprocess.run(self.cmd + (["--push"] if push else []),
                                capture_output=True, text=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_first_push_retry_and_reclone(self):
        self.assertIn("Resume prompt", self.save())
        self.assertEqual(self.git("rev-parse", "@{u}"), self.git("rev-parse", "HEAD"))
        (self.repo / "worker").write_text("code")
        self.git("add", "worker")
        self.git("commit", "-qm", "worker")
        (self.project / "handoff.md").write_text("handoff")
        (self.project / "context/info.md").write_text("info")
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.save("push failed")
        stranded = self.git("rev-parse", "HEAD")
        hook.unlink()
        self.save()
        self.assertEqual(self.git("rev-parse", "@{u}"), stranded)
        clone = Path(self.tmp) / "clone"
        self.git("clone", "-qb", "job-demo", self.remote, clone)
        for path in (self.project / "handoff.md", self.project / "context/info.md",
                     self.job_path / "request.md", self.repo / "worker"):
            self.assertEqual((clone / path.relative_to(self.repo)).read_bytes(), path.read_bytes())

    def test_refusals(self):
        self.save()
        self.git("switch", "-qc", "side")
        self.save("current branch")
        self.git("switch", "-q", "job-demo")
        helper = self.repo / "helper"
        helper.touch()
        self.save("outside checkpoint")
        self.git("add", "helper")
        self.save("outside checkpoint")
        self.git("commit", "-qm", "worker")
        helper.write_text("unfinished")
        self.save("outside checkpoint")
        helper.write_text("")
        ignored = self.job_path / "table.csv"
        ignored.touch()
        self.save("ignored checkpoint file")
        ignored.unlink()
        self.git("init", "-q", self.job_path / "output")
        self.save("embedded Git repository")

    def test_policy_and_commit_failure(self):
        self.save("flags disagree", push=False)
        for policy in ("manual", "local"):
            self.policy.write_text("Checkpoint policy: %s\n" % policy)
            self.git("commit", "-qm", "policy", "--", "HARNESS.md")
            self.save("manual" if policy == "manual" else "flags disagree")
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.save("commit failed", push=False)
        hook.unlink()
        self.assertIn("local checkpoint", self.save(push=False))
        self.assertFalse(vendor.git(self.remote, "branch"))
