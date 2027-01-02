"""Brief validation for CLI runs (spec sections 6, 8.1, 8.3, 9.5, 9.6).

A brief, `task.md` and `project.md` are written by an orchestrator the launcher does not
trust. The brief must sit at its exact place below `<data root>/projects/`, with no
symlinked component below the data root, and every value that reaches a command is checked
against a fixed list or pattern.
"""
import os
from collections import namedtuple

from . import locations
from .errors import HarnessError, LaunchRefusal, show, show_path
from .files import MissingFile, Source
from .paths import check_safe
from .settings import CLAUDE, CODEX, DEFAULT, EFFORTS, PROVIDERS, _WELL_FORMED, model_owner

KINDS_BY_NAME = {"work": "work", "decision": "decide"}
OUTPUT_MODES = {"work": "write", "review": "return", "decide": "return"}
WORKSPACE_KINDS = ("git", "sqlite", "folder", "other")

Brief = namedtuple(
    "Brief",
    "path kind reviewer provider model effort output_mode output_rel output_path "
    "job task_id task_dir round_dir name workspaces",
)
Workspace = namedtuple("Workspace", "name path kind root")


def _refuse(message):
    return LaunchRefusal(message)


def _brief_parts(data_root, brief_path, given_root):
    """The brief's path components below the data root, from the path as given."""
    shown = show_path(brief_path)
    if not isinstance(brief_path, str) or "\0" in brief_path or not os.path.isabs(brief_path):
        raise _refuse("brief %s: not an absolute path" % shown)
    check_safe(brief_path, "brief")
    prefixes = [data_root.rstrip("/") + "/"]
    if given_root:
        prefixes.append(os.path.abspath(given_root).rstrip("/") + "/")
    rest = None
    for prefix in prefixes:
        if brief_path.startswith(prefix):
            rest = brief_path[len(prefix):]
            break
    if rest is None:
        raise _refuse("brief %s: not below the data root %s" % (shown, show_path(data_root)))
    parts = rest.split("/")
    expected = (
        "brief %s: not <data root>/projects/<project>/jobs/<job>/tasks/<task>/attempts/NN/"
        "rounds/NN/{work,decision,reviews/<reviewer>}.brief.md" % shown
    )
    if len(parts) not in (11, 12):
        raise _refuse(expected)
    if (parts[0], parts[2], parts[4], parts[6], parts[8]) != (
        "projects", "jobs", "tasks", "attempts", "rounds"
    ):
        raise _refuse(expected)
    if not (
        locations.PROJECT_NAME.fullmatch(parts[1])
        and locations.JOB_ID.fullmatch(parts[3])
        and locations.TASK_ID.fullmatch(parts[5])
        and locations.TWO_DIGITS.fullmatch(parts[7])
        and locations.TWO_DIGITS.fullmatch(parts[9])
    ):
        raise _refuse(expected)
    if len(parts) == 11:
        name = parts[10]
        if not name.endswith(".brief.md") or name[:-9] not in KINDS_BY_NAME:
            raise _refuse(expected)
        stem = name[:-9]
        return parts, KINDS_BY_NAME[stem], None, stem
    if parts[10] != "reviews" or not parts[11].endswith(".brief.md"):
        raise _refuse(expected)
    reviewer = parts[11][:-9]
    if not locations.reviewer_name(reviewer):
        raise _refuse(expected)
    return parts, "review", reviewer, reviewer


def _number(value, digits, field, label):
    if isinstance(value, bool) or not (
        (isinstance(value, int) and value == int(digits))
        or (isinstance(value, str) and value in (digits, str(int(digits))))
    ):
        raise _refuse("%s: %s: %s does not match the path (%s)" % (label, field, show(value), digits))


def _field(brief, name, label):
    if name not in brief:
        raise _refuse("%s: %s: missing" % (label, name))
    return brief[name]


def check_model(provider, model, label):
    if not isinstance(model, str) or not _WELL_FORMED.fullmatch(model):
        raise _refuse("%s: model: %s is not a well-formed model name" % (label, show(model)))
    if model != DEFAULT:
        owner = model_owner(model)
        if owner is not None and owner != provider:
            raise _refuse("%s: model: %s is not a %s model" % (label, show(model), provider))
    return model


def check_effort(provider, effort, label):
    if not isinstance(effort, str) or effort not in (DEFAULT,) + EFFORTS[provider]:
        raise _refuse("%s: effort: %s is not a %s effort" % (label, show(effort), provider))
    return effort


