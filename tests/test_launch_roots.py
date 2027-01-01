"""Writable roots and their refusals, git directories and crafted .git files
(spec sections 9.3, 9.6). Pure checks get made-up protected paths; the rest use a real
fixture tree under ~/harness-cli-scratch/tests/."""
import os
import tempfile

import launchsupport as L
from harness_run import anchors, commands, gitdirs, roots
from harness_run.errors import HarnessError, LaunchRefusal

FAKE = roots.Protected(
    home="/Users/u", launcher=("/Users/u/src/harness", "/Users/u/src/harness/.git"),
    data_root="/Users/u/.harness", claude_dir="/Users/u/.claude",
    codex_dir="/Users/u/.codex", library="/Users/u/Library",
    temps=("/private/tmp", "/private/var/folders"),
    cli_paths=("/Users/u/tools/bin/claude",), path_dirs=("/Users/u/bin",),
)
RUN_WORK = "/Users/u/.harness/runtime/r1/work"
JOB_OUT = "/Users/u/.harness/projects/p/jobs/j/tasks/t/output"


class PureRefusals(L.unittest.TestCase):
    def refused(self, root, role=roots.WORKSPACE, needle=""):
        with self.assertRaises(LaunchRefusal) as caught:
            roots.check_root(root, role, FAKE, (RUN_WORK, JOB_OUT))
        message = str(caught.exception)
        self.assertIn(root, message)
        self.assertIn("refused as a writable root", message)
        self.assertIn(needle, message)
        self.assertIn(";", message)  # what to do

    def test_allowed(self):
        roots.check_root("/Users/u/src/api", roots.WORKSPACE, FAKE)
        roots.check_root("/Users/u/src/api/.git", roots.GIT, FAKE)
        roots.check_root(JOB_OUT, roots.JOB, FAKE, (JOB_OUT,))
        roots.check_root(RUN_WORK, roots.WORK_DIR, FAKE, (RUN_WORK,))

    def test_home(self):
        self.refused("/Users/u", needle="home")
        self.refused("/Users", needle="home")
        self.refused("/", needle="home")
        self.refused("/USERS/U", needle="home")

    def test_launcher(self):
        for path in ("/Users/u/src/harness", "/Users/u/src/harness/lib",
                     "/Users/u/src/harness/.git/worktrees/x", "/Users/u/src",
                     "/users/U/Src/Harness"):
            self.refused(path, needle="launcher")
        self.refused("/Users/u/src/harness/.git", roots.GIT, "launcher")
        self.refused("/Users/u/src/harness", roots.JOB, "launcher")

    def test_claude_and_codex_config(self):
        self.refused("/Users/u/.codex", needle="~/.codex")
        self.refused("/Users/u/.codex/rules", roots.JOB, "~/.codex")
        self.refused("/Users/u/.claude/x", roots.GIT, "~/.claude")

    def test_data_root(self):
        self.refused("/Users/u/.harness", roots.JOB, "data root")
        self.refused("/Users/u/.harness/projects", roots.JOB, "inside the data root")
        self.refused("/Users/u/.harness/projects/p/jobs/j", roots.JOB, "inside the data root")
        self.refused("/Users/u/.harness/runtime/r1", roots.WORK_DIR, "inside the data root")
        self.refused("/Users/u/.harness/runtime/r1/private", roots.JOB, "inside the data root")
        self.refused("/Users/u/.harness/runtime/r2/work", roots.WORK_DIR, "inside the data root")
        self.refused(JOB_OUT, roots.WORKSPACE, "inside the data root")
        self.refused(JOB_OUT + "/sub", roots.JOB, "inside the data root")

    def test_workspace_only_rules(self):
        self.refused("/Users/u/.local/src", needle="hidden directory")
        self.refused("/Users/u/.config", roots.GIT, "hidden directory")
        self.refused("/Users/u/Library/x", needle="Library")
        self.refused("/private/tmp/ws", needle="temporary")
        self.refused("/private/var/folders/ab/T/ws", needle="temporary")
        self.refused("/private", needle="temporary")
        self.refused("/Users/u/tools", needle="CLI executable")
        self.refused("/Users/u/bin", needle="PATH directory")

    def test_cli_inside_writable_root(self):
        with self.assertRaises(LaunchRefusal):
            roots.check_cli_outside(["/Users/u/src/api/bin/claude"], ["/Users/u/src/api"])
        roots.check_cli_outside(["/Users/u/tools/bin/claude"], ["/Users/u/src/api"])


