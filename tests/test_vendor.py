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
        task.write_text(support.document({"type": "planner"}))
        path.write_text(path.read_text().replace("worker: opus", "planner: opus"))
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
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")
        vendor.git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")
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

    def test_checkpoint_skips_interrupted_timing_temp(self):
        temp = self.job_path / ".timing.json.tmp-123456789abc"
        temp.write_text("[")
        self.save()
        self.assertTrue(temp.is_file())
        self.assertNotIn(temp.name.encode(), self.git("ls-files"))
        self.assertIn(b"job.md", self.git("ls-files"))

    def test_checkpoint_during_run(self):
        command = [self.cmd[0], "timing", "--job", self.job_path, "--data-root",
                   self.repo / "harness"]
        subprocess.check_output(command + ["launch", "--source", "native", "--brief",
            "tasks/000-plan/attempts/01/rounds/01/work.brief.md"])
        self.save()
        clone = Path(self.tmp) / "recover"
        self.git("clone", "-qb", "job-demo", self.remote, clone)
        restored = [clone / "workhorse/bin/harness-run", "timing", "--job",
                    clone / self.job_path.relative_to(self.repo), "--data-root", clone / "harness"]
        subprocess.check_output(restored + ["recover"])
        import json
        report = json.loads(subprocess.check_output(restored + ["show"]))
        self.assertEqual(report["outstanding"], [])
        self.assertEqual(report["totals_ms"]["paused"], 0)
        self.assertEqual(report["aggregate_ms"], 0)

    def test_first_push_retry_and_reclone(self):
        command = [self.cmd[0], "timing", "--job", self.job_path, "--data-root",
                   self.repo / "harness"]
        subprocess.check_output(command + ["pause"])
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
                     self.job_path / "timing.json",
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
        self.assertFalse(vendor.git(self.remote, "branch", "--list", "job-demo"))

    def test_single_branch_clone_and_explicit_resume(self):
        original = self.repo
        self.repo = Path(self.tmp) / "shallow"
        vendor.git(original, "clone", "--depth", "1", self.remote.as_uri(), self.repo)
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), b"true\n")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "commit.gpgsign", "false")
        self.git("switch", "-qc", "job-demo")
        job = self.repo / self.job_path.relative_to(original)
        shutil.copytree(self.job_path, job)
        self.cmd[0] = self.repo / "workhorse/bin/harness-run"
        self.cmd[3] = job
        prompt = self.save()
        refspec = "refs/heads/job-demo:refs/heads/job-demo"
        self.assertIn("git fetch origin " + refspec, prompt)
        self.assertEqual(self.git("config", "branch.job-demo.merge"), b"refs/heads/job-demo\n")
        (job / "request.md").write_text("updated")
        self.save()
        resume = Path(self.tmp) / "resume"
        self.git("clone", "--depth", "1", self.remote.as_uri(), resume)
        vendor.git(resume, "fetch", "origin", refspec)
        vendor.git(resume, "switch", "job-demo")
        self.assertEqual((resume / job.relative_to(self.repo) / "request.md").read_text(), "updated")

    def test_dirty_halt_preserves_state_and_index(self):
        self.save()
        self.policy.write_text(self.policy.read_text() + "\nowner edit\n")
        (self.repo / "half.py").write_text("unfinished")
        (self.repo / "staged.py").write_text("local")
        self.git("add", "staged.py")
        (self.job_path / "ignored.csv").touch()
        (self.job_path / "job.md").write_text(support.document({
            "id": self.job_path.name, "branch": "job-demo", "project": "demo", "status": "halted"}))
        (self.job_path / "questions.md").write_text("please advise")
        result = subprocess.run(self.cmd + ["--push"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertIn("verified remote", result.stdout)
        for path in ("HARNESS.md", "half.py", "staged.py", "ignored.csv"):
            self.assertIn(path, result.stderr)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), b"staged.py\n")
        clone = Path(self.tmp) / "recovery"
        self.git("clone", "-qb", "job-demo", self.remote, clone)
        job = clone / self.job_path.relative_to(self.repo)
        self.assertIn("halted", (job / "job.md").read_text())
        self.assertEqual((job / "questions.md").read_text(), "please advise")
        self.assertFalse((job / "ignored.csv").exists())
        self.assertNotIn("owner edit", (clone / "HARNESS.md").read_text())
        for name in ("half.py", "staged.py"):
            self.assertFalse((clone / name).exists())

    def test_remote_default_is_protected_even_with_custom_name(self):
        self.git("push", "-q", "origin", "HEAD:refs/heads/job-demo")
        vendor.git(self.remote, "symbolic-ref", "HEAD", "refs/heads/job-demo")
        before = self.git("rev-parse", "HEAD")
        self.save("default branch")
        self.assertEqual(self.git("rev-parse", "HEAD"), before)
        self.assertEqual(vendor.git(self.remote, "rev-parse", "HEAD"), before)

    def test_upstream_mismatch_and_divergence(self):
        self.git("branch", "--set-upstream-to=origin/main")
        self.save("git branch --unset-upstream")
        self.git("branch", "--unset-upstream")
        self.save()
        other = Path(self.tmp) / "other"
        self.git("clone", "-qb", "job-demo", self.remote, other)
        vendor.git(other, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                   "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "remote")
        vendor.git(other, "push", "origin", "job-demo")
        (self.job_path / "request.md").write_text("local")
        self.save("push failed")
        self.assertEqual(vendor.git(self.remote, "rev-parse", "job-demo"),
                         vendor.git(other, "rev-parse", "HEAD"))

    def test_hook_added_file_stops_push_and_retry(self):
        hook = self.repo / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\necho surprise > extra\ngit add extra\n")
        hook.chmod(0o755)
        self.save("unexpected path")
        hook.unlink()
        self.save("review the unexpected checkpoint commit")
        self.assertFalse(vendor.git(self.remote, "branch", "--list", "job-demo"))

    def test_missing_default_branch_stops_push(self):
        vendor.git(self.remote, "symbolic-ref", "HEAD", "refs/heads/missing")
        self.save("cannot verify origin's default")
        self.assertFalse(vendor.git(self.remote, "branch", "--list", "job-demo"))

    def test_local_partial_save_with_ignored_cache(self):
        self.policy.write_text("Checkpoint policy: local\n")
        self.git("commit", "-qm", "policy", "--", "HARNESS.md")
        (self.job_path / "cache.csv").touch()
        result = subprocess.run(self.cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 4)
        self.assertIn("local checkpoint", result.stdout)
        self.assertIn("cache.csv", result.stderr)
        path = self.job_path.relative_to(self.repo) / "request.md"
        self.assertEqual(self.git("show", "HEAD:" + str(path)), b"start")
        self.assertFalse(vendor.git(self.remote, "branch", "--list", "job-demo"))

    def test_book_checkpoint(self):
        import json
        shutil.copytree(Path(support.REPO) / "types", self.repo / "workhorse/types")
        project = self.project / "project.md"
        project.write_text(project.read_text().replace("verification: []", "").replace("role_models: {}", """role_models: {worker: opus}
verification:
  - {id: api, kind: json, file: api.json, required: true, phases: [review], seconds: 3}"""))
        self.git("add", "workhorse/types", "harness/projects/demo/project.md")
        self.git("commit", "-qm", "configure")
        task = self.job_path / "tasks/001-api"
        task.mkdir(parents=True)
        (task / "task.md").write_text(support.document(dict(id="001-api", type="worker",
                                                          reviewers=[], workspaces=["repo"])))
        state = dict(id=self.job_path.name, project="demo", status="running", branch="job-demo",
                     current_task=None, plan_imported=True, tasks=[dict(id="001-api", status="pending")])
        (self.job_path / "job.md").write_text(support.document(state))
        (self.job_path / "plan.md").write_text(support.document(dict(tasks=state["tasks"])))
        cmd = [self.cmd[0], "book", "--job", self.job_path, "--orchestrator", "claude",
               "--data-root", self.repo / "harness"]
        path = self.job_path / json.loads(subprocess.check_output(cmd))[0]
        self.assertEqual(parse_document(path.read_bytes())["model"], "opus")
        (path.parent / "work.md").write_text(support.document(dict(status="complete", checks=[])))
        result = subprocess.run(cmd, capture_output=True)
        self.assertIn(b"revise", result.stdout)
        self.assertIn(b"outstanding", result.stdout)
        history = path.parent / "verification.json"
        self.assertEqual(json.loads(history.read_text())[0]["outcome"], "blocked")
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.save("push failed")
        hook.unlink()
        (self.repo / "unfinished").touch()
        self.save("outside checkpoint")
        clone = Path(self.tmp) / "restore"
        self.git("clone", "-qb", "job-demo", self.remote, clone)
        for item in (history, path, self.job_path / "job.md"):
            self.assertEqual(item.read_bytes(), (clone / item.relative_to(self.repo)).read_bytes())
        self.assertFalse((clone / "unfinished").exists())

    def test_project_restore(self):
        import json
        from harness_run.project import identity
        launcher = self.cmd[0]
        data = self.repo / "harness"
        shutil.copytree(Path(support.REPO) / "types", self.repo / "workhorse/types")
        task = self.job_path / "tasks/001-api"
        task.mkdir(parents=True)
        row = dict(id="001-api", status="pending")
        (self.job_path / "job.md").write_text(support.document(dict(id=self.job_path.name,
            project="demo", branch="job-demo", tasks=[row], current_task=None,
            plan_imported=True, status="running")))
        (self.job_path / "plan.md").write_text(support.document(dict(tasks=[row])))
        (task / "task.md").write_text(support.document(dict(id="001-api", type="worker",
            reviewers=[dict(name="api", type="reviewer", focus="coverage", provider="same")],
            max_rounds=1, workspaces=["repo"])))
        rules = [dict(job=self.job_path.name, task="001-api", severity="*", mode="delegate",
                      action="*")]
        project = self.project / "project.md"
        config = data / "config.md"
        project.write_text(project.read_text().replace("role_models: {}",
            "role_models: {worker: opus}\nauthority: " + json.dumps(rules)))
        config.write_text(config.read_text().replace("vendored: true",
            "vendored: true\nauthority_pins: " + json.dumps(dict(demo=identity(rules)))))
        self.git("add", "workhorse/types", "harness/config.md", "harness/projects/demo/project.md")
        self.git("commit", "-qm", "owner configuration")

        def call(*args, fail=False):
            result = subprocess.run([launcher, *args, "--job", self.job_path, "--data-root", data],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, int(fail), result.stderr)
            if not fail:
                return json.loads(result.stdout)

        book = ("book", "--orchestrator", "claude")
        amend = dict(action="amend", task="001-api", previous=None, reason="coverage",
                     urgent=False, supersedes="old", replacement="new", rechecks=["api"])
        change = call("project", "--apply", json.dumps(amend))
        path = self.job_path / call(*book)[0]
        self.assertEqual(parse_document(path.read_bytes())["model"], "opus")
        (path.parent / "work.md").write_text(support.document(dict(status="complete",
            applied_amendments=[change["id"]], checks=[dict(command="api", outcome="passed",
            revision="unknown", evidence="work.md")])))
        review = call(*book)[0][:-9] + ".md"
        (self.job_path / review).write_text(support.document(dict(status="complete",
            reviewer="api", verdict="changes", findings=dict(high=1)), "### H1 [high] API"))
        call(*book)
        (path.parent / "decision.md").write_text(support.document(dict(status="complete",
            decision="proceed", rulings=[dict(finding=review + "#H1", action="carry", reason="risk")])))
        call(*book)
        item, = call("project", "--show")["obligations"].values()
        assign = json.dumps(dict(action="assign", id=item["id"], previous=item["revision"],
            reason="gate", condition="API passes", owner="Kim", milestones=["release"], jobs=["next"]))
        call("project", "--apply", assign, fail=True)
        request = call("project", "--show")["pending"][self.job_path.name]["id"]
        old = config.read_text()
        config.write_text(old.replace("vendored: true", "vendored: true\nowner_approval: " + request))
        call("project", "--apply", assign)
        config.write_text(old.replace("vendored: true", "vendored: true\nowner_approvals: [" + request + "]"))
        self.git("commit", "-qm", "retain approval", "--", "harness/config.md")
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.save("push failed")
        hook.unlink()
        (self.repo / "unfinished").touch()
        self.save("outside checkpoint")
        clone = Path(self.tmp) / "restore"
        self.git("clone", "-qb", "job-demo", self.remote, clone)
        restored = clone / launcher.relative_to(self.repo)
        job = clone / self.job_path.relative_to(self.repo)
        subprocess.check_call([restored, "audit", "--job", job])
        state = json.loads(subprocess.check_output([restored, "project", "--job", job,
                            "--data-root", clone / "harness", "--show"]))
        self.assertEqual(state["obligations"][item["id"]]["milestones"], ["release"])
        self.assertEqual(state["decisions"][0], change)
        self.assertFalse((clone / "unfinished").exists())

    def test_ignored_task_evidence_blocks_push(self):
        task = self.job_path / "tasks/001-test"
        task.mkdir(parents=True)
        (task / "result.csv").write_text("evidence")
        before = self.git("rev-parse", "HEAD")
        self.assertNotIn("verified remote", self.save("ignored job evidence"))
        self.assertEqual(before, self.git("rev-parse", "HEAD"))
        self.assertFalse(vendor.git(self.remote, "branch", "--list", "job-demo"))

    def test_joint_checkpoint_and_deletion(self):
        import json
        from harness_run.project import identity
        rules = [dict(job="*", task="001-api", severity="-", mode="delegate", action="amend")]
        project = self.project / "project.md"
        config = self.repo / "harness/config.md"
        config.write_text(config.read_text().replace("vendored: true", "vendored: true\nauthority_pins: "
                          + json.dumps(dict(demo=identity(rules)))))
        project.write_text(project.read_text().replace("role_models: {}",
                           "role_models: {}\nauthority: " + json.dumps(rules)))
        self.git("add", "harness/config.md", "harness/projects/demo/project.md")
        self.git("commit", "-qm", "owner pins")
        other = self.job_path.parent / "other"
        for job in (self.job_path, other):
            task = job / "tasks/001-api"
            task.mkdir(parents=True)
            row = dict(id="001-api", status="pending")
            (task / "task.md").write_text(support.document(dict(id="001-api", reviewers=[])))
            (job / "job.md").write_text(support.document(dict(id=job.name, project="demo",
                branch="job-demo", plan_imported=True, tasks=[row], status="running")))
            (job / "plan.md").write_text(support.document(dict(tasks=[row])))
            proposal = dict(action="amend", task="001-api", reason="coverage", urgent=False,
                            supersedes="old", replacement="new", rechecks=["api"], previous=None)
            subprocess.check_output([self.cmd[0], "project", "--job", job, "--data-root",
                                     config.parent, "--apply", json.dumps(proposal)])
        self.save("include-job")
        self.cmd.extend(["--include-job", other])
        ignored = other / "extra.csv"
        ignored.touch()
        self.save("ignored job evidence")
        ignored.unlink()
        project.write_text(project.read_text() + "\nowner edit\n")
        self.git("check-ignore", "-q", "x.csv")
        (self.repo / ".gitignore").write_text("decisions.md\n")
        self.save("ignored project history")
        (self.repo / ".gitignore").write_text("*.csv\n")
        self.save("outside checkpoint")
        committed = self.git("diff", "--name-only", "HEAD^", "HEAD").decode().splitlines()
        self.assertNotIn("harness/projects/demo/project.md", committed)
        for path in (self.job_path, other):
            self.assertIn(str((path / "job.md").relative_to(self.repo)), committed)
        self.cmd = self.cmd[:-2]
        ignored.touch()
        self.assertNotIn("verified remote", self.save("ignored job evidence"))
        ignored.unlink()
        for name in ("decisions.md", "obligations.md", "project-history.md"):
            (self.project / name).unlink()
        self.save("refusing to delete")
