"""Path comparisons and checks used by the launcher's refusals.

macOS volumes are usually case-insensitive and `realpath` keeps the spelling it is given,
so `/USERS/me/Air/harness` names the same directory as `/Users/me/air/harness`. Every
comparison therefore matches an ancestor by file identity when both exist, and also by a
case-insensitive string comparison; either one counts. Comparing more widely can only
refuse more, never less.
"""
import os
import re
import stat

from .errors import LaunchRefusal, show_path

# Characters allowed in a path that goes into a CLI command: in a Claude `Edit(...)` rule
# (a glob, inside a comma- or space-separated tool list), the sandbox JSON and a TOML key.
# No spaces, commas, glob or quoting characters, colons, or anything unprintable.
_SAFE_PATH = re.compile(r"(?:/[A-Za-z0-9_.@+-]+)+|/")


def _identity(path):
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino)


def _ancestors(path):
    current = path
    while True:
        yield current
        above = os.path.dirname(current)
        if above == current:
            return
        current = above


def _fold(path):
    return os.path.normpath(path).lower()


def is_within(path, parent):
    """Whether `path` is `parent` or lies inside it."""
    folded_parent = _fold(parent)
    if folded_parent == "/":
        return True
    folded = _fold(path)
    if folded == folded_parent or folded.startswith(folded_parent + "/"):
        return True
    parent_id = _identity(parent)
    if parent_id is None:
        return False
    for ancestor in _ancestors(path):
        if _identity(ancestor) == parent_id:
            return True
    return False


def overlaps(a, b):
    """Whether one of the two is, contains or lies inside the other."""
    return is_within(a, b) or is_within(b, a)


def real_directory(path):
    try:
        return stat.S_ISDIR(os.stat(path).st_mode)
    except (OSError, ValueError):
        return False


def check_safe(path, what):
    """Refuse a path the launcher would put into a command if it has characters that a
    CLI could read as more than one path (spec section 9.6, brief values)."""
    if not isinstance(path, str) or not _SAFE_PATH.fullmatch(path) or "//" in path:
        raise LaunchRefusal(
            "%s %s: has characters the launcher does not put into a command (only letters, "
            "digits and _ . @ + - in each part); rename or move it"
            % (what, show_path(path))
        )
    if any(part in (".", "..") for part in path.split("/")):
        raise LaunchRefusal("%s %s: has a . or .. part" % (what, show_path(path)))
    return path


def lstat_or_none(path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def no_symlink_below(base, path):
    """Whether no component of `path` below `base` (which `path` must start with) is a
    symlink. Missing trailing components are allowed."""
    if path == base:
        return True
    if not path.startswith(base.rstrip("/") + "/"):
        return False
    current = base
    for part in path[len(base.rstrip("/")) + 1:].split("/"):
        current = os.path.join(current, part)
        st = lstat_or_none(current)
        if st is None:
            return True
        if stat.S_ISLNK(st.st_mode):
            return False
    return True
