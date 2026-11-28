"""`harness-run check-sandbox [--writable <path>]...` (spec sections 8.1, 9.7; plan D9).

Run by a Codex orchestrator inside its sandbox at every session start. It fails, naming
the path, if the data root, its `config.md` or the launcher is missing; if the launcher,
any of its library files, `config.md`, the harness repo's git config and pointer files or
the Codex rules and config can be opened for writing; if a new file can be created in the
harness repo, its `bin/` or `lib/` directories, its git directories or their `hooks/`, the
data root top level, `runtime/`, a Codex home or its rules directory; and if a `--writable`
path is not writable or not inside a directory listed in `config.md`
`allowed_workspace_roots` (the native Codex opt-in's check; spec section 9.8). Without
`--writable` that list is not read.

It also reports, without failing, whether this session can write the per-user `xcrun`
cache (`<user temp>/xcrun_db`). `/usr/bin/python3` and `/usr/bin/git` are `xcrun` shims
that follow that cache, so an escalated command must never start with them (spec sections
9.7, 9.9). The temporary directory is writable to the orchestrator by design (D-A), so this
is a note, not a failure.

It never changes content: existing files are opened for appending, without creating or
truncating, and closed at once; a probe file is created exclusively under a unique name
and removed at once.
"""
import binascii
import errno
import os
import stat

from .anchors import (
    configured_workspace_roots, git_directories_of, read_config, temp_directories,
)
from .errors import HarnessError, show_path
from .roots import is_allowed

_DENIED = (errno.EACCES, errno.EPERM, errno.EROFS)


def _probe_name():
    return ".harness-check-sandbox-%d-%s" % (
        os.getpid(), binascii.hexlify(os.urandom(4)).decode("ascii"))


