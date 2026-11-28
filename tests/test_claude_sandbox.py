"""What keeps a Claude CLI run's shell away from the launcher and the CLIs' configuration
when its temp directory is redirected: the deny list of every Claude run and the check of
`<base>/claude-<uid>` (spec sections 9.2, 9.6). A stand-in base directory is used; the
real /tmp/claude-<uid> is never touched."""
import json
import os
from unittest import mock

import launchsupport as L
from harness_run import commands, paths
from harness_run.errors import LaunchRefusal

KINDS = ("work", "review", "decide")


def settings(plan):
    return json.loads(plan.argv[plan.argv.index("--settings") + 1])["sandbox"]["filesystem"]


class Case(L.ScratchCase):
    def setUp(self):
        super().setUp()
        self.ws = self.add_workspace("ws", self.git_repo("ws"))
        self.task(workspaces=["ws"])
        self.temp_base = os.path.join(self.base, "tmpbase")
        os.mkdir(self.temp_base)
        patcher = mock.patch.object(commands, "CLAUDE_TEMP_BASE", self.temp_base)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.temp = os.path.join(self.temp_base, "claude-%d" % os.getuid())

    def plan(self, kind="review", provider="claude"):
        return self.prepare(self.brief(kind, provider))


class DenyList(Case):
    def expected(self, plan):
        home = L.HOME
        paths = [os.path.join(home, name) for name in
                 (".claude", ".codex", ".claude.json", "Library", ".zshenv", ".zprofile",
                  ".zshrc", ".zlogin", ".gitconfig", ".config", ".local")]
        paths += [L.REPO, os.path.join(self.root, "config.md"),
                  os.path.join(self.root, "context"), os.path.join(self.root, "types"),
                  os.path.join(self.root, "claude-orchestrator.json"), plan.private_dir,
                  os.path.join(self.base, "clis")]
        paths += list(self.clis.values())
        return paths

    def test_every_claude_run_denies_the_protected_paths(self):
        for kind in KINDS:
            plan = self.plan(kind)
            denied = settings(plan)["denyWrite"]
            for path in self.expected(plan):
                with self.subTest(kind=kind, path=path):
                    self.assertIn(path, denied)
            self.assertEqual(len(denied), len(set(denied)))

    def test_no_deny_takes_away_a_grant(self):
        for kind in KINDS:
            plan = self.plan(kind)
            writable = [path for path, _ in plan.grants] + [plan.work_dir, plan.claude_temp]
            for denied in settings(plan)["denyWrite"]:
                for root in writable:
                    with self.subTest(kind=kind, denied=denied, root=root):
                        if denied in plan.protected:  # git protections lie inside grants
                            self.assertFalse(paths.is_within(root, denied))
                        else:
                            self.assertFalse(paths.overlaps(denied, root))

    def test_projects_is_denied_unless_the_run_writes_job_files(self):
        projects = os.path.join(self.root, "projects")
        for kind in ("review", "decide"):
            fs = settings(self.plan(kind))
            self.assertIn(projects, fs["denyWrite"])
            self.assertNotIn("allowWrite", fs)
        work = settings(self.plan("work"))
        self.assertNotIn(projects, work["denyWrite"])
        self.assertIn(self.ws + "/.git/hooks", work["denyWrite"])
        self.assertIn(os.path.join(self.task_dir, "output"), work["allowWrite"])

    def test_linked_config_and_harness_path_are_denied_with_their_targets(self):
        other = os.path.join(self.base, "other-harness")
        os.mkdir(other)
        target = os.path.join(self.base, "dotfiles", "config.md")
        config = self.config(harness_path=other)
        os.makedirs(os.path.dirname(target))
        os.rename(config, target)
        os.symlink(target, config)
        denied = settings(self.plan())["denyWrite"]
        for path in (other, config, target):
            self.assertIn(path, denied)

    def test_a_pattern_character_is_refused(self):
        odd = os.path.join(self.base, "odd[1]", "bin", "claude")
        self.write(odd, "#!/bin/sh\nexit 0\n")
        os.chmod(odd, 0o755)
        self.config(clis=dict(self.clis, claude=odd))
        self.assertRefusedWith("reads as a pattern", self.brief("review", "claude"))
        self.plan("review", "codex")  # Codex runs take no deny list

    def test_codex_runs_are_unchanged(self):
        plan = self.plan("review", "codex")
        self.assertIsNone(plan.claude_temp)
        self.assertNotIn("denyWrite", " ".join(plan.argv))


class TempDirectory(Case):
    def test_missing_is_accepted_then_created_private(self):
        plan = self.plan()
        self.assertEqual(plan.claude_temp, self.temp)
        self.assertIn(self.temp, plan.effective_roots)
        self.assertFalse(os.path.lexists(self.temp))  # planning changes nothing
        commands.create_run_directories(plan)
        self.assertEqual(os.lstat(self.temp).st_mode & 0o7777, 0o700)
        commands.final_check(plan)

    def test_good_directory_is_accepted(self):
        os.mkdir(self.temp, 0o700)
        for kind in KINDS:
            self.plan(kind)

    def test_link_is_refused_for_every_kind(self):
        victim = os.path.join(self.base, "victim")
        os.mkdir(victim, 0o700)
        for target in (victim, os.path.join(self.base, "dangling"), L.HOME):
            os.symlink(target, self.temp)
            for kind in KINDS:
                with self.subTest(kind=kind, target=target):
                    error = self.assertRefusedWith("is a symlink", self.brief(kind, "claude"))
                    self.assertIsInstance(error, LaunchRefusal)
                    self.assertEqual(error.category, "refused")
            os.unlink(self.temp)

    def test_file_is_refused(self):
        self.write(self.temp, "x")
        self.assertRefusedWith("is not a directory", self.brief("review", "claude"))

    def test_wrong_mode_is_refused(self):
        os.mkdir(self.temp)
        for mode in (0o755, 0o770, 0o600, 0o1700):
            os.chmod(self.temp, mode)
            with self.subTest(mode=oct(mode)):
                self.assertRefusedWith("not 0700", self.brief("review", "claude"))
        os.chmod(self.temp, 0o700)

    def test_wrong_owner_is_refused(self):
        os.mkdir(self.temp, 0o700)
        with self.assertRaises(LaunchRefusal) as caught:
            commands.check_claude_temp(self.temp, os.getuid() + 1)
        self.assertIn("owned by another user", str(caught.exception))

    def test_codex_runs_ignore_it(self):
        os.symlink(self.base, self.temp)
        self.plan("review", "codex")

    def test_final_check_catches_a_later_swap(self):
        os.mkdir(self.temp, 0o700)
        plan = self.plan()
        commands.create_run_directories(plan)
        commands.final_check(plan)
        os.rmdir(self.temp)
        with self.assertRaises(LaunchRefusal):
            commands.final_check(plan)
        os.symlink(self.base, self.temp)
        with self.assertRaises(LaunchRefusal) as caught:
            commands.final_check(plan)
        self.assertIn("is a symlink", str(caught.exception))

    def test_a_link_planted_before_creation_is_not_followed(self):
        plan = self.plan()
        victim = os.path.join(self.base, "victim")
        os.symlink(victim, self.temp)
        commands.create_run_directories(plan)
        self.assertFalse(os.path.exists(victim))
        with self.assertRaises(LaunchRefusal):
            commands.final_check(plan)
