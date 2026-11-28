"""The exact CLI command for a CLI run (spec sections 3.1, 8.3, 8.4, 9.2-9.6).

`build_plan` turns a checked brief into a `RunPlan`: argv (a list, never a shell string),
working directory, the CLI's whole environment, the prompt for stdin, the run directories
to create and the writable roots. It reads files but changes nothing.
`create_run_directories` and `final_check` are for `start` and `run` (task 005).
"""
import binascii
import json
import os
import re
import shlex
import stat
import time
from collections import OrderedDict, namedtuple

from . import gitdirs, locations
from .briefs import OUTPUT_MODES
from .errors import AlreadyExists, HarnessError, LaunchRefusal, show_path
from .files import Source
from .paths import check_safe, lstat_or_none, no_symlink_below, overlaps
from .roots import (
    GIT, JOB, WORK_DIR, WORKSPACE, check_allowed, check_cli_outside, check_root,
)
from .settings import CLAUDE, CODEX, DEFAULT

FORBIDDEN = ("--dangerously", "danger-full-access")
RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
RESPONSE_FILE = "response.md"
CODEX_PROFILE = "harness"

CLAUDE_SANDBOX = OrderedDict([
    ("enabled", True),
    ("failIfUnavailable", True),
    ("autoAllowBashIfSandboxed", True),
    ("allowUnsandboxedCommands", False),
])
CLAUDE_READ_TOOLS = ("Read", "Grep", "Glob", "Bash")
CLAUDE_WORK_TOOLS = CLAUDE_READ_TOOLS + ("Edit", "Write")
CLAUDE_ISOLATION = ("--setting-sources", "", "--strict-mcp-config")
# Claude puts its temp directory, writable to its sandboxed shell, at <base>/claude-<uid>.
# <base> is /tmp unless CLAUDE_CODE_TMPDIR is set, which the CLI's environment never carries.
CLAUDE_TEMP_BASE = "/tmp"
# Denied to every Claude run's shell (spec section 9.2). Under home: what a later
# unsandboxed program reads or runs, beside ~/.claude, ~/.codex and ~/Library.
HOME_DENIED = (
    ".claude.json", ".zshenv", ".zprofile", ".zshrc", ".zlogin", ".zlogout", ".bash_profile",
    ".bash_login", ".bashrc", ".profile", ".gitconfig", ".config", ".ssh", ".local",
)
DATA_ROOT_DENIED = ("config.md", "context", "types", "projects", "claude-orchestrator.json")
# Denied in the data root's projects/, where a Codex orchestrator starts. A work run's
# denies leave projects/ itself out, so these are named too.
PROJECTS_DENIED = (".git", ".codex")
GLOB_CHARACTERS = "*?[]{}"
CODEX_ISOLATION = (
    "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
    "--json", "-c", "features.apps=false", "-c", "features.hooks=false",
    # Web search and image generation are the model service's tools: the shell sandbox's
    # network rules don't apply to them.
    "-c", 'web_search="disabled"', "-c", "features.image_generation=false",
    "-c", "features.plugins=false",
)

RunPlan = namedtuple(
    "RunPlan",
    "provider kind cli argv cwd env stdin run_id data_root run_dir work_dir private_dir "
    "response_file dirs_to_create job_dirs_to_create output_path output_mode grants "
    "protected effective_roots identities sandbox_args claude_temp uid",
)


