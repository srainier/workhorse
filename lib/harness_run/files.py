"""Reading harness files, some of which a sandboxed orchestrator can write.

Reads are bounded, never block on a FIFO or device, and, for files below the data root's
projects/ directory, never follow a symlink below that directory (spec section 9.5).
"""
import errno
import os
import stat

from . import frontmatter
from .errors import HarnessError

MAX_FILE_BYTES = 1024 * 1024


class MissingFile(HarnessError):
    """The file does not exist."""


def _open_error(error, label):
    if error.errno == errno.ENOENT:
        return MissingFile("%s: no such file" % label)
    if error.errno in (errno.ELOOP, errno.ENOTDIR):
        return HarnessError("%s: a part of the path is a symlink or not a directory" % label)
    return HarnessError("%s: cannot read: %s" % (label, error.strerror or "error"))


def _read_fd(fd, label):
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise HarnessError("%s: not a regular file" % label)
    chunks = []
    total = 0
    while total <= MAX_FILE_BYTES:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > MAX_FILE_BYTES:
        raise HarnessError("%s: file is larger than %d bytes" % (label, MAX_FILE_BYTES))
    return b"".join(chunks)


class Source:
    """A file to read: `path` under an optional no-follow `root`, shown as `label`.

    With `root` None, symlinks are followed (the user's own files and the harness repo).
    With a `root`, every component of `parts` below it must be a real directory or file.
    """

    def __init__(self, label, root=None, parts=(), path=None):
        self.label = label
        self.root = root
        self.parts = tuple(parts)
        self.path = path if root is None else os.path.join(root, *self.parts)

    def read_bytes(self):
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY
        try:
            if self.root is None:
                fd = os.open(self.path, flags)
            else:
                fd = _open_beneath(self.root, self.parts, flags)
        except OSError as error:
            raise _open_error(error, self.label)
        except ValueError:
            raise HarnessError("%s: invalid path" % self.label)
        try:
            return _read_fd(fd, self.label)
        except OSError as error:
            raise _open_error(error, self.label)
        finally:
            os.close(fd)

    def read_frontmatter(self):
        data = self.read_bytes()
        try:
            return frontmatter.parse_document(data)
        except frontmatter.FrontmatterError as error:
            raise HarnessError("%s: %s" % (self.label, error))


def _open_beneath(root, parts, flags):
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory
            )
            os.close(directory)
            directory = child
        return os.open(parts[-1], flags | os.O_NOFOLLOW, dir_fd=directory)
    finally:
        os.close(directory)