class WorkspaceRoots(L.ScratchCase):
    def work(self, *names):
        self.task(workspaces=list(names))
        return self.brief("work", "codex")

    def test_ordinary_repo(self):
        ws = self.add_workspace("ws", self.git_repo())
        plan = self.prepare(self.work("ws"))
        self.assertIn((ws, roots.WORKSPACE), plan.grants)
        self.assertIn((ws + "/.git", roots.GIT), plan.grants)
        for leaf in ("hooks", "config", "commondir", "config.worktree"):
            self.assertIn(ws + "/.git/" + leaf, plan.protected)

    def test_linked_worktree_and_other_worktrees(self):
        main = self.git_repo("main")
        side = self.worktree(main, "side")
        wt = self.add_workspace("wt", self.worktree(main, "wt"))
        plan = self.prepare(self.work("wt"))
        common = main + "/.git"
        granted = [p for p, _ in plan.grants]
        for path in (wt, common + "/worktrees/wt", common + "/objects", common + "/refs",
                     common + "/logs"):
            self.assertIn(path, granted)
        self.assertNotIn(common, granted)
        self.assertNotIn(main, granted)
        for path in (wt + "/.git", common + "/hooks", common + "/config",
                     common + "/worktrees/wt/commondir", common + "/worktrees/wt/gitdir",
                     common + "/worktrees/wt/config.worktree"):
            self.assertIn(path, plan.protected)
        # The repo itself as a workspace protects every other worktree's pointers.
        self.add_workspace("main", main)
        plan = self.prepare(self.work("main"))
        for name in ("side", "wt"):
            for leaf in ("commondir", "gitdir", "config.worktree"):
                self.assertIn("%s/worktrees/%s/%s" % (common, name, leaf), plan.protected)
        self.assertTrue(side)

    def test_sqlite_and_folder(self):
        db = os.path.join(self.base, "dbdir", "app.sqlite")
        self.write(db, "")
        self.add_workspace("db", db, "sqlite")
        folder = os.path.join(self.base, "notes")
        os.makedirs(folder)
        self.add_workspace("notes", folder, "folder")
        plan = self.prepare(self.work("db", "notes"))
        self.assertIn((os.path.dirname(db), roots.WORKSPACE), plan.grants)
        self.assertIn((folder, roots.WORKSPACE), plan.grants)

    def test_folder_with_git_must_be_kind_git(self):
        self.add_workspace("ws", self.git_repo(), "folder")
        self.assertRefusedWith("set its kind to git", self.work("ws"))

    def test_file_at_a_repo_root(self):
        repo = self.git_repo()
        db = self.write(os.path.join(repo, "app.sqlite"), "")
        self.add_workspace("db", db, "sqlite")
        self.assertRefusedWith("move the file out of the repo's root", self.work("db"))

    def test_missing_workspace_and_unknown_name(self):
        self.add_workspace("gone", os.path.join(self.base, "gone"), "folder")
        self.assertRefusedWith("does not exist", self.work("gone"))
        self.assertRefusedWith("no entry", self.work("nope"))

    def test_kind_must_be_known(self):
        folder = os.path.join(self.base, "f")
        os.makedirs(folder)
        self.add_workspace("f", folder, "weird")
        self.assertRefusedWith("kind", self.work("f"))

    def test_symlinked_workspace_is_resolved_and_checked(self):
        real = self.git_repo()
        link = os.path.join(self.base, "link")
        os.symlink(real, link)
        self.add_workspace("ws", link)
        plan = self.prepare(self.work("ws"))
        self.assertIn((real, roots.WORKSPACE), plan.grants)
        # A link to the launcher's repo is refused after realpath.
        os.symlink(L.REPO, os.path.join(self.base, "harness-link"))
        self.add_workspace("h", os.path.join(self.base, "harness-link"))
        self.assertRefusedWith("launcher", self.work("h"))

    def test_workspace_at_protected_places(self):
        home = L.HOME
        live = "/Users/shane/air/harness"
        cases = [
            (L.REPO, "launcher"),
            # A checkout directly in home: its parent is home, which is refused as such.
            (os.path.dirname(L.REPO), "home" if os.path.dirname(L.REPO) == home
             else "launcher"),
            (home, "home"),
            (os.path.join(home, ".codex"), "~/.codex"),
            (os.path.join(home, ".claude"), "~/.claude"),
            (self.root, "data root"),
            (self.project_dir, "data root"),
            (os.path.join(self.root, "runtime"), "data root"),
        ]
        # The live checkout counts only when this checkout is a worktree of it (not in a
        # copy of the workspace).
        if os.path.isdir(live) and any(
                L.roots.overlaps(live, p) for p in anchors.launcher_paths(L.REPO)[1:]):
            cases.append((live, "launcher"))
        for path, needle in cases:
            if not os.path.isdir(path):
                os.makedirs(path)
            with self.subTest(path=path):
                self.workspaces = []
                self.add_workspace("x", path, "folder" if path != L.REPO else "git")
                self.assertRefusedWith(needle, self.work("x"))

    def test_workspace_in_temp(self):
        temp = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, temp)
        self.add_workspace("t", temp, "folder")
        self.assertRefusedWith("temporary", self.work("t"))

    def test_workspace_containing_a_cli(self):
        self.add_workspace("b", self.bin, "folder")
        self.assertRefusedWith("CLI executable", self.work("b"))

    def test_workspace_containing_a_path_directory(self):
        folder = os.path.join(self.base, "tools")
        os.makedirs(os.path.join(folder, "bin"))
        self.add_workspace("t", folder, "folder")
        brief = self.work("t")
        environ = {"PATH": os.path.join(folder, "bin") + ":/usr/bin:/bin"}
        self.assertRefusedWith("PATH directory", brief, environ=environ)
        self.prepare(brief, no_path_lookup=True, environ=environ)

    def test_workspace_path_injection(self):
        for name in ("a b", "a,b", "a*", "a(b)", 'a"b', "a]b", "a:b", "a\\b"):
            with self.subTest(name=name):
                path = os.path.join(self.base, name)
                os.makedirs(path, exist_ok=True)
                self.workspaces = []
                self.add_workspace("x", path, "folder")
                self.assertRefusedWith("characters", self.work("x"))
        self.workspaces = []
        self.add_workspace("x", "relative/path", "folder")
        self.assertRefusedWith("absolute", self.work("x"))
        self.workspaces = []
        self.add_workspace("x", "/a/../b", "folder")
        self.assertRefusedWith("(/a/../b): does not exist", self.work("x"))
        # An existing path with .. is resolved first; the grant is the real directory.
        for name in ("a", "b"):
            os.makedirs(os.path.join(self.base, name), exist_ok=True)
        self.workspaces = []
        self.add_workspace("x", self.base + "/a/../b", "folder")
        plan = self.prepare(self.work("x"))
        self.assertIn((self.base + "/b", roots.WORKSPACE), plan.grants)

    def test_protected_path_injection(self):
        """A worktree entry whose name has a space: only its protected paths carry it."""
        ws = self.add_workspace("ws", self.git_repo())
        brief = self.work("ws")
        # Made just before prepare: git's background maintenance may prune a hand-made entry.
        entry = os.path.join(ws, ".git", "worktrees", "a b")
        os.makedirs(entry)
        self.write(os.path.join(entry, "locked"), "")  # git worktree prune skips locked entries
        self.assertRefusedWith("protected path %s/commondir: has characters" % entry, brief)
        L.shutil.rmtree(entry)
        self.prepare(brief)

    def granted(self, plan):
        paths = [p for p, _ in plan.grants]
        self.assertEqual(len(paths), len(set(paths)), paths)
        return paths

    def test_shared_grants_are_granted_once(self):
        ws = self.git_repo()
        self.add_workspace("a", ws)
        self.add_workspace("b", ws)
        self.assertIn(ws, self.granted(self.prepare(self.work("a", "b"))))
        # Two linked worktrees of one repo share <common>/objects, refs and logs.
        main = self.git_repo("main")
        self.add_workspace("w1", self.worktree(main, "w1"))
        self.add_workspace("w2", self.worktree(main, "w2"))
        plan = self.prepare(self.work("w1", "w2"))
        self.assertIn(main + "/.git/objects", self.granted(plan))
        for name in ("w1", "w2"):
            self.assertIn(main + "/.git/worktrees/%s/gitdir" % name, plan.protected)
        # Two sqlite files in one directory, and a folder workspace for that directory.
        folder = os.path.join(self.base, "dbs")
        for name in ("one", "two"):
            self.write(os.path.join(folder, name + ".sqlite"), "")
            self.add_workspace(name, os.path.join(folder, name + ".sqlite"), "sqlite")
        self.add_workspace("dbs", folder, "folder")
        plan = self.prepare(self.work("one", "two", "dbs"))
        self.assertEqual(self.granted(plan).count(folder), 1)

    def test_granted_and_protected_for_another_workspace(self):
        ws, common, _ = CraftedGitFiles.make_fake_worktree(self)
        os.makedirs(common + "/hooks")
        self.add_workspace("ws", ws)
        self.add_workspace("hooks", common + "/hooks", "folder")
        self.assertRefusedWith("granted to one workspace and protected for another",
                               self.work("ws", "hooks"))

    def test_review_runs_get_no_grants_even_with_workspaces(self):
        ws = self.add_workspace("ws", self.git_repo())
        self.task(workspaces=["ws"])
        plan = self.prepare(self.brief("review", "claude"))
        self.assertEqual(plan.grants, [])
        self.assertNotIn(ws, " ".join(plan.argv))