def new_run_id(now=None):
    """`YYYYMMDD-HHMMSS-<8 hex digits>` (spec section 3.1)."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return "%s-%s" % (stamp, binascii.hexlify(os.urandom(4)).decode("ascii"))


# -- the prompt ---------------------------------------------------------------------------

_BLOCK = re.compile(r"^<!-- BEGIN (\w+) -->\n(.*?)\n<!-- END \1 -->$", re.S | re.M)


def prompt_text(template, mode, brief, harness, data_root, project_dir, job_dir):
    """templates/prompt.md: the common block, a blank line, the `write` or `return` block
    (spec section 8.4), with every placeholder replaced by a checked absolute path."""
    blocks = dict(_BLOCK.findall(template))
    if "common" not in blocks or mode not in blocks:
        raise HarnessError("harness:templates/prompt.md: missing the common or %s block" % mode)
    values = {
        "brief": brief, "harness": harness, "data_root": data_root,
        "project_dir": project_dir, "job_dir": job_dir,
    }
    text = blocks["common"] + "\n\n" + blocks[mode] + "\n"
    for name, value in values.items():
        check_safe(value, "prompt path %s" % name)
        text = text.replace("{{%s}}" % name, value)
    if "{{" in text:
        raise HarnessError("harness:templates/prompt.md: unknown placeholder")
    return text


def read_prompt_template(harness_repo=locations.HARNESS_REPO):
    path = os.path.join(harness_repo, "templates", "prompt.md")
    data = Source("harness:templates/prompt.md", path=path).read_bytes()
    return data.decode("utf-8")


# -- writable roots -----------------------------------------------------------------------

def _identity(path):
    st = lstat_or_none(path)
    return None if st is None else (st.st_dev, st.st_ino, stat.S_IFMT(st.st_mode))


def _workspace_root(workspace):
    """The directory granted for a workspace: its path, or a file's parent directory."""
    real = os.path.realpath(workspace.path)
    st = lstat_or_none(real)
    if st is None:
        raise LaunchRefusal(
            "workspace %s (%s): does not exist" % (workspace.name, show_path(workspace.path))
        )
    if workspace.kind == "sqlite" or (workspace.kind == "other" and stat.S_ISREG(st.st_mode)):
        if not stat.S_ISREG(st.st_mode):
            raise LaunchRefusal(
                "workspace %s (%s): kind %s needs a file"
                % (workspace.name, show_path(workspace.path), workspace.kind)
            )
        return os.path.dirname(real)
    if not stat.S_ISDIR(st.st_mode):
        raise LaunchRefusal(
            "workspace %s (%s): kind %s needs a directory"
            % (workspace.name, show_path(workspace.path), workspace.kind)
        )
    return real


def work_grants(brief, protected, work_dir):
    """The writable roots and protected paths of a work run (spec section 9.3), checked
    against every refusal and the allow-list of workspace roots (spec section 9.6).
    Returns (grants, protected_paths,
    job_dirs_to_create); each grant is (path, role)."""
    data_root = brief.job.data_root
    output_dir = os.path.join(brief.task_dir, "output")
    output_file = brief.output_path
    for path in (output_dir, output_file):
        if not no_symlink_below(data_root, path):
            raise LaunchRefusal("job path %s has a symlinked component" % show_path(path))
    job_dirs = []
    st = lstat_or_none(output_dir)
    if st is None:
        job_dirs.append(output_dir)
    elif not stat.S_ISDIR(st.st_mode):
        raise LaunchRefusal("%s is not a directory" % show_path(output_dir))
    if lstat_or_none(output_file) is not None:
        raise AlreadyExists("output %s already exists" % show_path(output_file))

    grants = [(output_dir, JOB), (output_file, JOB)]
    allowed = (output_dir, output_file, work_dir)
    protected_paths = []
    for workspace in brief.workspaces:
        root = _workspace_root(workspace)
        check_safe(root, "workspace %s" % workspace.name)
        # Refuse before reading anything inside it.
        check_root(root, WORKSPACE, protected, allowed)
        check_allowed(root, WORKSPACE, protected)
        grants.append((root, WORKSPACE))
        if workspace.kind == "git":
            layout = gitdirs.read_layout(root)
            grants.extend((path, GIT) for path in layout.writable if path != root)
            protected_paths.extend(layout.protected)
            for git_dir in layout.git_dirs:
                if not any(git_dir == g for g, _ in grants):
                    check_root(git_dir, GIT, protected)
        elif lstat_or_none(os.path.join(root, ".git")) is not None:
            if root != os.path.realpath(workspace.path):  # a file workspace: root is its parent
                raise LaunchRefusal(
                    "workspace %s: %s lies at the root of the repo %s, so its grant would be "
                    "the whole repo with its .git; move the file out of the repo's root, or "
                    "drop this entry if the repo is already a kind git workspace (the file "
                    "is then writable through it)"
                    % (workspace.name, show_path(workspace.path), show_path(root))
                )
            raise LaunchRefusal(
                "workspace %s: %s has a .git; set its kind to git so its hooks and config "
                "are protected" % (workspace.name, show_path(root))
            )
    # Two workspaces may share a grant (worktrees of one repo share <common>/objects; two
    # sqlite files share a directory): grant it once. A workspace's own role wins over git.
    unique = []
    for path, role in grants:
        check_safe(path, role)
        check_root(path, role, protected, allowed)
        same = [i for i, (p, _) in enumerate(unique) if os.path.normcase(p) == os.path.normcase(path)]
        if not same:
            unique.append((path, role))
        elif role == WORKSPACE:
            unique[same[0]] = (unique[same[0]][0], WORKSPACE)
    grants = unique
    # Git directories too: a linked worktree's lie in another directory than the workspace.
    for path, role in grants:
        if role in (WORKSPACE, GIT):
            check_allowed(path, role, protected)
    granted = set(path for path, _ in grants)
    for path in protected_paths:
        if path in granted:
            raise LaunchRefusal(
                "%s is granted to one workspace and protected for another; list the "
                "workspaces in separate tasks" % show_path(path)
            )
    for path in protected_paths:
        check_safe(path, "protected path")
    return grants, _unique(protected_paths), job_dirs