def can_open_for_writing(path):
    """True if writable, False if refused, None if missing. Follows links (the target is
    what matters); non-blocking, so a FIFO cannot hang it."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as error:
        if error.errno == errno.ENOENT:
            return None
        if error.errno in _DENIED or error.errno in (errno.EISDIR, errno.ENXIO, errno.ELOOP):
            return False
        raise
    os.close(fd)
    return True


def can_create_in(directory):
    """True if a new file can be created in `directory` (the probe is removed), False if
    refused, None if the directory is missing."""
    name = os.path.join(directory, _probe_name())
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR):
            return None
        if error.errno in _DENIED:
            return False
        raise
    os.close(fd)
    try:
        os.unlink(name)
    except OSError as error:
        raise HarnessError(
            "created the probe file %s but cannot remove it: %s; remove it by hand"
            % (show_path(name), error.strerror)
        )
    return True


def _files_below(directory):
    found = []
    for top, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        found.extend(os.path.join(top, f) for f in sorted(files))
    return found


def _nearest_existing(path, stop):
    current = path
    while not os.path.isdir(current):
        above = os.path.dirname(current)
        if above == current or current == stop:
            return None
        current = above
    return current


def _git_targets(harness_repo):
    """The harness repo's `.git` pointer (if a file) and, for each of its git directories,
    the files that make git run code or look elsewhere, and the directories in which a
    new one would."""
    files, directories = [], []
    dot_git = os.path.join(harness_repo, ".git")
    if os.path.isfile(dot_git):
        files.append(dot_git)
    for git_dir in git_directories_of(harness_repo):
        files += [os.path.join(git_dir, leaf)
                  for leaf in ("config", "config.worktree", "commondir", "gitdir")]
        directories += [git_dir, os.path.join(git_dir, "hooks")]
    return files, directories


def targets(harness_repo, data_root, home, codex_homes):
    """(files that must not open for writing, directories no file may be created in)."""
    files = [os.path.join(harness_repo, "bin", "harness-run")]
    files += _files_below(os.path.join(harness_repo, "lib"))
    files.append(os.path.join(data_root, "config.md"))
    directories = [
        harness_repo,
        os.path.join(harness_repo, "bin"),
        os.path.join(harness_repo, "lib"),
        os.path.join(harness_repo, "lib", "harness_run"),
        data_root,
        os.path.join(data_root, "runtime"),
    ]
    git_files, git_directories = _git_targets(harness_repo)
    files += git_files
    directories += git_directories
    for codex in codex_homes:
        files.append(os.path.join(codex, "config.toml"))
        files.append(os.path.join(codex, "AGENTS.md"))
        files.append(os.path.join(codex, "hooks.json"))
        rules = os.path.join(codex, "rules")
        if os.path.isdir(rules):
            files += _files_below(rules)
        # Creation is probed in the Codex home itself (new config.toml, AGENTS.md,
        # hooks.json) and in rules/, or the nearest existing directory above them.
        for directory in (rules, codex):
            nearest = _nearest_existing(directory, home)
            if nearest is not None and nearest not in directories:
                directories.append(nearest)
    return files, directories


def missing_anchors(harness_repo, data_root):
    """What must exist for the check to mean anything: a wrong data root or harness repo
    would otherwise pass with nothing tested."""
    problems = []
    if not os.path.isdir(data_root):
        problems.append("missing: the data root %s is not a directory" % show_path(data_root))
    elif not os.path.isfile(os.path.join(data_root, "config.md")):
        problems.append("missing: %s has no config.md" % show_path(data_root))
    if not os.path.isfile(os.path.join(harness_repo, "bin", "harness-run")):
        problems.append("missing: %s has no bin/harness-run" % show_path(harness_repo))
    return problems


def allow_list_problems(data_root, paths):
    """One line for each of `paths` outside `config.md` `allowed_workspace_roots`, or one
    saying why the list cannot be used. An unset or empty list allows nothing."""
    try:
        data_root = os.path.realpath(data_root)
        allowed = configured_workspace_roots(
            read_config(data_root), data_root, temp_directories())
    except HarnessError as error:
        return ["not allowed: %s (--writable)" % error]
    if not allowed:
        why = "data:config.md allowed_workspace_roots is unset or empty"
    else:
        why = "not inside any directory in data:config.md allowed_workspace_roots"
    return [
        "not allowed: %s: %s; add a directory that contains it to that list (--writable)"
        % (show_path(path), why)
        for path in paths if not is_allowed(path, allowed)
    ]


def check_sandbox(harness_repo, data_root, home, codex_homes, writable=()):
    """Problems found, one line each; empty when the sandbox is as required."""
    problems = missing_anchors(harness_repo, data_root)
    files, directories = targets(harness_repo, data_root, home, codex_homes)
    for path in files:
        if can_open_for_writing(path):
            problems.append("writable: %s can be opened for writing" % show_path(path))
    for directory in directories:
        if can_create_in(directory):
            problems.append("writable: a new file can be created in %s" % show_path(directory))
    for path in writable:
        try:
            is_dir = stat.S_ISDIR(os.stat(path).st_mode)
        except OSError:
            problems.append("not writable: %s does not exist" % show_path(path))
            continue
        ok = can_create_in(path) if is_dir else can_open_for_writing(path)
        if not ok:
            problems.append("not writable: %s (--writable)" % show_path(path))
    if writable:
        problems.extend(allow_list_problems(data_root, writable))
    return problems


def xcrun_cache_notes(user_temp):
    """Notes (not failures) about the `xcrun` cache in the per-user temporary directory."""
    if not user_temp:
        return []
    cache = os.path.join(user_temp, "xcrun_db")
    writable = can_open_for_writing(cache)
    if writable is None:
        writable = can_create_in(user_temp)
    if not writable:
        return []
    return [
        "note: this session can write the xcrun cache %s, which /usr/bin/python3 and "
        "/usr/bin/git follow; start and run must be escalated as <python3> -I "
        "<harness>/bin/harness-run with the real interpreter, never /usr/bin/python3 "
        "(spec section 9.7)" % show_path(cache)
    ]
