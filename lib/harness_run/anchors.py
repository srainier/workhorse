"""Trust anchors of `start` and `run` (spec section 9.6, plan D6).

`start` and `run` may run outside a Codex orchestrator's sandbox, started by a session that
controls their argv (beyond the rule's fixed prefix), environment and working directory.
Nothing that session can set may decide what they trust:

- the data root comes only from `--data-root`, first and exactly once;
- home comes from the password database, never `$HOME`;
- temporary directories are fixed system paths plus `confstr`, never `tempfile` (which
  reads `TMPDIR`); an inherited `TMPDIR` can only add to the list;
- a CLI is found through `config.md` `clis`, else through absolute `PATH` entries outside
  temporary directories and the data root, unless `--no-path-lookup` is given;
- the CLI's environment is built from an allow-list.
"""
import os
import pwd
import re
import stat
from collections import namedtuple

from . import locations
from .errors import HarnessError, LaunchRefusal, show, show_path
from .files import MissingFile, Source
from .paths import is_within, overlaps, real_directory

# The rule fixes this prefix: harness-run start --data-root <root> --no-path-lookup.
DATA_ROOT_FLAG = "--data-root"
NO_PATH_LOOKUP_FLAG = "--no-path-lookup"
LAUNCH_SUBCOMMANDS = ("start", "run")

# The PATH given to a CLI when PATH lookup is off, and so the inherited PATH is not trusted.
# The Codex entry point is a /bin/sh script that runs dirname and readlink through PATH.
SYSTEM_PATH = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
_FIXED_TEMP = ("/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp", "/var/folders",
               "/private/var/folders")
_DARWIN_USER_TEMP_DIR = 65537   # confstr names, <unistd.h>
_DARWIN_USER_CACHE_DIR = 65538
CLI_NAMES = {"claude": "claude", "codex": "codex"}

# Environment variables copied when their value looks like an ordinary setting.
_COPIED_VARIABLES = ("LANG", "LC_ALL", "LC_CTYPE", "TERM")
_PLAIN_SETTING = re.compile(r"[A-Za-z0-9_.@-]{1,64}")

LaunchArgs = namedtuple("LaunchArgs", "data_root no_path_lookup briefs")
Cli = namedtuple("Cli", "provider given real")


class UsageError(HarnessError):
    """A bad `start` or `run` command line (exit code 2)."""


# -- the command line ---------------------------------------------------------------------

def parse_launch_args(subcommand, argv):
    """`start|run --data-root <abs> [--no-path-lookup] <brief>...`, argv after the
    subcommand. No abbreviations, no `=` forms, no repeats, no other option, no `--`; every
    brief is an absolute path (the session controls the working directory)."""
    if subcommand not in LAUNCH_SUBCOMMANDS:
        raise UsageError("not a launch subcommand: %s" % show(subcommand))
    args = list(argv)
    if len(args) < 2 or args[0] != DATA_ROOT_FLAG:
        raise UsageError(
            "%s: %s <absolute path> must come first, exactly once"
            % (subcommand, DATA_ROOT_FLAG)
        )
    root = args[1]
    if not root or root.startswith("-") or "\0" in root or not os.path.isabs(root):
        raise UsageError("%s: %s needs an absolute path" % (subcommand, DATA_ROOT_FLAG))
    rest = args[2:]
    no_lookup = False
    if rest and rest[0] == NO_PATH_LOOKUP_FLAG:
        no_lookup = True
        rest = rest[1:]
    for value in rest:
        if value.startswith("-"):
            if value == DATA_ROOT_FLAG or value.startswith(DATA_ROOT_FLAG + "="):
                raise UsageError("%s: %s given more than once" % (subcommand, DATA_ROOT_FLAG))
            if value == NO_PATH_LOOKUP_FLAG:
                raise UsageError(
                    "%s: %s must come right after the data root, once"
                    % (subcommand, NO_PATH_LOOKUP_FLAG)
                )
            raise UsageError("%s: unknown option %s" % (subcommand, show(value)))
        if "\0" in value or not os.path.isabs(value):
            raise UsageError("%s: brief %s is not an absolute path" % (subcommand, show(value)))
    if not rest:
        raise UsageError("%s: no brief given" % subcommand)
    if subcommand == "run" and len(rest) != 1:
        raise UsageError("run: exactly one brief")
    return LaunchArgs(root, no_lookup, tuple(rest))


# -- system facts -------------------------------------------------------------------------

def user_entry():
    """This user's password-database entry (home, name, shell)."""
    return pwd.getpwuid(os.getuid())


