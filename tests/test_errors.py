"""Invalid input to resolve: values, type lookup, paths, links and the command line."""
import glob
import os
import shutil

import support
from harness_run.errors import HarnessError


class ValueErrorTest(support.RootCase):
    def places(self):
        """(label, prefix, writer) for each of the places a field can be."""
        return [
            ("data:config.md", "defaults.", lambda f: self.config(f)),
            ("project:project.md", "defaults.", lambda f: self.project(f)),
            ("project:types/worker.md", "", lambda f: self.type("project", "worker", **f)),
            ("tasks/004-x/task.md", "", lambda f: self.task(**f)),
        ]

    def reset(self):
        self.config()
        self.project()
        self.task()
        shutil.rmtree(os.path.join(self.project_dir, "types"), ignore_errors=True)

    BAD = [
        ({"provider": "gemini"}, "provider"),
        ({"provider": None}, "provider"),
        ({"provider": ["codex"]}, "provider"),
        ({"launch": "background"}, "launch"),
        ({"launch": True}, "launch"),
        ({"model": "sonet"}, "model"),
        ({"model": "gpt5"}, "model"),
        ({"model": "Opus"}, "model"),
        ({"model": "opus "}, "model"),
        ({"model": "claude-x y"}, "model"),
        ({"model": "gpt-\nx"}, "model"),
        ({"model": "gpt-$(id)"}, "model"),
        ({"model": "claude-" + "x" * 100}, "model"),
        ({"model": None}, "model"),
        ({"model": 5}, "model"),
        ({"effort": "extreme"}, "effort"),
        ({"effort": 3}, "effort"),
        ({"effort": None}, "effort"),
        ({"claude": "opus"}, "claude"),
        ({"codex": None}, "codex"),
        ({"codex": []}, "codex"),
        ({"codex": {"model": "opus"}}, "codex.model"),
        ({"claude": {"model": "gpt-1"}}, "claude.model"),
        ({"codex": {"model": "-m"}}, "codex.model"),
        ({"codex": {"model": "a b"}}, "codex.model"),
        ({"codex": {"model": "a;b"}}, "codex.model"),
        ({"codex": {"model": "x" * 101}}, "codex.model"),
        ({"codex": {"model": ""}}, "codex.model"),
        ({"codex": {"model": None}}, "codex.model"),
        ({"claude": {"effort": "ultra"}}, "claude.effort"),
        ({"codex": {"effort": "huge"}}, "codex.effort"),
        ({"codex": {"effort": None}}, "codex.effort"),
        ({"codex": {"temperature": "1"}}, "codex"),
    ]

    def test_every_bad_value_at_every_level_even_when_unused(self):
        for label, prefix, write in self.places():
            for fields, field in self.BAD:
                self.reset()
                write(fields)
                with self.subTest(label=label, fields=fields):
                    # Valid for every kind of run: all of them validate these levels.
                    kinds = ["work", "review", "decide"]
                    if label == "project:types/worker.md":
                        kinds = ["work"]
                    for kind in kinds:
                        self.assertRefused("%s: %s%s: " % (label, prefix, field), kind=kind)

    def test_fields_not_allowed_at_their_level(self):
        cases = [
            (self.places()[0], {"provider": "other"}),
            (self.places()[1], {"provider": "same"}),
            (self.places()[0], {"review_provider": "orchestrator"}),
            (self.places()[2], {"review_provider": "codex"}),
            (self.places()[3], {"provider": "same"}),
            (self.places()[3], {"review_provider": "orchestrator"}),
        ]
        for (label, prefix, write), fields in cases:
            self.reset()
            write(fields)
            field = next(iter(fields))
            self.assertRefused("%s: %s%s: " % (label, prefix, field))

    def test_reviewer_entry_values(self):
        for fields, field in self.BAD + [({"review_provider": "codex"}, "review_provider")]:
            self.task(reviewer=fields)
            with self.subTest(fields=fields):
                self.assertRefused(
                    "task.md: reviewers[review].%s: " % field, kind="review")

    def test_reviewer_and_decider_types_are_validated(self):
        self.type("project", "reviewer", model="sonet")
        self.assertRefused("project:types/reviewer.md: model", kind="review")
        self.type("user", "decider", review_provider="same")
        self.assertRefused("data:types/decider.md: review_provider", kind="decide")
        self.resolve("work")  # neither type is in a work run's chain

    def test_unknown_keys_are_ignored(self):
        self.config({"temperature": 1, "max_rounds": 3, "clis": {"x": 1}})
        self.task(provder="codex", clis={"claude": "/tmp/x"})
        self.assertEqual(self.resolve().provider, "claude")

    def test_defaults_absent_null_or_not_a_map(self):
        for text in ("---\nname: d\n---\n", "---\ndefaults:\n  # model: x\n---\n"):
            self.write(os.path.join(self.project_dir, "project.md"), text)
            self.resolve()
        self.write(os.path.join(self.project_dir, "project.md"), "---\ndefaults: [a]\n---\n")
        self.assertRefused("project:project.md: defaults: must be a map")

    def test_first_error_wins(self):
        self.task(model="sonet", effort="extreme")
        self.assertNotIn("effort", self.assertRefused("model"))

    def test_hostile_values_stay_on_one_ascii_line(self):
        self.task(model="x\n\u001b[31mharness-run: ok☃" + "y" * 5000)
        message = self.assertRefused("model")
        self.assertTrue(message.isascii())
        self.assertLess(len(message), 400)

    def test_parse_errors_name_the_file_and_line(self):
        self.write(self.task_path(), "---\ntype: worker\ntype: worker\n---\n")
        self.assertRefused("tasks/004-x/task.md: line 3: duplicate key")
        self.write(os.path.join(self.root, "config.md"), "no frontmatter")
        self.assertRefused("data:config.md: no frontmatter")

    def test_task_shape(self):
        self.task(id="005-y")
        self.assertRefused("task.md: id:", "does not match")
        for value in ("api", [1], [None], [""], {"a": 1}):
            self.task(workspaces=value)
            self.assertRefused("task.md: workspaces:")
        self.write(self.task_path(), "---\nid: 004-x\n---\n")
        self.assertRefused("task.md: type: missing")

    def test_reviewer_lookup(self):
        self.assertRefused('no reviewer named "nobody"', kind="review", reviewer="nobody")
        entry = {"name": "review", "type": "reviewer"}
        self.task(reviewers=[entry, entry])
        self.assertRefused("more than one reviewer", kind="review")
        for value in ("review", [None], {"name": "review"}):
            self.task(reviewers=value)
            self.assertRefused("task.md: reviewers:", kind="review")
        self.task(reviewers=[{"name": "review"}])
        self.assertRefused("reviewers[review].type: missing", kind="review")

    def test_request_arguments(self):
        self.assertRefused("--kind", kind="plan")
        self.assertRefused("--orchestrator", orchestrator="gemini")
        for task in ("x", "../x", "004-x/..", "004-x/../004-x", ""):
            self.assertRefused("--task", task=task)
        self.assertRefused("--reviewer: required", kind="review", reviewer=None)
        for name in ("../x", "a/b", "", ".hidden"):
            self.assertRefused("--reviewer", kind="review", reviewer=name)
        self.assertRefused("--reviewer: only", reviewer="review")
        self.assertRefused("--work-brief: only", work_brief=self.work_brief())

    def test_missing_files(self):
        self.assertRefused("tasks/009-z/task.md: no such file", task="009-z")
        os.remove(os.path.join(self.project_dir, "project.md"))
        self.assertRefused("project:project.md: no such file")
        os.remove(os.path.join(self.root, "config.md"))
        self.assertRefused("data:config.md: no such file", "harness-run init")


