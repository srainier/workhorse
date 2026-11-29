"""Fixtures for launcher tests that need paths outside temporary directories.

The launcher refuses data roots and workspaces in temporary directories, so these tests
build a throwaway tree under ~/harness-cli-scratch/tests/ (from the password database, not
$HOME) and remove it afterwards. No real CLI is ever run: the configured CLIs are stand-in
scripts.
"""
import binascii
import json
import os
import pwd
import shutil
import subprocess
import tempfile  # noqa: F401  (used by tests through this module)
import unittest

import support  # noqa: F401  (puts lib/ on sys.path)

from harness_run import anchors, briefs, commands, launch, roots  # noqa: E402

HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
SCRATCH = os.path.join(HOME, "harness-cli-scratch", "tests")
REPO = support.REPO
JOB_ID = "20261127-1200-demo"
TASK = "004-x"
ROUND = os.path.join("attempts", "01", "rounds", "01")


def git(*args, cwd=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": HOME, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null"}
    subprocess.run(["/usr/bin/git"] + list(args), cwd=cwd, env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _remove_if_empty(path):
    try:
        os.rmdir(path)
    except OSError:
        pass


def document(fields, body="Body.\n"):
    return support.document(fields, body)


class ScratchCase(unittest.TestCase):
    """A data root, project, job and task under ~/harness-cli-scratch/tests/<random>/."""

    def setUp(self):
        os.makedirs(SCRATCH, exist_ok=True)
        self.addCleanup(_remove_if_empty, SCRATCH)  # runs last: cleanups run in reverse
        self.base = os.path.join(SCRATCH, binascii.hexlify(os.urandom(6)).decode())
        os.mkdir(self.base)
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = os.path.join(self.base, "data")
        self.bin = os.path.join(self.base, "clis", "bin")  # install tree: <base>/clis
        os.makedirs(self.bin)
        self.clis = {}
        for name in ("claude", "codex"):
            path = os.path.join(self.bin, name)
            with open(path, "w") as handle:
                handle.write("#!/bin/sh\nexit 0\n")
            os.chmod(path, 0o755)
            self.clis[name] = path
        self.project_dir = os.path.join(self.root, "projects", "demo")
        self.job = os.path.join(self.project_dir, "jobs", JOB_ID)
        self.task_dir = os.path.join(self.job, "tasks", TASK)
        os.makedirs(os.path.join(self.task_dir, ROUND, "reviews"))
        self.workspaces = []
        self.config()
        self.project()
        self.task()

    # -- files ----------------------------------------------------------------------------

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write(text)
        return path

    def config(self, clis=None, **fields):
        # The whole scratch tree is allowed unless a test says otherwise (DROP: unset).
        base = {"harness_path": REPO, "clis": self.clis if clis is None else clis,
                "allowed_workspace_roots": [self.base],
                "defaults": {"model": "sonnet", "effort": "default"}}
        base.update(fields)
        base = {k: v for k, v in base.items() if v is not _DROP}
        return self.write(os.path.join(self.root, "config.md"), document(base))

    def project(self, workspaces=None):
        entries = self.workspaces if workspaces is None else workspaces
        return self.write(
            os.path.join(self.project_dir, "project.md"),
            document({"name": "demo", "workspaces": entries, "defaults": {}}),
        )

    def task(self, workspaces=(), **fields):
        base = {"id": TASK, "type": "worker", "workspaces": list(workspaces),
                "reviewers": [{"name": "review", "type": "reviewer", "focus": "x"}]}
        base.update(fields)
        return self.write(os.path.join(self.task_dir, "task.md"), document(base))

    def add_workspace(self, name, path, kind="git"):
        self.workspaces.append({"name": name, "path": path, "kind": kind})
        self.project()
        return path

    def git_repo(self, name="ws"):
        path = os.path.join(self.base, name)
        os.makedirs(path)
        git("init", "-q", path)
        self.write(os.path.join(path, "file.txt"), "x\n")
        git("-c", "user.email=t@t", "-c", "user.name=t", "add", "file.txt", cwd=path)
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "one", cwd=path)
        return path

    def worktree(self, repo, name):
        path = os.path.join(self.base, name)
        git("worktree", "add", "-q", path, cwd=repo)
        return path

    def brief(self, kind="work", provider="claude", reviewer="review", overrides=None,
              **fields):
        if kind == "work":
            name, rel_dir = "work", ROUND
        elif kind == "decide":
            name, rel_dir = "decision", ROUND
        else:
            name, rel_dir = reviewer, os.path.join(ROUND, "reviews")
        output = "/".join(["tasks", TASK, rel_dir, name + ".md"])
        base = {
            "run": kind, "job": JOB_ID, "task": TASK, "attempt": 1, "round": 1,
            "reviewer": reviewer if kind == "review" else None,
            "type_file": "harness:types/worker.md", "provider": provider,
            "model": "default", "effort": "default", "launch": "cli",
            "launch_reason": "provider-differs", "output": output,
            "output_mode": "write" if kind == "work" else "return",
            "started": "2026-11-27T12:00",
        }
        base.update(fields)
        base.update(overrides or {})
        base = {k: v for k, v in base.items() if v is not _DROP}
        return self.write(os.path.join(self.task_dir, rel_dir, name + ".brief.md"),
                          document(base))

    # -- the launcher ---------------------------------------------------------------------

    def args(self, no_path_lookup=False, root=None):
        argv = ["--data-root", root or self.root]
        if no_path_lookup:
            argv.append("--no-path-lookup")
        return argv

    def prepare(self, brief_path, no_path_lookup=False, environ=None, root=None):
        parsed = anchors.parse_launch_args("start", self.args(no_path_lookup, root) + [brief_path])
        environ = {"PATH": "/usr/bin:/bin"} if environ is None else environ
        return launch.prepare(parsed, brief_path, environ=environ, run_id="20261127-120000-0000abcd")

    def assertRefusedWith(self, needle, brief_path, **kwargs):
        from harness_run.errors import HarnessError
        with self.assertRaises(HarnessError) as caught:
            self.prepare(brief_path, **kwargs)
        message = str(caught.exception)
        self.assertNotIn("\n", message)
        self.assertIn(needle, message)
        return caught.exception


_DROP = object()
DROP = _DROP
