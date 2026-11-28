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
import sys
from collections import namedtuple

from . import locations
from .errors import HarnessError, LaunchRefusal, show, show_path
from .files import MissingFile, Source
from .paths import is_within, overlaps, real_directory

# The rule fixes this prefix (spec section 9.7):
# <python3> -I <harness>/bin/harness-run start --data-root <root> --no-path-lookup.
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


ALLOWED_ROOTS_FIELD = "allowed_workspace_roots"
_ALLOWED_ROOTS = "data:config.md: " + ALLOWED_ROOTS_FIELD


def configured_workspace_roots(config, data_root, temps):
    """`allowed_workspace_roots` from config.md's top level (spec section 9.6): the
    directories, realpath-ed, that a workspace must lie in. Unset, `null` and `[]` give
    (), which allows nothing. Anything else that is not a list of usable absolute paths
    refuses: a list is never partly applied, and never read as "no restriction".

    An entry may not itself be a symlink, and no link met resolving it may lie where a run
    or a sandboxed orchestrator can write (the data root, a temporary directory or a listed
    root): whoever can repoint such a link would choose what is allowed."""
    value = config.get(ALLOWED_ROOTS_FIELD)
    if value is None:
        return ()
    if not isinstance(value, list):
        raise LaunchRefusal(
            "%s: must be a list of absolute directory paths, not %s"
            % (_ALLOWED_ROOTS, show(value))
        )
    for entry in value:
        if (not isinstance(entry, str) or "\0" in entry or not os.path.isabs(entry)
                or any(part in (".", "..") for part in entry.split("/"))):
            raise LaunchRefusal(
                "%s: %s is not an absolute path without . or .. parts (~ and variables are "
                "not expanded); correct the entry" % (_ALLOWED_ROOTS, show(entry))
            )
    entries = [os.path.normpath(entry) for entry in value]
    found = tuple(os.path.realpath(entry) for entry in entries)
    for entry in entries:
        if os.path.islink(entry):
            raise LaunchRefusal(
                "%s: %s is a symlink; list the real directory it should allow"
                % (_ALLOWED_ROOTS, show_path(entry))
            )
        for link in link_chain(entry):
            # Whoever can write the directory holding a link can repoint it.
            if any(is_within(os.path.dirname(link), place)
                   for place in (data_root,) + tuple(temps) + found):
                raise LaunchRefusal(
                    "%s: %s goes through the symlink %s, which lies in the data root, a "
                    "temporary directory or a listed root, where it could be repointed; "
                    "list the real directory" % (_ALLOWED_ROOTS, show_path(entry),
                                                 show_path(link))
                )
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


MAX_LINK_HOPS = 40
_SHEBANG_BYTES = 256


def link_chain(path):
    """Every symlink met while resolving the absolute `path`, component by component, in
    the order met (a link's own target may hold further links). Missing components end the
    walk. Too many hops is a refusal, as for `realpath`."""
    links = []
    pending = [p for p in path.split("/") if p]
    current = "/"
    hops = 0
    while pending:
        part = pending.pop(0)
        if part == ".":
            continue
        if part == "..":
            current = os.path.dirname(current)
            continue
        candidate = os.path.join(current, part)
        try:
            st = os.lstat(candidate)
        except OSError:
            break
        if not stat.S_ISLNK(st.st_mode):
            current = candidate
            continue
        hops += 1
        if hops > MAX_LINK_HOPS:
            raise LaunchRefusal("%s: too many symbolic links" % show_path(path))
        if candidate not in links:
            links.append(candidate)
        target = os.readlink(candidate)
        if target.startswith("/"):
            current = "/"
        pending = [p for p in target.split("/") if p] + pending
    return links


def install_tree(real, home):
    """The directory a CLI program's install lives in, which no workspace may overlap
    (spec section 9.6): the outermost enclosing `*.app` bundle, else the parent of a `bin/`
    directory, else the program's own directory. A tree that is or contains home (`~/bin`,
    a program directly in home) falls back to the program's directory, and to nothing if
    that contains home too."""
    tree = None
    current = "/"
    for part in real.split("/")[1:-1]:
        current = os.path.join(current, part)
        if part.lower().endswith(".app"):
            tree = current
            break
    if tree is None:
        parent = os.path.dirname(real)
        tree = os.path.dirname(parent) if os.path.basename(parent).lower() == "bin" else parent
    if is_within(home, tree):
        tree = os.path.dirname(real)
        if is_within(home, tree):
            return None
    return tree