class CraftedGitFiles(L.ScratchCase):
    def refused(self, ws, needle):
        self.workspaces = []
        self.add_workspace("ws", ws)
        self.task(workspaces=["ws"])
        return self.assertRefusedWith(needle, self.brief("work", "claude"))

    def test_no_git(self):
        folder = os.path.join(self.base, "plain")
        os.makedirs(folder)
        self.refused(folder, "no .git")

    def test_symlinked_git(self):
        real = self.git_repo("real")
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws)
        os.symlink(real + "/.git", ws + "/.git")
        self.refused(ws, ".git is a symlink")

    def test_planted_commondir(self):
        ws = self.git_repo()
        self.write(ws + "/.git/commondir", "../fake\n")
        self.refused(ws, "redirects git")

    def test_symlinked_protected_entry(self):
        ws = self.git_repo()
        os.rename(ws + "/.git/hooks", ws + "/.git/hooks.real")
        os.symlink(ws + "/.git/hooks.real", ws + "/.git/hooks")
        self.refused(ws, "symlink")

    def test_symlinked_worktree_entry(self):
        main = self.git_repo("main")
        self.worktree(main, "wt")
        os.rename(main + "/.git/worktrees/wt", main + "/.git/worktrees/wt.real")
        os.symlink(main + "/.git/worktrees/wt.real", main + "/.git/worktrees/wt")
        self.refused(main, "symlink")

    def make_fake_worktree(self, gitdir_back=None, commondir="../..\n", name="wt"):
        """A hand-made linked worktree: <base>/fakecommon/worktrees/<name> and <base>/ws."""
        common = os.path.join(self.base, "fakecommon")
        entry = os.path.join(common, "worktrees", name)
        for sub in ("objects", "refs", "logs"):
            os.makedirs(os.path.join(common, sub), exist_ok=True)
        os.makedirs(entry, exist_ok=True)
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws, exist_ok=True)
        self.write(ws + "/.git", "gitdir: %s\n" % entry)
        self.write(entry + "/gitdir", (gitdir_back or ws + "/.git") + "\n")
        self.write(entry + "/commondir", commondir)
        return ws, common, entry

    def test_hand_made_worktree_accepted(self):
        ws, common, entry = self.make_fake_worktree()
        self.workspaces = []
        self.add_workspace("ws", ws)
        self.task(workspaces=["ws"])
        plan = self.prepare(self.brief("work", "claude"))
        self.assertIn((entry, roots.GIT), plan.grants)

    def test_not_mutual(self):
        ws, _, _ = self.make_fake_worktree(gitdir_back="/Users/shane/elsewhere/.git")
        self.refused(ws, "not mutual")

    def test_commondir_elsewhere(self):
        ws, _, _ = self.make_fake_worktree(commondir="/Users/shane/air/harness/.git\n")
        self.refused(ws, "commondir does not name")

    def test_gitdir_not_a_worktrees_entry(self):
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws)
        target = os.path.join(self.base, "somewhere")
        os.makedirs(target)
        self.write(ws + "/.git", "gitdir: %s\n" % target)
        self.refused(ws, "worktrees")

    def test_garbage_git_file(self):
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws)
        self.write(ws + "/.git", "gitdir: a\ngitdir: b\n")
        self.refused(ws, "single line")
        self.write(ws + "/.git", "hello\n")
        self.refused(ws, "gitdir")

    def test_git_file_into_the_launcher_repo(self):
        """A .git file naming the running harness's own worktree entry: not mutual, and
        the launcher's common directory is refused even when the link looks right."""
        own = anchors.git_directories_of(L.REPO)
        if len(own) < 2:
            self.skipTest("the launcher checkout is not a linked worktree")
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws)
        self.write(ws + "/.git", "gitdir: %s\n" % own[0])
        self.refused(ws, "not mutual")
        # Direct check of the derived directory against the launcher's git directories.
        protected = roots.system_protected(
            L.HOME, anchors.launcher_paths(), self.root, (), (), ())
        for path in own:
            with self.assertRaises(LaunchRefusal):
                roots.check_root(path, roots.GIT, protected)

    def test_worktree_of_the_live_harness_refused(self):
        own = anchors.git_directories_of(L.REPO)
        if len(own) < 2:
            self.skipTest("the launcher checkout is not a linked worktree")
        self.refused(L.REPO, "launcher")

    def test_layout_reader_runs_nothing(self):
        """read_layout only reads: a hook planted in the repo is never run."""
        ws = self.git_repo()
        marker = os.path.join(self.base, "hook-ran")
        self.write(ws + "/.git/hooks/post-checkout", "#!/bin/sh\ntouch %s\n" % marker)
        os.chmod(ws + "/.git/hooks/post-checkout", 0o755)
        gitdirs.read_layout(ws)
        self.assertFalse(os.path.exists(marker))