def _unique(paths):
    found = []
    for path in paths:
        if path not in found:
            found.append(path)
    return found


# -- the commands -------------------------------------------------------------------------

def claude_deny_writes(protected, data_root, private_dir, writable):
    """The paths denied to a Claude run's shell besides a work run's git protections (spec
    section 9.2). A deny beats every grant, including the one Claude adds for its temp
    directory should that be redirected, so these stay closed then. A path that is,
    contains or lies inside one of the run's own `writable` roots is left out: denying it
    would take away that grant. The paths of `_never_writable` are never left out: if one
    overlaps a writable root, the run is refused."""
    candidates = list(protected.launcher) + list(protected.config_paths)
    candidates += [protected.claude_dir, protected.codex_dir, protected.library]
    candidates += [os.path.join(protected.home, name) for name in HOME_DENIED]
    candidates += [os.path.join(data_root, name) for name in DATA_ROOT_DENIED]
    candidates.append(private_dir)
    candidates += list(protected.cli_paths) + list(protected.cli_trees)
    required = _never_writable(protected.home, data_root, os.path.dirname(private_dir))
    denied = []
    for candidate, must in [(c, False) for c in candidates] + [(c, True) for c in required]:
        for path in (candidate, os.path.realpath(candidate)):
            if path in denied:
                continue
            taken = [root for root in writable if overlaps(path, root)]
            if taken:
                if not must:
                    continue
                raise LaunchRefusal(
                    "%s must be closed to a Claude run but overlaps its writable root %s; "
                    "move the workspace or the data root"
                    % (show_path(path), show_path(taken[0]))
                )
            if any(char in path for char in GLOB_CHARACTERS):
                raise LaunchRefusal(
                    "%s has a character (one of %s) that Claude reads as a pattern, so it "
                    "cannot be protected; rename or move it"
                    % (show_path(path), GLOB_CHARACTERS)
                )
            denied.append(path)
    return denied


def _never_writable(home, data_root, run_dir):
    """What would make a later CLI run's directory, or the orchestrator's, part of a git
    work tree: `.git` in the run's directory and every directory above it (as written and
    `realpath`-ed) and in home. With it, `.git` and `.codex` in the data root's projects/.
    `work/`, the run's own writable directory, lies below all of these."""
    paths = []
    for current in (run_dir, os.path.realpath(run_dir)):
        while True:
            paths.append(os.path.join(current, ".git"))
            above = os.path.dirname(current)
            if above == current:
                break
            current = above
    paths.append(os.path.join(home, ".git"))
    paths += [os.path.join(data_root, "projects", name) for name in PROJECTS_DENIED]
    return paths


def claude_settings(grants, protected_paths, work, deny):
    sandbox = OrderedDict(CLAUDE_SANDBOX)
    filesystem = OrderedDict()
    if work:
        filesystem["allowWrite"] = [path for path, _ in grants]
    filesystem["denyWrite"] = _unique(list(protected_paths) + list(deny))
    sandbox["filesystem"] = filesystem
    return json.dumps({"sandbox": sandbox}, separators=(",", ":"))


