"""Command line of harness-run. Each subcommand is one `_add_*` and one `_cmd_*`."""
import argparse
import sys

import os

from . import anchors, initroot, lifecycle, locations, resolve, sandboxcheck
from .errors import HarnessError, show_path
from .settings import KINDS, PROVIDERS

EXIT_OK = 0
EXIT_INVALID = 1   # invalid input or a refused operation
EXIT_USAGE = 2     # bad command line
EXIT_INTERNAL = 3  # a bug or an unexpected system error
# start, run, wait and status: 0, 1 and 2 report runs; 3 means nothing could be reported
# (a bad command line or an internal error; spec section 8.1).

PROGRAM = "harness-run"


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    """No abbreviations, and one line on a usage error."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)
        self.register("action", None, _Once)
        self.register("action", "store", _Once)
        self.register("action", "flag", _OnceFlag)

    def error(self, message):
        raise _UsageError("%s: %s" % (self.prog, show_path(message)))


class _Once(argparse.Action):
    """Store a value, refusing a repeated option instead of taking the last one."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error("%s given more than once" % option_string)
        setattr(namespace, self.dest, values)


class _OnceFlag(argparse.Action):
    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, default=False, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest):
            parser.error("%s given more than once" % option_string)
        setattr(namespace, self.dest, True)


def _add_resolve(commands):
    parser = commands.add_parser(
        "resolve", help="print a run's provider, model, effort and launch method"
    )
    parser.add_argument("--job", required=True, metavar="DIR", help="the job directory")
    parser.add_argument("--task", required=True, metavar="ID")
    parser.add_argument("--kind", required=True, choices=KINDS)
    parser.add_argument("--orchestrator", required=True, choices=PROVIDERS)
    parser.add_argument("--reviewer", metavar="NAME", help="required for --kind review")
    parser.add_argument(
        "--work-brief", metavar="PATH", help="the round's current work.brief.md (reviews)"
    )
    parser.add_argument(
        "--no-native-effort", action="flag",
        help="the orchestrator's spawn tool cannot set an effort",
    )
    parser.add_argument("--data-root", metavar="PATH")
    parser.set_defaults(handler=_cmd_resolve)


def _cmd_resolve(args, out):
    request = resolve.Request(
        job_dir=args.job,
        task=args.task,
        kind=args.kind,
        orchestrator=args.orchestrator,
        reviewer=args.reviewer,
        work_brief=args.work_brief,
        native_effort=not args.no_native_effort,
        data_root=args.data_root,
    )
    out.write(resolve.format_resolution(resolve.resolve_run(request)))
    return EXIT_OK


def _add_init(commands):
    parser = commands.add_parser(
        "init", help="create a data root (run it yourself, in an ordinary terminal)"
    )
    parser.add_argument("--data-root", metavar="PATH")
    parser.set_defaults(handler=_cmd_init)


def _cmd_init(args, out):
    root = locations.data_root(args.data_root)
    report = initroot.init_data_root(root)
    for created, path in report:
        out.write("%s: %s\n" % ("created" if created else "exists", show_path(path)))
    if not any(created for created, _ in report):
        out.write("nothing to create; no file was changed\n")
    return EXIT_OK


def _add_check_sandbox(commands):
    parser = commands.add_parser(
        "check-sandbox",
        help="fail if this session can write the launcher, config.md or the Codex rules",
    )
    parser.add_argument(
        "--writable", action="append", metavar="PATH", default=None,
        help="a path that must be writable and inside config.md allowed_workspace_roots "
             "(repeatable)",
    )
    parser.add_argument("--data-root", metavar="PATH")
    parser.set_defaults(handler=_cmd_check_sandbox)


def _cmd_check_sandbox(args, out):
    root = locations.data_root(args.data_root)
    home = anchors.home_directory()
    codex_homes = [os.path.join(home, ".codex")]
    extra = os.environ.get("CODEX_HOME")
    if extra and os.path.isabs(extra) and os.path.realpath(extra) not in codex_homes:
        codex_homes.append(os.path.realpath(extra))
    problems = sandboxcheck.check_sandbox(
        locations.HARNESS_REPO, root, home, codex_homes, args.writable or ()
    )
    if problems:
        raise HarnessError("check-sandbox: " + "; ".join(problems))
    for note in sandboxcheck.xcrun_cache_notes(anchors.user_temp_directory()):
        out.write("check-sandbox: %s\n" % note)
    out.write("check-sandbox: ok\n")
    return EXIT_OK


def _add_report(commands, name, help_text, handler, timeout):
    parser = commands.add_parser(name, help=help_text)
    parser.add_argument("briefs", nargs="+", metavar="BRIEF", help="absolute brief paths")
    if timeout:
        parser.add_argument("--timeout", type=float, metavar="SECONDS", default=None,
                            help="how long to wait (default %d)" % DEFAULT_WAIT)
    parser.set_defaults(handler=handler)


DEFAULT_WAIT = 90
MAX_WAIT = 24 * 3600


def _check_briefs(paths):
    for path in paths:
        if "\0" in path or not os.path.isabs(path):
            raise _UsageError("%s: brief %s is not an absolute path" % (PROGRAM, show_path(path)))
        try:
            lifecycle.stem_paths(path)
        except HarnessError as error:
            raise _UsageError("%s: %s" % (PROGRAM, error))


