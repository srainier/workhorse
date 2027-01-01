"""Refusals added or left untested in round 1 (spec sections 9.3, 9.5, 9.6): the CLI's
install tree, links on the way to it and its interpreter; a linked config.md; workspaces
that are git directories; derived git directories; the linked layout's own checks;
final_check; and every branch of the layout reader and workspace lookup. Fixtures live
under ~/harness-cli-scratch/tests/; no real CLI is run."""
import os
import sys

import launchsupport as L
from harness_run import anchors, briefs, commands, roots
from harness_run.errors import HarnessError, LaunchRefusal


def executable(path, text="#!/bin/sh\nexit 0\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as handle:
        handle.write(text)
    os.chmod(path, 0o755)
    return path


class InstallTreePure(L.unittest.TestCase):
    HOME = "/Users/u"

    def test_trees(self):
        cases = [
            ("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
             "/Applications/ChatGPT.app"),
            ("/opt/homebrew/lib/node_modules/@openai/codex/bin/codex.js",
             "/opt/homebrew/lib/node_modules/@openai/codex"),
            ("/opt/homebrew/Caskroom/codex/0.9/codex", "/opt/homebrew/Caskroom/codex/0.9"),
            ("/Users/u/tools/claude/bin/claude", "/Users/u/tools/claude"),
            ("/Users/u/.local/share/claude/versions/2.1", "/Users/u/.local/share/claude/versions"),
            ("/Users/u/bin/claude", "/Users/u/bin"),       # parent of bin/ would be home
            ("/usr/local/bin/claude", "/usr/local"),
            ("/bin/sh", "/bin"),                            # parent of bin/ would be /
        ]
        for real, tree in cases:
            with self.subTest(real=real):
                self.assertEqual(anchors.install_tree(real, self.HOME), tree)
        self.assertIsNone(anchors.install_tree("/Users/u/claude", self.HOME))
        self.assertIsNone(anchors.install_tree("/claude", "/"))

    def test_tree_refuses_overlapping_workspaces(self):
        tree = "/Applications/ChatGPT.app"
        protected = L.roots.Protected(
            home=self.HOME, launcher=(), data_root="/Users/u/.harness",
            claude_dir="/Users/u/.claude", codex_dir="/Users/u/.codex",
            library="/Users/u/Library", temps=(),
            cli_paths=(tree + "/Contents/Resources/codex-cli/bin/codex",), path_dirs=(),
            cli_trees=(tree,))
        for root in (tree + "/Contents/Resources/codex-cli/CodexCLI.app", tree,
                     "/Applications"):
            with self.subTest(root=root), self.assertRaises(LaunchRefusal) as caught:
                roots.check_root(root, roots.WORKSPACE, protected)
            self.assertIn("CLI", str(caught.exception))
        roots.check_root("/Applications/Other.app", roots.WORKSPACE, protected)


class InterpreterTrustPure(L.unittest.TestCase):
    HOME = "/Users/u"

    def test_trees(self):
        xcode = "/Nowhere/Xcode.app/Contents/Developer/Library/Frameworks/Python3.framework"
        files, trees = anchors.interpreter_trust(
            self.HOME, xcode + "/Versions/3.9/bin/python3.9", xcode + "/Versions/3.9")
        self.assertEqual(trees, ["/Nowhere/Xcode.app"])
        self.assertIn(xcode + "/Versions/3.9/bin/python3.9", files)
        clt = "/Nowhere/CommandLineTools/Library/Frameworks/Python3.framework/Versions/3.9"
        _, trees = anchors.interpreter_trust(self.HOME, clt + "/bin/python3.9", clt)
        self.assertEqual(trees, [clt])
        # A stdlib outside the program's own tree is protected as well.
        _, trees = anchors.interpreter_trust(self.HOME, "/opt/py/bin/python3", "/opt/stdlib")
        self.assertEqual(trees, ["/opt/py", "/opt/stdlib"])
        # Never home itself.
        _, trees = anchors.interpreter_trust(self.HOME, "/Users/u/bin/python3", "/Users/u")
        self.assertEqual(trees, ["/Users/u/bin"])
        for bad in ("", "python3"):
            with self.subTest(executable=bad), self.assertRaises(LaunchRefusal):
                anchors.interpreter_trust(self.HOME, bad, "/opt/stdlib")

    def test_the_running_interpreter_by_default(self):
        files, trees = anchors.interpreter_trust(L.HOME)
        self.assertIn(os.path.realpath(sys.executable), files)
        self.assertTrue(any(roots.is_within(os.path.realpath(sys.base_prefix), t)
                            for t in trees), trees)


class LauncherInterpreter(L.ScratchCase):
    """The Python running the launcher: never in the data root or temp, never granted."""

    def prepare_with(self, brief_path, interpreter):
        parsed = anchors.parse_launch_args("start", self.args() + [brief_path])
        return L.launch.prepare(parsed, brief_path, environ={"PATH": "/usr/bin:/bin"},
                                run_id="20261127-120000-0000abcd", interpreter=interpreter)

    def test_install_and_stdlib_are_protected(self):
        python = executable(os.path.join(self.base, "py", "bin", "python3"))
        stdlib = os.path.join(self.base, "stdlib")
        os.makedirs(os.path.join(stdlib, "lib"))
        other = os.path.join(self.base, "other")
        os.makedirs(other)
        for name, path in (("py", os.path.join(self.base, "py")), ("lib", stdlib + "/lib"),
                           ("other", other)):
            self.add_workspace(name, path, "folder")
        for name in ("py", "lib"):
            with self.subTest(workspace=name):
                self.task(workspaces=[name])
                with self.assertRaises(LaunchRefusal) as caught:
                    self.prepare_with(self.brief("work", "codex"), (python, stdlib))
                self.assertRegex(str(caught.exception), "launcher(.s)? Python")
        self.task(workspaces=["other"])
        self.prepare_with(self.brief("work", "codex"), (python, stdlib))
        # A link to the interpreter, outside its tree, can't be granted either.
        os.symlink(python, os.path.join(other, "python3"))
        with self.assertRaises(LaunchRefusal) as caught:
            self.prepare_with(self.brief("work", "codex"),
                              (os.path.join(other, "python3"), stdlib))
        self.assertIn("launcher Python) %s/python3" % other, str(caught.exception))
        # The running interpreter is protected by default.
        self.workspaces = []
        here = os.path.dirname(os.path.realpath(sys.executable))
        self.add_workspace("here", here, "folder")
        self.task(workspaces=["here"])
        self.assertRefusedWith("launcher", self.brief("work", "claude"))

    def test_interpreter_in_data_root_or_temp(self):
        python = executable(os.path.join(self.project_dir, "py", "bin", "python3"))
        brief = self.brief("review", "claude")
        with self.assertRaises(LaunchRefusal) as caught:
            self.prepare_with(brief, (python, os.path.dirname(python)))
        self.assertIn("the Python running the launcher depends on %s, inside the data root"
                      % python, str(caught.exception))
        temp = os.path.realpath(L.tempfile.mkdtemp())
        self.addCleanup(L.shutil.rmtree, temp, True)
        link = os.path.join(temp, "python3")
        os.symlink(sys.executable, link)
        with self.assertRaises(LaunchRefusal) as caught:
            self.prepare_with(brief, (link, sys.base_prefix))
        self.assertIn("inside the temporary directory", str(caught.exception))


class CliInstall(L.ScratchCase):
    def work(self, *names):
        self.task(workspaces=list(names))
        return self.brief("work", "claude")

    def folder(self, path):
        os.makedirs(path, exist_ok=True)
        return path

    def test_wrapper_script_and_its_package(self):
        """bin/codex execs ../CodexCLI.app/...: the package beside bin/ is protected."""
        cli_dir = os.path.join(self.base, "Chat.app", "Contents", "Resources", "codex-cli")
        real = executable(os.path.join(cli_dir, "CodexCLI.app", "Contents", "MacOS", "codex"))
        entry = executable(os.path.join(cli_dir, "bin", "codex"),
                           '#!/bin/sh\nexec "$(dirname "$0")/../CodexCLI.app/Contents/MacOS/'
                           'codex" "$@"\n')
        self.config(clis={"claude": self.clis["claude"], "codex": entry})
        self.add_workspace("pkg", os.path.dirname(os.path.dirname(os.path.dirname(real))),
                           "folder")
        self.add_workspace("outside", self.folder(os.path.join(self.base, "outside")), "folder")
        # Refused for the Codex run and, as the other provider's CLI, for a Claude run.
        self.assertRefusedWith("install of a CLI", self.work("pkg"))
        self.task(workspaces=["pkg"])
        self.assertRefusedWith("install of a CLI", self.brief("work", "codex"))
        self.prepare(self.work("outside"))

    def test_links_on_the_way_are_protected(self):
        """clis.claude -> links/claude -> the real file: links/ may not be granted."""
        links = self.folder(os.path.join(self.base, "links"))
        os.symlink(self.clis["claude"], os.path.join(links, "claude"))
        entry = os.path.join(self.base, "opt", "claude")
        os.makedirs(os.path.dirname(entry))
        os.symlink(os.path.join(links, "claude"), entry)
        self.config(clis={"claude": entry, "codex": None})
        self.add_workspace("links", links, "folder")
        self.assertRefusedWith("Python) %s/claude" % links, self.work("links"))
        # A symlinked directory on the way counts too.
        real_dir = self.folder(os.path.join(self.base, "realdir"))
        executable(os.path.join(real_dir, "claude"))
        os.symlink(real_dir, os.path.join(self.base, "dirlink"))
        self.config(clis={"claude": os.path.join(self.base, "dirlink", "claude"), "codex": None})
        self.add_workspace("realdir", real_dir, "folder")
        self.assertRefusedWith("CLI executable", self.work("realdir"))

    def test_link_or_interpreter_in_temp_or_data_root(self):
        temp = os.path.realpath(L.tempfile.mkdtemp())
        self.addCleanup(L.shutil.rmtree, temp, True)
        link = os.path.join(temp, "claude")
        os.symlink(self.clis["claude"], link)
        entry = os.path.join(self.base, "opt", "claude")
        os.makedirs(os.path.dirname(entry))
        os.symlink(link, entry)
        self.config(clis={"claude": entry, "codex": self.clis["codex"]})
        self.assertRefusedWith("depends on %s, inside the temporary directory" % link,
                               self.brief("review", "claude"))
        # The other provider's CLI counts too.
        self.assertRefusedWith("depends on", self.brief("review", "codex"))
        interpreter = executable(os.path.join(self.project_dir, "fakesh"))
        executable(self.clis["claude"], "#!%s\n" % interpreter)
        self.config()
        self.assertRefusedWith("depends on %s, inside the data root" % interpreter,
                               self.brief("review", "claude"))

    def test_link_chain(self):
        a = os.path.join(self.base, "a")
        b = os.path.join(self.base, "b")
        os.symlink(b, a)
        os.symlink(self.clis["claude"], b)
        self.assertEqual(anchors.link_chain(a), [a, b])
        loop = os.path.join(self.base, "loop")
        os.symlink(loop, loop)
        with self.assertRaises(LaunchRefusal):
            anchors.link_chain(loop)
        self.assertEqual(anchors.link_chain(os.path.join(self.base, "missing", "x")), [])

    def test_script_interpreter_is_protected(self):
        """`#!/usr/bin/env fakenode`: the interpreter found on PATH and its package."""
        node_pkg = os.path.join(self.base, "nodepkg")
        executable(os.path.join(node_pkg, "bin", "fakenode"))
        executable(self.clis["claude"], "#!/usr/bin/env -S fakenode --flag\n")
        self.assertEqual(
            anchors.script_interpreter(self.clis["claude"], [os.path.join(node_pkg, "bin")]),
            os.path.join(node_pkg, "bin", "fakenode"))
        lib = self.folder(os.path.join(node_pkg, "lib"))
        self.add_workspace("lib", lib, "folder")
        environ = {"PATH": os.path.join(node_pkg, "bin") + ":/usr/bin:/bin"}
        self.assertRefusedWith("Python), %s" % node_pkg, self.work("lib"),
                               environ=environ)
        # An absolute interpreter, and no interpreter at all.
        executable(self.clis["claude"], "#!%s/bin/fakenode\n" % node_pkg)
        self.assertRefusedWith("install of a CLI", self.work("lib"))
        # `/usr/bin/env /abs/path` names the absolute interpreter directly.
        executable(self.clis["claude"], "#!/usr/bin/env %s/bin/fakenode\n" % node_pkg)
        self.assertEqual(anchors.script_interpreter(self.clis["claude"], []),
                         "%s/bin/fakenode" % node_pkg)
        self.assertRefusedWith("Python), %s" % node_pkg, self.work("lib"))
        executable(self.clis["claude"], "not a script\n")
        self.assertIsNone(anchors.script_interpreter(self.clis["claude"], []))
        self.prepare(self.work("lib"))


class LinkedConfig(L.ScratchCase):
    def test_config_target_and_links_are_protected(self):
        dotfiles = os.path.join(self.base, "dotfiles", "harness")
        os.makedirs(dotfiles)
        config = os.path.join(self.root, "config.md")
        os.rename(config, os.path.join(dotfiles, "config.md"))
        os.symlink(os.path.join(dotfiles, "config.md"), config)
        self.add_workspace("dots", os.path.dirname(dotfiles), "folder")
        self.task(workspaces=["dots"])
        self.assertRefusedWith("config.md", self.brief("work", "codex"))
        self.workspaces = []
        self.add_workspace("dots", dotfiles, "folder")
        self.assertRefusedWith("config.md", self.brief("work", "codex"))

    def test_every_link_on_the_way_to_config_is_protected(self):
        """config.md -> mid/config.md -> dots/config.md: mid holds only a link."""
        dots = os.path.join(self.base, "dots")
        mid = os.path.join(self.base, "mid")
        other = os.path.join(self.base, "other")
        for path in (dots, mid, other):
            os.makedirs(path)
        config = os.path.join(self.root, "config.md")
        os.rename(config, os.path.join(dots, "config.md"))
        os.symlink(os.path.join(dots, "config.md"), os.path.join(mid, "config.md"))
        os.symlink(os.path.join(mid, "config.md"), config)
        self.assertEqual(anchors.config_paths(self.root),
                         [config, os.path.join(mid, "config.md"), os.path.join(dots, "config.md")])
        self.add_workspace("mid", mid, "folder")
        self.add_workspace("other", other, "folder")
        self.task(workspaces=["mid"])
        self.assertRefusedWith("link to it, %s/config.md" % mid, self.brief("work", "claude"))
        self.task(workspaces=["other"])
        self.prepare(self.brief("work", "claude"))


class GitDirectoryWorkspaces(L.ScratchCase):
    def work(self, *names):
        self.task(workspaces=list(names))
        return self.brief("work", "claude")

    def test_folder_that_is_or_lies_inside_a_git_directory(self):
        repo = self.git_repo()
        for name, path in (("dotgit", repo + "/.git"), ("hooks", repo + "/.git/hooks")):
            with self.subTest(path=path):
                self.workspaces = []
                self.add_workspace(name, path, "folder")
                self.assertRefusedWith("inside the git directory %s/.git" % repo,
                                       self.work(name))
        # A sqlite file inside .git grants .git itself.
        self.write(repo + "/.git/x.sqlite", "")
        self.workspaces = []
        self.add_workspace("db", repo + "/.git/x.sqlite", "sqlite")
        self.assertRefusedWith("git directory", self.work("db"))

    def test_empty_directory_named_dot_git(self):
        """Named .git is enough, even without HEAD, objects/ and refs/."""
        parent = os.path.join(self.base, "plain")
        os.makedirs(os.path.join(parent, ".git", "sub"))
        for name, path in (("dotgit", parent + "/.git"), ("sub", parent + "/.git/sub")):
            with self.subTest(path=path):
                self.workspaces = []
                self.add_workspace(name, path, "folder")
                self.assertRefusedWith("inside the git directory %s/.git" % parent,
                                       self.work(name))

    def test_bare_repo(self):
        bare = os.path.join(self.base, "bare.repo")
        L.git("init", "-q", "--bare", bare)
        for name, path in (("bare", bare), ("refs", bare + "/refs")):
            with self.subTest(path=path):
                self.workspaces = []
                self.add_workspace(name, path, "folder")
                self.assertRefusedWith("git directory %s" % bare, self.work(name))
        self.workspaces = []
        self.add_workspace("bare", bare, "git")
        self.assertRefusedWith("git directory", self.work("bare"))


class DerivedGitDirectories(L.ScratchCase):
    def fake_worktree(self, common):
        entry = os.path.join(common, "worktrees", "wt")
        for sub in ("objects", "refs", "logs"):
            os.makedirs(os.path.join(common, sub), exist_ok=True)
        os.makedirs(entry, exist_ok=True)
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws, exist_ok=True)
        self.write(ws + "/.git", "gitdir: %s\n" % entry)
        self.write(entry + "/gitdir", ws + "/.git\n")
        self.write(entry + "/commondir", "../..\n")
        self.workspaces = []
        self.add_workspace("ws", ws)
        self.task(workspaces=["ws"])
        return ws, entry

    def test_worktree_of_the_configured_harness_repo(self):
        """config.md harness_path names a repo (not the running one); a worktree of it is
        refused through its derived git directories alone."""
        other = self.git_repo("other-harness")
        wt = self.worktree(other, "other-wt")
        self.config(harness_path=other)
        self.add_workspace("wt", wt)
        self.task(workspaces=["wt"])
        self.assertRefusedWith("launcher's repo or git directory", self.brief("work", "codex"))
        # Without harness_path naming it, the same worktree is accepted.
        self.config()
        self.prepare(self.brief("work", "codex"))

    def test_common_directory_containing_a_path_directory(self):
        """Only the common directory (never granted itself) contains the PATH entry."""
        common = os.path.join(self.base, "common")
        self.fake_worktree(common)
        os.makedirs(common + "/bin")
        brief = self.brief("work", "claude")
        self.assertRefusedWith("git directory %s is refused" % common, brief,
                               environ={"PATH": common + "/bin:/usr/bin:/bin"})
        self.prepare(brief)

    def test_common_directory_inside_the_data_root(self):
        self.fake_worktree(os.path.join(self.root, "elsewhere", "common"))
        self.assertRefusedWith("inside the data root", self.brief("work", "claude"))

    def test_common_directory_inside_a_hidden_directory_under_home(self):
        """Pure: home is a scratch directory, so no real ~/.x is made."""
        home = os.path.join(self.base, "home")
        ws, entry = self.fake_worktree(os.path.join(home, ".config", "common"))
        protected = roots.Protected(
            home=home, launcher=(), data_root=self.root, claude_dir=home + "/.claude",
            codex_dir=home + "/.codex", library=home + "/Library", temps=(), cli_paths=(),
            path_dirs=(), allowed_roots=(self.base,))
        brief = briefs.load_brief(self.root, self.brief("work", "claude"))
        with self.assertRaises(LaunchRefusal) as caught:
            commands.work_grants(brief, protected, self.root + "/runtime/r/work")
        self.assertIn("hidden directory %s/.config" % home, str(caught.exception))

    def test_job_files_are_checked_too(self):
        """Pure: a Protected that names the task's output/ as the launcher repo."""
        self.task()
        brief = briefs.load_brief(self.root, self.brief("work", "claude"))
        protected = roots.Protected(
            home=os.path.join(self.base, "home"), launcher=(brief.task_dir + "/output",),
            data_root=self.root, claude_dir="/nonexistent/.claude",
            codex_dir="/nonexistent/.codex", library="/nonexistent/Library", temps=(),
            cli_paths=(), path_dirs=())
        with self.assertRaises(LaunchRefusal) as caught:
            commands.work_grants(brief, protected, self.root + "/runtime/r/work")
        self.assertIn("job file", str(caught.exception))


