"""Writing and reading through held directory descriptors (spec sections 3.2, 9.5, plan D6).

The launcher may run outside the orchestrator's sandbox, and the orchestrator can change
the job directory (and so a run's `<name>.cli/`) while it runs. So the launcher never
writes by path: it holds a descriptor of each directory it writes in, creates every file
with `O_CREAT | O_EXCL | O_NOFOLLOW` (an existing name, symlink or hard link included, is
an error, never written through) and installs finished files by `rename` or `link`
relative to those descriptors. A rename replaces a planted symlink or hard link as a
directory entry; it never writes into the file it pointed at.
"""
import binascii
import errno
import os
import stat

from .errors import HarnessError, show_path

# Fail closed on a platform that cannot do this relative to directory descriptors.
for _function in (os.open, os.mkdir, os.rename, os.link, os.unlink, os.stat):
    if _function not in os.supports_dir_fd:
        raise ImportError("harness_run.fsafe needs %s with dir_fd" % _function.__name__)
if os.link not in os.supports_follow_symlinks:
    raise ImportError("harness_run.fsafe needs os.link with follow_symlinks")

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY


class FileError(HarnessError):
    """A launcher write or read relative to a held descriptor failed."""


def open_beneath(root, parts):
    """A descriptor of the directory `root/parts...`, with no symlink below `root`."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            if part in ("", ".", "..") or "/" in part:
                raise FileError("bad path part %s" % show_path(part))
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def make_directory(dir_fd, name, mode=0o700):
    """Create `name` fresh (an existing entry raises FileExistsError) and return a
    descriptor of the directory just made, opened without following links."""
    os.mkdir(name, mode, dir_fd=dir_fd)
    return os.open(name, DIR_FLAGS, dir_fd=dir_fd)


def create(dir_fd, name, mode=0o600, append=False, readable=False):
    """A new file `name` in the held directory; never an existing entry."""
    flags = _CREATE | (os.O_APPEND if append else 0)
    if readable:
        flags = (flags & ~os.O_WRONLY) | os.O_RDWR
    return os.open(name, flags, mode, dir_fd=dir_fd)


def write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def write_new(dir_fd, name, data, mode=0o600, temporary=False):
    """Create `name` with `data`; fails if anything is there."""
    fd = create(dir_fd, name, mode)
    try:
        write_all(fd, data)
        os.fsync(fd)
    except BaseException:
        if temporary:
            _unlink_quietly(dir_fd, name)
        raise
    finally:
        os.close(fd)


def _temporary_name(name):
    return ".%s.tmp-%s" % (name, binascii.hexlify(os.urandom(6)).decode("ascii"))


def write_temporary(dir_fd, name, data, mode=0o600):
    """Write `data` to a fresh, randomly named file next to `name`; returns its name."""
    for _ in range(8):
        temp = _temporary_name(name)
        try:
            write_new(dir_fd, temp, data, mode, temporary=True)
            return temp
        except FileExistsError:
            continue
    raise FileError("cannot create a temporary file for %s" % show_path(name))


def replace_atomically(dir_fd, name, data, mode=0o600):
    """Write `name` atomically: a fresh temporary file, then a rename over `name` within
    the held directory. Whatever was at `name` (a planted symlink or hard link included)
    is replaced as an entry, never written through."""
    temp = write_temporary(dir_fd, name, data, mode)
    try:
        os.rename(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        _unlink_quietly(dir_fd, temp)
        raise


def install_new(src_fd, src, dst_fd, dst):
    """Give the finished file `src` the name `dst`, which must not exist (link, which fails
    on any existing entry, then unlink the old name). Raises FileExistsError."""
    os.link(src, dst, src_dir_fd=src_fd, dst_dir_fd=dst_fd, follow_symlinks=False)
    _unlink_quietly(src_fd, src)


def write_exclusive(dir_fd, name, data, mode=0o644):
    """Create `name` atomically with `data`: it appears complete or not at all, and only
    if nothing is at `name`. Raises FileExistsError."""
    temp = write_temporary(dir_fd, name, data, mode)
    try:
        install_new(dir_fd, temp, dir_fd, name)
    except BaseException:
        _unlink_quietly(dir_fd, temp)
        raise


def rename_aside(dir_fd, name, new_name):
    """Rename the entry `name` (whatever it is: file, symlink, directory) to `new_name`
    in the same held directory, without replacing anything at `new_name`. Tries
    `new_name`, then `new_name` with `-2`, `-3`, ... before its extension. Returns the
    name used, or None if `name` does not exist."""
    stem, dot, extension = new_name.rpartition(".")
    for attempt in range(1, 100):
        target = new_name if attempt == 1 else "%s-%d%s%s" % (stem, attempt, dot, extension)
        try:
            os.stat(target, dir_fd=dir_fd, follow_symlinks=False)
            continue  # taken
        except FileNotFoundError:
            pass
        try:
            os.rename(name, target, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            return target
        except FileNotFoundError:
            return None
    raise FileError("no free name to rename %s aside" % show_path(name))


def lstat_at(dir_fd, name):
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def read_at(dir_fd, name, limit):
    """The bytes of the regular file `name` in the held directory, opened without
    following links and without blocking. Returns (data, None) or (None, reason)."""
    try:
        fd = os.open(name, _READ, dir_fd=dir_fd)
    except FileNotFoundError:
        return None, "missing"
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None, "a symlink"
        return None, "cannot be opened (%s)" % (error.strerror or "error")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file"
        chunks, total = [], 0
        while total <= limit:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > limit:
            return None, "larger than %d bytes" % limit
        return b"".join(chunks), None
    except OSError as error:
        return None, "cannot be read (%s)" % (error.strerror or "error")
    finally:
        os.close(fd)


def _unlink_quietly(dir_fd, name):
    try:
        os.unlink(name, dir_fd=dir_fd)
    except OSError:
        pass
