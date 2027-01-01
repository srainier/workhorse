"""Mechanical part of §14. The orchestrator supplies classified review facts."""
import json
import re

from .errors import HarnessError


def justified(args):
    """Check coverage mechanically. Truth and adequacy belong to the decider."""
    try:
        data = json.loads(args.evidence)
        ids = data["ids"]
        rows = data["rows"]
        if not isinstance(ids, list) or not isinstance(rows, list):
            return False
        pending = set(ids)
        dismissed = data["dismissed"]
        if not isinstance(dismissed, list) or len(set(dismissed)) != len(dismissed):
            return False
        remaining = set(dismissed)
        if len(pending) != len(ids) or not all(
                re.fullmatch(r"tasks/[^#]+/reviews/[^/#]+[.]md#[CH][0-9]+", ref)
                for ref in ids):
            return False
        for letter, flag in (("C", args.critical), ("H", args.high)):
            if any("#" + letter in ref for ref in ids) != flag:
                return False
        if args.round >= 2 and not (isinstance(data["recurrence"], str)
                                   and data["recurrence"].strip()):
            return False
        expected = "carry" if args.decision == "proceed" else args.decision
        for row in rows:
            ref, ruling, reason = row
            if not isinstance(row, list) or not isinstance(reason, str) or not reason.strip():
                return False
            pending.remove(ref)
            if ruling == "dismiss":
                remaining.remove(ref)
            if ruling != "dismiss" and (ruling != expected or
                                        (args.plan and ruling == "carry")):
                return False
        return not pending and not remaining
    except (TypeError, ValueError, KeyError, RecursionError):
        return False


def action(args):
    if args.round < 1 or args.max_rounds < 1:
        raise HarnessError("round and max-rounds must be positive")
    limit = args.round >= args.max_rounds
    findings = args.critical or args.high
    if limit and args.decision and args.evidence is not None and not justified(args):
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
    if limit and args.decision == "halt" and findings and not (args.plan or args.ambiguous):
        return "supersede"
    if args.decision == "revise" and limit:
        return "supersede"
    if limit and args.evidence is not None:
        return args.decision
    if args.decision == "proceed" and findings and (args.plan or (args.critical and not limit)):
        return "supersede"
    return args.decision


def run(args, out):
    result = action(args)
    if args.recorded_plan:
        if not args.plan:
            raise HarnessError("--recorded-plan requires --plan")
        if result != "proceed":
            result = "restore"
    print(result, file=out)
    return 0
