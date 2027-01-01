"""Command construction for CLI runs: every provider and kind, `default` handling,
private/ placement and forbidden flags (spec sections 3.1, 8.3, 8.4, 9.2-9.4)."""
import json
import os
from unittest import mock

import launchsupport as L
from harness_run import commands
from harness_run.errors import AlreadyExists, HarnessError

KINDS = ("work", "review", "decide")
PROVIDERS = ("claude", "codex")


def after(argv, flag):
    return argv[argv.index(flag) + 1]


class EveryProviderAndKind(L.ScratchCase):
    def setUp(self):
        super().setUp()
        self.ws = self.add_workspace("ws", self.git_repo("ws"))
        self.task(workspaces=["ws"])

    def plans(self, **fields):
        for kind in KINDS:
            for provider in PROVIDERS:
                yield kind, provider, self.prepare(self.brief(kind, provider, **fields))

    def test_working_directory_and_run_directories(self):
        for kind, provider, plan in self.plans():
            with self.subTest(kind=kind, provider=provider):
                run = os.path.join(self.root, "runtime", "20261127-120000-0000abcd")
                self.assertEqual(plan.run_dir, run)
                self.assertEqual(plan.cwd, os.path.join(run, "work"))
                self.assertEqual(plan.work_dir, plan.cwd)
                self.assertEqual(plan.private_dir, os.path.join(run, "private"))
                self.assertEqual(plan.dirs_to_create, [
                    os.path.join(self.root, "runtime"), run, plan.work_dir, plan.private_dir])
                self.assertNotIn("stage", "".join(plan.dirs_to_create))

    def test_private_is_outside_every_writable_root(self):
        for kind, provider, plan in self.plans():
            with self.subTest(kind=kind, provider=provider):
                private = plan.private_dir
                self.assertNotEqual(plan.cwd, private)
                self.assertIn(plan.work_dir, plan.effective_roots)
                if provider == "claude":
                    self.assertIn(commands.claude_temp_directory(), plan.effective_roots)
                for root in plan.effective_roots:
                    self.assertFalse(commands.overlaps(root, private), root)
                for temp in L.anchors.temp_directories():
                    self.assertFalse(commands.overlaps(temp, private), temp)
                if provider == "codex":
                    out = after(plan.argv, "-o")
                    self.assertEqual(out, os.path.join(private, "response.md"))
                    self.assertEqual(plan.response_file, out)
                else:
                    # Settings are inline JSON: no settings file at all.
                    settings = after(plan.argv, "--settings")
                    self.assertTrue(settings.startswith("{"))
                    json.loads(settings)
                    self.assertIsNone(plan.response_file)
                for path in plan.argv:
                    if path.startswith(self.root + "/runtime"):
                        self.assertTrue(path.startswith(private) or path == plan.work_dir, path)

    def test_no_forbidden_flag_anywhere(self):
        for kind in KINDS:
            for provider in PROVIDERS:
                model = {"claude": "opus", "codex": "gpt-6.2-sol"}[provider]
                for fields in ({}, {"model": model, "effort": "high"}):
                    plan = self.prepare(self.brief(kind, provider, **fields))
                    with self.subTest(kind=kind, provider=provider, fields=fields):
                        self.assertEqual(commands.forbidden_in(plan.argv), [])
                        joined = "\n".join(plan.argv)
                        self.assertNotIn("--dangerously", joined)
                        self.assertNotIn("danger-full-access", joined)
        self.assertEqual(commands.forbidden_in(["x", "--dangerously-skip-permissions"]),
                         ["--dangerously-skip-permissions"])
        self.assertEqual(commands.forbidden_in(["-c", 'sandbox_mode="danger-full-access"']),
                         ['sandbox_mode="danger-full-access"'])

    def test_default_model_and_effort_add_no_flag(self):
        for kind, provider, plan in self.plans():
            with self.subTest(kind=kind, provider=provider):
                for flag in ("--model", "-m", "--effort"):
                    self.assertNotIn(flag, plan.argv)
                self.assertFalse([a for a in plan.argv if "model_reasoning_effort" in a])

    def test_model_and_effort_flags(self):
        claude = self.prepare(self.brief("review", "claude", model="opus", effort="max"))
        self.assertEqual(after(claude.argv, "--model"), "opus")
        self.assertEqual(after(claude.argv, "--effort"), "max")
        codex = self.prepare(self.brief("decide", "codex", model="gpt-6.2-sol", effort="ultra"))
        self.assertEqual(after(codex.argv, "-m"), "gpt-6.2-sol")
        self.assertIn('model_reasoning_effort="ultra"', codex.argv)
        self.assertEqual(codex.argv[-1], "-")

    def test_streaming_and_isolation_flags(self):
        for kind, provider, plan in self.plans():
            with self.subTest(kind=kind, provider=provider):
                argv = plan.argv
                self.assertEqual(argv[0], self.clis[provider])
                self.assertNotIn("--mcp-config", argv)
                if provider == "claude":
                    self.assertEqual(argv[1], "-p")
                    self.assertEqual(after(argv, "--output-format"), "stream-json")
                    self.assertIn("--verbose", argv)
                    self.assertIn("--no-session-persistence", argv)
                    self.assertEqual(after(argv, "--setting-sources"), "")
                    self.assertIn("--strict-mcp-config", argv)
                    settings = json.loads(after(argv, "--settings"))
                    self.assertNotIn("hooks", settings)
                    sandbox = settings["sandbox"]
                    self.assertIs(sandbox["enabled"], True)
                    self.assertIs(sandbox["failIfUnavailable"], True)
                    self.assertIs(sandbox["allowUnsandboxedCommands"], False)
                else:
                    self.assertEqual(argv[1:4], ["-a", "never", "exec"])
                    for flag in ("--ignore-user-config", "--ignore-rules", "--ephemeral",
                                 "--skip-git-repo-check", "--json"):
                        self.assertIn(flag, argv)
                    self.assertIn("features.apps=false", argv)
                    self.assertIn("features.hooks=false", argv)
                    self.assertIn('web_search="disabled"', argv)
                    self.assertIn("features.image_generation=false", argv)
                    self.assertIn("features.plugins=false", argv)
                    self.assertEqual(after(argv, "-C"), plan.work_dir)
                    self.assertEqual(argv[-1], "-")

    def test_review_and_decide_are_read_only(self):
        for kind in ("review", "decide"):
            claude = self.prepare(self.brief(kind, "claude"))
            self.assertEqual(after(claude.argv, "--permission-mode"), "dontAsk")
            self.assertEqual(after(claude.argv, "--tools"), "Read,Grep,Glob,Bash")
            self.assertFalse([a for a in claude.argv if a.startswith(("Edit", "Write"))])
            filesystem = json.loads(after(claude.argv, "--settings"))["sandbox"]["filesystem"]
            self.assertEqual(list(filesystem), ["denyWrite"])  # nothing granted
            self.assertEqual(claude.grants, [])
            self.assertEqual(claude.output_mode, "return")
            codex = self.prepare(self.brief(kind, "codex"))
            self.assertEqual(after(codex.argv, "-s"), "read-only")
            self.assertFalse([a for a in codex.argv if "permissions" in a])
            self.assertEqual(codex.grants, [])
            self.assertIn("You cannot write or change any file", codex.stdin)
            self.assertNotIn("Everything you produce must be written", codex.stdin)

    def test_claude_work_command(self):
        plan = self.prepare(self.brief("work", "claude"))
        argv = plan.argv
        self.assertEqual(after(argv, "--permission-mode"), "acceptEdits")
        self.assertEqual(after(argv, "--permission-prompts"), "none")
        self.assertEqual(after(argv, "--tools"), "Read,Grep,Glob,Bash,Edit,Write")
        output_dir = os.path.join(self.task_dir, "output")
        output = os.path.join(self.task_dir, L.ROUND, "work.md")
        self.assertIn("Edit(/%s/**)" % output_dir, argv)
        self.assertIn("Edit(/%s)" % output, argv)
        self.assertIn("Edit(/%s/**)" % self.ws, argv)
        self.assertFalse([a for a in argv if a.startswith("Edit(") and ".git" in a])
        fs = json.loads(after(argv, "--settings"))["sandbox"]["filesystem"]
        self.assertEqual(fs["allowWrite"], [output_dir, output, self.ws, self.ws + "/.git"])
        for leaf in ("hooks", "config", "commondir", "config.worktree"):
            self.assertIn(self.ws + "/.git/" + leaf, fs["denyWrite"])
        self.assertIn("Everything you produce must be written", plan.stdin)

    def test_codex_work_command(self):
        plan = self.prepare(self.brief("work", "codex"))
        argv = plan.argv
        self.assertNotIn("-s", argv)
        self.assertNotIn("workspace-write", " ".join(argv))
        self.assertNotIn("writable_roots", " ".join(argv))
        self.assertEqual(plan.sandbox_args[:2], ["-c", 'default_permissions="harness"'])
        table = plan.sandbox_args[3]
        self.assertTrue(table.startswith("permissions.harness.filesystem={"))
        self.assertIn('":minimal"="read","/"="read","%s"="write"' % plan.work_dir, table)
        self.assertIn('"%s/.git"="write"' % self.ws, table)
        self.assertIn('"%s/.git/hooks"="read"' % self.ws, table)
        self.assertNotIn('"deny"', table)
        for arg in plan.sandbox_args:
            self.assertIn(arg, argv)
        self.assertLess(argv.index("exec"), argv.index(plan.sandbox_args[1]))

    def test_prompt(self):
        plan = self.prepare(self.brief("review", "claude"))
        brief = os.path.join(self.task_dir, L.ROUND, "reviews", "review.brief.md")
        self.assertTrue(plan.stdin.startswith(
            "You are a run in a file-based agent harness. Read `%s`" % brief))
        self.assertIn("`harness:` = `%s`" % L.REPO, plan.stdin)
        self.assertIn("`data:` = `%s`" % self.root, plan.stdin)
        self.assertIn(self.project_dir, plan.stdin)
        self.assertNotIn("{{", plan.stdin)
        self.assertNotIn("<!--", plan.stdin)
        self.assertIn("halt_reason: needs-human", plan.stdin)

    def test_prompt_uses_config_harness_path(self):
        self.config(harness_path="/Users/nobody/harness")
        plan = self.prepare(self.brief("review", "claude"))
        self.assertIn("`harness:` = `/Users/nobody/harness`", plan.stdin)

    def test_format_command(self):
        plan = self.prepare(self.brief("review", "claude"))
        text = commands.format_command(plan)
        self.assertIn("cwd: %s\n" % plan.cwd, text)
        self.assertIn("--setting-sources ''", text)
        self.assertIn("env: HOME=", text)

    def test_output_already_exists(self):
        for kind in KINDS:
            brief = self.brief(kind, "claude")
            output = brief.replace(".brief.md", ".md")
            self.write(output, "x")
            with self.assertRaises(AlreadyExists):
                self.prepare(brief)
            os.unlink(output)

    def test_output_mode_must_match_kind(self):
        self.assertRefusedWith("output_mode", self.brief("work", "claude", output_mode="return"))
        self.assertRefusedWith("output_mode", self.brief("review", "codex", output_mode="write"))


