"""Import one normalized, exclusive usage snapshot per native launch."""
import re

from . import files, locations, timing
from .evidence import encode, load, optional, put, require


def validate(row, job):
    require(isinstance(row, dict) and set(row) == {"job", "brief", "identity", "source",
            "provider", "tokens", "cost"} and row["job"] == job and
            row["provider"] in ("claude", "codex") and isinstance(row["brief"], str)
            and isinstance(row["source"], str) and locations.SLUG.fullmatch(row["source"])
            and (row["identity"] is None or isinstance(row["identity"], str)
                 and timing.TOKEN.fullmatch(row["identity"])), "invalid usage identity")
    tokens = row["tokens"]
    require(isinstance(tokens, dict) and set(tokens) <= {"input", "output", "cache_read",
            "cache_write"} and all(type(n) is int and 0 <= n < 10**18 for n in tokens.values()),
            "invalid exclusive tokens")
    cost = row["cost"]
    if cost is not None:
        require(isinstance(cost, dict) and set(cost) == {"kind", "amount", "currency", "basis"}
                and all(isinstance(v, str) and v.strip() for v in cost.values())
                and cost["kind"] in ("reported", "estimated")
                and re.fullmatch("[A-Z]{3}", cost["currency"])
                and re.fullmatch(r"(0|[1-9]\d{0,16})(\.\d{1,12})?", cost["amount"]), "invalid cost")


def reconcile(audit, inventories, job, fd=None, source=None, identities_only=False):
    launches = {}
    for path, brief, result in inventories:
        token = brief.get("identity")
        if not token:
            continue
        require(isinstance(token, str) and timing.TOKEN.fullmatch(token) and token not in launches,
                "invalid or duplicate brief identity")
        launches[token] = (path, brief)
    if identities_only:
        return
    old = optional(audit.source("usage.json"))
    ledger = load(old) if old is not None else {}
    require(isinstance(ledger, dict), "invalid usage ledger")
    incoming = []
    if source:
        require(locations.SLUG.fullmatch(source), "expected source basename")
        incoming = load(files.Source(source, job.data_root, [source]).read_bytes())
        require(isinstance(incoming, list), "expected usage array")
    key = job.project + "/" + job.job_id if source else job
    unknown = 0
    paths = {}
    for index, row in list(ledger.items()) + [(None, r) for r in incoming]:
        validate(row, key)
        token = row["identity"]
        require(index is None or index == token, "wrong ledger key")
        if token not in launches:
            require(index is None, "missing usage brief")
            unknown += 1
            continue
        path, brief = launches[token]
        original = re.sub(r"\.brief\.(?:superseded-\w+|incomplete)-[^/]+\.md$", ".brief.md", path)
        original = re.sub(r"/attempts.reset-\d{8}-\d{4,6}/", "/attempts/", original)
        require(brief.get("launch") == "native" and brief["provider"] == row["provider"]
                and row["brief"] in (original, path), "usage does not match native launch")
        row = dict(row, brief=original)
        paths[token] = path
        prior = ledger.get(token, row)
        require(prior["source"] == row["source"] and all(prior["tokens"].get(k, n) == n
                for k, n in row["tokens"].items()) and
                (not prior["cost"] or not row["cost"] or prior["cost"] == row["cost"]),
                "contradictory usage")
        ledger[token] = dict(row, tokens={**prior["tokens"], **row["tokens"]},
                             cost=prior["cost"] or row["cost"])
    require(not audit.errors, ", ".join(audit.errors))
    if source:
        put(fd, "usage.json", encode(ledger).encode(), old)
    return dict(paths=paths, unknown=unknown, observations=len(ledger))