def _edit_rule(path, directory):
    absolute = "/" + path  # Claude reads one leading "/" as relative to the settings file
    return "Edit(%s/**)" % absolute if directory else "Edit(%s)" % absolute


def claude_argv(cli, kind, model, effort, grants, protected_paths, output_file, deny):
    work = kind == "work"
    argv = [cli, "-p", "--output-format", "stream-json", "--verbose",
            "--no-session-persistence"] + list(CLAUDE_ISOLATION)
    if work:
        argv += ["--permission-mode", "acceptEdits", "--permission-prompts", "none",
                 "--tools", ",".join(CLAUDE_WORK_TOOLS)]
    else:
        argv += ["--permission-mode", "dontAsk", "--tools", ",".join(CLAUDE_READ_TOOLS)]
    argv += ["--allowedTools"] + list(CLAUDE_READ_TOOLS)
    if work:
        for path, role in grants:
            if role == GIT:
                continue  # Claude's file tools refuse .git paths anyway; Bash has the sandbox
            argv.append(_edit_rule(path, path != output_file))
    argv += ["--settings", claude_settings(grants, protected_paths, work, deny)]
    if model != DEFAULT:
        argv += ["--model", model]
    if effort != DEFAULT:
        argv += ["--effort", effort]
    return argv


def toml_string(value):
    """A TOML basic string. Paths were checked to be printable ASCII without quotes."""
    out = []
    for char in value:
        if char in '"\\':
            out.append("\\" + char)
        elif " " <= char <= "~":
            out.append(char)
        else:
            raise HarnessError("cannot put %r into a TOML string" % char)
    return '"%s"' % "".join(out)


def codex_permissions(work_dir, grants, protected_paths):
    """The `-c` arguments of the Codex work permission profile (spec section 9.3)."""
    entries = OrderedDict([(":minimal", "read"), ("/", "read"), (work_dir, "write")])
    for path, _ in grants:
        entries[path] = "write"
    for path in protected_paths:
        if path in entries:
            raise HarnessError("%s is both granted and protected" % show_path(path))
        entries[path] = "read"
    table = "{%s}" % ",".join(
        "%s=%s" % (toml_string(key), toml_string(value)) for key, value in entries.items()
    )
    return ["-c", 'default_permissions="%s"' % CODEX_PROFILE,
            "-c", "permissions.%s.filesystem=%s" % (CODEX_PROFILE, table)]


def codex_argv(cli, kind, model, effort, work_dir, response_file, sandbox_args):
    argv = [cli, "-a", "never", "exec"]
    if kind != "work":
        argv += ["-s", "read-only"]
    argv += list(CODEX_ISOLATION) + list(sandbox_args)
    argv += ["-C", work_dir, "-o", response_file]
    if model != DEFAULT:
        argv += ["-m", model]
    if effort != DEFAULT:
        argv += ["-c", 'model_reasoning_effort="%s"' % effort]
    argv.append("-")
    return argv


def forbidden_in(argv):
    """The argv elements that contain a forbidden flag or value."""
    return [a for a in argv if any(word in a for word in FORBIDDEN)]


def claude_temp_directory(uid=None, base=None):
    """<base>/claude-<uid> with only the base resolved: the last part must not be a link
    (`check_claude_temp`)."""
    uid = os.getuid() if uid is None else uid
    base = CLAUDE_TEMP_BASE if base is None else base
    return os.path.join(os.path.realpath(base), "claude-%d" % uid)