class RunDirectories(L.ScratchCase):
    def test_create_and_refuse_existing(self):
        plan = self.prepare(self.brief("work", "codex"))
        output_dir = os.path.join(self.task_dir, "output")
        self.assertEqual(plan.job_dirs_to_create, [output_dir])
        commands.create_run_directories(plan)
        for path in (plan.work_dir, plan.private_dir, output_dir):
            self.assertTrue(os.path.isdir(path))
        self.assertEqual(sorted(os.listdir(plan.run_dir)), ["private", "work"])
        self.assertEqual(os.listdir(plan.work_dir), [])
        with self.assertRaises(HarnessError):
            commands.create_run_directories(plan)
        with self.assertRaises(HarnessError):  # the plan itself sees the run directory
            self.prepare(self.brief("work", "codex"))

    def test_runtime_symlink_refused(self):
        os.makedirs(os.path.join(self.base, "elsewhere"))
        os.symlink(os.path.join(self.base, "elsewhere"), os.path.join(self.root, "runtime"))
        self.assertRefusedWith("symlinked", self.brief("review", "claude"))

    def test_final_check_sees_swaps(self):
        ws = self.add_workspace("ws", self.git_repo("ws"))
        self.task(workspaces=["ws"])
        # The final check needs Claude's temp directory to exist: use one of the test's
        # own, not whatever /tmp/claude-<uid> the machine happens to have.
        patch = mock.patch.object(commands, "CLAUDE_TEMP_BASE", self.base)
        patch.start()
        self.addCleanup(patch.stop)
        os.mkdir(commands.claude_temp_directory(), 0o700)
        plan = self.prepare(self.brief("work", "claude"))
        commands.final_check(plan)
        os.rename(ws, ws + ".orig")
        os.symlink(ws + ".orig", ws)
        with self.assertRaises(HarnessError):
            commands.final_check(plan)
        os.unlink(ws)
        os.rename(ws + ".orig", ws)
        commands.final_check(plan)
        os.symlink("/etc/passwd", os.path.join(ws, ".git", "config.worktree"))
        with self.assertRaises(HarnessError):
            commands.final_check(plan)
        os.unlink(os.path.join(ws, ".git", "config.worktree"))
        self.write(plan.output_path, "x")
        with self.assertRaises(AlreadyExists):
            commands.final_check(plan)


class Toml(L.ScratchCase):
    def test_toml_string_escaping(self):
        self.assertEqual(commands.toml_string('a"b\\c'), '"a\\"b\\\\c"')
        with self.assertRaises(HarnessError):
            commands.toml_string("a\nb")

    def test_granted_and_protected_conflict(self):
        with self.assertRaises(HarnessError):
            commands.codex_permissions("/w", [("/a", "x")], ["/a"])
