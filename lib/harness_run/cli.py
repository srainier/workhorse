"""Command line of harness-run. Each subcommand is one `_add_*` and one `_cmd_*`."""
import argparse
import sys

import os

from . import anchors, initroot, locations, resolve, sandboxcheck
from .errors import HarnessError, show_path
from .settings import KINDS, PROVIDERS

EXIT_OK = 0
EXIT_INVALID = 1   # invalid input or a refused operation
EXIT_USAGE = 2     # bad command line
EXIT_INTERNAL = 3  # a bug or an unexpected system error
# Later subcommands (wait, status) define their own meanings of 1 and 2 (spec section 8.1).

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
        help="a path that must be writable (repeatable)",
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


def build_parser():
    parser = _Parser(prog=PROGRAM, description="The harness launcher.")
    commands = parser.add_subparsers(
        dest="command", metavar="COMMAND", required=True, parser_class=_Parser
    )
    _add_resolve(commands)
    _add_init(commands)
    _add_check_sandbox(commands)
    return parser


def main(argv, out=None, err=None):
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    try:
        args = build_parser().parse_args(argv)
        return args.handler(args, out)
    except _UsageError as error:
        err.write("%s\n" % error)
        return EXIT_USAGE
    except HarnessError as error:
        err.write("%s: error: %s\n" % (PROGRAM, error))
        return EXIT_INVALID
    except Exception as error:  # one line, never a traceback built from untrusted input
        err.write(
            "%s: internal error: %s: %s\n"
            % (PROGRAM, type(error).__name__, show_path(error)[:200])
        )
        return EXIT_INTERNAL