class TypeLookupTest(support.RootCase):
    def used(self):
        result = self.resolve()
        return result.type_file, result.model

    def test_layers(self):
        self.assertEqual(self.used(), ("harness:types/worker.md", "sonnet"))
        self.type("user", "worker", model="opus")
        self.assertEqual(self.used(), ("data:types/worker.md", "opus"))
        self.type("project", "worker", model="haiku")
        self.assertEqual(self.used(), ("project:types/worker.md", "haiku"))

    def test_qualified_names(self):
        self.type("user", "worker", model="opus")
        self.type("project", "worker", model="haiku")
        for name, expected in (("builtin:worker", ("harness:types/worker.md", "sonnet")),
                               ("user:worker", ("data:types/worker.md", "opus")),
                               ("project:worker", ("project:types/worker.md", "haiku"))):
            self.task(type=name)
            self.assertEqual(self.used(), expected)

    def test_qualified_reviewer_and_decider_layers(self):
        self.type("project", "reviewer", model="haiku", provider="claude")
        self.task(reviewer={"type": "builtin:reviewer"})
        self.assertEqual(self.resolve("review").type_file, "harness:types/reviewer.md")
        self.type("user", "decider")
        self.assertEqual(self.resolve("decide").type_file, "data:types/decider.md")
        self.type("project", "decider")
        self.assertEqual(self.resolve("decide").type_file, "project:types/decider.md")

    def test_decide_ignores_the_task_type(self):
        self.task(type="no-such-type")
        self.assertEqual(self.resolve("decide").type_file, "harness:types/decider.md")
        self.resolve("review")

    def test_not_found(self):
        self.task(type="nothing")
        self.assertRefused('task.md: type: no type "nothing" in the project, user or built-in')
        self.task(type="user:worker")
        self.assertRefused('no type "user:worker" in the user layer')
        self.task(reviewer={"type": "nothing"})
        self.assertRefused("reviewers[review].type: no type", kind="review")

    def test_hostile_names(self):
        self.write(os.path.join(self.project_dir, "secret.md"), "---\nname: s\n---\n")
        for name in ("../secret", "../../types/worker", "/etc/passwd", "a/b", "", ".x",
                     "other:worker", "builtin:../worker", "builtin:", 5, None, ["worker"]):
            self.task(type=name)
            with self.subTest(name=name):
                self.assertRefused("task.md: type: ")

    def test_a_broken_higher_layer_is_an_error_not_skipped(self):
        types = os.path.join(self.project_dir, "types")
        self.write(os.path.join(types, "worker.md"), "no frontmatter")
        self.assertRefused("project:types/worker.md: no frontmatter")
        os.remove(os.path.join(types, "worker.md"))
        os.mkdir(os.path.join(types, "worker.md"))
        self.assertRefused("project:types/worker.md:")
        shutil.rmtree(types)
        os.makedirs(os.path.join(self.root, "types"))
        os.symlink("/nonexistent", os.path.join(self.root, "types", "worker.md"))
        self.assertRefused("data:types/worker.md: broken symlink")


