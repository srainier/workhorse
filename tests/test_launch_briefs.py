"""Brief validation and trust anchors of `start` and `run` (spec sections 8.1, 9.5, 9.6)."""
import json
import os
import subprocess
import tempfile

import launchsupport as L
from harness_run import anchors
from harness_run.anchors import UsageError, parse_launch_args


class BriefValidation(L.ScratchCase):
    def test_every_kind_accepted(self):
        for kind in ("work", "review", "decide"):
            for provider in ("claude", "codex"):
                plan = self.prepare(self.brief(kind, provider))
                self.assertEqual((plan.kind, plan.provider), (kind, provider))

    def test_fields_must_match_the_path(self):
        cases = [
            ({"run": "review"}, "run"),
            ({"job": "20261127-1200-other"}, "job"),
            ({"task": "005-y"}, "task"),
            ({"attempt": 2}, "attempt"),
            ({"round": "02"}, "round"),
            ({"attempt": True}, "attempt"),
            ({"launch": "native"}, "launch"),
            ({"output": "tasks/004-x/attempts/01/rounds/01/other.md"}, "output"),
            ({"output": "/abs/work.md"}, "output"),
            ({"output_mode": "return"}, "output_mode"),
            ({"launch": L.DROP}, "launch: missing"),
            ({"output_mode": L.DROP}, "output_mode: missing"),
            ({"model": L.DROP}, "model: missing"),
        ]
        for fields, needle in cases:
            with self.subTest(fields=fields):
                self.assertRefusedWith(needle, self.brief("work", "claude", **fields))

    def test_reviewer_must_match_the_file_name(self):
        self.assertRefusedWith("reviewer", self._wrong_reviewer())

    def _wrong_reviewer(self):
        return self.brief("review", "claude", overrides={"reviewer": "other"})

    def test_work_brief_with_a_reviewer(self):
        self.assertRefusedWith("reviewer", self.brief("work", "claude", overrides={"reviewer": "review"}))

    def test_provider_values(self):
        for value in ("gpt", "orchestrator", "other", None, ["claude"]):
            with self.subTest(value=value):
                self.assertRefusedWith(
                    "provider", self.brief("work", "claude", overrides={"provider": value}))

    def test_attempt_and_round_forms(self):
        self.prepare(self.brief("work", "claude", attempt="01", round="1"))

    def test_model_and_effort_injection(self):
        cases = [
            ("claude", {"model": "--dangerously-skip-permissions"}, "model"),
            ("claude", {"model": "opus --settings x"}, "model"),
            ("claude", {"model": "gpt-6.2-sol"}, "not a claude model"),
            ("codex", {"model": "opus"}, "not a codex model"),
            ("codex", {"model": 'x" -c sandbox_mode="danger'}, "model"),
            ("codex", {"model": "a\nb"}, "model"),
            ("codex", {"model": ""}, "model"),
            ("codex", {"model": 5}, "model"),
            ("claude", {"effort": "ultra"}, "not a claude effort"),
            ("codex", {"effort": 'high"\n'}, "effort"),
            ("codex", {"effort": "--x"}, "effort"),
        ]
        for provider, fields, needle in cases:
            with self.subTest(fields=fields):
                self.assertRefusedWith(needle, self.brief("review", provider, **fields))
        plan = self.prepare(self.brief("review", "codex", model="custom-model:v1"))
        self.assertIn("custom-model:v1", plan.argv)

    def test_brief_location(self):
        good = self.brief("work", "claude")
        self.assertRefusedWith("absolute", "relative/work.brief.md")
        self.assertRefusedWith("not below the data root", "/Users/shane/work.brief.md")
        self.assertRefusedWith("not <data root>", os.path.join(self.task_dir, "work.brief.md"))
        superseded = good.replace("work.brief.md", "work.brief.superseded-failed-20261127-120000.md")
        os.rename(good, superseded)
        self.assertRefusedWith("not <data root>", superseded)
        self.assertRefusedWith("no such file", good)
        os.rename(superseded, good)
        self.assertRefusedWith(". or ..", os.path.join(self.task_dir, L.ROUND, "..", "01", "work.brief.md"))
        self.assertRefusedWith("not <data root>", os.path.join(self.task_dir, L.ROUND, "foo.brief.md"))
        self.assertRefusedWith("not <data root>", os.path.join(self.task_dir, L.ROUND, "work.md"))

    def symlink_component(self, path):
        os.rename(path, path + ".real")
        os.symlink(path + ".real", path)

    def test_symlinked_job_paths(self):
        brief = self.brief("work", "claude")
        for path in (self.job, self.task_dir, os.path.join(self.task_dir, "attempts"),
                     os.path.join(self.root, "projects"), self.project_dir):
            with self.subTest(path=path):
                self.symlink_component(path)
                self.assertRefusedWith("symlink", brief)
                os.unlink(path)
                os.rename(path + ".real", path)
        self.prepare(brief)
        self.symlink_component(brief)
        self.assertRefusedWith("symlink", brief)

    def test_symlinked_output_and_task_paths(self):
        brief = self.brief("work", "claude")
        output = brief.replace(".brief.md", ".md")
        os.symlink("/Users/shane/nowhere", output)
        self.assertRefusedWith("symlink", brief)
        os.unlink(output)
        os.makedirs(os.path.join(self.base, "out"))
        os.symlink(os.path.join(self.base, "out"), os.path.join(self.task_dir, "output"))
        self.assertRefusedWith("symlink", brief)
        os.unlink(os.path.join(self.task_dir, "output"))
        os.rename(os.path.join(self.task_dir, "task.md"), os.path.join(self.base, "task.md"))
        os.symlink(os.path.join(self.base, "task.md"), os.path.join(self.task_dir, "task.md"))
        self.assertRefusedWith("symlink", brief)

    def test_task_id_mismatch_and_missing_task(self):
        self.task(id="005-y")
        self.assertRefusedWith("id", self.brief("work", "claude"))
        os.unlink(os.path.join(self.task_dir, "task.md"))
        self.assertRefusedWith("no such file", self.brief("work", "claude"))

    def test_data_root_through_a_link(self):
        link = os.path.join(self.base, "root-link")
        os.symlink(self.root, link)
        brief = self.brief("work", "claude")
        plan = self.prepare(link + brief[len(self.root):], root=link)
        self.assertEqual(plan.data_root, self.root)
        plan = self.prepare(brief, root=link)
        self.assertEqual(plan.data_root, self.root)


