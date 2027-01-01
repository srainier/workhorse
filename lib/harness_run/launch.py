"""From a `start`/`run` command line to a checked `RunPlan`, one brief at a time.

This is the entry point task 005 calls: `parse_launch_args` once, then `prepare` for each
brief. Every trust anchor of spec section 9.6 is applied here.
"""
import os

from . import anchors, briefs, commands, locations, roots
from .errors import HarnessError, LaunchRefusal


def prepare(args, brief_path, environ=None, harness_repo=locations.HARNESS_REPO,
            run_id=None, interpreter=None):
    """`args` from `anchors.parse_launch_args`. Raises UsageError, LaunchRefusal
    (with a category), AlreadyExists or HarnessError. `interpreter` is (executable,
    base_prefix) for tests; by default the Python running this."""
    if locations.vendored_snapshot(harness_repo):
        raise LaunchRefusal("vendored Workhorse permits only native Claude runs")
    environ = os.environ if environ is None else environ
    temps = anchors.temp_directories(environ)
    home = anchors.home_directory()
    data_root = anchors.check_data_root(
        args.data_root, temps, anchors.launcher_paths(harness_repo), harness_repo
    )
    # The Python running this launcher (unsandboxed when escalated) may not live where a
    # run or the orchestrator can write, and no run may be granted its install.
    python_files, python_trees = anchors.interpreter_trust(home, *(interpreter or ()))
    anchors.check_trusted_files("the Python running the launcher", python_files,
                                data_root, temps)
    config = anchors.read_config(data_root)
    if "vendored" in config:
        raise LaunchRefusal("vendored data roots permit only native Claude runs")
    harness_path = anchors.configured_harness_path(config) or harness_repo
    launcher = anchors.launcher_paths(harness_repo, harness_path)
    clis = anchors.configured_clis(config)
    if args.no_path_lookup:
        entries = ()
    else:
        entries = anchors.lookup_entries(environ.get("PATH", ""), data_root, temps)

    brief = briefs.load_brief(data_root, brief_path, args.data_root)
    cli = anchors.find_cli(brief.provider, clis[brief.provider], entries,
                           args.no_path_lookup, data_root, temps)
    # No writable root may contain any CLI this launcher could run, for either provider,
    # a link on the way to it or its interpreter, or overlap the install they live in.
    path_dirs = entries if not args.no_path_lookup else anchors.SYSTEM_PATH
    cli_paths, cli_trees = anchors.cli_trust(cli, home, path_dirs)
    anchors.check_cli_files(cli.provider, cli_paths, data_root, temps)
    for provider in anchors.CLI_NAMES:
        if provider == brief.provider:
            continue
        try:
            other = anchors.find_cli(provider, clis[provider], entries,
                                     args.no_path_lookup, data_root, temps)
        except HarnessError:
            continue
        files, trees = anchors.cli_trust(other, home, path_dirs)
        anchors.check_cli_files(other.provider, files, data_root, temps)
        cli_paths += [f for f in files if f not in cli_paths]
        cli_trees += [t for t in trees if t not in cli_trees]
    cli_paths += [f for f in python_files if f not in cli_paths]
    cli_trees += [t for t in python_trees if t not in cli_trees]
    # Only a run that is given workspaces needs the allow-list (only work runs are).
    allowed_roots = ()
    if brief.workspaces:
        allowed_roots = anchors.configured_workspace_roots(config, data_root, temps)
    protected = roots.system_protected(home, launcher, data_root, temps, cli_paths, path_dirs,
                                       cli_trees, anchors.config_paths(data_root),
                                       allowed_roots)
    env = anchors.cli_environment(anchors.cli_path_value(entries, args.no_path_lookup), environ)
    template = commands.read_prompt_template(harness_repo)
    return commands.build_plan(brief, cli, env, protected, harness_path, template, run_id)
