"""Mechanical part of §14. The orchestrator supplies classified review facts."""
from .errors import HarnessError


def action(args):
    if args.round < 1 or args.max_rounds < 1:
        raise HarnessError("round and max-rounds must be positive")
    if args.rejection:
        return "reject"
    limit = args.round >= args.max_rounds
    findings = args.critical or args.high
    if not args.ambiguous:
        if not findings:
            return "proceed"
        if not limit and args.round == 1 and not args.flagged:
            return "revise"
    if not args.decision:
        return "decide"
    if args.decision == "revise" and limit:
        return "supersede"
    if args.decision == "proceed" and findings and (args.plan or (args.critical and not limit)):
        return "supersede"
    return args.decision


def run(args, out):
    print(action(args), file=out)
    return 0
