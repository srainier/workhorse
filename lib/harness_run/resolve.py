"""Provider, model, effort and launch method of one run (spec section 7).

Only reads files. `resolve_run` is also the entry point for later subcommands that need a
run's settings and its job.
"""
import os
import re
from collections import namedtuple

from . import locations, typefiles
from .errors import HarnessError, show, show_path
from .files import MissingFile, Source
from .settings import (
    CLAUDE, CODEX, DEFAULT, DEFAULTS, EFFORTS, FALLBACK_MODEL, KINDS, NATIVE_EFFORTS,
    NATIVE_MODELS, ORCHESTRATOR, OTHER, PROVIDERS, REVIEWER, SAME, TASK, TYPE, Level,
    model_owner,
)

DECIDER_TYPE = "decider"

Request = namedtuple(
    "Request",
    "job_dir task kind orchestrator reviewer work_brief native_effort data_root",
)
Request.__new__.__defaults__ = (None, None, True, None)

Resolution = namedtuple(
    "Resolution",
    "provider model effort launch launch_reason type_file job workspaces",
)
OUTPUT_FIELDS = ("provider", "model", "effort", "launch", "launch_reason", "type_file")


def format_resolution(resolution):
    return "".join("%s: %s\n" % (f, getattr(resolution, f)) for f in OUTPUT_FIELDS)


def _vendored_project(root, repo, config, job, project):
    snapshot = locations.vendored_snapshot(repo)
    if not snapshot and "vendored" not in config:
        return False
    root = os.path.realpath(root)
    host = os.path.dirname(root)
    if (not snapshot or config.get("vendored") is not True
            or config.get("harness_path") != "../workhorse"
            or root != os.path.join(host, "harness")
            or os.path.realpath(repo) != os.path.join(host, "workhorse")
            or job.projects_root != os.path.join(root, "projects")):
        raise HarnessError("vendored setup requires this checkout's workhorse/VERSION, "
                           "harness/config.md and harness/projects")
    revision = Source("harness:VERSION", root=repo, parts=("VERSION",)).read_bytes()
    if not re.fullmatch(rb"(?:[a-f0-9]{40}|[a-f0-9]{64})\n?", revision):
        raise HarnessError("workhorse/VERSION must contain the pinned Git revision")
    spaces = project.get("workspaces")
    if job.project == "_default":
        if spaces != []:
            raise HarnessError("vendored _default must have no workspaces")
    elif (not isinstance(spaces, list) or len(spaces) != 1 or not isinstance(spaces[0], dict)
          or spaces[0].get("name") != "repo" or spaces[0].get("kind") != "git"
          or spaces[0].get("path") != ".."):
        raise HarnessError("vendored projects require one git workspace named repo "
                           "with path '..' relative to the data root")
    return True


