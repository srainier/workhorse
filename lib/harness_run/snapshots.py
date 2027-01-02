"""Inputs a reviewer approves, independent of launch preferences."""
import hashlib
import json
import os
import re
import stat

from . import frontmatter, fsafe
from .errors import HarnessError


def roster(roles):
    return [(role["name"], role["type"], role["focus"]) for role in roles]


def contract(raw):
    fields = frontmatter.parse_document(raw)
    for key in ("provider", "review_provider", "launch", "model", "effort",
                "claude", "codex", "max_rounds"):
        fields.pop(key, None)
    fields["reviewers"] = roster(fields.get("reviewers", []))
    body = re.split(rb"(?m)^---[ \t]*\r?$", raw, maxsplit=2)[2]
    body = re.sub(rb"(?ms)^## Answers[ \t]*\r?$.*?(?=^## |\Z)", b"", body, count=1).rstrip()
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode() + b"\0" + body).hexdigest()


def digest_tree(audit, base):
    digest = hashlib.sha256()
    try:
        fd = fsafe.open_beneath(audit.root, [*base.rstrip("/").split("/"), "output"])
    except FileNotFoundError:
        return None

    def visit(parent, depth):
        if depth > 64:
            raise HarnessError("output tree too deep")
        for name in sorted(os.listdir(parent)):
            st = os.stat(name, dir_fd=parent, follow_symlinks=False)
            digest.update(os.fsencode(name) + b"\0")
            if stat.S_ISDIR(st.st_mode):
                child = os.open(name, fsafe.DIR_FLAGS, dir_fd=parent)
                try:
                    digest.update(b"D")
                    visit(child, depth + 1)
                    digest.update(b"\0")
                finally:
                    os.close(child)
            elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                       dir_fd=parent), "rb") as stream:
                    if not os.path.samestat(st, os.fstat(stream.fileno())):
                        raise HarnessError("output changed during inspection")
                    content = hashlib.sha256()
                    for chunk in iter(lambda: stream.read(65536), b""):
                        content.update(chunk)
                    digest.update(b"F" + content.digest())
            else:
                raise HarnessError("linked or special output")
    try:
        visit(fd, 0)
        return digest.hexdigest()
    finally:
        os.close(fd)


def inputs(audit, base):
    return dict(contract_sha256=contract(audit.source(base + "task.md").read_bytes()),
                output_sha256=digest_tree(audit, base))
