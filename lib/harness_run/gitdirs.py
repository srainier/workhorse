"""The git directories a CLI work run needs, read from a workspace's `.git` without
running git or any other program in it (spec section 9.3; CLI probe section 3).

A workspace's repo config can execute code, so the launcher only reads files, with
`lstat` and no-follow opens, and refuses anything that isn't the plain layout git itself
writes: an ordinary repo (`WS/.git` a directory), or a linked worktree (`WS/.git` a file
naming `C/worktrees/<name>`, whose `gitdir` points back at `WS/.git` and whose
`commondir` names `C`).
"""
import os
import stat
from collections import namedtuple

from .errors import HarnessError, LaunchRefusal, show_path
from .files import Source
from .paths import lstat_or_none

MAX_POINTER_BYTES = 4096

# writable: directories granted for writing. protected: paths inside them that must stay
# read-only, whether or not they exist yet (an entry for a missing path blocks its
# creation). `.git` pointers are listed for every worktree entry, granted or not.
GitLayout = namedtuple("GitLayout", "kind writable protected git_dirs")


def _refuse(workspace, problem):
    return LaunchRefusal(
        "workspace %s: %s; a kind git workspace needs the plain .git layout git writes "
        "(fix the repo, or change the workspace's kind)" % (show_path(workspace), problem)
    )


def _read_pointer(path, workspace, what):
    st = lstat_or_none(path)
    if st is None or not stat.S_ISREG(st.st_mode):
        raise _refuse(workspace, "%s %s is missing or not a regular file" % (what, show_path(path)))
    try:
        data = Source(what, path=path).read_bytes()
    except HarnessError as error:
        raise _refuse(workspace, "cannot read %s: %s" % (show_path(path), error))
    if len(data) > MAX_POINTER_BYTES:
        raise _refuse(workspace, "%s %s is too large" % (what, show_path(path)))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _refuse(workspace, "%s %s is not UTF-8" % (what, show_path(path)))
    if text.endswith("\n"):
        text = text[:-1]
    if not text or "\n" in text or "\0" in text or "\r" in text:
        raise _refuse(workspace, "%s %s is not a single line" % (what, show_path(path)))
    return text


def _check_entry_kinds(workspace, paths):
    """A protected path may be missing, a regular file or a directory, never a link."""
    for path in paths:
        st = lstat_or_none(path)
        if st is not None and stat.S_ISLNK(st.st_mode):
            raise _refuse(workspace, "%s is a symlink" % show_path(path))


def _worktree_entries(git_dir, workspace):
    """`G/worktrees/<n>/{commondir,gitdir,config.worktree}` for every entry <n>."""
    worktrees = os.path.join(git_dir, "worktrees")
    st = lstat_or_none(worktrees)
    if st is None:
        return []
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise _refuse(workspace, "%s is not a directory" % show_path(worktrees))
    protected = []
    for name in sorted(os.listdir(worktrees)):
        entry = os.path.join(worktrees, name)
        entry_st = os.lstat(entry)
        if stat.S_ISLNK(entry_st.st_mode):
            raise _refuse(workspace, "%s is a symlink" % show_path(entry))
        if not stat.S_ISDIR(entry_st.st_mode):
            protected.append(entry)
            continue
        protected.extend(
            os.path.join(entry, leaf) for leaf in ("commondir", "gitdir", "config.worktree")
        )
    return protected


def read_layout(workspace):
    """The git layout of a workspace (realpath-ed, existing directory)."""
    dot_git = os.path.join(workspace, ".git")
    st = lstat_or_none(dot_git)
    if st is None:
        raise _refuse(workspace, "it has no .git")
    if stat.S_ISLNK(st.st_mode):
        raise _refuse(workspace, ".git is a symlink")
    if stat.S_ISDIR(st.st_mode):
        return _ordinary(workspace, dot_git)
    if stat.S_ISREG(st.st_mode):
        return _linked(workspace, dot_git)
    raise _refuse(workspace, ".git is neither a directory nor a file")


def _ordinary(workspace, git_dir):
    if lstat_or_none(os.path.join(git_dir, "commondir")) is not None:
        raise _refuse(workspace, "%s/commondir exists, which redirects git" % show_path(git_dir))
    for needed in ("objects", "refs"):
        path = os.path.join(git_dir, needed)
        st = lstat_or_none(path)
        if st is None or not stat.S_ISDIR(st.st_mode):
            raise _refuse(workspace, "%s is missing or not a directory" % show_path(path))
    protected = [os.path.join(git_dir, leaf)
                 for leaf in ("hooks", "config", "commondir", "config.worktree")]
    protected += _worktree_entries(git_dir, workspace)
    _check_entry_kinds(workspace, protected)
    return GitLayout("ordinary", [workspace, git_dir], protected, [git_dir])


def _linked(workspace, dot_git):
    text = _read_pointer(dot_git, workspace, ".git file")
    if not text.startswith("gitdir: "):
        raise _refuse(workspace, ".git file does not start with \"gitdir: \"")
    target = os.path.join(workspace, text[len("gitdir: "):])
    entry = os.path.realpath(target)
    worktrees = os.path.dirname(entry)
    common = os.path.dirname(worktrees)
    if os.path.basename(worktrees) != "worktrees" or not os.path.isdir(entry):
        raise _refuse(
            workspace, ".git names %s, not an existing <common>/worktrees/<name>"
            % show_path(entry)
        )
    # The entry and the common directory must be real directories, not reached by a link.
    for path in (entry, worktrees, common):
        st = lstat_or_none(path)
        if st is None or stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise _refuse(workspace, "%s is not a directory" % show_path(path))
    back = _read_pointer(os.path.join(entry, "gitdir"), workspace, "gitdir file")
    back_real = os.path.realpath(os.path.join(entry, back))
    if back_real != os.path.realpath(dot_git):
        raise _refuse(
            workspace, "the link is not mutual: %s/gitdir points at %s, not at %s"
            % (show_path(entry), show_path(back_real), show_path(dot_git))
        )
    common_text = _read_pointer(os.path.join(entry, "commondir"), workspace, "commondir file")
    if os.path.realpath(os.path.join(entry, common_text)) != common:
        raise _refuse(
            workspace, "%s/commondir does not name %s" % (show_path(entry), show_path(common))
        )
    if lstat_or_none(os.path.join(common, "commondir")) is not None:
        raise _refuse(workspace, "%s/commondir exists, which redirects git" % show_path(common))
    writable = [workspace, entry]
    for needed in ("objects", "refs", "logs"):
        path = os.path.join(common, needed)
        st = lstat_or_none(path)
        if st is None:
            if needed == "logs":
                continue
            raise _refuse(workspace, "%s is missing" % show_path(path))
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise _refuse(workspace, "%s is not a directory" % show_path(path))
        writable.append(path)
    protected = [dot_git, os.path.join(common, "hooks"), os.path.join(common, "config")]
    protected += [os.path.join(entry, leaf) for leaf in ("commondir", "gitdir", "config.worktree")]
    _check_entry_kinds(workspace, protected)
    return GitLayout("linked", writable, protected, [entry, common])