def resolve_run(request, harness_repo=locations.HARNESS_REPO):
    kind = request.kind
    _check_request(request)
    root = locations.data_root(request.data_root)
    job = locations.locate_job(root, request.job_dir)

    config = _read_config(root)
    project = job.project_source("project:project.md", "project.md").read_frontmatter()
    vendored = _vendored_project(root, harness_repo, config, job, project)
    task_file = job.job_source("tasks", request.task, "task.md")
    task = task_file.read_frontmatter()
    label = task_file.label
    if "id" in task and task["id"] != request.task:
        raise HarnessError(
            "%s: id: %s does not match --task %s" % (label, show(task["id"]), request.task)
        )
    workspaces = _workspaces(task, label)
    if vendored and workspaces and (job.project == "_default" or workspaces != ("repo",)):
        raise HarnessError("vendored tasks can only use the project's repo workspace")

    reviewer = None
    if kind == "work":
        if "type" not in task:
            raise HarnessError("%s: type: missing" % label)
        type_name, type_where = task["type"], "%s: type" % label
    elif kind == "review":
        reviewer = _reviewer(task, request.reviewer, label)
        prefix = "reviewers[%s]." % request.reviewer
        if "type" not in reviewer:
            raise HarnessError("%s: %stype: missing" % (label, prefix))
        type_name, type_where = reviewer["type"], "%s: %stype" % (label, prefix)
    else:
        type_name, type_where = DECIDER_TYPE, "decide run"
    type_file, type_fields = typefiles.find_type(job, harness_repo, type_name, type_where)

    if vendored:
        models = project.get("role_models", {})
        if not isinstance(models, dict) or any(
                value not in NATIVE_MODELS[CLAUDE] for value in models.values()):
            raise HarnessError("project:project.md: role_models must map type names to Claude aliases")
        for key in models:
            if not isinstance(key, str) or not locations.SLUG.fullmatch(key):
                raise HarnessError("invalid role_models type name")
            typefiles.find_type(job, harness_repo, key, "project:role_models")
        role = type_name.split(":")[-1]
        if role in models:
            type_fields = dict(type_fields, model=models[role])

    # Validate every level of the chain, used or not (spec section 7.4).
    task_level = Level(TASK, label, "", task)
    reviewer_level = None
    if reviewer is not None:
        reviewer_level = Level(
            REVIEWER, label, "reviewers[%s]." % request.reviewer, reviewer
        )
    type_level = Level(TYPE, type_file, "", type_fields)
    project_level = _defaults_level("project:project.md", project)
    config_level = _defaults_level("data:config.md", config)

    # The levels for model, effort and blocks, highest first (spec section 7.5).
    first = reviewer_level if kind == "review" else task_level
    levels = (first, type_level, project_level, config_level)

    work_provider = None
    if request.work_brief is not None:
        work_provider = _work_provider(job, request.task, request.work_brief)

    provider = _provider(
        kind, task_level, reviewer_level, type_level, project_level, config_level,
        request.orchestrator, work_provider,
    )
    model = _model(provider, levels)
    effort = _effort(provider, levels)
    # A task's launch applies to its work run only, so a decide run skips the task.
    launch_levels = levels[1:] if kind == "decide" else levels
    wanted = _first(launch_levels, "launch")[1] or "auto"
    launch, reason = launch_method(
        kind, provider, model, effort, wanted, bool(workspaces),
        request.orchestrator, request.native_effort,
    )
    if vendored and (provider != CLAUDE or launch != "native"):
        raise HarnessError("vendored Workhorse permits only native Claude runs "
                           "(resolved %s/%s: %s)" % (provider, launch, reason))
    version = type_fields.get("review_rules_version")
    if type(version) is not int or version != 1:
        raise HarnessError("%s: review_rules_version: update instructions to spec §14 "
                           "and declare version 1" % type_file)
    return Resolution(
        provider, model, effort, launch, reason, type_file, job, workspaces
    )


def launch_method(kind, provider, model, effort, wanted, has_workspaces, orchestrator,
                  native_effort):
    """The ordered rules of spec section 7.6. Returns (launch, launch_reason)."""
    if provider != orchestrator:
        return "cli", "provider-differs"
    if wanted == "cli":
        return "cli", "launch-cli"
    if provider == CODEX and kind == "work" and has_workspaces and wanted == "auto":
        return "cli", "codex-workspace"
    if model not in NATIVE_MODELS[orchestrator]:
        return "cli", "native-model"
    efforts = NATIVE_EFFORTS[orchestrator] if native_effort else (DEFAULT,)
    if effort not in efforts:
        return "cli", "native-effort"
    return "native", "native"


def _check_request(request):
    if request.kind not in KINDS:
        raise HarnessError("--kind: must be work, review or decide")
    if request.orchestrator not in PROVIDERS:
        raise HarnessError("--orchestrator: must be claude or codex")
    if not isinstance(request.task, str) or not locations.TASK_ID.fullmatch(request.task):
        raise HarnessError("--task: %s is not a task ID (NNN-slug)" % show(request.task))
    if request.kind == "review":
        if request.reviewer is None:
            raise HarnessError("--reviewer: required for --kind review")
        locations.check_slug(request.reviewer, "--reviewer")
    else:
        if request.reviewer is not None:
            raise HarnessError("--reviewer: only for --kind review")
        if request.work_brief is not None:
            raise HarnessError("--work-brief: only for --kind review")


