"""The harness repo, the data root and the job, task and type files (spec sections 3-5)."""
import os
import re

from .errors import HarnessError, show, show_path
from .files import Source

HARNESS_REPO = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
)

# Names that become path components. None may start with "." or "-", or contain "/".
PROJECT_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
JOB_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}")
TASK_ID = re.compile(r"[0-9]{3}-[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
SLUG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
TWO_DIGITS = re.compile(r"[0-9]{2}")

def reviewer_name(name):
    return (isinstance(name, str) and SLUG.fullmatch(name) and not name.endswith(".brief")
            and ".superseded-" not in name and ".incomplete-" not in name)


def data_root(flag=None, environ=None):
    """--data-root, else $HARNESS_HOME, else ~/.harness. Returned absolute."""
    environ = os.environ if environ is None else environ
    if flag is not None:
        if not flag:
            raise HarnessError("--data-root: must not be empty")
        chosen = flag
    elif environ.get("HARNESS_HOME"):
        chosen = environ["HARNESS_HOME"]
    else:
        chosen = os.path.expanduser("~/.harness")
        if not os.path.isabs(chosen):
            raise HarnessError("cannot find the home directory; pass --data-root")
    try:
        return os.path.abspath(chosen)
    except (OSError, ValueError):
        raise HarnessError("cannot make the data root path absolute")


def vendored_snapshot(repo):
    return os.path.lexists(os.path.join(repo, "VENDORED"))


class Job:
    """A job directory that has been checked to lie at projects/<p>/jobs/<job>."""

    def __init__(self, root, project, job_id):
        self.data_root = root
        self.projects_root = os.path.realpath(os.path.join(root, "projects"))
        self.project = project
        self.job_id = job_id
        self.project_dir = os.path.join(self.projects_root, project)
        self.path = os.path.join(self.project_dir, "jobs", job_id)

    def project_source(self, label, *parts):
        """A file in the project directory, read without following links."""
        return Source(label, root=self.projects_root, parts=(self.project,) + parts)

    def job_source(self, *parts):
        """A file in the job directory, labelled by its job-relative path."""
        return self.project_source("/".join(parts), "jobs", self.job_id, *parts)


def _same_directory(a, b):
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def locate_job(root, job_dir):
    """Check --job: <data root>/projects/<project>/jobs/<job>, with no symlink below
    projects/. The data root and projects/ itself may be reached through links."""
    shown = show_path(job_dir)
    if not job_dir or "\0" in job_dir:
        raise HarnessError("--job: invalid path")
    path = os.path.abspath(job_dir)
    jobs_dir, job_id = os.path.split(path)
    project_dir, jobs_name = os.path.split(jobs_dir)
    projects_dir, project = os.path.split(project_dir)
    if (
        jobs_name != "jobs"
        or not JOB_ID.fullmatch(job_id)
        or not PROJECT_NAME.fullmatch(project)
        or not _same_directory(projects_dir, os.path.join(root, "projects"))
    ):
        raise HarnessError(
            "--job: %s is not <data root>/projects/<project>/jobs/<job> under data root %s"
            % (shown, show_path(root))
        )
    job = Job(root, project, job_id)
    current = job.projects_root
    for part in (project, "jobs", job_id):
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise HarnessError("--job: %s has a symlinked component" % shown)
    if not os.path.isdir(job.path):
        raise HarnessError("--job: %s is not a directory" % shown)
    return job


def work_brief_source(job, task_id, path):
    """Check --work-brief: this task's current work.brief.md for some attempt and round."""
    if not path or "\0" in path:
        raise HarnessError("--work-brief: invalid path")
    parts = os.path.abspath(path).split(os.sep)
    expected = (
        "--work-brief: %s is not tasks/%s/attempts/NN/rounds/NN/work.brief.md of this job"
        % (show_path(path), task_id)
    )
    if len(parts) < 8:
        raise HarnessError(expected)
    job_dir = os.sep.join(parts[:-7]) or os.sep
    tasks, task, attempts, attempt, rounds, number, name = parts[-7:]
    if (
        (tasks, task, attempts, rounds, name)
        != ("tasks", task_id, "attempts", "rounds", "work.brief.md")
        or not TWO_DIGITS.fullmatch(attempt)
        or not TWO_DIGITS.fullmatch(number)
        or not _same_directory(job_dir, job.path)
    ):
        raise HarnessError(expected)
    return job.job_source(*parts[-7:])


def check_slug(value, what):
    if not isinstance(value, str) or not SLUG.fullmatch(value):
        raise HarnessError("%s: %s is not a valid name" % (what, show(value)))
    return value