class LinkedLayout(L.ScratchCase):
    def make(self):
        ws, common, entry = TestShapes.make_fake_worktree(self)
        self.workspaces = []
        self.add_workspace("ws", ws)
        self.task(workspaces=["ws"])
        return ws, common, entry

    def refused(self, needle):
        return self.assertRefusedWith(needle, self.brief("work", "claude"))

    def test_common_commondir_redirect(self):
        _, common, _ = self.make()
        self.write(common + "/commondir", "../elsewhere\n")
        self.refused("%s/commondir exists, which redirects git" % common)

    def test_symlinked_protected_entry(self):
        _, common, _ = self.make()
        os.makedirs(self.base + "/hooks.real")
        os.symlink(self.base + "/hooks.real", common + "/hooks")
        self.refused("%s/hooks is a symlink" % common)

    def test_objects_and_logs(self):
        _, common, _ = self.make()
        os.rmdir(common + "/logs")
        plan = self.prepare(self.brief("work", "claude"))
        self.assertNotIn(common + "/logs", [p for p, _ in plan.grants])
        self.write(common + "/logs", "")
        self.refused("%s/logs is not a directory" % common)
        os.remove(common + "/logs")
        os.rmdir(common + "/objects")
        self.refused("%s/objects is missing" % common)

    def test_pointer_too_large_or_not_utf8(self):
        ws, _, _ = self.make()
        self.write(ws + "/.git", "gitdir: " + "a" * 5000 + "\n")
        self.refused("too large")
        with open(ws + "/.git", "wb") as handle:
            handle.write(b"gitdir: \xff\n")
        self.refused("not UTF-8")