def _read_config(root):
    source = Source("data:config.md", path=os.path.join(root, "config.md"))
    try:
        return source.read_frontmatter()
    except MissingFile:
        raise HarnessError(
            "data:config.md: no such file under data root %s (create it with "
            "harness-run init)" % show_path(root)
        )


def _defaults_level(label, document):
    defaults = document.get("defaults")
    if defaults is None:
        defaults = {}
    if not isinstance(defaults, dict):
        raise HarnessError("%s: defaults: must be a map, not %s" % (label, show(defaults)))
    return Level(DEFAULTS, label, "defaults.", defaults)


def _workspaces(task, label):
    value = task.get("workspaces")
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(w, str) and w for w in value):
        raise HarnessError("%s: workspaces: must be a list of workspace names" % label)
    return tuple(value)


def _reviewer(task, name, label):
    reviewers = task.get("reviewers")
    if reviewers is None:
        reviewers = []
    if not isinstance(reviewers, list) or not all(isinstance(r, dict) for r in reviewers):
        raise HarnessError("%s: reviewers: must be a list of reviewer maps" % label)
    found = [r for r in reviewers if r.get("name") == name]
    if len(found) != 1:
        raise HarnessError(
            "%s: reviewers: %s reviewer named %s"
            % (label, "more than one" if found else "no", show(name))
        )
    return found[0]


def _work_provider(job, task_id, path):
    source = locations.work_brief_source(job, task_id, path)
    brief = source.read_frontmatter()
    if "run" in brief and brief["run"] != "work":
        raise HarnessError("%s: run: %s is not a work brief" % (source.label, show(brief["run"])))
    if "task" in brief and brief["task"] != task_id:
        raise HarnessError(
            "%s: task: %s does not match --task %s"
            % (source.label, show(brief["task"]), task_id)
        )
    if "provider" not in brief:
        return CLAUDE  # written before briefs recorded a provider (spec section 7.3)
    provider = brief["provider"]
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise HarnessError(
            "%s: provider: %s is not claude or codex" % (source.label, show(provider))
        )
    return provider


def _first(levels, field):
    for level in levels:
        value = level.get(field)
        if value is not None:
            return level, value
    return None, None


def _provider(kind, task, reviewer, type_level, project, config, orchestrator, work):
    if kind == "work":
        chain = [(task, "provider"), (type_level, "provider"),
                 (project, "provider"), (config, "provider")]
        fallback = ORCHESTRATOR
    elif kind == "decide":
        chain = [(type_level, "provider"), (project, "provider"), (config, "provider")]
        fallback = ORCHESTRATOR
    else:
        chain = [(reviewer, "provider"), (task, "review_provider"),
                 (type_level, "provider"), (project, "review_provider"),
                 (config, "review_provider")]
        fallback = OTHER
    value, where = fallback, "default review_provider"
    for level, field in chain:
        if level.get(field) is not None:
            value, where = level.get(field), level.where(field)
            break
    if value == ORCHESTRATOR:
        return orchestrator
    if value in (OTHER, SAME):
        if kind != "review":
            raise HarnessError(
                '%s: "%s" is only for review runs, not a %s run' % (where, value, kind)
            )
        if work is None:
            raise HarnessError(
                '%s: "%s" needs --work-brief (the round\'s current work.brief.md)'
                % (where, value)
            )
        if value == SAME:
            return work
        return CODEX if work == CLAUDE else CLAUDE
    return value


def _model(provider, levels):
    for level in levels:
        block = level.block(provider)
        if "model" in block:
            return block["model"]
        flat = level.get("model")
        if flat is not None and (flat == DEFAULT or model_owner(flat) == provider):
            return flat
    return FALLBACK_MODEL[provider]


def _effort(provider, levels):
    for level in levels:
        block = level.block(provider)
        if "effort" in block:
            return block["effort"]
        flat = level.get("effort")
        if flat is None or (flat != DEFAULT and flat not in EFFORTS[provider]):
            continue
        # A flat effort written beside the other provider's flat model is meant for it.
        model = level.get("model")
        if model is None or model == DEFAULT or model_owner(model) == provider:
            return flat
    return DEFAULT
