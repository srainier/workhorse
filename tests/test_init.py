import io
import os
import shutil
from unittest import mock

import support
from harness_run import cli, initroot
from harness_run.errors import HarnessError
from harness_run.frontmatter import parse_document

CREATED = [
    "", "config.md", "context", "types", "projects", "projects/AGENTS.md",
    "projects/_default", "projects/_default/project.md",
]


class InitCase(support.RootCase):
    """The test directories are temporary ones, so that one refusal is switched off here.
    LocationTest covers it."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(initroot, "temp_directories", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.new = os.path.join(self.tmp, "new", "harness")

    def path(self, relative):
        return os.path.join(self.new, relative)

    def read(self, relative):
        with open(self.path(relative), "rb") as handle:
            return handle.read()

    def run_init(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = cli.main(["init"] + list(argv or ("--data-root", self.new)), out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def tree(self):
        return {
            os.path.relpath(os.path.join(top, name), self.new)
            for top, dirs, files in os.walk(self.new) for name in dirs + files
        }


class NewDataRootTest(InitCase):
    def test_creates_everything_and_says_so(self):
        code, out, err = self.run_init()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.tree(), set(CREATED[1:]))
        lines = out.splitlines()
        self.assertEqual(len(lines), len(CREATED))
        self.assertTrue(all(line.startswith("created: ") for line in lines), out)
        for relative in CREATED[1:]:
            self.assertIn(self.path(relative), out)
        self.assertEqual(os.listdir(self.path("context")), [])
        self.assertEqual(os.listdir(self.path("types")), [])

    def test_contents(self):
        self.run_init()
        config = parse_document(self.read("config.md"))
        self.assertEqual(config["harness_path"], support.REPO)
        self.assertEqual(config["clis"], {"claude": None, "codex": None})
        with open(os.path.join(support.REPO, "templates", "config.md"), "rb") as handle:
            template = handle.read().splitlines()
        written = self.read("config.md").splitlines()
        self.assertEqual(len(written), len(template))
        changed = [a for a, b in zip(template, written) if a != b]
        self.assertLessEqual(len(changed), 1)
        default = parse_document(self.read("projects/_default/project.md"))
        self.assertEqual((default["name"], default["workspaces"], default["defaults"]),
                         ("_default", [], {}))
        agents = self.read("projects/AGENTS.md").decode()
        self.assertIn(os.path.join(support.REPO, "orchestrator.md"), agents)
        self.assertNotIn("<harness path>", agents)

    def test_the_new_root_resolves(self):
        self.run_init()
        job = self.path("projects/_default/jobs/20261125-1430-x")
        self.write(os.path.join(job, "tasks", "000-plan", "task.md"),
                   "---\nid: 000-plan\ntype: planner\nworkspaces: []\n---\n")
        result = self.resolve(data_root=self.new, job_dir=job, task="000-plan")
        self.assertEqual((result.provider, result.model), ("claude", "sonnet"))

    def test_data_root_from_the_environment(self):
        with mock.patch.dict(os.environ, {"HARNESS_HOME": self.new}):
            out = io.StringIO()
            self.assertEqual(cli.main(["init"], out=out, err=io.StringIO()), 0)
        self.assertTrue(os.path.isfile(self.path("config.md")))

    def test_data_root_in_the_home_directory(self):
        with mock.patch.dict(os.environ, {"HOME": self.tmp, "HARNESS_HOME": ""}):
            self.assertEqual(cli.main(["init"], out=io.StringIO(), err=io.StringIO()), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, ".harness", "config.md")))

    def test_odd_repo_paths_are_written_so_they_read_back(self):
        for name in ("plain", "with space", "a: b #c", 'quo"te\\x', "it's", "[x]", "café"):
            repo = os.path.join(self.tmp, "repos", name)
            for template in ("config.md", "projects-AGENTS.md"):
                with open(os.path.join(support.REPO, "templates", template)) as handle:
                    self.write(os.path.join(repo, "templates", template), handle.read())
            config = initroot.config_text(repo)
            self.assertEqual(parse_document(config.encode())["harness_path"], repo)
        with self.assertRaises(HarnessError):
            initroot.config_text(self.tmp + "/a\nb")

    def test_a_broken_harness_repo_creates_nothing(self):
        with self.assertRaisesRegex(HarnessError, "templates/config.md"):
            initroot.init_data_root(self.new, harness_repo=os.path.join(self.tmp, "none"))
        self.assertFalse(os.path.exists(self.new))


class ExistingDataRootTest(InitCase):
    def test_second_run_changes_nothing(self):
        self.run_init()
        for relative in ("config.md", "projects/AGENTS.md", "projects/_default/project.md"):
            self.write(self.path(relative), "mine: " + relative)
        before = {p: os.lstat(self.path(p)).st_mtime_ns for p in self.tree()}
        code, out, _ = self.run_init()
        self.assertEqual(code, 0)
        self.assertEqual({p: os.lstat(self.path(p)).st_mtime_ns for p in self.tree()}, before)
        self.assertEqual(self.read("config.md"), b"mine: config.md")
        lines = out.splitlines()
        self.assertEqual(len(lines), len(CREATED) + 1)
        self.assertTrue(all(line.startswith("exists: ") for line in lines[:-1]), out)
        self.assertIn("nothing to create", lines[-1])

    def test_only_missing_things_are_created(self):
        self.write(self.path("config.md"), "mine")
        self.write(self.path("context/note.md"), "note")
        code, out, _ = self.run_init()
        self.assertEqual(code, 0)
        self.assertEqual(self.read("config.md"), b"mine")
        self.assertEqual(self.read("context/note.md"), b"note")
        self.assertIn("exists: " + self.path("config.md"), out)
        self.assertIn("exists: " + self.path("context"), out)
        self.assertIn("created: " + self.path("projects/AGENTS.md"), out)

    def test_planted_file_links_are_never_written_through(self):
        os.makedirs(self.path("projects/_default"))
        for relative in ("config.md", "projects/AGENTS.md", "projects/_default/project.md"):
            target = os.path.join(self.tmp, "target-" + os.path.basename(relative))
            if os.path.lexists(self.path(relative)):
                os.remove(self.path(relative))
            os.symlink(target, self.path(relative))
            code, out, err = self.run_init()
            self.assertEqual(code, 0, err)
            self.assertIn("exists: " + self.path(relative), out)
            self.assertFalse(os.path.exists(target))
        existing = self.write(os.path.join(self.tmp, "victim"), "keep")
        os.remove(self.path("projects/AGENTS.md"))
        os.symlink(existing, self.path("projects/AGENTS.md"))
        self.run_init()
        with open(existing) as handle:
            self.assertEqual(handle.read(), "keep")

    def test_planted_directory_link_below_projects_is_refused(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        os.makedirs(self.path("projects"))
        os.symlink(outside, self.path("projects/_default"))
        code, _, err = self.run_init()
        self.assertEqual(code, 1)
        self.assertIn("symlinks are not followed", err)
        self.assertEqual(os.listdir(outside), [])

    def test_users_own_directory_links_are_kept(self):
        dotfiles = os.path.join(self.tmp, "dotfiles")
        os.makedirs(dotfiles)
        os.makedirs(self.new)
        os.symlink(dotfiles, self.path("context"))
        code, out, err = self.run_init()
        self.assertEqual(code, 0, err)
        self.assertIn("exists: " + self.path("context"), out)

    def test_wrong_kinds_of_entry_are_errors(self):
        self.write(self.path("types"), "a file")
        code, _, err = self.run_init()
        self.assertEqual(code, 1)
        self.assertIn("not a directory", err)
        os.remove(self.path("types"))
        os.remove(self.path("config.md"))
        os.mkdir(self.path("config.md"))
        code, _, err = self.run_init()
        self.assertEqual(code, 1)
        self.assertIn("is a directory", err)

    def test_data_root_that_is_a_file(self):
        self.write(self.new, "x")
        code, _, err = self.run_init()
        self.assertEqual(code, 1)
        self.assertEqual(err.count("\n"), 1)


class LocationTest(support.RootCase):
    def refused(self, root, needle):
        with self.assertRaisesRegex(HarnessError, needle):
            initroot.init_data_root(root)

    def test_temporary_directories(self):
        for root in ("/tmp/harness-x", "/private/tmp/harness-x", "/var/tmp/harness-x",
                     os.path.join(self.tmp, "x"), "/TMP/harness-x"):
            if root.startswith("/TMP") and not os.path.exists("/TMP"):
                continue  # a case-sensitive file system
            with self.subTest(root=root):
                if root.startswith("/private/tmp/") and \
                        os.path.realpath("/tmp") != "/private/tmp":
                    self.skipTest("/private/tmp is a temporary directory only where /tmp "
                                  "links to it (macOS)")
                if not os.path.exists(root):  # a failure here must not leave it behind
                    self.addCleanup(shutil.rmtree, root, True)
                self.refused(root, "temporary directory")
                self.assertFalse(os.path.exists(root))

    def test_the_command_refuses_a_temporary_directory(self):
        done = self.launcher("init", "--data-root", os.path.join(self.tmp, "x"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("temporary directory", done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x")))

    def test_projects_and_the_harness_repo(self):
        with mock.patch.object(initroot, "temp_directories", return_value=[]):
            for name in ("projects/x", "a/Projects/b", "x/projects"):
                self.refused(os.path.join(self.tmp, name), 'named "projects"')
            self.refused(os.path.join(support.REPO, "data"), "inside the harness repo")
            self.refused(support.REPO, "inside the harness repo")
            repo = os.path.join(self.tmp, "r", "projects", "harness")
            with self.assertRaisesRegex(HarnessError, "orchestrator can write"):
                initroot.check_location(os.path.join(self.tmp, "r"), repo)

    def test_empty_flag(self):
        done = self.launcher("init", "--data-root", "")
        self.assertEqual(done.returncode, 1)
        self.assertIn("must not be empty", done.stderr)


if __name__ == "__main__":
    support.unittest.main()