class TestShapes(L.ScratchCase):
    """Shapes of .git, project.md and task.md the reader must refuse."""

    @staticmethod
    def make_fake_worktree(case, name="wt"):
        common = os.path.join(case.base, "fakecommon")
        entry = os.path.join(common, "worktrees", name)
        for sub in ("objects", "refs", "logs"):
            os.makedirs(os.path.join(common, sub), exist_ok=True)
        os.makedirs(entry, exist_ok=True)
        ws = os.path.join(case.base, "ws")
        os.makedirs(ws, exist_ok=True)
        case.write(ws + "/.git", "gitdir: %s\n" % entry)
        case.write(entry + "/gitdir", ws + "/.git\n")
        case.write(entry + "/commondir", "../..\n")
        return ws, common, entry

    def work(self, *names, **task_fields):
        self.task(workspaces=list(names), **task_fields)
        return self.brief("work", "claude")

    def test_dot_git_neither_file_nor_directory(self):
        ws = os.path.join(self.base, "ws")
        os.makedirs(ws)
        os.mkfifo(ws + "/.git")
        self.add_workspace("ws", ws)
        self.assertRefusedWith(".git is neither a directory nor a file", self.work("ws"))

    def test_worktrees_not_a_directory(self):
        repo = self.git_repo()
        self.write(repo + "/.git/worktrees", "")
        self.add_workspace("ws", repo)
        self.assertRefusedWith("worktrees is not a directory", self.work("ws"))

    def test_ordinary_repo_without_objects_or_refs(self):
        for needed in ("objects", "refs"):
            with self.subTest(needed=needed):
                repo = self.git_repo("repo-" + needed)
                os.rename(repo + "/.git/" + needed, repo + "/" + needed + ".away")
                self.workspaces = []
                self.add_workspace("ws", repo)
                self.assertRefusedWith("%s/.git/%s is missing or not a directory"
                                       % (repo, needed), self.work("ws"))

    def test_task_workspace_lists(self):
        self.add_workspace("a", self.git_repo())
        brief = self.work()
        self.write(os.path.join(self.task_dir, "task.md"),
                   L.document({"id": L.TASK, "type": "worker", "workspaces": "a"}))
        self.assertRefusedWith("must be a list of workspace names", brief)
        self.task(workspaces=["a", ""])
        self.assertRefusedWith("must be a list of workspace names", brief)
        self.task(workspaces=["a", "a"])
        self.assertRefusedWith("a name is listed twice", brief)

    def test_project_md(self):
        brief = self.work("a")
        self.write(os.path.join(self.project_dir, "project.md"),
                   L.document({"name": "demo", "workspaces": ["a"]}))
        self.assertRefusedWith("must be a list of maps", brief)
        self.write(os.path.join(self.project_dir, "project.md"),
                   L.document({"name": "demo", "workspaces": {"a": 1}}))
        self.assertRefusedWith("must be a list of maps", brief)
        os.remove(os.path.join(self.project_dir, "project.md"))
        self.assertRefusedWith("project:project.md: no such file", brief)
        self.write(os.path.join(self.project_dir, "project.md"),
                   L.document({"name": "demo", "workspaces": [
                       {"name": "a", "path": "/x", "kind": "git"},
                       {"name": "a", "path": "/y", "kind": "git"}]}))
        self.assertRefusedWith("more than one", brief)

    def test_kind_and_file_type(self):
        folder = os.path.join(self.base, "dir")
        os.makedirs(folder)
        a_file = self.write(os.path.join(self.base, "files", "file.txt"), "")
        for kind, path, needle in (("sqlite", folder, "kind sqlite needs a file"),
                                   ("folder", a_file, "kind folder needs a directory"),
                                   ("git", a_file, "kind git needs a directory")):
            with self.subTest(kind=kind):
                self.workspaces = []
                self.add_workspace("x", path, kind)
                self.assertRefusedWith(needle, self.work("x"))
        # kind other takes either; a file grants its directory.
        self.workspaces = []
        self.add_workspace("x", a_file, "other")
        plan = self.prepare(self.work("x"))
        self.assertIn((os.path.dirname(a_file), roots.WORKSPACE), plan.grants)

    def test_task_output_not_a_directory(self):
        self.write(os.path.join(self.task_dir, "output"), "")
        self.assertRefusedWith("output is not a directory", self.work())


