"""One-time setup for native Claude projects sharing a Git workspace."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import frontmatter, initroot, locations
from .errors import HarnessError

OUTPUTS = ("workhorse", "harness", "HARNESS.md")


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args])


def project_text(name, repo):
    return f"""---
name: "{name}"
description: Work on {name} in this repository.
workspaces:
  - name: "{name}"
    path: {json.dumps(str(repo), ensure_ascii=False)}
    kind: git
    notes: >-
      Work from the repository root. Keep changes within the task's scope.
      Never stage or change harness/ or workhorse/ as workspace content.
      Stage only your own paths. Commit only those paths on the current branch.
      Never push, switch or create branches, or rewrite history.
defaults: {{}}
---

# {name}

Describe the project's scope, build and test commands here.
Keep lasting knowledge in `context/`. Use `ws:{name}/` for paths from the repository root.
"""


def populate(stage, repo, names, revision):
    vendor = stage / "workhorse"
    data = stage / "harness"
    initroot.init_data_root(str(data), str(vendor))
    # init writes absolute paths. Record the final location, never the staging path.
    config = data / "config.md"
    text = config.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^harness_path:.*$", lambda _: "harness_path: " +
                  json.dumps(str(repo / "workhorse"), ensure_ascii=False), text)
    text = text.replace("\ndefaults:\n", "\ndefaults:\n  provider: claude\n"
                        "  review_provider: same\n  launch: native\n", 1)
    config.write_text(text, encoding="utf-8")
    fields = frontmatter.parse_document(config.read_bytes())
    if (fields["harness_path"] != str(repo / "workhorse")
            or fields["defaults"].get("launch") != "native"):
        raise HarnessError("unexpected config template")
    projects = data / "projects"
    agents = projects / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8").replace(str(vendor), str(repo / "workhorse")),
                      encoding="utf-8")
    (data / ".gitignore").write_text("/runtime/\n")
    for name in names:
        project = projects / name
        project.mkdir()
        path = project / "project.md"
        path.write_text(project_text(name, repo), encoding="utf-8")
        frontmatter.parse_document(path.read_bytes())
    for parent in [data, projects / "_default", *(projects / n for n in names)]:
        for child in ("context", "types"):
            (parent / child).mkdir(exist_ok=True)
            (parent / child / ".gitkeep").touch()
        if parent != data:
            (parent / "jobs").mkdir()
            (parent / "jobs" / ".gitkeep").touch()
    template = (vendor / "templates/vendor.md").read_text(encoding="utf-8")
    (stage / "HARNESS.md").write_text(template.replace("<revision>", revision)
        .replace("<short>", revision[:7]).replace("<project>", names[0]), encoding="utf-8")


def install(source, repo, names):
    repo = repo.resolve()
    for name in names:
        if len(name) > 100 or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
            raise HarnessError("invalid project slug: %r" % name)
    if len(set(names)) != len(names):
        raise HarnessError("duplicate project slug")
    for root in (source, repo):
        if Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel")[:-1])).resolve() != root:
            raise HarnessError("expected a Git checkout root: %s" % root)
    if source == repo or source in repo.parents or repo in source.parents:
        raise HarnessError("use separate Workhorse and target checkouts")
    for name in OUTPUTS:
        if os.path.lexists(repo / name) or git(repo, "ls-files", "--", name):
            raise HarnessError("refusing to overwrite %s" % (repo / name))
    revision = git(source, "rev-parse", "HEAD").decode().strip()
    with tempfile.TemporaryDirectory(dir=repo, prefix=".vendor-") as tmp:
        stage = Path(tmp)
        archive = git(source, "archive", "--prefix=workhorse/", revision, "--", ".",
                      ":(exclude)AGENTS.md", ":(exclude)CLAUDE.md")
        subprocess.run(["tar", "-xf", "-", "-C", stage], input=archive, check=True)
        populate(stage, repo, names, revision)
        for name in OUTPUTS:
            if os.path.lexists(repo / name):
                raise HarnessError("destination appeared during setup: %s" % name)
            (stage / name).rename(repo / name)
    return revision


def main(repo, names):
    try:
        revision = install(Path(locations.HARNESS_REPO), repo, names)
    except (HarnessError, OSError, subprocess.CalledProcessError) as error:
        print("vendor-workhorse:", error, file=sys.stderr)
        return 1
    print("Installed Workhorse %s. Review HARNESS.md and each project.md before committing." % revision)
    return 0
