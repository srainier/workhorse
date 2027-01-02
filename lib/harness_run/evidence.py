"""Shared formats, bounded storage and qualified findings."""
import hashlib
import json
import os
import re
from contextlib import contextmanager

from . import files, frontmatter, fsafe, locations, snapshots
from .errors import HarnessError


def require(ok, message):
    if not ok:
        raise HarnessError(message)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def document(fields, body):
    text = "---\n" + "".join(k + ": " + encode(v) + "\n" for k, v in fields.items())
    # Escape characters rejected in raw YAML without turning non-BMP
    # characters into surrogate pairs that the subset parser rejects.
    text = frontmatter._FORBIDDEN.sub(lambda m: "\\u%04x" % ord(m[0]), text)
    data = (text + "---\n" + body).encode()
    require(frontmatter.parse_document(data) == fields, "unsafe document round trip")
    return data


def load(data):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "duplicate evidence key")
        return dict(pairs)
    try:
        return json.loads(data.decode(), object_pairs_hook=unique)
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
        if old is not None and old in (data, previous):
            st = fsafe.lstat_at(target, name)
            if st.st_nlink == 2:
                for sibling in os.listdir(target):
                    if (re.fullmatch(r"\." + re.escape(name) + r"\.tmp-[a-f0-9]{12}", sibling)
                            and os.path.samestat(st, fsafe.lstat_at(target, sibling))):
                        os.unlink(sibling, dir_fd=target)
                        os.fsync(target)
                        break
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
        require(isinstance(row, dict) and set(row) - {"workspace"} ==
                {"command", "revision", "outcome", "evidence"}
                and all(isinstance(v, str) and v.strip() for v in row.values())
                and ("workspace" not in row or locations.SLUG.fullmatch(row["workspace"]))
                and (row.get("workspace"), row["command"]) not in seen
                and row["outcome"] in ("passed", "failed", "blocked", "unrun")
                and re.fullmatch(r"work\.md|output/[A-Za-z0-9_][\w.-]*", row["evidence"]),
                "invalid or duplicate check")
        require(not frontmatter._FORBIDDEN.search(encode(row)), "forbidden character in check")
        document({"check": row}, "")
        seen.add((row.get("workspace"), row["command"]))
    return rows


class InvalidReport(HarnessError):
    def __init__(self, path, reason):
        self.path = path
        super().__init__(path + ": " + str(reason))


def findings(audit, inventory, archived=False):
    reports, edges, parents = {}, [], {}

    def root(ref):
        while ref in parents:
            ref = parents[ref]
        return ref

    def order(item):
        path, brief, _ = item
        return (path.split("/")[:6], brief["run"] == "decide", path)

    work, reviewed, pairs = {}, {}, set()
    latest = max((p.split("/")[:6] for p, _, _ in inventory), default=[])

    def process(path, brief):
        output = path[:-9] + ".md"
        kind = brief["run"]
        fields = audit.output(output, kind, True)
        if archived:
            # Citations inside an immutable reset generation retain their
            # original paths. The enclosing archive name disambiguates them.
            output = re.sub(r"/attempts.reset-\d{8}-\d{4,6}/", "/attempts/", output)
        require(not audit.errors, ", ".join(audit.errors))
        if not fields or fields["status"] != "complete":
            return
        step = output.split("/")[:6]
        reviewer = brief.get("reviewer")
        if kind != "review":
            require(not {"continued", "promoted", "resolved"}.intersection(fields),
                    "review authority required")
        if kind == "work":
            require("duplicate_links" not in fields, "worker cannot link findings")
            work[tuple(step)] = brief
            if brief.get("identity"):
                for row in checks(fields):
                    if not archived and step == latest and row["evidence"] != "work.md":
                        base = "/".join(step[:2]) + "/"
                        artifact = row["evidence"]
                        if "rejected-output" in audit.names("/".join(step[:4])):
                            artifact = "attempts/" + step[3] + "/rejected-" + artifact
                        data = audit.source(base + artifact).read_bytes()
                        if row["revision"].startswith("sha256:"):
                            require(row["revision"] == "sha256:" + hashlib.sha256(data).hexdigest(),
                                    "stale work check evidence")
            return
        if kind == "review":
            require(fields.get("reviewer", reviewer) == reviewer, "reviewer mismatch")
            reviewed.setdefault(tuple(step), set()).add(reviewer)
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
                if ref in reports and reports[ref]["state"] == "dismissed" and (
                        reports[ref]["reviewer"] == reviewer and reports[ref]["step"] < step):
                    continue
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
            from .routing import dismissal_refs
            if fields["decision"] == "halt":
                return
            origin = work.get(tuple(step))
            if not origin or "roster" not in origin:
                return
            require(reviewed.get(tuple(step), set()) == {r["name"] for r in origin["roster"]},
                    "decision before independent reviews")
            refs = {ref for ref, item in reports.items() if item["step"] == step
                    and item["severity"] in "CH"}
            dismissed = dismissal_refs(fields, refs)
            require(dismissed is not None, "invalid dismissal evidence")
            for ref in dismissed:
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
                    and a != b, "premature, broken or self link")
            pair = frozenset((a, b))
            if pair in pairs:
                continue
            require(root(a) != root(b), "cyclic link")
            pairs.add(pair)
            parents[root(a)] = root(b)
            edges.append(dict(edge, by=output))
    require(not audit.errors, ", ".join(audit.errors))
    for path, brief, result in sorted(inventory, key=order):
        if result == "succeeded":
            try:
                process(path, brief)
            except (HarnessError, TypeError, ValueError, KeyError, AttributeError) as error:
                raise InvalidReport(path, error)
    for item in reports.values():
        if item["state"] == "open" and item["step"][3] < latest[3]:
            item["state"] = "rejected-attempt"
    return dict(reports=reports, links=edges)


def inspect_task(audit, row, expected):
    """Recompute from original evidence, never start a check during audit."""
    from . import lifecycle, verification
    inventory = [(p, b, r) for p, (b, r) in expected.items()]
    if any("roster" in b or "work_sha256" in b for _, b, _ in inventory):
        require(all(b.get("identity") for _, b, _ in inventory), "missing Stage 2 identity")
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
        require(snapshots.roster(brief["roster"]) == snapshots.roster(contract.get("reviewers", [])),
                "changed reviewer roster")
        if final and row["status"] == "running":
            continue
        if folder in row.get("verification_revisions", []):
            require(not final and verification.failed_review(audit, folder, brief),
                    "unsupported skipped reviews")
            continue
        work_hash = hashlib.sha256(audit.source(folder + "work.md").read_bytes()).hexdigest()
        pins = (snapshots.inputs(audit, "tasks/" + row["id"] + "/")
                if final and brief.get("evidence_version") == 2 else {})
        for role in brief["roster"]:
            review = folder + "reviews/" + role["name"] + ".brief.md"
            require(review in expected and expected[review][0].get("focus") == role["focus"]
                    and expected[review][0].get("work_sha256") == work_hash
                    and all(expected[review][0].get(k) == v for k, v in pins.items()),
                    "missing or changed scheduled review " + review)
        if final and row["status"] == "done":
            for phase in ("review", "finish"):
                verification.verify(audit, None, folder, brief, phase)
