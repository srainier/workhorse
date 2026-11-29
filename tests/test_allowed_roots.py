"""`config.md` `allowed_workspace_roots`: CLI work runs may only be given workspaces, and
git directories, inside a listed directory (spec section 9.6). Fixtures live under
~/harness-cli-scratch/tests/; no real CLI is run."""
import os
import tempfile

import launchsupport as L
import lifecyclesupport as S
from harness_run import anchors, roots
from harness_run.errors import LaunchRefusal

FIELD = "allowed_workspace_roots"


class Case(L.ScratchCase):
    def setUp(self):
        super().setUp()
        self.inside = self.directory("allowed")
        self.outside = self.directory("other")
        self.allow([self.inside])

    def directory(self, *parts):
        path = os.path.join(self.base, *parts)
        os.makedirs(path, exist_ok=True)
        return path

    def link(self, target, *parts):
        path = os.path.join(self.base, *parts)
        os.symlink(target, path)
        return path

    def allow(self, value):
        self.config(**{FIELD: value})

    def work(self, path, kind="folder", provider="claude"):
        self.workspaces = []
        self.add_workspace("ws", path, kind)
        self.task(workspaces=["ws"])
        return self.brief("work", provider)

    def granted(self, path, **kwargs):
        plan = self.prepare(self.work(path, **kwargs))
        return [p for p, role in plan.grants if role in (roots.WORKSPACE, roots.GIT)]

    def refused(self, needle, path, **kwargs):
        error = self.assertRefusedWith(needle, self.work(path, **kwargs))
        self.assertIsInstance(error, LaunchRefusal)
        self.assertEqual(error.category, "refused")
        self.assertIn(FIELD, str(error))
        return str(error)


class Workspaces(Case):
    def test_inside_and_the_root_itself(self):
        below = self.directory("allowed", "a", "b")
        for provider in ("claude", "codex"):
            for path in (self.inside, below):
                with self.subTest(provider=provider, path=path):
                    self.assertEqual(self.granted(path, provider=provider), [path])

    def test_outside_a_parent_and_a_name_prefix(self):
        parent = self.directory("parent")
        self.allow([self.directory("parent", "allowed")])
        for path in (self.outside, parent, self.directory("parent", "allowed-evil")):
            for provider in ("claude", "codex"):
                with self.subTest(provider=provider, path=path):
                    message = self.refused("not inside any directory", path, provider=provider)
                    self.assertIn(path, message)
                    self.assertIn("add a directory", message)

    def test_any_of_several_roots(self):
        self.allow([self.directory("first"), self.outside])
        self.assertEqual(self.granted(self.outside), [self.outside])

    def test_every_workspace_must_be_inside(self):
        self.add_workspace("a", self.inside, "folder")
        self.add_workspace("b", self.outside, "folder")
        self.task(workspaces=["a", "b"])
        self.assertRefusedWith(FIELD, self.brief("work", "claude"))

    def test_dot_dot_is_resolved_first(self):
        self.refused("not inside any directory", self.inside + "/../other")
        self.assertEqual(self.granted(self.outside + "/../allowed"), [self.inside])

    def test_file_workspace_needs_its_directory_inside(self):
        db = self.write(os.path.join(self.inside, "app.sqlite"), "")
        self.assertEqual(self.granted(db, kind="sqlite"), [self.inside])
        self.allow([db])  # a file is not a root: the grant is its directory
        self.refused("not inside any directory", db, kind="sqlite")

    def test_missing_root_allows_nothing(self):
        self.allow([os.path.join(self.base, "gone")])
        self.refused("not inside any directory", self.inside)

    def test_existing_refusals_still_apply_inside_a_listed_root(self):
        """The list adds to the refused roots and relaxes none of them."""
        self.allow(["/", L.HOME, self.base])
        cases = [(L.REPO, "launcher", "git"), (L.HOME, "home", "folder"),
                 (self.root, "data root", "folder"), (self.bin, "CLI executable", "folder")]
        for path, needle, kind in cases:
            with self.subTest(path=path):
                self.assertRefusedWith(needle, self.work(path, kind))
        temp = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, temp)
        self.allow([os.path.realpath(temp)])
        self.assertRefusedWith("temporary", self.work(temp))

    def test_case_is_decided_by_the_file_system(self):
        spelled = os.path.join(self.base, "ALLOWED")
        if os.path.exists(spelled):  # case-insensitive volume: the same directory
            self.allow([spelled])
            self.assertEqual(self.granted(self.inside), [self.inside])
        else:
            self.refused("not inside any directory", self.directory("ALLOWED"))


