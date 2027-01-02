"""Shared test setup: a throwaway data root with one project, job and task."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(REPO, "lib"))

from harness_run import resolve  # noqa: E402
from harness_run.errors import HarnessError  # noqa: E402

LAUNCHER = os.path.join(REPO, "bin", "harness-run")
TASK = "004-x"
TEMPLATE_DEFAULTS = {"model": "sonnet", "effort": "default"}


def document(fields, body="Body.\n"):
    """A harness file. JSON values are valid YAML flow values."""
    lines = ["%s: %s" % (key, json.dumps(value)) for key, value in fields.items()]
    return "---\n%s\n---\n\n%s" % ("\n".join(lines), body)


class RootCase(unittest.TestCase):
    """Each test gets a fresh data root. Setting methods rewrite whole files."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="harness-test-"))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = os.path.join(self.tmp, "data")
        self.project_dir = os.path.join(self.root, "projects", "demo")
        self.job = os.path.join(self.project_dir, "jobs", "20261125-1430-demo")
        self.task_id = TASK
        os.makedirs(self.job)
        self.config()
        self.project()
        self.task()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(text, bytes) else "w"
        with open(path, mode) as handle:
            handle.write(text)
        return path

    def config(self, defaults=None):
        defaults = TEMPLATE_DEFAULTS if defaults is None else defaults
        return self.write(
            os.path.join(self.root, "config.md"),
            document({"harness_path": REPO, "defaults": defaults}),
        )

    def project(self, defaults=None, **fields):
        fields = dict({"name": "demo", "workspaces": []}, **fields)
        fields["defaults"] = defaults or {}
        return self.write(os.path.join(self.project_dir, "project.md"), document(fields))

    def owner(self, rules=None, approval=None):
        from harness_run import project, frontmatter
        path = os.path.join(self.root, "config.md")
        with open(path, "rb") as handle:
            fields = frontmatter.parse_document(handle.read())
        if rules is not None:
            self.project(authority=rules)
            fields["authority_pins"] = dict(demo=project.identity(rules))
        if approval:
            fields.setdefault("owner_approvals", []).append(approval)
        fields["owner_approval"] = approval
        self.write(path, document(fields))

    def task_path(self, name="task.md"):
        return os.path.join(self.job, "tasks", self.task_id, name)

    def task(self, reviewer=None, reviewers=None, **fields):
        if reviewers is None:
            entry = dict({"name": "review", "type": "reviewer", "focus": "x"}, **(reviewer or {}))
            reviewers = [entry]
        base = {"id": self.task_id, "type": "worker", "workspaces": [], "reviewers": reviewers}
        base.update(fields)
        return self.write(self.task_path(), document(base))

    def type(self, layer, name, **fields):
        base = {
            "project": self.project_dir, "user": self.root,
        }[layer]
        fields = dict({"name": name, "description": "x", "review_rules_version": 4}, **fields)
        return self.write(os.path.join(base, "types", name + ".md"), document(fields))

    def work_brief(self, provider="claude", attempt="01", round_="01", **fields):
        base = {"run": "work", "task": self.task_id}
        if provider is not None:
            base["provider"] = provider
        base.update(fields)
        return self.write(
            self.task_path(os.path.join("attempts", attempt, "rounds", round_, "work.brief.md")),
            document(base),
        )

    # -- resolving ----------------------------------------------------------------------

    def resolve(self, kind="work", orchestrator="claude", worked="claude", **options):
        """Resolve a run. For reviews, a work brief with provider `worked` is written."""
        if kind == "review":
            options.setdefault("reviewer", "review")
            if "work_brief" not in options:
                options["work_brief"] = self.work_brief(worked)
        request = resolve.Request(
            job_dir=options.pop("job_dir", self.job),
            task=options.pop("task", self.task_id),
            kind=kind,
            orchestrator=orchestrator,
            data_root=options.pop("data_root", self.root),
            **options
        )
        return resolve.resolve_run(request)

    def line(self, *args, **kwargs):
        r = self.resolve(*args, **kwargs)
        return "%s / %s / %s / %s (%s)" % (
            r.provider, r.model, r.effort, r.launch, r.launch_reason
        )

    def assertRefused(self, *needles, **kwargs):
        with self.assertRaises(HarnessError) as caught:
            self.resolve(**kwargs)
        message = str(caught.exception)
        self.assertNotIn("\n", message)
        for needle in needles:
            self.assertIn(needle, message)
        return message

    def launcher(self, *args, env=None, cwd=None, prefix=()):
        environment = {"PATH": "/usr/bin:/bin", "HOME": self.tmp}
        environment.update(env or {})
        return subprocess.run(
            list(prefix) + [LAUNCHER] + list(args), env=environment, cwd=cwd or self.tmp,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
            timeout=60,
        )