def check_claude_temp(path, uid, missing_ok=True):
    """Refuse a Claude temp directory that is not a real directory of this user with mode
    0700: a session that can write /tmp could put a link there to widen the run's grant.
    The check can be raced; `claude_deny_writes` is what still holds then."""
    st = lstat_or_none(path)
    if st is None:
        if missing_ok:
            return
        problem = "does not exist"
    elif stat.S_ISLNK(st.st_mode):
        problem = "is a symlink"
    elif not stat.S_ISDIR(st.st_mode):
        problem = "is not a directory"
    elif os.path.realpath(path) != path:
        problem = "resolves to another path"
    elif st.st_uid != uid:
        problem = "is owned by another user (uid %d)" % st.st_uid
    elif stat.S_IMODE(st.st_mode) != 0o700:
        problem = "has mode %04o, not 0700" % stat.S_IMODE(st.st_mode)
    else:
        return
    raise LaunchRefusal(
        "Claude's temporary directory %s %s; with no Claude session running, check what "
        "made it so, then remove it (Claude recreates it)" % (show_path(path), problem)
    )


# -- the plan -----------------------------------------------------------------------------

def build_plan(brief, cli, env, protected, harness_path, prompt_template, run_id=None,
               uid=None):
    """Everything needed to start one CLI run. `brief` comes from `briefs.load_brief`,
    `cli` from `anchors.find_cli`, `env` from `anchors.cli_environment`, `protected` from
    `roots.system_protected`. Raises LaunchRefusal, AlreadyExists or HarnessError."""
    if brief.provider != cli.provider:
        raise HarnessError("the CLI is for %s, the brief for %s" % (cli.provider, brief.provider))
    if brief.output_mode != OUTPUT_MODES[brief.kind]:
        raise HarnessError("output_mode does not match the run kind")
    data_root = brief.job.data_root
    run_id = new_run_id() if run_id is None else run_id
    if not RUN_ID.fullmatch(run_id):
        raise HarnessError("bad run id %s" % show_path(run_id))
    runtime = os.path.join(data_root, "runtime")
    run_dir = os.path.join(runtime, run_id)
    work_dir = os.path.join(run_dir, "work")
    private_dir = os.path.join(run_dir, "private")
    for path in (data_root, run_dir):
        check_safe(path, "path")
    if not no_symlink_below(data_root, run_dir):
        raise LaunchRefusal("%s has a symlinked component" % show_path(run_dir))
    if lstat_or_none(run_dir) is not None:
        raise HarnessError("run directory %s already exists" % show_path(run_dir))
    if brief.kind != "work" and lstat_or_none(brief.output_path) is not None:
        raise AlreadyExists("output %s already exists" % show_path(brief.output_path))

    grants, protected_paths, job_dirs = [], [], []
    if brief.kind == "work":
        grants, protected_paths, job_dirs = work_grants(brief, protected, work_dir)
    check_root(work_dir, WORK_DIR, protected, (work_dir,))

    effective = [path for path, _ in grants] + [work_dir]
    claude_temp = None
    uid = os.getuid() if uid is None else uid
    if brief.provider == CLAUDE:
        claude_temp = claude_temp_directory(uid)
        check_claude_temp(claude_temp, uid)
        effective.append(claude_temp)
    check_cli_outside((cli.given, cli.real), effective)
    for path in effective:
        if overlaps(path, private_dir):
            raise HarnessError("internal: %s overlaps private/" % show_path(path))

    response_file = None
    sandbox_args = []
    if brief.provider == CLAUDE:
        deny = claude_deny_writes(protected, data_root, private_dir,
                                  [path for path, _ in grants] + [work_dir])
        argv = claude_argv(cli.real, brief.kind, brief.model, brief.effort, grants,
                           protected_paths, brief.output_path, deny)
    else:
        response_file = os.path.join(private_dir, RESPONSE_FILE)
        if brief.kind == "work":
            sandbox_args = codex_permissions(work_dir, grants, protected_paths)
        argv = codex_argv(cli.real, brief.kind, brief.model, brief.effort, work_dir,
                          response_file, sandbox_args)
    bad = forbidden_in(argv)
    if bad:
        raise HarnessError("internal: forbidden argument %s" % show_path(bad[0]))

    stdin = prompt_text(
        prompt_template, brief.output_mode, brief.path, harness_path, data_root,
        brief.job.project_dir, brief.job.path,
    )
    watched = [path for path, _ in grants] + list(protected_paths)
    return RunPlan(
        provider=brief.provider, kind=brief.kind, cli=cli, argv=argv, cwd=work_dir,
        env=dict(env), stdin=stdin, run_id=run_id, data_root=data_root, run_dir=run_dir,
        work_dir=work_dir, private_dir=private_dir, response_file=response_file,
        dirs_to_create=[runtime, run_dir, work_dir, private_dir],
        job_dirs_to_create=job_dirs, output_path=brief.output_path,
        output_mode=brief.output_mode, grants=grants, protected=protected_paths,
        effective_roots=effective,
        identities=OrderedDict((path, _identity(path)) for path in watched),
        sandbox_args=sandbox_args, claude_temp=claude_temp, uid=uid,
    )


