"""Read classified evidence from current files and apply the single §14 table."""
import re

from . import files, locations
from .audit import Audit
from .errors import HarnessError


def meaningful(text):
    return isinstance(text, str) and sum(c.isalnum() for c in text) >= 3


def dismissal_refs(fields, refs):
    """Shared by audit and routing. Substance remains the decider's responsibility."""
    dismissed = fields.get("dismissed_findings", [])
    rows = fields.get("rulings", [])
    if (not isinstance(dismissed, list) or not isinstance(rows, list)
            or any(not isinstance(ref, str) or ref not in refs for ref in dismissed)
            or len(set(dismissed)) != len(dismissed)):
        return None
    found = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        if row.get("action") == "dismiss":
            ref = row.get("finding")
            proof = row.get("counterevidence")
            if (ref not in dismissed or ref in found or not meaningful(row.get("reason"))
                    or not isinstance(proof, str) or not re.fullmatch(r"\S+:[1-9][0-9]*", proof)):
                return None
            found.add(ref)
    return found if found == set(dismissed) else None


def justified(fields, refs, plan):
    expected = fields["decision"]
    if expected == "proceed":
        expected = "carry"
    pending = set(refs)
    for row in fields.get("rulings", []):
        ref, action = row.get("finding"), row.get("action")
        if not isinstance(ref, str) or ref not in pending or not meaningful(row.get("reason")):
            return False
        pending.remove(ref)
        if action != "dismiss" and (action != expected or (plan and action == "carry")):
            return False
    return not pending


def current(audit, path, kind, task, attempt, number, reviewer=None):
    try:
        brief = audit.source(path[:-3] + ".brief.md").read_frontmatter()
    except files.MissingFile:
        if kind == "decide":
            try:
                audit.source(path).read_bytes()
            except files.MissingFile:
                return None
            raise HarnessError("decision without a current brief")
        return None
    try:
        audit.source(path).read_bytes()
    except files.MissingFile:
        if kind == "decide":
            raise HarnessError("recover unfinished decision before routing")
        return None
    if (brief.get("run"), brief.get("task"), brief.get("attempt"), brief.get("round"),
            brief.get("reviewer")) != (kind, task, attempt, number, reviewer):
        raise HarnessError("current brief disagrees with location")
    result = audit.output(path, kind, True)
    if not result or result.get("status") != "complete" or audit.errors:
        raise HarnessError("inconsistent review evidence; resolve before continuing")
    return result