def home_directory():
    home = user_entry().pw_dir
    if not home or not os.path.isabs(home):
        raise HarnessError("the password database has no absolute home directory")
    return os.path.realpath(home)


def _confstr(name):
    try:
        value = os.confstr(name)
    except (OSError, ValueError):
        return None
    return value if value and os.path.isabs(value) else None


def user_temp_directory():
    """The system's per-user temp directory (macOS `confstr`), or None."""
    return _confstr(_DARWIN_USER_TEMP_DIR)


def temp_directories(environ=None):
    """Every temporary directory, from fixed paths and `confstr`. An inherited `TMPDIR`
    is added too: it can only widen the refusals, never narrow them."""
    environ = os.environ if environ is None else environ
    found = list(_FIXED_TEMP)
    for name in (_DARWIN_USER_TEMP_DIR, _DARWIN_USER_CACHE_DIR):
        value = _confstr(name)
        if value:
            found.append(value)
    extra = environ.get("TMPDIR")
    if extra and os.path.isabs(extra) and "\0" not in extra:
        found.append(extra)
    return tuple(sorted({os.path.realpath(p) for p in found}))


def git_directories_of(repo):
    """The git directories of a checkout, read from its `.git` (no git run): `[G]` for an
    ordinary repo, `[D, C]` (its worktrees entry and common directory) for a linked one.
    Unreadable layouts give what could be found; the repo itself is checked anyway."""
    dot_git = os.path.join(repo, ".git")
    found = []
    try:
        mode = os.lstat(dot_git).st_mode
    except OSError:
        return found
    if stat.S_ISDIR(mode):
        return [os.path.realpath(dot_git)]
    if not stat.S_ISREG(mode):
        return found
    try:
        text = Source(".git", path=dot_git).read_bytes().decode("utf-8")
    except (HarnessError, UnicodeDecodeError):
        return found
    if not text.startswith("gitdir: "):
        return found
    target = text[len("gitdir: "):].strip("\n")
    gitdir = os.path.realpath(os.path.join(repo, target))
    found.append(gitdir)
    try:
        common = Source("commondir", path=os.path.join(gitdir, "commondir")).read_bytes()
        found.append(os.path.realpath(os.path.join(gitdir, common.decode("utf-8").strip("\n"))))
    except (HarnessError, UnicodeDecodeError):
        found.append(os.path.realpath(os.path.dirname(os.path.dirname(gitdir))))
    return found


def launcher_paths(harness_repo=locations.HARNESS_REPO, configured=None):
    """The launcher's repo, the repo named by `config.md` `harness_path` (if any), and
    their git directories. No writable root may overlap any of them."""
    paths = []
    for repo in (harness_repo, configured):
        if not repo or not os.path.isabs(repo):
            continue
        real = os.path.realpath(repo)
        for path in [real] + git_directories_of(real):
            if path not in paths:
                paths.append(path)
    return tuple(paths)


# -- the data root ------------------------------------------------------------------------

def check_data_root(value, temps, launcher, harness_repo=locations.HARNESS_REPO):
    """The data root from `--data-root`, realpath-ed and checked (spec sections 3, 9.6)."""
    shown = show_path(value)
    if not value or "\0" in value or not os.path.isabs(value):
        raise UsageError("%s: needs an absolute path" % DATA_ROOT_FLAG)
    real = os.path.realpath(value)
    if not real_directory(real):
        raise LaunchRefusal("data root %s is not a directory" % shown)
    for temp in temps:
        if is_within(real, temp):
            raise LaunchRefusal(
                "data root %s is inside the temporary directory %s, which a sandboxed "
                "orchestrator can write; move the data root" % (shown, show_path(temp))
            )
    if any(part.lower() == "projects" for part in real.split(os.sep)):
        raise LaunchRefusal(
            'data root %s is inside a directory named "projects", which an orchestrator '
            "can write; move the data root" % shown
        )
    for path in launcher:
        if overlaps(real, path):
            raise LaunchRefusal(
                "data root %s overlaps the launcher's repo or git directory %s"
                % (shown, show_path(path))
            )
    if is_within(os.path.realpath(harness_repo), os.path.join(real, "projects")):
        raise LaunchRefusal("the harness repo is inside %s/projects" % shown)
    try:
        mode = os.stat(os.path.join(real, "config.md")).st_mode
    except OSError:
        mode = 0
    if not stat.S_ISREG(mode):
        raise LaunchRefusal(
            "data root %s has no config.md; create it with harness-run init" % shown
        )
    return real