class DataRootAnchors(L.ScratchCase):
    def test_standalone_launcher_rejects_vendored_data(self):
        self.config(vendored=True)
        self.assertRefusedWith("native Claude", self.brief())

    def test_harness_repo_inside_projects(self):
        inside = os.path.join(self.root, "projects", "harness")
        os.makedirs(inside)
        with self.assertRaises(LaunchRefusal) as caught:
            anchors.check_data_root(self.root, (), (), harness_repo=inside)
        self.assertIn("the harness repo is inside", str(caught.exception))
        anchors.check_data_root(self.root, (), (), harness_repo=self.base + "/elsewhere")


class FinalCheck(L.ScratchCase):
    def plan(self):
        folder = os.path.join(self.base, "notes")
        os.makedirs(folder)
        self.add_workspace("notes", folder, "folder")
        self.task(workspaces=["notes"])
        plan = self.prepare(self.brief("work", "codex"))
        commands.final_check(plan)
        return plan, folder

    def failed(self, plan, needle):
        with self.assertRaises(HarnessError) as caught:
            commands.final_check(plan)
        self.assertIn(needle, str(caught.exception))

    def test_directory_replaced_by_another_directory(self):
        plan, folder = self.plan()
        os.rename(folder, folder + ".old")
        os.makedirs(folder)
        self.failed(plan, "%s changed since it was checked" % folder)

    def test_directory_replaced_by_a_link(self):
        plan, folder = self.plan()
        os.rename(folder, folder + ".old")
        os.symlink(folder + ".old", folder)
        self.failed(plan, "%s changed since it was checked (symlink)" % folder)

    def test_missing_path_now_a_link(self):
        plan, _ = self.plan()
        os.symlink("/etc/hosts", plan.output_path)
        self.failed(plan, "is now a symlink")

    def test_intermediate_component_now_a_link(self):
        plan, _ = self.plan()
        rounds = os.path.join(self.task_dir, "attempts", "01", "rounds")
        os.rename(rounds + "/01", rounds + "/01.real")
        os.symlink(rounds + "/01.real", rounds + "/01")
        self.failed(plan, "has a symlinked component")

    def test_output_appeared(self):
        plan, _ = self.plan()
        self.write(plan.output_path, "x")
        self.failed(plan, "already exists")


