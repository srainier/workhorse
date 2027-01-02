"""Import one normalized, exclusive usage snapshot per native launch."""
import re
from decimal import Decimal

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
                and locations.SLUG.fullmatch(cost["basis"])
                and re.fullmatch("[A-Z]{3}", cost["currency"])
                and re.fullmatch(r"(0|[1-9]\d{0,16})(\.\d{1,12})?", cost["amount"]), "invalid cost")


def combine(old, new):
    if not old or not new:
        return old or new
    require(old["currency"] == new["currency"], "contradictory currency")
    if old["kind"] != new["kind"]:
        return old if old["kind"] == "reported" else new
    require(Decimal(old["amount"]) == Decimal(new["amount"]), "contradictory cost")
    return old


def dispatches(fd, key):
    from . import fsafe
    raw, error = fsafe.read_at(fd, timing.FILE, timing.LIMIT)
    require(error in (None, "missing"), "unreadable dispatch receipts")
    events = load(raw) if raw is not None else []
    timing.replay(events, key)
    return {e["run"]: e for e in events if e["event"] == "launch"
            and e["source"] == "native" and "identity" in e}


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
    receipts = None
    for index, row in list(ledger.items()) + [(None, r) for r in incoming]:
        require(isinstance(row, dict), "invalid usage row")
        row = dict(row)
        sources = row.pop("sources", []) if index is not None else []
        require(isinstance(sources, list) and all(isinstance(v, str)
                and locations.SLUG.fullmatch(v) for v in sources), "invalid sources")
        if index is None and "run" in row:
            require("identity" not in row, "use run or identity")
            run = row.pop("run")
            require(isinstance(run, str) and timing.TOKEN.fullmatch(run), "invalid dispatch token")
            if receipts is None:
                receipts = dispatches(fd, key)
            receipt = receipts.get(run)
            require(not receipt or receipt["brief"] == row.get("brief"), "wrong dispatch path")
            row["identity"] = receipt["identity"] if receipt else None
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
        require(all(prior["tokens"].get(k, n) == n for k, n in row["tokens"].items()),
                "contradictory usage")
        provenance = sorted(set(sources + prior.get("sources", []) +
                                [prior["source"], row["source"]]))
        ledger[token] = dict(row, source=provenance[0], tokens={**prior["tokens"], **row["tokens"]},
                             cost=combine(prior["cost"], row["cost"]))
        if len(provenance) > 1:
            ledger[token]["sources"] = provenance
    require(not audit.errors, ", ".join(audit.errors))
    if source:
        put(fd, "usage.json", encode(ledger).encode(), old)
    coverage = {}
    for path, brief, _ in inventories:
        if brief.get("launch") == "native":
            token = brief.get("identity")
            measured = ledger.get(token, {})
            status = "measured" if measured.get("tokens") or measured.get("cost") else "unknown"
            coverage[path] = dict(identity=token, status=status)
    missing = sum(item["status"] == "unknown" for item in coverage.values())
    return dict(paths=paths, unknown=missing + unknown, unmatched=unknown,
                coverage=coverage, observations=len(ledger))
