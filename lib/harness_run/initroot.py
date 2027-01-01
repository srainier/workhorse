"""`harness-run init`: create a data root without ever overwriting a file (plan D9).

Meant to be run by the user outside any sandbox, possibly on an existing data root whose
projects/ directory a sandboxed orchestrator has written. So nothing at or below
projects/<anything> is reached through a symlink, and every file is created exclusively.
"""
import os
import re
import stat
import tempfile

from . import frontmatter, locations
from .errors import HarnessError, show_path
from .files import Source

_PLAIN_PATH = re.compile(r"/[A-Za-z0-9_./@+-]+(?: [A-Za-z0-9_./@+-]+)*")
_DARWIN_USER_TEMP_DIR = 65537  # confstr name, <unistd.h>

DEFAULT_PROJECT = """\
---
name: _default
description: Jobs with no natural project.
workspaces: []
defaults: {}
---

# _default

The "no project" project: no context and no workspaces.
"""


def temp_directories():
    """The temporary directories a data root must not be in (spec section 3)."""
    found = ["/tmp", "/var/tmp", "/var/folders", tempfile.gettempdir()]
    try:
        value = os.confstr(_DARWIN_USER_TEMP_DIR)
        if value:
            found.append(value)
    except (OSError, ValueError):
        pass
    return sorted({os.path.realpath(path) for path in found if os.path.isabs(path)})


def _within(path, parent):
    """Whether `path` is `parent` or inside it. Compares existing directories by identity,
    so the case-insensitive spellings of macOS paths count too."""
    current = path
    while True:
        if current == parent:
            return True
        try:
            if os.path.samefile(current, parent):
                return True
        except OSError:
            pass
        above = os.path.dirname(current)
        if above == current:
            return False
        current = above


def check_location(root, harness_repo, *, vendored=False):
    """Refuse a data root where the spec says it must not be (sections 3 and 9.7)."""
    real = os.path.realpath(root)
    shown = show_path(root)
    for temp in temp_directories():
        if _within(real, temp):
            raise HarnessError(
                "data root %s is inside the temporary directory %s; choose another place"
                % (shown, show_path(temp))
            )
    if not vendored and any(part.lower() == "projects" for part in real.split(os.sep)):
        raise HarnessError(
            'data root %s is inside a directory named "projects"; choose another place' % shown
        )
    repo = os.path.realpath(harness_repo)
    if _within(real, repo):
        raise HarnessError("data root %s is inside the harness repo" % shown)
    if _within(repo, os.path.join(real, "projects")):
        raise HarnessError(
            "the harness repo is inside %s/projects, which an orchestrator can write" % shown
        )


def _yaml_path(path):
    if _PLAIN_PATH.fullmatch(path):
        return path
    return '"%s"' % path.replace("\\", "\\\\").replace('"', '\\"')


def _template(harness_repo, name):
    label = "harness:templates/%s" % name
    data = Source(label, path=os.path.join(harness_repo, "templates", name)).read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise HarnessError("%s: not valid UTF-8" % label)


def config_text(harness_repo):
    """templates/config.md with harness_path set to this repo."""
    if not harness_repo.isprintable():
        raise HarnessError("the harness repo path has unprintable characters")
    line = "harness_path: " + _yaml_path(harness_repo)
    text, count = re.subn(
        r"(?m)^harness_path:.*$", lambda _: line, _template(harness_repo, "config.md"),
        count=1,
    )
    if count != 1:
        raise HarnessError("harness:templates/config.md: harness_path: missing")
    parsed = frontmatter.parse_document(text.encode("utf-8"))
    if parsed.get("harness_path") != harness_repo:
        raise HarnessError("cannot write the harness repo path into config.md")
    return text


def agents_text(harness_repo):
    text = _template(harness_repo, "projects-AGENTS.md")
    if "<harness path>" not in text:
        raise HarnessError("harness:templates/projects-AGENTS.md: <harness path>: missing")
    return text.replace("<harness path>", harness_repo)


class _Creator:
    def __init__(self):
        self.report = []  # (created: bool, path)

    def directory(self, path, parent_fd, name, follow):
        """Make directory `name` in `parent_fd` if missing, and return a descriptor of it."""
        created = True
        try:
            os.mkdir(name, 0o755, dir_fd=parent_fd)
        except FileExistsError:
            created = False
        flags = os.O_RDONLY | os.O_DIRECTORY | (0 if follow else os.O_NOFOLLOW)
        try:
            fd = os.open(name, flags, dir_fd=parent_fd)
        except OSError:
            raise HarnessError(
                "%s exists and is not a directory%s; move it aside and run init again"
                % (show_path(path), "" if follow else " (symlinks are not followed here)")
            )
        self.report.append((created, path + os.sep))
        return fd

    def file(self, path, parent_fd, name, text):
        """Create file `name` with `text`. An existing entry of any kind is left alone."""
        try:
            fd = os.open(
                name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644,
                dir_fd=parent_fd,
            )
        except FileExistsError:
            mode = os.stat(name, dir_fd=parent_fd, follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                raise HarnessError("%s is a directory, not a file" % show_path(path))
            self.report.append((False, path))
            return
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(text.encode("utf-8"))
        except OSError:
            # Our own half-written file; removing it lets the next init write it whole.
            os.unlink(name, dir_fd=parent_fd)
            raise
        self.report.append((True, path))


def init_data_root(root, harness_repo=locations.HARNESS_REPO, *, vendored=False):
    """Create what is missing of a data root. Returns [(created, path), ...]."""
    check_location(root, harness_repo, vendored=vendored)
    # Read everything first, so a broken harness repo leaves nothing half made.
    if vendored:
        config = _template(harness_repo, "vendor/config.md")
        agents = None
    else:
        config = config_text(harness_repo)
        agents = agents_text(harness_repo)
    creator = _Creator()
    opened = []

    def keep(fd):
        opened.append(fd)
        return fd

    def join(*parts):
        return os.path.join(root, *parts)

    try:
        try:
            existed = os.path.isdir(root)
            os.makedirs(root, 0o755, exist_ok=True)
            top = keep(os.open(root, os.O_RDONLY | os.O_DIRECTORY))
            creator.report.append((not existed, root + os.sep))
            creator.file(join("config.md"), top, "config.md", config)
            # The user's own directories may be links (e.g. into a dotfiles repo).
            for name in ("context", "types"):
                keep(creator.directory(join(name), top, name, follow=True))
            projects = keep(creator.directory(join("projects"), top, "projects", follow=True))
            if agents is not None:
                creator.file(join("projects", "AGENTS.md"), projects, "AGENTS.md", agents)
            default = keep(creator.directory(
                join("projects", "_default"), projects, "_default", follow=False))
            creator.file(
                join("projects", "_default", "project.md"), default, "project.md",
                DEFAULT_PROJECT,
            )
        except OSError as error:
            raise HarnessError(
                "cannot create the data root %s: %s"
                % (show_path(root), error.strerror or "error")
            )
    finally:
        for fd in opened:
            os.close(fd)
    return creator.report