class Symlinks(Case):
    def test_link_inside_a_root_pointing_out(self):
        link = self.link(self.outside, "allowed", "out")
        self.refused("not inside any directory", link)
        below = self.directory("other", "deep")
        self.refused("not inside any directory", os.path.join(link, "deep"))
        self.assertTrue(below)

    def test_link_outside_pointing_in(self):
        link = self.link(self.inside, "in")
        self.assertEqual(self.granted(link), [self.inside])

    def test_root_that_is_a_link(self):
        link = self.link(self.inside, "rootlink")
        for value in (link, link + "/"):
            with self.subTest(value=value):
                self.allow([value])
                self.refused("is a symlink", self.inside)

    def test_one_bad_entry_refuses_the_whole_list(self):
        self.allow([self.inside, self.link(self.outside, "rootlink")])
        self.refused("is a symlink", self.inside)

    def test_root_through_an_ordinary_link(self):
        """A link in a place no run or orchestrator writes is followed."""
        holder = self.directory("real", "src")
        self.link(os.path.dirname(holder), "alias")
        self.allow([os.path.join(self.base, "alias", "src")])
        self.assertEqual(self.granted(holder), [holder])

    def test_root_through_a_link_inside_a_listed_root(self):
        """A run given `allowed` could repoint a link in it, and so choose what is allowed."""
        os.makedirs(os.path.join(self.outside, "src"))
        self.link(self.outside, "allowed", "alias")
        self.allow([self.inside, os.path.join(self.inside, "alias", "src")])
        self.refused("could be repointed", self.inside)

    def test_root_through_a_link_in_the_data_root(self):
        os.makedirs(os.path.join(self.outside, "src"))
        link = self.link(self.outside, "data", "projects", "alias")
        self.allow([os.path.join(link, "src")])
        self.refused("could be repointed", os.path.join(self.outside, "src"))

    def test_root_through_a_link_in_a_temporary_directory(self):
        os.makedirs(os.path.join(self.outside, "src"))
        temp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, temp)
        link = os.path.join(temp, "alias")
        os.symlink(self.outside, link)
        self.addCleanup(os.unlink, link)
        self.allow([os.path.join(link, "src")])
        self.refused("could be repointed", os.path.join(self.outside, "src"))


class UnsetEmptyAndMalformed(Case):
    def test_unset_null_and_empty_refuse(self):
        for value in (L.DROP, None, []):
            for provider in ("claude", "codex"):
                with self.subTest(value=value, provider=provider):
                    self.allow(value)
                    message = self.refused("unset or empty", self.inside, provider=provider)
                    self.assertIn("add a directory", message)

    def test_malformed_values_refuse(self):
        for value in (self.inside, True, 3, {"a": self.inside}, [self.inside, 3],
                      [self.inside, None], [""], ["relative"], ["~/src"], [None],
                      [self.inside + "/../allowed"], [[self.inside]]):
            with self.subTest(value=value):
                self.allow(value)
                self.refused("data:config.md: " + FIELD, self.inside)

    def test_runs_without_workspaces_do_not_need_it(self):
        """Planning runs and reviews, with the list unset or even malformed."""
        self.add_workspace("ws", self.outside, "folder")
        for value in (L.DROP, [], "nonsense"):
            self.allow(value)
            for provider in ("claude", "codex"):
                with self.subTest(value=value, provider=provider):
                    self.task(workspaces=[])
                    self.prepare(self.brief("work", provider))
                    # A review or decide run of a task with workspaces is given none.
                    self.task(workspaces=["ws"])
                    self.prepare(self.brief("review", provider))
                    self.prepare(self.brief("decide", provider))

    def test_read_only_from_config_md(self):
        self.allow(L.DROP)
        claim = {FIELD: [self.base]}
        brief = self.work(self.inside)
        self.write(os.path.join(self.project_dir, "project.md"), L.document(dict(
            claim, name="demo", defaults=claim,
            workspaces=[dict(claim, name="ws", path=self.inside, kind="folder")])))
        self.task(workspaces=["ws"], **claim)
        brief = self.brief("work", "claude", **claim)
        self.assertRefusedWith("unset or empty", brief)
        self.config(**{FIELD: L.DROP, "defaults": claim})  # not config.md defaults either
        self.assertRefusedWith("unset or empty", brief)
        # And nothing there widens a list that config.md does set.
        self.allow([self.outside])
        self.assertRefusedWith("not inside any directory", brief)

    def test_parser_returns_real_paths(self):
        self.assertEqual(anchors.configured_workspace_roots({}, self.root, ()), ())
        self.assertEqual(
            anchors.configured_workspace_roots({FIELD: [self.inside + "/"]}, self.root, ()),
            (self.inside,))

    def test_protected_without_a_list_allows_nothing(self):
        protected = roots.system_protected(L.HOME, [], self.root, [], [], [])
        with self.assertRaises(LaunchRefusal):
            roots.check_allowed(self.inside, roots.WORKSPACE, protected)


class GitDirectories(Case):
    def test_ordinary_repo(self):
        repo = self.git_repo("allowed/repo")
        self.assertIn(repo + "/.git", self.granted(repo, kind="git"))
        self.refused("not inside any directory", self.git_repo("other/repo"), kind="git")

    def test_worktree_whose_git_directories_are_outside(self):
        main = self.git_repo("other/main")
        wt = self.worktree(main, "allowed/wt")
        message = self.refused("not inside any directory", wt, kind="git")
        self.assertIn("git directory %s/.git/" % main, message)
        # Listing the main repo as well allows it.
        self.allow([self.inside, main])
        self.assertIn(main + "/.git/objects", self.granted(wt, kind="git"))

    def test_worktree_outside_with_the_main_repo_inside(self):
        main = self.git_repo("allowed/main")
        wt = self.worktree(main, "other/wt")
        message = self.refused("not inside any directory", wt, kind="git")
        self.assertIn("workspace %s " % wt, message)


class Lifecycle(S.LifecycleCase):
    def test_start_records_the_refusal_and_runs_nothing(self):
        folder = os.path.join(self.base, "ws")
        os.makedirs(folder)
        self.add_workspace("ws", folder, "folder")
        self.task(workspaces=["ws"])
        self.config(**{FIELD: L.DROP})
        brief = self.brief("work", "claude")
        done = self.launcher("start", "--data-root", self.root, brief)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertTrue(done.stdout.startswith("refused: "), done.stdout)
        status = self.status_json()
        self.assertEqual((status["state"], status["category"], status["log"]),
                         ("failed", "refused", None))
        self.assertIn(FIELD, status["message"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "runtime")))


if __name__ == "__main__":
    L.unittest.main()