def read_config(data_root):
    """config.md's frontmatter (the user's own file; it may be a link)."""
    source = Source("data:config.md", path=os.path.join(data_root, "config.md"))
    try:
        return source.read_frontmatter()
    except MissingFile:
        raise LaunchRefusal("data:config.md: no such file; create it with harness-run init")


def configured_clis(config):
    """`clis` from config.md: {provider: absolute path or None}."""
    clis = config.get("clis")
    if clis is None:
        clis = {}
    if not isinstance(clis, dict):
        raise LaunchRefusal("data:config.md: clis: must be a map, not %s" % show(clis))
    found = {}
    for provider in CLI_NAMES:
        value = clis.get(provider)
        if value is not None and (
            not isinstance(value, str) or not value or "\0" in value
            or not os.path.isabs(value)
        ):
            raise LaunchRefusal(
                "data:config.md: clis.%s: %s is not an absolute path or null"
                % (provider, show(value)),
                "missing-binary",
            )
        found[provider] = value
    return found


def configured_harness_path(config):
    value = config.get("harness_path")
    if isinstance(value, str) and os.path.isabs(value) and "\0" not in value:
        return value
    return None


# -- PATH and the CLI ---------------------------------------------------------------------

def lookup_entries(path_value, data_root, temps):
    """The PATH entries a lookup may use: absolute, existing directories, outside every
    temporary directory and the data root. Returned realpath-ed, in order, once each."""
    entries = []
    for entry in (path_value or "").split(":"):
        if not entry or "\0" in entry or not os.path.isabs(entry):
            continue
        real = os.path.realpath(entry)
        if not real_directory(real):
            continue
        if is_within(real, data_root) or any(is_within(real, t) for t in temps):
            continue
        if real not in entries:
            entries.append(real)
    return tuple(entries)


def _executable_file(path):
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and os.access(path, os.X_OK)


def find_cli(provider, configured, entries, no_path_lookup, data_root, temps):
    """Where the provider's CLI is (spec section 9.6). A configured path that isn't an
    executable file is an error, with no fallback to PATH."""
    if configured is not None:
        if not _executable_file(configured):
            raise LaunchRefusal(
                "data:config.md: clis.%s: %s is not an executable file; fix the path"
                % (provider, show_path(configured)),
                "missing-binary",
            )
        given = configured
    elif no_path_lookup:
        raise LaunchRefusal(
            "data:config.md: clis.%s is not set and %s was given, so the %s CLI is not "
            "looked up on PATH; set clis.%s to its absolute path"
            % (provider, NO_PATH_LOOKUP_FLAG, provider, provider),
            "missing-binary",
        )
    else:
        given = None
        for entry in entries:
            candidate = os.path.join(entry, CLI_NAMES[provider])
            if _executable_file(candidate):
                given = candidate
                break
        if given is None:
            raise LaunchRefusal(
                "the %s CLI is not configured (data:config.md clis.%s) and not on PATH"
                % (provider, provider),
                "missing-binary",
            )
    real = os.path.realpath(given)
    for path in (given, real):
        if is_within(path, data_root):
            raise LaunchRefusal(
                "the %s CLI %s is inside the data root, which runs and orchestrators can "
                "write; install it elsewhere" % (provider, show_path(path))
            )
        for temp in temps:
            if is_within(path, temp):
                raise LaunchRefusal(
                    "the %s CLI %s is inside the temporary directory %s; install it "
                    "elsewhere" % (provider, show_path(path), show_path(temp))
                )
    return Cli(provider, given, real)


def cli_path_value(entries, no_path_lookup):
    """The PATH given to the CLI."""
    return ":".join(SYSTEM_PATH if no_path_lookup else entries)


def cli_environment(path_value, environ=None, entry=None):
    """The CLI's whole environment, from an allow-list (spec section 9.6). Nothing that
    selects configuration, credentials or a data root is inherited."""
    environ = os.environ if environ is None else environ
    entry = user_entry() if entry is None else entry
    env = {
        "PATH": path_value,
        "HOME": os.path.realpath(entry.pw_dir),
        "USER": entry.pw_name,
        "LOGNAME": entry.pw_name,
    }
    if entry.pw_shell and os.path.isabs(entry.pw_shell):
        env["SHELL"] = entry.pw_shell
    temp = user_temp_directory()
    if temp:
        env["TMPDIR"] = temp
    for name in _COPIED_VARIABLES:
        value = environ.get(name)
        if value is not None and _PLAIN_SETTING.fullmatch(value):
            env[name] = value
    return env