class LinkAndPathTest(support.RootCase):
    def swap_for_link(self, path):
        moved = os.path.join(self.tmp, "moved-" + os.path.basename(path))
        os.rename(path, moved)
        os.symlink(moved, path)
        return moved

    def restore(self, path, moved):
        os.remove(path)
        os.rename(moved, path)

    def test_no_symlink_below_projects(self):
        self.type("project", "worker")
        brief = self.work_brief()
        types = os.path.join(self.project_dir, "types")
        for path in (
            self.project_dir,
            os.path.join(self.project_dir, "jobs"),
            self.job,
            os.path.join(self.project_dir, "project.md"),
            types,
            os.path.join(types, "worker.md"),
            os.path.join(self.job, "tasks"),
            os.path.dirname(self.task_path()),
            self.task_path(),
        ):
            moved = self.swap_for_link(path)
            with self.subTest(path=path):
                self.assertRefused("symlink")
            self.restore(path, moved)
        self.resolve()
        for path in (os.path.dirname(brief), brief):
            moved = self.swap_for_link(path)
            with self.subTest(path=path):
                self.assertRefused("symlink", kind="review", work_brief=brief)
            self.restore(path, moved)

    def test_user_owned_links_are_followed(self):
        self.type("user", "worker", model="opus")
        for path in (os.path.join(self.root, "config.md"), os.path.join(self.root, "types"),
                     os.path.join(self.root, "types", "worker.md")):
            self.swap_for_link(path)
        self.assertEqual(self.resolve().model, "opus")

    def test_linked_data_root_and_projects_directory(self):
        self.swap_for_link(os.path.join(self.root, "projects"))
        self.resolve()
        link = os.path.join(self.tmp, "root-link")
        os.symlink(self.root, link)
        real_job = self.job
        for root in (link, self.root):
            for job_root in (link, self.root):
                job = real_job.replace(self.root, job_root)
                self.resolve(data_root=root, job_dir=job)
                brief = self.work_brief().replace(self.root, job_root)
                self.resolve("review", data_root=root, job_dir=job, work_brief=brief)

    def test_job_dir_must_be_in_this_data_root(self):
        elsewhere = os.path.join(self.tmp, "other", "projects", "demo", "jobs", "j")
        shutil.copytree(self.job, elsewhere)
        for job in (elsewhere, self.project_dir, self.job + "/tasks", self.root, "/", "",
                    self.job + "/../../../..", os.path.join(self.root, "runtime", "jobs", "j"),
                    self.job + "\0"):
            with self.subTest(job=job):
                self.assertRefused("--job", job_dir=job)
        self.assertRefused("not a directory", job_dir=self.job + "-missing")
        self.resolve(job_dir=self.job + "/")

    def test_work_brief_must_be_this_tasks_current_one(self):
        good = self.work_brief("claude")
        rounds = os.path.dirname(good)
        bad = [
            os.path.join(rounds, "work.brief.superseded-failed-20261125-120000.md"),
            os.path.join(rounds, "work.md"),
            os.path.join(rounds, "reviews", "work.brief.md"),
            good.replace("004-x", "005-y"),
            good.replace("rounds/01", "rounds/1"),
            good.replace("attempts/01", "attempts.reset-20261125-120000/01"),
            good.replace(self.job, os.path.join(self.project_dir, "jobs", "another")),
            "/work.brief.md", "work.brief.md", "",
        ]
        for path in bad:
            if os.path.isabs(path) and path.startswith(self.tmp) and path != good:
                self.write(path, support.document({"run": "work", "provider": "claude"}))
            with self.subTest(path=path):
                self.assertRefused("--work-brief", kind="review", work_brief=path)
        self.assertRefused(
            "work.brief.md: no such file", kind="review",
            work_brief=good.replace("rounds/01", "rounds/07"))

    def test_work_brief_contents(self):
        for provider in ("gemini", "orchestrator", "other", 1, ["codex"]):
            path = self.work_brief(provider)
            self.assertRefused("work.brief.md: provider:", kind="review", work_brief=path)
        path = self.write(
            self.work_brief(), "---\nrun: work\nprovider: null\n---\n")
        self.assertRefused("provider: null", kind="review", work_brief=path)
        path = self.work_brief(run="review")
        self.assertRefused("run:", "not a work brief", kind="review", work_brief=path)
        path = self.work_brief(task="005-y")
        self.assertRefused("task:", kind="review", work_brief=path)