class LaunchArguments(L.unittest.TestCase):
    def test_accepted(self):
        args = parse_launch_args("start", ["--data-root", "/d", "/d/a.brief.md", "/d/b.brief.md"])
        self.assertEqual(args, anchors.LaunchArgs("/d", False, ("/d/a.brief.md", "/d/b.brief.md")))
        args = parse_launch_args("run", ["--data-root", "/d", "--no-path-lookup", "/d/a"])
        self.assertTrue(args.no_path_lookup)

    def test_refused(self):
        cases = [
            ("start", []),
            ("start", ["/d/a"]),
            ("start", ["--data-root"]),
            ("start", ["--data-root", "/d"]),
            ("start", ["--data-root=/d", "/d/a"]),
            ("start", ["--data-roo", "/d", "/d/a"]),
            ("start", ["--data-root", "relative", "/d/a"]),
            ("start", ["--data-root", "-x", "/d/a"]),
            ("start", ["--data-root", "", "/d/a"]),
            ("start", ["--no-path-lookup", "--data-root", "/d", "/d/a"]),
            ("start", ["--data-root", "/d", "/d/a", "--data-root", "/fake"]),
            ("start", ["--data-root", "/d", "--data-root", "/fake", "/d/a"]),
            ("start", ["--data-root", "/d", "/d/a", "--data-root=/fake"]),
            ("start", ["--data-root", "/d", "--no-path-lookup", "--no-path-lookup", "/d/a"]),
            ("start", ["--data-root", "/d", "/d/a", "--no-path-lookup"]),
            ("start", ["--data-root", "/d", "--", "/d/a"]),
            ("start", ["--data-root", "/d", "--verbose", "/d/a"]),
            ("start", ["--data-root", "/d", "-h"]),
            ("start", ["--data-root", "/d", "rel.brief.md"]),
            ("run", ["--data-root", "/d", "/d/a", "/d/b"]),
            ("wait", ["--data-root", "/d", "/d/a"]),
        ]
        for subcommand, argv in cases:
            with self.subTest(argv=argv):
                with self.assertRaises(UsageError):
                    parse_launch_args(subcommand, argv)


class DataRootAnchor(L.ScratchCase):
    def test_temp_projects_and_missing_config(self):
        brief = self.brief("review", "claude")
        temp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, temp)
        self.assertRefusedWith("temporary", brief, root=temp)
        nested = os.path.join(self.root, "projects", "demo", "fake")
        os.makedirs(nested)
        self.write(os.path.join(nested, "config.md"), L.document({"harness_path": L.REPO}))
        self.assertRefusedWith('"projects"', brief, root=nested)
        empty = os.path.join(self.base, "empty")
        os.makedirs(empty)
        self.assertRefusedWith("no config.md", brief, root=empty)
        self.assertRefusedWith("not a directory", brief, root=os.path.join(self.base, "nope"))
        self.assertRefusedWith("launcher", brief, root=L.REPO)

    def test_temp_list_ignores_a_narrowing_tmpdir(self):
        temps = anchors.temp_directories({"TMPDIR": "/Users/shane/somewhere"})
        self.assertIn("/private/tmp", temps)
        self.assertIn("/private/var/folders", temps)
        self.assertIn("/Users/shane/somewhere", temps)  # only ever adds
        self.assertIn("/private/var/tmp", anchors.temp_directories({}))


