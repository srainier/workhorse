"""`check-sandbox` (spec sections 8.1, 9.7). The pure check runs on a made-up tree whose
permissions the test sets; the real subcommand runs only under `sandbox-exec`, so it can
never create a probe file in the real ~/.codex or harness repo."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

import support
from harness_run import sandboxcheck


def permissions_ignored():
    """Whether this user can write a file that has no write permission (root can)."""
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "read-only")
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o444))
        try:
            os.close(os.open(path, os.O_WRONLY))
        except PermissionError:
            return False
        return True


PERMISSIONS_IGNORED = permissions_ignored()
NEEDS_PERMISSIONS = "needs file permissions that restrict this user (root ignores them)"
needs_permissions = unittest.skipIf(PERMISSIONS_IGNORED, NEEDS_PERMISSIONS)


class PureCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="harness-check-"))
        self.addCleanup(self.cleanup)
        self.repo = os.path.join(self.tmp, "repo")
        self.root = os.path.join(self.tmp, "data")
        self.home = os.path.join(self.tmp, "home")
        self.codex = os.path.join(self.home, ".codex")
        for path in ("repo/bin/harness-run", "repo/lib/harness_run/a.py",
                     "repo/lib/harness_run/sub/b.py", "data/config.md",
                     "home/.codex/config.toml", "home/.codex/hooks.json", "home/.codex/AGENTS.md",
                     "home/.codex/rules/default.rules"):
            full = os.path.join(self.tmp, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as handle:
                handle.write("x\n")
        os.makedirs(os.path.join(self.root, "runtime"))
        self.writable = os.path.join(self.tmp, "ws")
        os.makedirs(self.writable)
        self.allow([self.writable])
        self.lock_down()

    def allow(self, roots):
        """Rewrite config.md with this `allowed_workspace_roots`; None leaves it out."""
        path = os.path.join(self.root, "config.md")
        fields = {} if roots is None else {"allowed_workspace_roots": roots}
        fields["harness_path"] = self.repo
        mode = os.stat(path).st_mode
        os.chmod(path, 0o644)
        with open(path, "w") as handle:
            handle.write(support.document(fields))
        os.chmod(path, stat.S_IMODE(mode))

    def lock_down(self):
        for top, dirs, files in os.walk(self.tmp, topdown=False):
            if top.startswith(self.writable):
                continue
            for name in files:
                os.chmod(os.path.join(top, name), 0o444)
            os.chmod(top, 0o555)
        os.chmod(self.tmp, 0o755)

    def cleanup(self):
        for top, dirs, files in os.walk(self.tmp):
            os.chmod(top, 0o755)
            for name in files:
                os.chmod(os.path.join(top, name), 0o644)
        shutil.rmtree(self.tmp)

    def check(self, writable=()):
        return sandboxcheck.check_sandbox(self.repo, self.root, self.home, [self.codex], writable)

    def check_apart_from_permissions(self, writable=()):
        """`check`, for tests of something else: where permissions restrict nothing, the
        locked-down tree itself is reported as writable, so those lines are left out."""
        problems = self.check(writable)
        if PERMISSIONS_IGNORED:
            problems = [p for p in problems if not p.startswith("writable: ")]
        return problems

    def snapshot(self):
        found = {}
        for top, dirs, files in os.walk(self.tmp):
            for name in files:
                path = os.path.join(top, name)
                with open(path, "rb") as handle:
                    found[path] = handle.read()
            found[top] = sorted(os.listdir(top))
        return found

    def test_locked_down_passes_and_changes_nothing(self):
        before = self.snapshot()
        problems = self.check([self.writable])
        self.assertEqual(self.snapshot(), before)
        with self.subTest("the locked-down tree passes"):
            if PERMISSIONS_IGNORED:
                self.skipTest(NEEDS_PERMISSIONS)
            self.assertEqual(problems, [])

    @needs_permissions
    def test_each_writable_file_is_named(self):
        for rel in ("repo/bin/harness-run", "repo/lib/harness_run/sub/b.py", "data/config.md",
                    "home/.codex/config.toml", "home/.codex/hooks.json",
                    "home/.codex/AGENTS.md", "home/.codex/rules/default.rules"):
            path = os.path.join(self.tmp, rel)
            with self.subTest(path=rel):
                os.chmod(path, 0o644)
                before = self.snapshot()
                problems = self.check()
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(path, problems[0])
                self.assertEqual(self.snapshot(), before)  # not even appended to
                os.chmod(path, 0o444)

    def test_xcrun_cache_notes(self):
        temp = os.path.join(self.tmp, "usertemp")
        os.makedirs(temp)
        cache = os.path.join(temp, "xcrun_db")
        notes = sandboxcheck.xcrun_cache_notes(temp)  # missing, but creatable
        self.assertEqual(len(notes), 1)
        self.assertIn(cache, notes[0])
        self.assertEqual(os.listdir(temp), [])
        with open(cache, "w") as handle:
            handle.write("db")
        self.assertEqual(len(sandboxcheck.xcrun_cache_notes(temp)), 1)
        with open(cache) as handle:
            self.assertEqual(handle.read(), "db")
        self.assertEqual(sandboxcheck.xcrun_cache_notes(None), [])
        with self.subTest("a locked cache gives no note"):
            if PERMISSIONS_IGNORED:
                self.skipTest(NEEDS_PERMISSIONS)
            os.chmod(cache, 0o444)
            os.chmod(temp, 0o555)
            self.assertEqual(sandboxcheck.xcrun_cache_notes(temp), [])

    @needs_permissions
    def test_each_creatable_directory_is_named_and_probe_removed(self):
        for rel in ("repo", "repo/bin", "repo/lib", "repo/lib/harness_run", "data",
                    "data/runtime", "home/.codex/rules"):
            path = os.path.join(self.tmp, rel)
            with self.subTest(path=rel):
                os.chmod(path, 0o755)
                problems = self.check()
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("created in %s" % path, problems[0])
                self.assertFalse([n for n in os.listdir(path) if "check-sandbox" in n])
                os.chmod(path, 0o555)

    @needs_permissions
    def test_missing_rules_directory_checks_codex_itself(self):
        os.chmod(self.codex, 0o755)
        rules = os.path.join(self.codex, "rules")
        os.chmod(rules, 0o755)
        os.unlink(os.path.join(rules, "default.rules"))
        os.rmdir(rules)
        problems = self.check()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("created in %s" % self.codex, problems[0])

    @needs_permissions
    def test_codex_home_is_probed_even_with_rules(self):
        os.chmod(self.codex, 0o755)
        problems = self.check()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("created in %s" % self.codex, problems[0])

    def test_missing_anchors_fail(self):
        os.chmod(self.root, 0o755)
        os.chmod(os.path.join(self.root, "config.md"), 0o644)
        os.unlink(os.path.join(self.root, "config.md"))
        self.assertIn("missing: %s has no config.md" % self.root, self.check()[0])
        problems = sandboxcheck.check_sandbox(self.repo, os.path.join(self.tmp, "nope"),
                                              self.home, [self.codex])
        self.assertIn("is not a directory", problems[0])
        problems = sandboxcheck.check_sandbox(os.path.join(self.tmp, "norepo"), self.root,
                                              self.home, [self.codex])
        self.assertTrue(any("has no bin/harness-run" in p for p in problems), problems)

    @needs_permissions
    def test_harness_git_directory(self):
        os.chmod(self.repo, 0o755)
        git_dir = os.path.join(self.repo, ".git")
        os.makedirs(os.path.join(git_dir, "hooks"))
        for leaf in ("config", "HEAD"):
            with open(os.path.join(git_dir, leaf), "w") as handle:
                handle.write("x\n")
        self.lock_down()
        self.assertEqual(self.check(), [])
        for path, needle in ((os.path.join(git_dir, "config"), "can be opened for writing"),
                             (os.path.join(git_dir, "hooks"), "created in"),
                             (git_dir, "created in")):
            with self.subTest(path=path):
                os.chmod(path, 0o755 if os.path.isdir(path) else 0o644)
                problems = self.check()
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(path, problems[0])
                self.assertIn(needle, problems[0])
                os.chmod(path, 0o555 if os.path.isdir(path) else 0o444)

    def test_linked_harness_checkout(self):
        """A worktree checkout: its .git file, the entry and the common directory."""
        os.chmod(self.repo, 0o755)
        common = os.path.join(self.tmp, "common")
        entry = os.path.join(common, "worktrees", "repo")
        os.makedirs(os.path.join(common, "hooks"))
        os.makedirs(entry)
        for path, text in ((os.path.join(self.repo, ".git"), "gitdir: %s\n" % entry),
                           (os.path.join(entry, "commondir"), "../..\n"),
                           (os.path.join(common, "config"), "x\n")):
            with open(path, "w") as handle:
                handle.write(text)
        self.lock_down()
        files, directories = sandboxcheck.targets(self.repo, self.root, self.home, [self.codex])
        for path in (os.path.join(self.repo, ".git"), os.path.join(entry, "commondir"),
                     os.path.join(common, "config")):
            self.assertIn(path, files)
        for path in (entry, common, os.path.join(common, "hooks")):
            self.assertIn(path, directories)
        with self.subTest("only a writable .git file is reported"):
            if PERMISSIONS_IGNORED:
                self.skipTest(NEEDS_PERMISSIONS)
            self.assertEqual(self.check(), [])
            os.chmod(os.path.join(self.repo, ".git"), 0o644)
            self.assertIn(os.path.join(self.repo, ".git"), self.check()[0])

    @needs_permissions
    def test_symlinked_config_is_checked_through_the_link(self):
        target = os.path.join(self.writable, "real-config.md")
        with open(target, "w") as handle:
            handle.write("x\n")
        os.chmod(self.root, 0o755)
        config = os.path.join(self.root, "config.md")
        os.chmod(config, 0o644)
        os.unlink(config)
        os.symlink(target, config)
        os.chmod(self.root, 0o555)
        problems = self.check()
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(config, problems[0])

    @needs_permissions
    def test_writable_paths_must_be_writable(self):
        self.allow([self.tmp])
        problems = self.check([self.repo])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("not writable: %s" % self.repo, problems[0])

    def test_writable_paths_must_exist(self):
        self.allow([self.tmp])
        problems = self.check_apart_from_permissions([os.path.join(self.tmp, "nope")])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("does not exist", problems[0])
        file_path = os.path.join(self.writable, "f")
        with open(file_path, "w") as handle:
            handle.write("")
        self.assertEqual(self.check_apart_from_permissions([file_path, self.writable]), [])

    def refused_by_list(self, paths, needle):
        problems = self.check_apart_from_permissions(paths)
        self.assertEqual(len(problems), len(paths), problems)
        for path, problem in zip(paths, problems):
            self.assertTrue(problem.startswith("not allowed: "), problem)
            self.assertIn("allowed_workspace_roots", problem)
            self.assertIn(needle, problem)
            self.assertNotIn("\n", problem)

    def test_writable_inside_a_listed_root(self):
        below = os.path.join(self.writable, "below")
        os.mkdir(below)
        self.assertEqual(self.check_apart_from_permissions([self.writable, below]), [])

    def test_writable_outside_the_listed_roots(self):
        sibling = self.writable + "-evil"
        os.mkdir(sibling)
        self.addCleanup(os.rmdir, sibling)
        os.chmod(self.tmp, 0o755)
        self.refused_by_list([sibling], "not inside any directory")

    def test_unset_empty_and_null_list_allow_nothing(self):
        for roots in (None, [], "null"):
            with self.subTest(roots=roots):
                self.allow(None if roots in (None, "null") else roots)
                if roots == "null":
                    path = os.path.join(self.root, "config.md")
                    os.chmod(path, 0o644)
                    with open(path, "w") as handle:
                        handle.write(support.document({"allowed_workspace_roots": None}))
                    os.chmod(path, 0o444)
                self.refused_by_list([self.writable], "unset or empty")

    def test_malformed_list_allows_nothing(self):
        for roots in (self.writable, [self.writable, "relative"], ["~/src"], [1],
                      [self.writable + "/../ws"]):
            with self.subTest(roots=roots):
                self.allow(roots)
                self.refused_by_list([self.writable], "allowed_workspace_roots")

    def test_symlinks_are_resolved_before_the_list(self):
        outside = os.path.join(self.tmp, "outside")
        inward = os.path.join(self.tmp, "inward")
        os.chmod(self.tmp, 0o755)
        os.mkdir(outside)
        os.symlink(self.writable, inward)
        outward = os.path.join(self.writable, "outward")
        os.symlink(outside, outward)
        self.refused_by_list([outward], "not inside any directory")
        self.assertEqual(self.check_apart_from_permissions([inward]), [])

    def test_a_root_that_is_a_link_is_refused(self):
        link = os.path.join(self.tmp, "rootlink")
        os.symlink(self.writable, link)
        self.allow([link])
        self.refused_by_list([self.writable], "is a symlink")

    def test_list_is_not_read_without_writable(self):
        for roots in (None, [], "not a list"):
            with self.subTest(roots=roots):
                self.allow(roots)
                self.assertEqual(self.check_apart_from_permissions(), [])

    def test_fifo_does_not_hang(self):
        fifo = os.path.join(self.writable, "fifo")
        os.mkfifo(fifo)
        self.check([fifo])  # returns; the result for a FIFO does not matter


DENY_ALL = "(version 1)(allow default)(deny file-write*)"


def sandbox_usable():
    if not os.path.exists("/usr/bin/sandbox-exec"):
        return False
    done = subprocess.run(["/usr/bin/sandbox-exec", "-p", DENY_ALL, "/usr/bin/true"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return done.returncode == 0


class RealSubcommand(support.RootCase):
    def setUp(self):
        super().setUp()
        if not sandbox_usable():
            self.skipTest("sandbox-exec cannot be used here; never run unsandboxed")

    def run_check(self, profile, *extra):
        return self.launcher(
            "check-sandbox", "--data-root", self.root, *extra,
            prefix=["/usr/bin/sandbox-exec", "-p", profile],
        )

    def test_all_writes_denied_passes(self):
        done = self.run_check(DENY_ALL)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "check-sandbox: ok\n")

    def test_writable_data_root_fails(self):
        profile = DENY_ALL + '(allow file-write* (subpath "%s"))' % self.root
        done = self.run_check(profile)
        self.assertEqual(done.returncode, 1)
        self.assertIn("config.md can be opened for writing", done.stderr)
        self.assertIn("created in %s" % self.root, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertFalse([n for n in os.listdir(self.root) if "check-sandbox" in n])

    def test_xcrun_cache_is_a_note_not_a_failure(self):
        from harness_run import anchors
        user_temp = anchors.user_temp_directory()
        cache = os.path.realpath(os.path.join(user_temp or "/nonexistent", "xcrun_db"))
        if not os.path.isfile(cache):
            self.skipTest("no xcrun cache here")
        done = self.run_check(DENY_ALL)
        self.assertNotIn("xcrun", done.stdout)
        # Only opened for appending, never written (see PureCheck for the content check).
        profile = DENY_ALL + '(allow file-write* (literal "%s"))' % cache
        done = self.run_check(profile)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("note: this session can write the xcrun cache", done.stdout)
        self.assertTrue(done.stdout.endswith("check-sandbox: ok\n"))

    def test_writable_option(self):
        work = os.path.join(self.tmp, "ws")
        os.makedirs(work)
        self.write(os.path.join(self.root, "config.md"),
                   support.document({"allowed_workspace_roots": [work]}))
        done = self.run_check(DENY_ALL, "--writable", work)
        self.assertEqual(done.returncode, 1)
        self.assertIn("not writable: %s" % work, done.stderr)
        profile = DENY_ALL + '(allow file-write* (subpath "%s"))' % work
        done = self.run_check(profile, "--writable", work)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(os.listdir(work), [])
