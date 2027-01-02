"""Shared formats, bounded storage and qualified findings."""
import hashlib
import json
import os
import re
from contextlib import contextmanager

from . import files, frontmatter, fsafe, timing
from .errors import HarnessError


def require(ok, message):
    if not ok:
        raise HarnessError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def document(fields, body):
    text = "---\n" + "".join(k + ": " + encode(v) + "\n" for k, v in fields.items())
    data = (text + "---\n" + body).encode()
    require(frontmatter.parse_document(data) == fields, "unsafe document round trip")
    return data


def load(data):
    try:
        return json.loads(data.decode(), object_pairs_hook=timing.unique_fields)
    except (ValueError, RecursionError):
        raise HarnessError("invalid evidence JSON")


@contextmanager
def directory(fd, path):
    child = os.dup(fd)
    try:
        for part in path.split("/") if path else ():
            require(part not in ("", ".", "..", ".git"), "unsafe path")
            try:
                nxt = os.open(part, fsafe.DIR_FLAGS, dir_fd=child)
            except FileNotFoundError:
                nxt = fsafe.make_directory(child, part)
            os.close(child)
            child = nxt
        yield child
    finally:
        os.close(child)


def put(fd, path, data, previous=None):
    parent, _, name = path.rpartition("/")
    require(len(data) <= files.MAX_FILE_BYTES, "evidence too large")
    with directory(fd, parent) as target:
        old, error = fsafe.read_at(target, name, files.MAX_FILE_BYTES)
        require(error in (None, "missing") and (old is None or
                fsafe.lstat_at(target, name).st_nlink == 1), "unsafe destination " + path)
        if old == data:
            return
        require(old == previous, "conflict at " + path)
        if old is None:
            fsafe.write_exclusive(target, name, data, mode=0o600)
        else:
            fsafe.replace_atomically(target, name, data)
        os.fsync(target)


def optional(source):
    try:
        return source.read_bytes()
    except files.MissingFile:
        return None


def checks(fields):
    rows = fields.get("checks")
    require(isinstance(rows, list), "expected checks list")
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"command", "revision", "outcome", "evidence"}
                and all(isinstance(v, str) and v.strip() for v in row.values())
                and row["command"] not in seen
                and row["outcome"] in ("passed", "failed", "blocked", "unrun")
                and re.fullmatch(r"work\.md|output/[A-Za-z0-9_][\w.-]*", row["evidence"]),
                "invalid or duplicate check")
        seen.add(row["command"])
    return rows


