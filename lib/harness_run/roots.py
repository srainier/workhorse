"""Refused writable roots (spec section 9.6, plan D6), and the allow-list that
workspaces and their git directories must also pass (`check_allowed`).

`check_root` is a pure check: everything it protects comes in a `Protected`, so tests can
pass made-up paths. `system_protected` builds the real one.
"""
import os
import stat
from collections import namedtuple

from .errors import LaunchRefusal, show_path
from .paths import is_within, overlaps

# Roles of a writable root. Job roots may lie inside the data root when they are exactly
# one of the run's own job files; workspace and git roots get the extra refusals.
JOB = "job file"
WORK_DIR = "working directory"
WORKSPACE = "workspace"
GIT = "git directory"

Protected = namedtuple(
    "Protected",
    "home launcher data_root claude_dir codex_dir library temps cli_paths path_dirs "
    "cli_trees config_paths allowed_roots",
    defaults=((), (), ()),
)


def system_protected(home, launcher, data_root, temps, cli_paths, path_dirs, cli_trees=(),
                     config_paths=(), allowed_roots=()):
    return Protected(
        home=home,
        launcher=tuple(launcher),
        data_root=data_root,
        claude_dir=os.path.join(home, ".claude"),
        codex_dir=os.path.join(home, ".codex"),
        library=os.path.join(home, "Library"),
        temps=tuple(temps),
        cli_paths=tuple(cli_paths),
        path_dirs=tuple(path_dirs),
        cli_trees=tuple(cli_trees),
        config_paths=tuple(config_paths),
        allowed_roots=tuple(allowed_roots),
    )


def _refuse(role, root, rule, todo):
    return LaunchRefusal(
        "%s %s is refused as a writable root: %s; %s" % (role, show_path(root), rule, todo)
    )


def _hidden_under_home(root, home):
    """Whether `root` is or lies inside a directory `<home>/.<x>`."""
    current = root
    while True:
        above = os.path.dirname(current)
        if above == current:
            return None
        if is_within(above, home) and is_within(home, above):
            return current if os.path.basename(current).startswith(".") else None
        current = above


def _looks_like_git_dir(path):
    """A directory holding `HEAD`, `objects/` and `refs/` (a `.git` or a bare repo)."""
    try:
        return (stat.S_ISREG(os.lstat(os.path.join(path, "HEAD")).st_mode)
                and stat.S_ISDIR(os.lstat(os.path.join(path, "objects")).st_mode)
                and stat.S_ISDIR(os.lstat(os.path.join(path, "refs")).st_mode))
    except OSError:
        return False


def _git_directory_at_or_above(root):
    """`root` or its nearest ancestor that is named `.git` or looks like a git directory."""
    current = root
    while True:
        if os.path.basename(current).lower() == ".git" or _looks_like_git_dir(current):
            return current
        above = os.path.dirname(current)
        if above == current:
            return None
        current = above


