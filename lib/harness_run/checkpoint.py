"""Save one vendored job on its approved branch. Never stage application changes."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

from . import locations, resolve
from .errors import HarnessError


EXIT_PARTIAL = 4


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
    # A killed writer can leave an untracked partial snapshot. Use exact
    # job paths in this case so Git never sweeps it into a directory add.
    roots = [p for p in paths if Path(p).parent == Path(paths[0]).parent]
    scratch = re.compile(
        "(?:" + "|".join(map(re.escape, roots)) + ")" + r"/(?:[.](?:(?:timing|usage)[.]json|(?:job|plan)[.]md)|"
        r"tasks/[^/]+/(?:[.](?:record|task)[.]md|attempts/[0-9]{2}/rounds/[0-9]{2}/"
        r"(?:[.]verification[.]json|[.](?:work|decision)[.]brief[.]md|"
        r"reviews/[.][^/]+[.]brief[.]md)))[.]tmp-[0-9a-f]{12}")
    entries = raw.split("\0")
    narrow = any(entry.startswith("?? ") and scratch.fullmatch(entry[3:]) for entry in entries)
    omitted = []
    for entry in entries:
        if not entry:
            continue
        for path in paths:
            if entry[3:] == path or entry[3:].startswith(path + "/"):
                if narrow and path in roots:
                    if not (entry.startswith("?? ") and scratch.fullmatch(entry[3:])):
                        changed.add(entry[3:])
                else:
                    changed.add(path)
                break
        else:
            omitted.append("unsaved change outside checkpoint: %r" % entry[3:])
    ignored = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "-z",
                  "--", *paths)
    omitted.extend("ignored checkpoint file: %r" % name
                   for name in ignored.split("\0") if name)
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
    return sorted(changed), omitted


def _walk_error(error):
    raise HarnessError("cannot inspect checkpoint: %s" % error)


def destination(repo, branch):
    # A fetch URL that differs from the push URL makes remote verification ambiguous.
    urls = git(repo, "remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(urls) != 1 or urls[0] != git(repo, "remote", "get-url", "origin"):
        raise HarnessError("require a single matching fetch and push destination for origin")
    # Narrow fetch refspecs can leave @{u} unresolved even with valid settings.
    ref = "refs/heads/" + branch
    for field, expected in (("remote", "origin"), ("merge", ref)):
        key = "branch.%s.%s" % (branch, field)
        setting = subprocess.run(["git", "config", "--get-all", key], cwd=repo,
                                 capture_output=True)
        if setting.returncode != 1 and (setting.returncode or
                                        os.fsdecode(setting.stdout).splitlines() != [expected]):
            raise HarnessError("unexpected upstream for job branch. Verify the branch, "
                               "then use git branch --unset-upstream if appropriate")
    advertised = git(repo, "ls-remote", "--symref", "origin", "HEAD")
    default = re.search(r"^ref: (refs/heads/[^\t]+)\tHEAD$", advertised, re.MULTILINE)
    if not default:
        raise HarnessError("cannot verify origin's default branch. Check remote HEAD before pushing")
    if default.group(1) == ref:
        raise HarnessError("refusing to push to origin's default branch. Use a dedicated job branch")
    return urls[0]


def check_job_evidence(repo, project_dir, selected, cited):
    # git status omits ignored files. A clean cited job can still depend
    # on a report that would disappear in a fresh clone.
    for name in sorted(selected | cited):
        relative = str((project_dir / "jobs" / name).relative_to(repo))
        ignored = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard",
                      "-z", "--", relative)
        for path in ignored.split("\0"):
            if not path:
                continue
            suffix = path[len(relative) + 1:]
            if (name in cited or suffix.startswith("tasks/") or
                    suffix.endswith((".md", ".json", ".jsonl"))):
                raise HarnessError("ignored job evidence: %r" % path)
        if name not in selected and (
                not git(repo, "ls-files", "--", relative) or
                git(repo, "status", "--porcelain", "--untracked-files=all", "--", relative)):
            raise HarnessError("checkpoint referenced job first or pass --include-job " + relative)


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
             (Path(job.path), project_dir / "context", project_dir / "handoff.md",
              project_dir / "obligations.md", project_dir / "decisions.md")]
    selected_jobs = {job.job_id}
    for directory in args.include_job:
        other = locations.locate_job(data, directory)
        state = other.job_source("job.md").read_frontmatter()
        if (other.project != job.project or other.job_id in selected_jobs
                or state.get("branch") != branch or state.get("project") != job.project
                or state.get("id") != other.job_id):
            raise HarnessError("include-job must name another job in the same project and branch")
        selected_jobs.add(other.job_id)
        paths.append(str(Path(other.path).relative_to(repo)))
    warning = repo / git(repo, "rev-parse", "--git-path", "workhorse-review-required")
    if warning.exists():
        raise HarnessError("review the unexpected checkpoint commit listed in %s before "
                           "retrying. Remove that marker only after correcting local history "
                           "or approving the commit" % warning)
    from .project import MARKER, register
    with register(job, validate=True) as ledger:
        history = paths[3:5] + [str((project_dir / page).relative_to(repo))
                                for page in ledger.pages]
        if ledger.marker:
            history.append(str((project_dir / MARKER).relative_to(repo)))
        paths.extend(history[2:])
        if not ledger.raw and git(repo, "ls-tree", "--name-only", "HEAD", "--", *history):
            raise HarnessError("refusing to delete committed project registers")
        cited = {e["job"] for e in ledger.events if e["result"] in ("owner", "delegate")
                 and e["proposal"]["action"] in ("defer", "amend", "close")}
        check_job_evidence(repo, project_dir, selected_jobs, cited)
        if ledger.raw and git(repo, "ls-files", "--others", "--ignored", "--exclude-standard",
                              "--", *history):
            raise HarnessError("ignored project history")
        selected, _ = inspect(repo, paths)
        if selected:
            git(repo, "add", "-A", "--", *selected)
            inspect(repo, paths)
            branch_check(repo, branch)
            if git(repo, "diff", "--cached", "--name-only", "-z", "--", *selected):
                before = git(repo, "rev-parse", "HEAD")
                git(repo, "commit", "--only", "-m", "harness: %s checkpoint" % job.job_id,
                    "--", *selected)
                committed = git(repo, "rev-parse", "HEAD")
                files = git(repo, "diff", "--name-only", "--no-renames", "-z", before, committed)
                for name in files.split("\0"):
                    if name and not any(name == p or name.startswith(p + "/") for p in paths):
                        warning.write_text(committed + "\n")
                        raise HarnessError("unexpected path %r in local commit %s. Push blocked. "
                                           "Inspect git show and fix the hook and commit before "
                                           "removing %s" % (name, committed, warning))
        branch_check(repo, branch)
        check_job_evidence(repo, project_dir, selected_jobs, cited)
        remaining, omitted = inspect(repo, paths)
        if remaining:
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
        git(repo, "config", "--local", "branch.%s.remote" % branch, "origin")
        git(repo, "config", "--local", "branch.%s.merge" % branch, ref)
        check_job_evidence(repo, project_dir, selected_jobs, cited)
        remaining, omitted = inspect(repo, paths)
        if git(repo, "rev-parse", "HEAD") != head or remaining:
            raise HarnessError("checkout changed during push")
    out.write("%s checkpoint %s on %s\n" % ("verified remote" if args.push else "local", head, branch))
    if args.push:
        fetch = shlex.quote(ref + ":" + ref)
        out.write("Resume prompt: In a fresh clean clone run git fetch origin %s then "
                  "git switch %s. Read HARNESS.md and workhorse/orchestrator.md. Resume "
                  "job %s in project %s using this checkout's harness/. I authorize checkpoint "
                  "pushes to origin on that branch only.\n" %
                  (fetch, shlex.quote(branch), job.job_id, job.project))
    if omitted:
        print("Partial checkpoint. Files left local:", file=sys.stderr)
        for message in omitted:
            print(message, file=sys.stderr)
        return EXIT_PARTIAL
    return 0