def _cmd_status(args, out):
    _check_briefs(args.briefs)
    reports = [lifecycle.report(b) for b in args.briefs]
    out.write("\n".join(r.text() for r in reports))
    return lifecycle.exit_code(reports)


def _cmd_wait(args, out):
    _check_briefs(args.briefs)
    timeout = DEFAULT_WAIT if args.timeout is None else args.timeout
    if not (0 <= timeout <= MAX_WAIT):
        raise _UsageError("%s: --timeout must be between 0 and %d seconds" % (PROGRAM, MAX_WAIT))
    reports = lifecycle.wait(args.briefs, timeout)
    out.write("\n".join(r.text() for r in reports))
    return lifecycle.exit_code(reports)


def build_parser():
    parser = _Parser(prog=PROGRAM, description="The harness launcher.")
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True, parser_class=_Parser
    )
    if locations.vendored_snapshot(locations.HARNESS_REPO):
        from . import checkpoint
        save = commands.add_parser("checkpoint", help="save a vendored job on its recorded branch")
        save.add_argument("--job", required=True)
        save.add_argument("--branch", required=True)
        save.add_argument("--include-job", action="append", default=[], metavar="PATH",
                          help="also save another job on this project branch (repeatable)")
        save.add_argument("--push", action="store_true", help="authorize push to origin")
        save.set_defaults(handler=checkpoint.save)
    from . import audit, routing
    from . import book
    book.register(commands)
    from . import project
    project.parser(commands)
    route = commands.add_parser("review-route", help="apply the review decision table")
    route.add_argument("--round", required=True, type=int)
    route.add_argument("--max-rounds", required=True, type=int)
    for flag in ("plan", "critical", "high", "flagged", "ambiguous", "recorded-plan"):
        route.add_argument("--" + flag, action="flag")
    route.add_argument("--rejection", choices=("blocked", "poor-attempt"))
    route.add_argument("--decision", choices=("revise", "proceed", "reject", "halt"))
    route.add_argument("--job")
    route.add_argument("--task")
    from . import timing
    timing.register(commands)
    route.set_defaults(handler=routing.run)
    check = commands.add_parser("audit", help="check job state and records without writing")
    check.add_argument("--job", required=True, metavar="DIR")
    check.set_defaults(handler=audit.run)
    _add_resolve(commands)
    _add_init(commands)
    _add_check_sandbox(commands)
    _add_report(commands, "wait", "wait for CLI runs and report them (reads only)",
                _cmd_wait, True)
    _add_report(commands, "status", "report CLI runs (reads only)", _cmd_status, False)
    commands.add_parser("start", help="start CLI runs in the background: start "
                        "--data-root <path> [--no-path-lookup] <brief>...")
    commands.add_parser("run", help="run one CLI run in the foreground: run --data-root "
                        "<path> [--no-path-lookup] <brief>")
    return parser


def _launch_main(subcommand, argv, out):
    """`start` and `run`. Their command line is parsed by hand, not by argparse: the Codex
    rule fixes its prefix (spec sections 8.1, 9.7)."""
    args = anchors.parse_launch_args(subcommand, argv)
    if locations.vendored_snapshot(locations.HARNESS_REPO):
        raise HarnessError("vendored Workhorse permits only native Claude runs")
    if subcommand == "start":
        outcomes = lifecycle.start_briefs(args)
        for outcome in outcomes:
            out.write(outcome.line() + "\n")
        out.flush()
        ok = all(o.outcome in (lifecycle.STARTED, lifecycle.EXISTS) for o in outcomes)
        return EXIT_OK if ok else lifecycle.EXIT_FAILED
    outcome = lifecycle.start_briefs(args, foreground=True)[0]
    out.write(outcome.line() + "\n")
    try:
        report = lifecycle.report(outcome.brief)
    except HarnessError:
        return lifecycle.EXIT_FAILED
    out.write(report.text())
    if report.state in (lifecycle.NOT_STARTED, lifecycle.ANOMALY):
        return lifecycle.EXIT_FAILED
    return lifecycle.exit_code([report])


_REPORTING = ("start", "run", "wait", "status")


def main(argv, out=None, err=None):
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    argv = list(argv)
    command = argv[0] if argv else None
    # For these, exit codes 1 and 2 report runs; a command that could not report anything
    # exits 3 (spec section 8.1).
    reporting = command in _REPORTING
    try:
        if command in anchors.LAUNCH_SUBCOMMANDS:
            return _launch_main(command, argv[1:], out)
        args = build_parser().parse_args(argv)
        if (locations.vendored_snapshot(locations.HARNESS_REPO)
                and args.handler in (_cmd_init, _cmd_check_sandbox)):
            raise HarnessError("use the standalone checkout for init and check-sandbox")
        return args.handler(args, out)
    except (_UsageError, anchors.UsageError) as error:
        text = str(error)
        if isinstance(error, anchors.UsageError):
            text = "%s: %s" % (PROGRAM, text)
        err.write("%s\n" % text)
        return lifecycle.EXIT_ERROR if reporting else EXIT_USAGE
    except HarnessError as error:
        err.write("%s: error: %s\n" % (PROGRAM, error))
        return lifecycle.EXIT_ERROR if reporting else EXIT_INVALID
    except Exception as error:  # one line, never a traceback built from untrusted input
        err.write(
            "%s: internal error: %s: %s\n"
            % (PROGRAM, type(error).__name__, show_path(error)[:200])
        )
        return lifecycle.EXIT_ERROR if reporting else EXIT_INTERNAL