def format_command(plan):
    """command.txt: the exact argv (shell-quoted), working directory and environment."""
    lines = ["cwd: %s" % shlex.quote(plan.cwd)]
    lines += ["env: %s=%s" % (k, shlex.quote(v)) for k, v in sorted(plan.env.items())]
    lines.append("argv: %s" % " ".join(shlex.quote(a) for a in plan.argv))
    return "\n".join(lines) + "\n"


# -- for start and run --------------------------------------------------------------------

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_parts(base_fd, parts, create_last=False, mode=0o700):
    """Walk `parts` below `base_fd` without following links; optionally create the last."""
    fd = os.dup(base_fd)
    try:
        for index, part in enumerate(parts):
            if create_last and index == len(parts) - 1:
                try:
                    os.mkdir(part, mode, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _relative(base, path):
    if not path.startswith(base.rstrip("/") + "/"):
        raise HarnessError("%s is not below %s" % (show_path(path), show_path(base)))
    return path[len(base.rstrip("/")) + 1:].split("/")


def create_run_directories(plan):
    """Create `runtime/` (if missing), then `runtime/<run-id>/` with `work/` and
    `private/` fresh, and any missing job directory (the task's `output/`), through held
    directory descriptors without following links. A run directory that exists is an error.
    For a Claude run, also create its temp directory (mode 0700) if it is missing."""
    if plan.claude_temp is not None:
        try:
            os.mkdir(plan.claude_temp, 0o700)
        except FileExistsError:
            pass  # final_check says whether what is there may be used
        except OSError as error:
            raise HarnessError("cannot create Claude's temporary directory %s: %s"
                               % (show_path(plan.claude_temp), error.strerror or error))
    root_fd = os.open(plan.data_root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        runtime_fd = _open_parts(root_fd, ["runtime"], create_last=True)
        try:
            os.mkdir(plan.run_id, 0o700, dir_fd=runtime_fd)
            run_fd = os.open(plan.run_id, _DIR_FLAGS, dir_fd=runtime_fd)
            try:
                for name in ("work", "private"):
                    os.mkdir(name, 0o700, dir_fd=run_fd)
            finally:
                os.close(run_fd)
        finally:
            os.close(runtime_fd)
        for path in plan.job_dirs_to_create:
            os.close(_open_parts(root_fd, _relative(plan.data_root, path), True, 0o755))
    except OSError as error:
        raise HarnessError("cannot create the run directories: %s" % (error.strerror or error))
    finally:
        os.close(root_fd)


def final_check(plan):
    """Right before the CLI starts: nothing granted or protected was swapped since the
    plan was made, a Claude run's temp directory is still acceptable, and the output file
    is still absent. The CLIs refuse symlinked roots themselves (spec section 9.5); this
    catches swaps the launcher can see."""
    if plan.claude_temp is not None:
        check_claude_temp(plan.claude_temp, plan.uid, missing_ok=False)
    for path, identity in plan.identities.items():
        if identity is None:
            st = lstat_or_none(path)
            if st is not None and stat.S_ISLNK(st.st_mode):
                raise LaunchRefusal("%s is now a symlink" % show_path(path))
            continue
        if os.path.realpath(path) != path:
            raise LaunchRefusal("%s changed since it was checked (symlink)" % show_path(path))
        if _identity(path) != identity:
            raise LaunchRefusal("%s changed since it was checked" % show_path(path))
    if not no_symlink_below(plan.data_root, plan.output_path):
        raise LaunchRefusal("job path %s has a symlinked component" % show_path(plan.output_path))
    if lstat_or_none(plan.output_path) is not None:
        raise AlreadyExists("output %s already exists" % show_path(plan.output_path))