class CommandLineTest(support.RootCase):
    def args(self, **changes):
        values = {"--job": self.job, "--task": "004-x", "--kind": "work",
                  "--orchestrator": "claude", "--data-root": self.root}
        values.update(changes)
        out = ["resolve"]
        for key, value in values.items():
            if value is not None:
                out += [key, value]
        return out

    def assertOneLine(self, done, code, needle):
        self.assertEqual(done.returncode, code, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertEqual(done.stderr.count("\n"), 1, done.stderr)
        self.assertIn(needle, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_output_format(self):
        done = self.launcher(*self.args())
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout, (
            "provider: claude\nmodel: sonnet\neffort: default\nlaunch: native\n"
            "launch_reason: native\ntype_file: harness:types/worker.md\n"))

    def test_review_with_options(self):
        brief = self.work_brief()
        done = self.launcher(*self.args(**{"--kind": "review"}), "--reviewer", "review",
                             "--work-brief", brief, "--no-native-effort")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("provider: codex\n", done.stdout)

    def test_data_root_choice(self):
        no_flag = self.args(**{"--data-root": None})
        done = self.launcher(*no_flag, env={"HARNESS_HOME": self.root})
        self.assertEqual(done.returncode, 0, done.stderr)
        # The flag wins over the variable.
        done = self.launcher(*self.args(), env={"HARNESS_HOME": "/nonexistent"})
        self.assertEqual(done.returncode, 0, done.stderr)
        # Neither: ~/.harness.
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        os.symlink(self.root, os.path.join(home, ".harness"))
        job = self.job.replace(self.root, os.path.join(home, ".harness"))
        for env in ({"HOME": home}, {"HOME": home, "HARNESS_HOME": ""}):
            done = self.launcher(*self.args(**{"--data-root": None, "--job": job}), env=env)
            self.assertEqual(done.returncode, 0, done.stderr)

    def test_relative_paths_are_from_the_working_directory(self):
        done = self.launcher(*self.args(**{
            "--job": os.path.relpath(self.job, self.root), "--data-root": "."}), cwd=self.root)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_invalid_input_exits_1(self):
        self.task(model="sonet")
        done = self.launcher(*self.args())
        self.assertOneLine(
            done, 1, 'harness-run: error: tasks/004-x/task.md: model: "sonet" is not')

    def test_usage_errors_exit_2(self):
        cases = [
            ([], "required"),
            (["nonsense"], "invalid choice"),
            (["start", "x"], "invalid choice"),
            (["resolve"], "required"),
            (self.args(**{"--kind": "plan"}), "invalid choice"),
            (self.args(**{"--orchestrator": "x\ny"}), "invalid choice"),
            (self.args() + ["--force"], "unrecognized"),
            (self.args() + ["extra"], "unrecognized"),
            (self.args() + ["--task", "004-x"], "more than once"),
            (self.args() + ["--data-root=" + self.root], "more than once"),
            (self.args() + ["--no-native-effort", "--no-native-effort"], "more than once"),
            (self.args(**{"--orchestrator": None}) + ["--orch", "claude"], "required"),
            (self.args() + ["--no-native"], "unrecognized"),
        ]
        for argv, needle in cases:
            with self.subTest(argv=argv):
                self.assertOneLine(self.launcher(*argv), 2, needle)

    def test_help(self):
        done = self.launcher("resolve", "--help")
        self.assertEqual(done.returncode, 0)
        self.assertIn("--work-brief", done.stdout)

    def test_script_runs_through_a_link_and_ignores_the_environment(self):
        planted = os.path.join(self.tmp, "planted")
        self.write(os.path.join(planted, "harness_run", "__init__.py"), "raise SystemExit(9)")
        self.write(os.path.join(planted, "argparse.py"), "raise SystemExit(9)")
        link = os.path.join(planted, "hr")
        os.symlink(support.LAUNCHER, link)
        done = support.subprocess.run(
            [link] + self.args(), cwd=planted, env={"PYTHONPATH": planted, "HOME": self.tmp},
            stdout=support.subprocess.PIPE, stderr=support.subprocess.PIPE,
            universal_newlines=True)
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def copy_of_repo(self):
        repo = os.path.join(self.tmp, "repo")
        for part in ("bin", "lib", "types", "templates"):
            shutil.copytree(os.path.join(support.REPO, part), os.path.join(repo, part),
                            ignore=shutil.ignore_patterns("__pycache__"))
        return repo

    def test_resolve_writes_nothing(self):
        repo = self.copy_of_repo()

        def snapshot():
            return sorted(
                (os.path.join(top, name), os.lstat(os.path.join(top, name)).st_mtime_ns)
                for top, dirs, files in os.walk(self.tmp) for name in dirs + files)

        before = snapshot()
        done = support.subprocess.run(
            [os.path.join(repo, "bin", "harness-run")] + self.args(), cwd=self.tmp,
            env={"HOME": self.tmp}, stdout=support.subprocess.PIPE,
            stderr=support.subprocess.PIPE, universal_newlines=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(snapshot(), before)
        self.assertEqual(glob.glob(repo + "/**/__pycache__", recursive=True), [])

    def test_resolve_in_a_sandbox_that_denies_all_writes(self):
        sandbox = ["/usr/bin/sandbox-exec", "-p",
                   "(version 1)(allow default)(deny file-write*)"]
        probe = support.subprocess.run(
            sandbox + ["/usr/bin/true"], stdout=support.subprocess.DEVNULL,
            stderr=support.subprocess.DEVNULL) if os.path.exists(sandbox[0]) else None
        if probe is None or probe.returncode != 0:
            self.skipTest("sandbox-exec cannot be used here")
        done = self.launcher(*self.args(), prefix=sandbox)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("provider: claude\n", done.stdout)


class InternalErrorTest(support.unittest.TestCase):
    def test_unexpected_errors_are_one_line(self):
        import io
        from unittest import mock

        from harness_run import cli

        err = io.StringIO()
        with mock.patch.object(cli.resolve, "resolve_run", side_effect=KeyError("a\nb")):
            code = cli.main(
                ["resolve", "--job", "j", "--task", "t", "--kind", "work",
                 "--orchestrator", "claude"], out=io.StringIO(), err=err)
        self.assertEqual(code, 3)
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertIn("internal error: KeyError", err.getvalue())
        self.assertTrue(issubclass(HarnessError, Exception))


if __name__ == "__main__":
    support.unittest.main()
