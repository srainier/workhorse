"""`harness-run check-sandbox [--writable <path>]...` (spec sections 8.1, 9.7; plan D9).

Run by a Codex orchestrator inside its sandbox at every session start. It fails, naming
the path, if the launcher, any of its library files, `config.md` or the Codex rules and
config can be opened for writing, or a new file can be created in the harness repo, its
`bin/` or `lib/` directories, the data root top level, `runtime/` or the Codex rules
directory; and if a `--writable` path is not writable.

It never changes content: existing files are opened for appending, without creating or
truncating, and closed at once; a probe file is created exclusively under a unique name
and removed at once.
"""
import binascii
import errno
import os
import stat

from .errors import HarnessError, show_path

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
    for codex in codex_homes:
        files.append(os.path.join(codex, "config.toml"))
        files.append(os.path.join(codex, "AGENTS.md"))
        rules = os.path.join(codex, "rules")
        if os.path.isdir(rules):
            files += _files_below(rules)
        nearest = _nearest_existing(rules, home)
        if nearest is not None and nearest not in directories:
            directories.append(nearest)
    return files, directories


def check_sandbox(harness_repo, data_root, home, codex_homes, writable=()):
    """Problems found, one line each; empty when the sandbox is as required."""
    problems = []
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
    return problems