def from_job(args):
    if not args.task or not locations.TASK_ID.fullmatch(args.task):
        raise HarnessError("review-route requires a valid --task")
    if any((args.decision, args.rejection, args.critical, args.high, args.plan, args.flagged)):
        raise HarnessError("job mode derives review facts from files")
    audit = Audit(args.job)
    rows = audit.source("job.md").read_frontmatter().get("tasks")
    if not isinstance(rows, list):
        raise HarnessError("missing job tasks")
    matches = [r for r in rows if isinstance(r, dict) and r.get("id") == args.task]
    if len(matches) != 1 or matches[0].get("round") != args.round:
        raise HarnessError("task or round differs from job.md")
    attempt = matches[0].get("attempt")
    if type(attempt) is not int or attempt < 1:
        raise HarnessError("invalid attempt")
    args.plan = args.task == "000-plan"
    base = "tasks/" + args.task
    task = audit.source(base + "/task.md").read_frontmatter()
    roster = task.get("reviewers", [])
    if task.get("id") != args.task or not isinstance(roster, list) or (args.plan and not roster):
        raise HarnessError("invalid review roster")
    folder = base + "/attempts/%02d/rounds/%02d/" % (attempt, args.round)
    refs = set()
    names = set()
    for role in roster:
        name = role.get("name") if isinstance(role, dict) else None
        if not isinstance(name, str) or not locations.SLUG.fullmatch(name) or name in names:
            raise HarnessError("invalid or duplicate reviewer")
        names.add(name)
        path = folder + "reviews/" + name + ".md"
        review = current(audit, path, "review", args.task, attempt, args.round, name)
        if review is None:
            return "review"
        if review.get("reviewer", name) != name:
            raise HarnessError("reviewer mismatch")
        ids = review["_ids"]
        if any(count != 1 for count in ids.values()):
            raise HarnessError("ambiguous finding headings")
        refs.update(path + "#" + ident for ident in ids if ident[0] in "CH")
        flags = review.get("non_repairable", [])
        if (not isinstance(flags, list) or any(not isinstance(f, str) or f not in ids
                or f[0] not in "CH" for f in flags) or len(set(flags)) != len(flags)):
            args.ambiguous = True
        elif flags:
            args.flagged = True
        if review.get("verdict") == "reject":
            rejection = review.get("rejection")
            if rejection not in ("blocked", "poor-attempt"):
                args.ambiguous = True
            elif args.rejection != "blocked":
                args.rejection = rejection
    for name in audit.names(folder + "reviews", optional=True):
        if name.endswith(".brief.md") and name[:-9] not in names:
            raise HarnessError("unassigned current reviewer")
    if audit.errors:
        raise HarnessError("unreadable reviews")
    decision = current(audit, folder + "decision.md", "decide", args.task, attempt, args.round)
    args.critical = any("#C" in ref for ref in refs)
    args.high = any("#H" in ref for ref in refs)
    if decision:
        if args.round >= 2 and not meaningful(decision.get("recurrence")):
            return "supersede"
        direct = action(args, verified=True)
        if direct in ("revise", "reject"):
            return direct
        args.decision = decision["decision"]
        if (args.round >= args.max_rounds and args.decision == "halt" and refs
                and not (args.plan or args.ambiguous)
                and decision.get("halt_reason") not in ("plan-flaw", "needs-human")):
            return "supersede"
        dismissed = dismissal_refs(decision, refs)
        if dismissed is None:
            return "supersede"
        if args.decision == "reject" and (decision.get("rejection") not in ("blocked", "poor-attempt")
                                          or args.rejection and args.rejection != decision["rejection"]):
            return "supersede"
        if args.round >= args.max_rounds:
            if not justified(decision, refs, args.plan):
                return "supersede"
        elif dismissed:
            args.ambiguous = True
            args.critical = any("#C" in ref for ref in refs - dismissed)
            args.high = any("#H" in ref for ref in refs - dismissed)
    return action(args, verified=True)


def action(args, verified=False):
    limit = args.round >= args.max_rounds
    findings = args.critical or args.high
    if limit and args.decision and not verified:
        return "supersede"
    if args.rejection:
        if limit and findings:
            if not args.decision:
                return "decide"
            if args.decision != "reject":
                return "supersede"
        return "reject"
    if not args.ambiguous:
        if not findings:
            return "proceed"
        if not limit and args.round == 1 and not args.flagged:
            return "revise"
    if not args.decision:
        return "decide"
    if args.decision == "revise" and limit:
        return "supersede"
    if limit and verified:
        return args.decision
    if args.decision == "proceed" and findings and (args.plan or args.critical):
        return "supersede"
    return args.decision


def check_copies(root):
    """A retry may reuse only identical destinations before plan publication."""
    audit = Audit(root)
    draft = "tasks/000-plan/output/"
    plan = audit.source(draft + "plan.md")
    tasks = audit.task_ids(plan.label, plan.read_frontmatter())
    disk = {name for name in audit.names("tasks") if locations.TASK_ID.fullmatch(name)}
    if audit.errors or "000-plan" in tasks or disk - set(tasks) - {"000-plan"}:
        raise HarnessError("invalid draft or extra task copies; reconcile before publication")
    paths = [(plan, "plan.md")]
    for task in tasks:
        source = audit.source(draft + "tasks/" + task + ".md")
        if source.read_frontmatter().get("id") != task:
            raise HarnessError("draft task ID mismatch")
        paths.append((source, "tasks/" + task + "/task.md"))
    for source, dest in paths:
        try:
            data = audit.source(dest).read_bytes()
        except files.MissingFile:
            continue
        if source.read_bytes() != data:
            raise HarnessError("stale publication copy; reconcile before publication")


def run(args, out):
    if args.round < 1 or args.max_rounds < 1:
        raise HarnessError("round and max-rounds must be positive")
    result = from_job(args) if args.job else action(args)
    if not args.job and result == "proceed" and (args.plan or args.round >= args.max_rounds):
        raise HarnessError("publication and limit approval require --job and --task")
    if args.recorded_plan:
        if not args.plan:
            raise HarnessError("--recorded-plan requires --plan")
        if result == "proceed":
            check_copies(args.job)
        else:
            result = "restore"
    print(result, file=out)
    return 0