def load_brief(data_root, brief_path, given_root=None):
    """Read and check a CLI brief. `data_root` is the realpath-ed root from --data-root;
    the brief may be named below it or below `given_root`, the flag's own spelling. Every
    component below the data root is opened without following links."""
    parts, kind, reviewer, stem = _brief_parts(data_root, brief_path, given_root)
    label = "brief " + show_path(brief_path)
    source = Source(label, root=data_root, parts=parts)
    try:
        brief = source.read_frontmatter()
    except MissingFile:
        raise _refuse("%s: no such file" % label)
    project, job_id, task_id = parts[1], parts[3], parts[5]
    attempt, round_ = parts[7], parts[9]

    run = _field(brief, "run", label)
    if run != kind:
        raise _refuse("%s: run: %s does not match the file name (%s)" % (label, show(run), kind))
    if _field(brief, "job", label) != job_id:
        raise _refuse("%s: job: %s does not match the path" % (label, show(brief["job"])))
    if _field(brief, "task", label) != task_id:
        raise _refuse("%s: task: %s does not match the path" % (label, show(brief["task"])))
    _number(_field(brief, "attempt", label), attempt, "attempt", label)
    _number(_field(brief, "round", label), round_, "round", label)
    if brief.get("reviewer") != reviewer:
        raise _refuse(
            "%s: reviewer: %s does not match the path (%s)"
            % (label, show(brief.get("reviewer")), show(reviewer))
        )
    launch = _field(brief, "launch", label)
    if launch != "cli":
        raise _refuse("%s: launch: %s; only launch: cli briefs are started" % (label, show(launch)))
    provider = _field(brief, "provider", label)
    if provider not in PROVIDERS:
        raise _refuse("%s: provider: %s is not claude or codex" % (label, show(provider)))
    model = check_model(provider, _field(brief, "model", label), label)
    effort = check_effort(provider, _field(brief, "effort", label), label)
    mode = _field(brief, "output_mode", label)
    if mode != OUTPUT_MODES[kind]:
        raise _refuse(
            "%s: output_mode: %s; a CLI %s run uses %s (spec section 8.3)"
            % (label, show(mode), kind, OUTPUT_MODES[kind])
        )
    output_parts = parts[4:-1] + [stem + ".md"]
    output_rel = "/".join(output_parts)
    if _field(brief, "output", label) != output_rel:
        raise _refuse(
            "%s: output: %s is not this brief's sibling %s"
            % (label, show(brief["output"]), output_rel)
        )

    job = locations.Job(data_root, project, job_id)
    from .project import dispatch
    dispatch(job, brief)
    task_dir = os.path.join(job.path, "tasks", task_id)
    round_dir = os.path.join(data_root, *parts[:10])
    task_file = job.job_source("tasks", task_id, "task.md")
    try:
        task = task_file.read_frontmatter()
    except MissingFile:
        raise _refuse("%s: no such file" % task_file.label)
    if "id" in task and task["id"] != task_id:
        raise _refuse("%s: id: %s does not match the brief" % (task_file.label, show(task["id"])))
    workspaces = ()
    if kind == "work":
        workspaces = _workspaces(job, task, task_file.label)
    return Brief(
        path=os.path.join(data_root, *parts), kind=kind, reviewer=reviewer,
        provider=provider, model=model, effort=effort, output_mode=mode,
        output_rel=output_rel, output_path=os.path.join(job.path, *output_parts),
        job=job, task_id=task_id, task_dir=task_dir, round_dir=round_dir, name=stem,
        workspaces=workspaces,
    )


def _workspaces(job, task, label):
    names = task.get("workspaces")
    if names is None:
        return ()
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise _refuse("%s: workspaces: must be a list of workspace names" % label)
    if len(set(names)) != len(names):
        raise _refuse("%s: workspaces: a name is listed twice" % label)
    if not names:
        return ()
    project_source = job.project_source("project:project.md", "project.md")
    try:
        project = project_source.read_frontmatter()
    except MissingFile:
        raise _refuse("project:project.md: no such file")
    entries = project.get("workspaces")
    if entries is None:
        entries = []
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise _refuse("project:project.md: workspaces: must be a list of maps")
    found = []
    for name in names:
        matches = [e for e in entries if e.get("name") == name]
        if len(matches) != 1:
            raise _refuse(
                "%s: workspaces: %s: %s entry of that name in project:project.md"
                % (label, show(name), "more than one" if matches else "no")
            )
        entry = matches[0]
        where = "project:project.md: workspaces[%s]" % show(name)
        path = entry.get("path")
        if not isinstance(path, str) or "\0" in path or not os.path.isabs(path):
            raise _refuse("%s.path: %s is not an absolute path" % (where, show(path)))
        kind = entry.get("kind")
        if kind not in WORKSPACE_KINDS:
            raise _refuse(
                "%s.kind: %s is not one of %s" % (where, show(kind), ", ".join(WORKSPACE_KINDS))
            )
        found.append(Workspace(name, path, kind, None))
    return tuple(found)