class CliLocation(L.ScratchCase):
    def test_configured(self):
        plan = self.prepare(self.brief("review", "claude"))
        self.assertEqual(plan.argv[0], self.clis["claude"])

    def test_configured_symlink_runs_the_target(self):
        link = os.path.join(self.base, "links", "claude")
        os.makedirs(os.path.dirname(link))
        os.symlink(self.clis["claude"], link)
        self.config(clis={"claude": link, "codex": None})
        plan = self.prepare(self.brief("review", "claude"))
        self.assertEqual(plan.argv[0], self.clis["claude"])
        self.assertEqual(plan.cli.given, link)

    def test_configured_not_executable_no_fallback(self):
        os.chmod(self.clis["claude"], 0o644)
        environ = {"PATH": self.bin}
        error = self.assertRefusedWith("not an executable", self.brief("review", "claude"),
                                       environ=environ)
        self.assertEqual(error.category, "missing-binary")
        self.config(clis={"claude": os.path.join(self.base, "nope"), "codex": None})
        self.assertRefusedWith("not an executable", self.brief("review", "claude"))
        self.config(clis={"claude": "relative/claude", "codex": None})
        self.assertRefusedWith("absolute path", self.brief("review", "claude"))
        self.config(clis={"claude": ["x"], "codex": None})
        self.assertRefusedWith("absolute path", self.brief("review", "claude"))
        self.config(clis="x")
        self.assertRefusedWith("clis", self.brief("review", "claude"))

    def test_path_lookup(self):
        self.config(clis={"claude": None, "codex": None})
        other = os.path.join(self.base, "other")
        os.makedirs(other)
        environ = {"PATH": "relative:%s:%s" % (other, self.bin)}
        plan = self.prepare(self.brief("review", "codex"), environ=environ)
        self.assertEqual(plan.argv[0], self.clis["codex"])
        self.assertEqual(plan.env["PATH"], "%s:%s" % (other, self.bin))
        self.config(clis={})  # unset entirely
        plan = self.prepare(self.brief("review", "codex"), environ=environ)
        self.assertEqual(plan.argv[0], self.clis["codex"])

    def test_no_path_lookup(self):
        self.config(clis={"claude": None, "codex": self.clis["codex"]})
        environ = {"PATH": self.bin}
        error = self.assertRefusedWith("--no-path-lookup", self.brief("review", "claude"),
                                       no_path_lookup=True, environ=environ)
        self.assertEqual(error.category, "missing-binary")
        plan = self.prepare(self.brief("review", "codex"), no_path_lookup=True, environ=environ)
        self.assertEqual(plan.env["PATH"], ":".join(anchors.SYSTEM_PATH))

    def test_not_found(self):
        self.config(clis={"claude": None, "codex": None})
        error = self.assertRefusedWith("not on PATH", self.brief("review", "claude"),
                                       environ={"PATH": "/usr/bin:/bin"})
        self.assertEqual(error.category, "missing-binary")

    def test_path_entries_in_temp_and_data_root_are_skipped(self):
        self.config(clis={"claude": None, "codex": None})
        temp = tempfile.mkdtemp()
        self.addCleanup(lambda: (os.unlink(temp + "/claude"), os.rmdir(temp)))
        planted = [temp, os.path.join(self.project_dir, "bin"), os.path.join(self.root, "runtime")]
        os.makedirs(planted[1])
        os.makedirs(planted[2])
        for directory in planted:
            path = os.path.join(directory, "claude")
            self.write(path, "#!/bin/sh\n")
            os.chmod(path, 0o755)
        self.addCleanup(lambda: None)
        environ = {"PATH": ":".join(planted)}
        self.assertRefusedWith("not on PATH", self.brief("review", "claude"), environ=environ)
        environ = {"PATH": ":".join(planted + [self.bin])}
        plan = self.prepare(self.brief("review", "claude"), environ=environ)
        self.assertEqual(plan.argv[0], self.clis["claude"])
        self.assertEqual(plan.env["PATH"], self.bin)

    def test_configured_cli_in_projects_or_temp_refused(self):
        inside = os.path.join(self.project_dir, "claude")
        self.write(inside, "#!/bin/sh\n")
        os.chmod(inside, 0o755)
        self.config(clis={"claude": inside, "codex": None})
        self.assertRefusedWith("inside the data root", self.brief("review", "claude"))
        temp = tempfile.mkdtemp()
        cli = os.path.join(temp, "claude")
        self.addCleanup(lambda: (os.unlink(cli), os.rmdir(temp)))
        self.write(cli, "#!/bin/sh\n")
        os.chmod(cli, 0o755)
        self.config(clis={"claude": cli, "codex": None})
        self.assertRefusedWith("temporary", self.brief("review", "claude"))
        # A link outside to a CLI inside temp is refused by its target.
        link = os.path.join(self.base, "claude-link")
        os.symlink(cli, link)
        self.config(clis={"claude": link, "codex": None})
        self.assertRefusedWith("temporary", self.brief("review", "claude"))

    def test_cli_inside_a_workspace_refused(self):
        folder = os.path.join(self.base, "ws")
        os.makedirs(folder)
        cli = os.path.join(folder, "claude")
        self.write(cli, "#!/bin/sh\n")
        os.chmod(cli, 0o755)
        self.config(clis={"claude": cli, "codex": self.clis["codex"]})
        self.add_workspace("ws", folder, "folder")
        self.task(workspaces=["ws"])
        self.assertRefusedWith("CLI executable", self.brief("work", "claude"))
        # The other provider's CLI counts too.
        self.assertRefusedWith("CLI executable", self.brief("work", "codex"))
