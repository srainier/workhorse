"""Install a committed native Claude snapshot or add projects to an existing one."""
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

from . import initroot, locations
from .errors import HarnessError

RUNTIME = ("bin/harness-run", "lib", "templates", "types", "orchestrator.md",
           "docs/spec.md", "docs/runs.md", "docs/severity.md", "docs/vendoring.md")
OUTPUTS = ("workhorse", "harness", "HARNESS.md")


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], stderr=subprocess.PIPE)


def check_ignored(repo, paths):
    result = subprocess.run(["git", "-C", repo, "check-ignore", "--no-index", "-z", "--stdin"],
                            input=b"".join(os.fsencode(path) + b"\0" for path in paths),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode == 0:
        ignored = os.fsdecode(result.stdout).strip("\0").split("\0")
        raise HarnessError("Git ignores required paths: %s. Check git check-ignore -v, "
                           "narrow the patterns and retry." % ", ".join(ignored[:8]))
    if result.returncode != 1:
        raise HarnessError("git check-ignore failed: " + os.fsdecode(result.stderr).strip())


def project_files(project, templates, scope):
    project.mkdir(parents=True)
    text = (templates / "project.md").read_text(encoding="utf-8")
    note = "Change only files under %s/." % scope if scope else "Stay within the task's scope."
    (project / "project.md").write_text(
        text.replace("<project>", project.name).replace("<scope>", note), encoding="utf-8")


def populate(stage, revision, names, scope):
    snapshot = stage / "workhorse"
    templates = snapshot / "templates/vendor"
    data = stage / "harness"
    if revision:
        (snapshot / "VENDORED").touch()
        (snapshot / "ruff.toml").write_text('exclude = ["**/*"]\n')
        (snapshot / "VERSION").write_text(revision + "\n")
        initroot.init_data_root(str(data), str(snapshot), vendored=True)
        (data / ".gitignore").write_text("/runtime/\n")
        shutil.copyfile(templates / "environment.md", data / "context/environment.md")
        (data / "types/.gitkeep").touch()
        text = (snapshot / "templates/vendor.md").read_text(encoding="utf-8")
        (stage / "HARNESS.md").write_text(text.replace("<project>", names[0]), encoding="utf-8")
    for name in names + (["_default"] if revision else []):
        project = data / "projects" / name
        if name != "_default":
            project_files(project, templates, scope)
        for child in ("context", "types", "jobs"):
            (project / child).mkdir()
            (project / child / ".gitkeep").touch()


def smoke_test(repo, name):
    data = repo / "harness"
    jobs = data / "projects" / name / "jobs"
    with tempfile.TemporaryDirectory(dir=jobs, prefix="20000101-0000-check-") as tmp:
        task = Path(tmp) / "tasks/001-check"
        task.mkdir(parents=True)
        (task / "task.md").write_text("---\nid: 001-check\ntype: worker\nworkspaces: [repo]\n---\n")
        result = subprocess.run([repo / "workhorse/bin/harness-run", "resolve", "--data-root",
                                 data, "--job", tmp, "--task", "001-check", "--kind", "work",
                                 "--orchestrator", "claude"], capture_output=True, text=True)
        lines = result.stdout.splitlines()
        if result.returncode or "provider: claude" not in lines or "launch: native" not in lines:
            raise HarnessError("worker resolution failed for %s: %s" %
                               (name, result.stderr.strip() or result.stdout.strip()))


def instructions(stage, repo):
    path = repo / "CLAUDE.md"
    if path.is_symlink():
        block = (stage / "workhorse/templates/vendor/claude.md").read_text(encoding="utf-8")
        if (path.resolve().is_relative_to(repo) and path.is_file()
                and block.encode() in path.read_bytes()):
            return None
        raise HarnessError("CLAUDE.md is linked. For an in-repo target, prepend this "
                           "block yourself and retry. Otherwise use a regular file.\n" + block)
    if path.exists() and not path.is_file():
        raise HarnessError("CLAUDE.md must be a regular file or absent")
    before = path.read_bytes() if path.exists() else None
    if before and b"<!-- BEGIN Workhorse -->" in before:
        raise HarnessError("CLAUDE.md already contains a Workhorse block")
    block = (stage / "workhorse/templates/vendor/claude.md").read_bytes()
    new = stage / "CLAUDE.md"
    new.write_bytes(block + (b"\n" + before if before else b""))
    if before is not None:
        shutil.copymode(path, new)
    return before


def publish(stage, repo, outputs, names, adding):
    # Test the final paths against the host's actual ignore rules and launcher.
    # Keep the original instructions untouched until every other step succeeds.
    moved = []
    if not adding:
        before = instructions(stage, repo)
    try:
        for item in outputs:
            if os.path.lexists(repo / item):
                raise HarnessError("destination appeared during setup: %s" % item)
            (stage / item).rename(repo / item)
            moved.append(item)
        paths = [] if adding else ["CLAUDE.md"]
        for item in outputs:
            path = repo / item
            files = path.rglob("*") if path.is_dir() else [path]
            paths.extend(p.relative_to(repo) for p in files if p.is_file())
        for name in names:
            sample = Path("harness/projects") / name / "jobs/20000101-0000-example"
            paths.extend(sample / p for p in (
                "request.md", "job.md", "plan.md", "tasks/001-test/task.md",
                "tasks/001-test/output/result.md", "tasks/001-test/output/report.json",
                "tasks/001-test/attempts/01/rounds/01/reviews/review.md",
                "tasks/001-test/attempts/01/rounds/01/work.brief.md", "tasks/001-test/record.md"))
        check_ignored(repo, paths)
        for name in names:
            smoke_test(repo, name)
        if not adding and (stage / "CLAUDE.md").exists():
            path = repo / "CLAUDE.md"
            if path.is_symlink() or (path.read_bytes() if path.exists() else None) != before:
                raise HarnessError("CLAUDE.md changed during setup")
            (stage / "CLAUDE.md").replace(path)
    except BaseException:
        for item in reversed(moved):
            (repo / item).rename(stage / item)
        raise


def install(source, repo, names, adding=False, scope=None):
    repo = repo.resolve()
    for name in names:
        if len(name) > 100 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise HarnessError("invalid project slug %r: use lowercase letters, digits and "
                               "single hyphens between words (max 100 characters)" % name)
    if len(set(names)) != len(names):
        raise HarnessError("duplicate project slug")
    if scope is not None:
        scope = scope.rstrip("/")
        if (not re.fullmatch(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*", scope)
                or any(part in (".", "..", ".git") for part in scope.split("/"))
                or scope.split("/")[0] in ("workhorse", "harness")):
            raise HarnessError("--scope must be a relative application directory")
    for root in (source, repo):
        if Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel")[:-1])).resolve() != root:
            raise HarnessError("expected a Git checkout root: %s" % root)
    if source == repo or source in repo.parents or repo in source.parents:
        raise HarnessError("use separate Workhorse and target checkouts")
    initroot.check_location(str(repo / "harness"), str(repo / "workhorse"), vendored=True)
    outputs = list(OUTPUTS)
    if adding:
        for path in ("workhorse", "harness", "harness/projects"):
            if (repo / path).resolve() != repo / path or not (repo / path).is_dir():
                raise HarnessError("expected installed directory: %s" % path)
        if not (repo / "workhorse/VERSION").is_file():
            raise HarnessError("missing workhorse/VERSION")
        pinned = (repo / "workhorse/VERSION").read_text().strip()
        if pinned != git(source, "rev-parse", "HEAD").decode().strip():
            raise HarnessError("--add-project requires the source revision in workhorse/VERSION")
        outputs = ["harness/projects/" + name for name in names]
    pending = [str(path) for path in repo.glob(".vendor-*") if path.is_dir()]
    if pending:
        remaining = [str(repo / item) for item in outputs if os.path.lexists(repo / item)]
        raise HarnessError("possible interrupted install. Inspect CLAUDE.md and move aside "
                           "only incomplete generated paths before retrying: "
                           + ", ".join(pending + remaining))
    for item in outputs:
        if os.path.lexists(repo / item) or git(repo, "ls-files", "--", item):
            raise HarnessError("refusing to overwrite %s" % (repo / item))
    with tempfile.TemporaryDirectory(dir=repo, prefix=".vendor-") as tmp:
        stage = Path(tmp)
        if adding:
            revision = None
            (stage / "workhorse").symlink_to(repo / "workhorse")
        else:
            revision = git(source, "rev-parse", "HEAD").decode().strip()
            archive = git(source, "archive", "--prefix=workhorse/", revision, "--",
                          *RUNTIME, ":(exclude)lib/harness_run/vendor.py")
            subprocess.run(["tar", "-xf", "-", "-C", stage], input=archive, check=True)
        populate(stage, revision, names, scope)
        publish(stage, repo, outputs, names, adding)
    return revision


def _terminate(signum, frame):
    raise InterruptedError("installation interrupted by SIGTERM")


def main(repo, names, adding=False, scope=None):
    previous = signal.signal(signal.SIGTERM, _terminate)
    try:
        revision = install(Path(locations.HARNESS_REPO), repo, names, adding, scope)
    except (HarnessError, OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None)
        print("vendor-workhorse:", os.fsdecode(detail).strip() if detail else error,
              file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGTERM, previous)
    if any((repo / name).is_file() for name in ("pyproject.toml", "setup.py", "setup.cfg")):
        print("Python project: exclude workhorse and harness from package discovery. "
              'For setuptools find, add exclude = ["workhorse", "workhorse.*", '
              '"harness", "harness.*"]. See workhorse/docs/vendoring.md.')
    if revision:
        print("Installed Workhorse", revision)
    print("Native worker resolution passed. Review the generated files and commit before use.")
    print("Read HARNESS.md and workhorse/orchestrator.md. Use data root %s/harness. "
          "Verify the current branch is a dedicated job branch distinct from origin's "
          "default. Only then do I authorize creating the same-name branch "
          "on origin and pushing this job and its worker commits there. Start a job "
          "in project %s to document how to run the tests." % (repo.resolve(), names[0]))
    return 0