HOSTILE_SCRIPT = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from harness_run import anchors, launch
from harness_run.errors import HarnessError
args = anchors.parse_launch_args("start", sys.argv[2:])
try:
    plan = launch.prepare(args, args.briefs[0], run_id="20261127-120000-0000abcd")
    print(json.dumps({"argv": plan.argv, "env": plan.env, "data_root": plan.data_root}))
except HarnessError as error:
    print(json.dumps({"error": str(error), "category": getattr(error, "category", None)}))
"""


class HostileEnvironment(L.ScratchCase):
    """The library run in a fresh process whose environment a sandboxed session chose."""

    def run_hostile(self, env, *extra):
        brief = self.brief("work", "codex")
        script = os.path.join(self.base, "hostile.py")
        self.write(script, HOSTILE_SCRIPT)
        argv = ["/usr/bin/python3", "-I", "-B", script, os.path.join(L.REPO, "lib"),
                "--data-root", self.root] + list(extra) + [brief]
        done = subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60, cwd=self.base)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_environment_is_an_allow_list(self):
        evil = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(lambda: (os.unlink(evil + "/codex"), os.rmdir(evil)))
        self.write(evil + "/codex", "#!/bin/sh\n")
        os.chmod(evil + "/codex", 0o755)
        fake_root = os.path.join(self.base, "fake-root")
        os.makedirs(fake_root)
        env = {
            "HOME": evil, "PATH": evil + ":/usr/bin:/bin", "HARNESS_HOME": fake_root,
            "CODEX_HOME": evil, "CLAUDE_CONFIG_DIR": evil, "TMPDIR": evil,
            "ANTHROPIC_API_KEY": "k", "OPENAI_API_KEY": "k", "PYTHONPATH": evil,
            "GIT_DIR": evil, "LANG": "en_US.UTF-8", "TERM": "xterm;rm -rf",
            "LC_ALL": "C",
        }
        self.config(clis={"claude": None, "codex": self.clis["codex"]})
        result = self.run_hostile(env)
        self.assertEqual(result.get("error"), None, result)
        self.assertEqual(result["data_root"], self.root)
        self.assertEqual(result["argv"][0], self.clis["codex"])
        child = result["env"]
        self.assertEqual(child["HOME"], L.HOME)
        # Resolved and listed once: where /bin links to /usr/bin, that is one entry.
        system = dict.fromkeys(os.path.realpath(p) for p in ("/usr/bin", "/bin"))
        self.assertEqual(child["PATH"], ":".join(system))
        for name in ("HARNESS_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "ANTHROPIC_API_KEY",
                     "OPENAI_API_KEY", "PYTHONPATH", "GIT_DIR", "TERM"):
            self.assertNotIn(name, child)
        self.assertEqual(child["LANG"], "en_US.UTF-8")
        # The system's per-user temp directory, never the inherited one; Linux has none.
        temp = anchors.user_temp_directory()
        self.assertEqual(child.get("TMPDIR"), temp)
        expected = ["HOME", "LANG", "LC_ALL", "LOGNAME", "PATH", "SHELL", "USER"]
        self.assertEqual(sorted(child), sorted(expected + (["TMPDIR"] if temp else [])))

    def test_found_in_hostile_path_only(self):
        evil = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(lambda: (os.unlink(evil + "/codex"), os.rmdir(evil)))
        self.write(evil + "/codex", "#!/bin/sh\n")
        os.chmod(evil + "/codex", 0o755)
        self.config(clis={"claude": None, "codex": None})
        result = self.run_hostile({"PATH": evil, "HOME": evil})
        self.assertIn("not on PATH", result["error"])
        self.assertEqual(result["category"], "missing-binary")

    def test_no_path_lookup_ignores_path(self):
        self.config(clis={"claude": None, "codex": self.clis["codex"]})
        result = self.run_hostile({"PATH": self.bin + ":/usr/bin"}, "--no-path-lookup")
        self.assertEqual(result["argv"][0], self.clis["codex"])
        self.assertEqual(result["env"]["PATH"], ":".join(anchors.SYSTEM_PATH))

    def test_home_from_password_database(self):
        self.config(clis={"claude": None, "codex": self.clis["codex"]})
        ws = os.path.join(self.base, "fakehome")
        os.makedirs(ws)
        self.add_workspace("ws", ws, "folder")
        self.task(workspaces=["ws"])
        # $HOME pointing at the workspace's parent does not make the real home grantable,
        # and the real home is still refused.
        self.workspaces = []
        self.add_workspace("ws", L.HOME, "folder")
        result = self.run_hostile({"PATH": "/usr/bin", "HOME": ws})
        self.assertIn("home", result["error"])