def findings(audit, inventory):
    reports, edges, parents = {}, [], {}

    def root(ref):
        while ref in parents:
            ref = parents[ref]
        return ref

    def order(item):
        path, brief, _ = item
        return (path.split("/")[:6], brief["run"] == "decide", path)

    for path, brief, result in sorted(inventory, key=order):
        if result != "succeeded":
            continue
        output = path[:-9] + ".md"
        kind = brief["run"]
        fields = audit.output(output, kind, True)
        if not fields:
            continue
        step = output.split("/")[:6]
        reviewer = brief.get("reviewer")
        if kind != "review":
            require("continued" not in fields and "promoted" not in fields and "resolved" not in fields, "review authority required")
        if kind == "work":
            require("duplicate_links" not in fields, "worker cannot link findings")
            if brief.get("identity") or "checks" in fields:
                for row in checks(fields):
                    if row["evidence"] != "work.md":
                        base = "/".join(step[:2]) + "/"
                        artifact = row["evidence"]
                        if "rejected-output" in audit.names("/".join(step[:4])):
                            artifact = "attempts/" + step[3] + "/rejected-" + artifact
                        data = audit.source(base + artifact).read_bytes()
                        if row["revision"].startswith("sha256:") and not any(
                                p.split("/")[:6] > step for p, _, _ in inventory):
                            require(row["revision"] == "sha256:" + hashlib.sha256(data).hexdigest(),
                                    "stale work check evidence")
            continue
        if kind == "review":
            ids = fields["_ids"]
            promoted = fields.get("promoted", [])
            require(isinstance(promoted, list) and all(isinstance(i, str) and i in ids
                    and i[0] in "ML" for i in promoted) and len(set(promoted)) == len(promoted),
                    "invalid promotion")
            for ident, count in ids.items():
                require(count == 1, "ambiguous heading")
                if ident[0] in "CH" or ident in promoted:
                    reports[output + "#" + ident] = dict(reviewer=reviewer, severity=ident[0],
                                                          step=step, state="open")
            resolved = fields.get("resolved", [])
            require(isinstance(resolved, list), "invalid resolutions")
            for ref in resolved:
                require(ref in reports and reports[ref]["step"] < step and
                        reports[ref]["reviewer"] == reviewer and reports[ref]["state"] == "open",
                        "unauthorized resolution")
                reports[ref].update(state="verified", by=output)
            continued = fields.get("continued", [])
            require(isinstance(continued, list), "invalid continuations")
            for item in continued:
                ref, ident = item["prior"], item["current"]
                current = output + "#" + ident
                require(ref in reports and reports[ref]["step"] < step and
                        reports[ref]["reviewer"] == reviewer and reports[ref]["state"] == "open"
                        and current in reports and (reports[ref]["severity"] not in "CH"
                        or ident[0] in "CH"), "invalid continuation")
                reports[ref].update(state="continued", by=current)
        else:
            for ref in fields.get("dismissed_findings", []):
                if ref in reports and reports[ref]["step"] == step:
                    reports[ref].update(state="dismissed", by=output)
        links = fields.get("duplicate_links", [])
        require(isinstance(links, list), "invalid links")
        for edge in links:
            require(isinstance(edge, dict) and set(edge) == {"left", "right", "reason"}
                    and isinstance(edge["reason"], str) and len(edge["reason"].strip()) >= 3,
                    "invalid link")
            a, b = edge["left"], edge["right"]
            require(all(isinstance(r, str) and r in reports and
                        (kind == "decide" or reports[r]["step"] < step) for r in (a, b))
                    and root(a) != root(b), "premature, broken or cyclic link")
            parents[root(a)] = root(b)
            edges.append(dict(edge, by=output))
    require(not audit.errors, ", ".join(audit.errors))
    return dict(reports=reports, links=edges)


def inspect_task(audit, row, expected):
    """Recompute from original evidence, never start a check during audit."""
    from . import lifecycle, verification
    inventory = [(p, b, r) for p, (b, r) in expected.items()]
    if not any("identity" in b for _, b, _ in inventory):
        return
    tracked = findings(audit, inventory)
    if row["status"] == "done":
        for ref, report in tracked["reports"].items():
            step = report["step"]
            if int(step[3]) == row["attempt"] and int(step[5]) < row["round"]:
                require(report["state"] != "open", "missing disposition " + ref)
    contract = audit.source("tasks/" + row["id"] + "/task.md").read_frontmatter()
    for path, brief, result in inventory:
        if result == "succeeded" and brief.get("launch") == "cli":
            if row["status"] != "running" or (brief["attempt"], brief["round"]) != (
                    row["attempt"], row["round"]):
                require(lifecycle.report(os.path.join(audit.root, path)).state == "succeeded",
                        "missing successful CLI status " + path)
        if result != "succeeded" or brief["run"] != "work":
            continue
        folder = path[:-len("work.brief.md")]
        final = (brief["attempt"], brief["round"]) == (row["attempt"], row["round"])
        require(brief.get("roster") == contract.get("reviewers", []), "changed reviewer roster")
        if final and row["status"] == "running":
            continue
        work_hash = hashlib.sha256(audit.source(folder + "work.md").read_bytes()).hexdigest()
        for role in brief["roster"]:
            review = folder + "reviews/" + role["name"] + ".brief.md"
            require(review in expected and expected[review][0].get("focus") == role["focus"]
                    and expected[review][0].get("work_sha256") == work_hash,
                    "missing or changed scheduled review " + review)
        if final and row["status"] == "done":
            for phase in ("review", "finish"):
                verification.verify(audit, None, folder, brief, phase)