def script_interpreter(real, path_entries):
    """The interpreter a `#!` script names (through `/usr/bin/env <name>`, looked up in
    the CLI's PATH), or None. Only read, never run."""
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        head = os.read(fd, _SHEBANG_BYTES)
    except OSError:
        return None
    finally:
        os.close(fd)
    if not head.startswith(b"#!"):
        return None
    try:
        words = head[2:].split(b"\n", 1)[0].decode("utf-8").split()
    except UnicodeDecodeError:
        return None
    if not words or not os.path.isabs(words[0]):
        return None
    if os.path.basename(words[0]) != "env":
        return words[0]
    for word in words[1:]:
        if word.startswith("-") or "=" in word:
            continue
        if os.path.isabs(word):
            return word
        for entry in path_entries:
            candidate = os.path.join(entry, word)
            if _executable_file(candidate):
                return candidate
        return None
    return None


def cli_trust(cli, home, path_entries):
    """What a CLI's run depends on, for the refused-roots rules: (files, trees). `files`
    holds the configured or found path, every link met resolving it, its target, and the
    same for a script's interpreter; a root may not contain any of them. `trees` holds
    their install trees; a workspace may not overlap any of them."""
    files, trees = [], []
    programs = [cli.given]
    interpreter = script_interpreter(cli.real, path_entries)
    if interpreter is not None:
        programs.append(interpreter)
    for program in programs:
        real = os.path.realpath(program)
        for path in [program] + link_chain(program) + [real]:
            if path not in files:
                files.append(path)
        tree = install_tree(real, home)
        if tree is not None and tree not in trees:
            trees.append(tree)
    return files, trees


def check_cli_files(provider, files, data_root, temps):
    """A link on the way to a CLI, or its interpreter, may not be in a place a run or a
    sandboxed orchestrator can write: the data root or a temporary directory."""
    check_trusted_files("the %s CLI" % provider, files, data_root, temps)


def check_trusted_files(what, files, data_root, temps):
    for path in files:
        if is_within(path, data_root):
            raise LaunchRefusal(
                "%s depends on %s, inside the data root, which runs and "
                "orchestrators can write; install it elsewhere" % (what, show_path(path))
            )
        for temp in temps:
            if is_within(path, temp):
                raise LaunchRefusal(
                    "%s depends on %s, inside the temporary directory %s; install "
                    "it elsewhere" % (what, show_path(path), show_path(temp))
                )


def interpreter_trust(home, executable=None, base_prefix=None):
    """The Python running this launcher, which runs unsandboxed when escalated (spec
    section 9.6): (files, trees) as for `cli_trust`. `files` holds the interpreter path,
    every link met resolving it and its target; `trees` its install tree and, if not
    inside that, `sys.base_prefix` (the standard library). Neither may be granted.

    This protects the interpreter from runs; it cannot detect an `xcrun` shim that ran
    something else instead (that runs before any Python does): only the escalation rule
    naming the real interpreter closes that (spec section 9.7)."""
    executable = sys.executable if executable is None else executable
    base_prefix = sys.base_prefix if base_prefix is None else base_prefix
    files, trees = [], []
    if not executable or not os.path.isabs(executable):
        raise LaunchRefusal(
            "cannot tell which Python runs the launcher (sys.executable is %s); run it as "
            "<python3> -I <harness>/bin/harness-run" % show_path(executable or "empty")
        )
    real = os.path.realpath(executable)
    for path in [executable] + link_chain(executable) + [real]:
        if path not in files:
            files.append(path)
    tree = install_tree(real, home)
    if tree is not None:
        trees.append(tree)
    if base_prefix and os.path.isabs(base_prefix):
        prefix = os.path.realpath(base_prefix)
        if (not is_within(home, prefix)
                and not any(is_within(prefix, t) for t in trees)):
            trees.append(prefix)
    return files, trees


def config_paths(data_root):
    """`config.md`, every link met resolving it, and its target: no root may contain any
    of them (spec section 9.6)."""
    path = os.path.join(data_root, "config.md")
    found = [path]
    for item in link_chain(path) + [os.path.realpath(path)]:
        if item not in found:
            found.append(item)
    return found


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