class CliInsideWritableRoot(L.ScratchCase):
    def test_build_plan_refuses_even_when_check_root_would_not(self):
        """Pure: a Protected that does not know the CLI; build_plan's own check refuses."""
        folder = os.path.join(self.base, "ws")
        cli_path = executable(os.path.join(folder, "claude"))
        self.add_workspace("ws", folder, "folder")
        self.task(workspaces=["ws"])
        brief = briefs.load_brief(self.root, self.brief("work", "claude"))
        protected = roots.Protected(
            home=os.path.join(self.base, "home"), launcher=(), data_root=self.root,
            claude_dir="/nonexistent/.claude", codex_dir="/nonexistent/.codex",
            library="/nonexistent/Library", temps=(), cli_paths=(), path_dirs=(),
            allowed_roots=(self.base,))
        template = commands.read_prompt_template(L.REPO)
        cli = anchors.Cli("claude", cli_path, cli_path)
        with self.assertRaises(LaunchRefusal) as caught:
            commands.build_plan(brief, cli, {}, protected, L.REPO, template,
                                "20261127-120000-0000abcd")
        self.assertIn("is inside the writable root %s" % folder, str(caught.exception))


class Environment(L.unittest.TestCase):
    def test_xcrun_and_config_variables_never_reach_the_cli(self):
        environ = {"DEVELOPER_DIR": "/tmp/fake", "SDKROOT": "/tmp/sdk", "TOOLCHAINS": "x",
                   "CODEX_HOME": "/tmp/c", "CLAUDE_CONFIG_DIR": "/tmp/d", "HOME": "/tmp/h",
                   "HARNESS_HOME": "/tmp/r", "PATH": "/tmp/bin", "TMPDIR": "/tmp/t",
                   "BASH_ENV": "/tmp/e", "ZDOTDIR": "/tmp/z", "LANG": "en_US.UTF-8"}
        env = anchors.cli_environment("/usr/bin:/bin", environ)
        for name in ("DEVELOPER_DIR", "SDKROOT", "TOOLCHAINS", "CODEX_HOME",
                     "CLAUDE_CONFIG_DIR", "HARNESS_HOME", "BASH_ENV", "ZDOTDIR"):
            self.assertNotIn(name, env)
        self.assertEqual(env["PATH"], "/usr/bin:/bin")
        self.assertNotEqual(env["HOME"], "/tmp/h")
        self.assertNotEqual(env.get("TMPDIR"), "/tmp/t")
        self.assertEqual(env["LANG"], "en_US.UTF-8")


if __name__ == "__main__":
    L.unittest.main()
