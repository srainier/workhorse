"""Save one vendored job on its approved branch. Never stage application changes."""
import os
from pathlib import Path
import re
import subprocess

from . import locations, resolve
from .errors import HarnessError


def git(repo, *args):
    result = subprocess.run(["git", "--literal-pathspecs", *args], cwd=repo, capture_output=True)
    if result.returncode:
        raise HarnessError("git %s failed: %s" % (args[0], os.fsdecode(result.stderr).strip()))
    return os.fsdecode(result.stdout).rstrip("\n")


def branch_check(repo, branch):
    if git(repo, "symbolic-ref", "HEAD") != "refs/heads/" + branch:
        raise HarnessError("current branch differs from the approved job branch")
    if git(repo, "rev-parse", "--show-toplevel") != str(repo):
        raise HarnessError("expected the application Git root")
    for state in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if (repo / git(repo, "rev-parse", "--git-path", state)).exists():
            raise HarnessError("Git operation in progress: " + state)


def inspect(repo, paths):
    # Include all staged, unstaged and untracked files. Do not pair renames across scopes.
    raw = git(repo, "status", "--porcelain=v1", "-z", "--no-renames",
              "--untracked-files=all", "--ignore-submodules=none")
    changed = set()
    for entry in raw.split("\0"):
        if not entry:
            continue
        for path in paths:
            if entry[3:] == path or entry[3:].startswith(path + "/"):
                changed.add(path)
                break
        else:
            raise HarnessError("unsaved change outside checkpoint: %r" % entry[3:])
    ignored = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z",
                  "--", *paths)
    if ignored:
        raise HarnessError("ignored checkpoint file: %r" % ignored.split("\0")[0])
    for path in paths:
        root = repo / path
        if root.is_symlink():
            raise HarnessError("linked checkpoint root: " + path)
        if root.is_dir():
            for directory, dirs, files in os.walk(root, onerror=_walk_error):
                if ".git" in dirs or ".git" in files:
                    raise HarnessError("embedded Git repository: " + directory)
    entries = git(repo, "ls-files", "--stage", "-z", "--", *paths)
    if any(item.startswith("160000 ") for item in entries.split("\0")):
        raise HarnessError("Git link in checkpoint paths")
    return sorted(changed)


def _walk_error(error):
    raise HarnessError("cannot inspect checkpoint: %s" % error)


def destination(repo, branch):
    # A fetch URL that differs from the push URL makes remote verification ambiguous.
    urls = git(repo, "remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(urls) != 1 or urls[0] != git(repo, "remote", "get-url", "origin"):
        raise HarnessError("require a single matching fetch and push destination for origin")
    upstream = git(repo, "for-each-ref", "--format=%(upstream)", "refs/heads/" + branch)
    if upstream and upstream != "refs/remotes/origin/" + branch:
        raise HarnessError("unexpected upstream for job branch")
    return urls[0]


def save(args, out):
    snapshot = Path(locations.HARNESS_REPO)
    if not locations.vendored_snapshot(snapshot):
        raise HarnessError("checkpoint requires a vendored launcher")
    repo = snapshot.parent
    data = str(repo / "harness")
    job = locations.locate_job(data, args.job)
    config = resolve._read_config(data)
    project = job.project_source("project:project.md", "project.md").read_frontmatter()
    resolve._vendored_project(data, str(snapshot), config, job, project)
    info = job.job_source("job.md").read_frontmatter()
    branch = args.branch
    if (info.get("branch") != branch or info.get("id") != job.job_id
            or info.get("project") != job.project):
        raise HarnessError("job.md must match job ID, project and approved branch")
    policy = re.findall(r"^Checkpoint policy: (\S+) *$", (repo / "HARNESS.md").read_text(
        encoding="utf-8"), re.MULTILINE)
    if policy == ["manual"]:
        raise HarnessError("manual checkpoint policy: owner must save state")
    if policy != ["push" if args.push else "local"]:
        raise HarnessError("checkpoint flags disagree with HARNESS.md policy")
    branch_check(repo, branch)
    if args.push:
        remote = destination(repo, branch)
    project_dir = Path(job.project_dir)
    paths = [str(p.relative_to(repo)) for p in
             (Path(job.path), project_dir / "context", project_dir / "handoff.md")]
    selected = inspect(repo, paths)
    if selected:
        git(repo, "add", "-A", "--", *selected)
        inspect(repo, paths)
        branch_check(repo, branch)
        if git(repo, "diff", "--cached", "--name-only", "-z"):
            git(repo, "commit", "--only", "-m", "harness: %s checkpoint" % job.job_id,
                "--", *selected)
    branch_check(repo, branch)
    if inspect(repo, paths):
        raise HarnessError("changes remain after commit, checkpoint incomplete")
    head = git(repo, "rev-parse", "HEAD")
    if args.push:
        ref = "refs/heads/" + branch
        if destination(repo, branch) != remote:
            raise HarnessError("origin changed during checkpoint")
        # Pin the verified object, never a moving HEAD. No forced updates.
        git(repo, "push", "--no-follow-tags", "origin", head + ":" + ref)
        if git(repo, "ls-remote", "--refs", "origin", ref) != head + "\t" + ref:
            raise HarnessError("remote branch does not match checkpoint")
        branch_check(repo, branch)
        git(repo, "branch", "--set-upstream-to=origin/" + branch, "--", branch)
        if git(repo, "rev-parse", "HEAD") != head or inspect(repo, paths):
            raise HarnessError("checkout changed during push")
    out.write("%s checkpoint %s on %s\n" % ("verified remote" if args.push else "local", head, branch))
    if args.push:
        out.write("Resume prompt: In a clean checkout fetch origin and check out branch %s "
                  "before resuming. Read HARNESS.md and workhorse/orchestrator.md. Resume "
                  "job %s in project %s using this checkout's harness/. I authorize checkpoint "
                  "pushes to origin on that branch only.\n" % (branch, job.job_id, job.project))
    return 0