def check_root(root, role, protected, allowed=()):
    """Refuse `root` (realpath-ed) if it may not be granted to a run. `allowed` lists the
    exact paths inside the data root this run may write (its job files, its `work/`)."""
    p = protected
    if is_within(p.home, root):
        raise _refuse(role, root, "it is or contains your home directory",
                      "use a directory below home")
    for path in p.launcher:
        if overlaps(root, path):
            raise _refuse(
                role, root,
                "it is, contains or lies inside the launcher's repo or git directory %s"
                % show_path(path),
                "use a separate clone for the work, or a native Claude work run",
            )
    for name, path in (("~/.claude", p.claude_dir), ("~/.codex", p.codex_dir)):
        if overlaps(root, path):
            raise _refuse(role, root, "it is, contains or lies inside %s" % name,
                          "never grant CLI configuration")
    if is_within(p.data_root, root):
        raise _refuse(role, root, "it is or contains the data root",
                      "use a directory outside the data root")
    for path in p.config_paths:
        if is_within(path, root):
            raise _refuse(role, root,
                          "it contains config.md or a link to it, %s" % show_path(path),
                          "never grant the launcher's configuration")
    if is_within(root, p.data_root):
        exact = role in (JOB, WORK_DIR) and any(
            os.path.normcase(root) == os.path.normcase(a) for a in allowed
        )
        if not exact:
            raise _refuse(
                role, root,
                "it lies inside the data root and is not one of this run's own job files "
                "or working directory", "move the workspace out of the data root",
            )
    if role not in (WORKSPACE, GIT):
        return
    if role == WORKSPACE:
        git_dir = _git_directory_at_or_above(root)
        if git_dir is not None:
            raise _refuse(
                role, root, "it is or lies inside the git directory %s" % show_path(git_dir),
                "name the repo's working tree as a kind git workspace instead",
            )
    hidden = _hidden_under_home(root, p.home)
    if hidden is not None:
        raise _refuse(role, root,
                      "it is or lies inside the hidden directory %s" % show_path(hidden),
                      "hidden directories under home hold configuration; move the workspace")
    if is_within(root, p.library):
        raise _refuse(role, root, "it is or lies inside ~/Library", "move the workspace")
    for temp in p.temps:
        if overlaps(root, temp):
            raise _refuse(
                role, root,
                "it is, contains or lies inside the temporary directory %s, which a "
                "sandboxed orchestrator can write" % show_path(temp),
                "move the workspace out of temporary directories",
            )
    for path in p.cli_paths:
        if is_within(path, root):
            raise _refuse(role, root,
                          "it contains the CLI executable (or launcher Python) %s" % show_path(path),
                          "install the CLI elsewhere, or use another workspace")
    for tree in p.cli_trees:
        if overlaps(root, tree):
            raise _refuse(role, root,
                          "it is, contains or lies inside the install of a CLI (or of the launcher's Python), %s"
                          % show_path(tree),
                          "install the CLI elsewhere, or use another workspace")
    for path in p.path_dirs:
        if is_within(path, root):
            raise _refuse(role, root,
                          "it contains the PATH directory %s" % show_path(path),
                          "remove that directory from PATH, or use another workspace")


def is_allowed(path, allowed_roots):
    """Whether `path`, after `realpath`, is or lies inside one of the `allowed_roots`
    directories. Directories are matched by file identity only: unlike the refusals, which
    may safely compare more widely (`paths`), an allow-list must not treat two names that
    differ in case as one unless the file system does. A missing root, or one that is not a
    directory, allows nothing."""
    wanted = set()
    for root in allowed_roots:
        try:
            st = os.stat(root)
        except (OSError, ValueError):
            continue
        if stat.S_ISDIR(st.st_mode):
            wanted.add((st.st_dev, st.st_ino))
    current = os.path.realpath(path)
    while True:
        try:
            st = os.stat(current)
        except (OSError, ValueError):
            pass
        else:
            if (st.st_dev, st.st_ino) in wanted:
                return True
        above = os.path.dirname(current)
        if above == current:
            return False
        current = above


def check_allowed(root, role, protected):
    """Refuse a workspace or git directory outside `allowed_workspace_roots`. This comes
    on top of `check_root`, never instead of it. No list allows nothing."""
    if is_allowed(root, protected.allowed_roots):
        return
    if not protected.allowed_roots:
        raise _refuse(
            role, root,
            "data:config.md allowed_workspace_roots is unset or empty, so no workspace is "
            "allowed", "add a directory that contains it to that list",
        )
    raise _refuse(
        role, root,
        "it is not inside any directory listed in data:config.md allowed_workspace_roots",
        "add a directory that contains it to that list, or move it",
    )


def check_cli_outside(cli_paths, roots):
    """A CLI executable inside a writable root of the run is refused (spec section 9.6)."""
    for path in cli_paths:
        for root in roots:
            if is_within(path, root):
                raise LaunchRefusal(
                    "the CLI %s is inside the writable root %s of this run; install it "
                    "elsewhere" % (show_path(path), show_path(root))
                )
