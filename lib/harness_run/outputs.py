"""Output validity (spec section 6.1, plan D8) and the captured response (section 8.3)."""
import re

from . import frontmatter
from .errors import show

MAX_OUTPUT_BYTES = 1024 * 1024
HALT_REASONS = ("plan-flaw", "blocked", "needs-human")
VERDICTS = ("approve", "changes", "reject")
DECISIONS = ("revise", "proceed", "reject", "halt")
_FENCE_OPEN = re.compile(r"(`{3,}|~{3,})[A-Za-z0-9_+.-]*[ \t]*")


def check_output(data, kind, identified=False):
    """(True, summary) if `data`, an output file's bytes, is a valid output of a `kind`
    run (work, review, decide); else (False, reason). Malformation beyond these fields
    (counts and so on) is not checked: it is the decider's case (spec section 14)."""
    if len(data) > MAX_OUTPUT_BYTES:
        return False, "larger than %d bytes" % MAX_OUTPUT_BYTES
    try:
        fields = frontmatter.parse_document(data)
    except frontmatter.FrontmatterError as error:
        return False, "frontmatter: %s" % error
    status = fields.get("status")
    if status not in ("complete", "halt"):
        return False, "status: %s is not complete or halt" % show(status)
    if status == "halt":
        reason = fields.get("halt_reason")
        if reason not in HALT_REASONS:
            return False, "status: halt needs halt_reason %s, not %s" % (
                " | ".join(HALT_REASONS), show(reason))
        return True, "status: halt (%s)" % reason
    if kind == "work" and identified:
        from .evidence import checks, HarnessError
        try:
            checks(fields)
        except HarnessError as error:
            return False, str(error)
    if kind == "review":
        verdict = fields.get("verdict")
        if verdict not in VERDICTS:
            return False, "verdict: %s is not one of %s" % (show(verdict), ", ".join(VERDICTS))
        return True, "status: complete, verdict: %s" % verdict
    if kind == "decide":
        decision = fields.get("decision")
        if decision not in DECISIONS:
            return False, "decision: %s is not one of %s" % (show(decision), ", ".join(DECISIONS))
        if decision == "halt":
            reason = fields.get("halt_reason")
            if reason not in HALT_REASONS:
                return False, "decision: halt needs halt_reason %s, not %s" % (
                    " | ".join(HALT_REASONS), show(reason))
            return True, "decision: halt (%s)" % reason
        return True, "status: complete, decision: %s" % decision
    return True, "status: complete"


def captured_text(response):
    """The output file's content from a run's final response (`return` mode): blank lines
    around it and one enclosing code fence are removed; nothing else is changed. Any other
    text before the frontmatter is left in place, so the result is then invalid."""
    lines = response.replace("\r\n", "\n").split("\n")
    lines = _trim_blank(lines)
    if len(lines) >= 2:
        opening = _FENCE_OPEN.fullmatch(lines[0])
        if opening:
            fence = opening.group(1)
            closing = lines[-1].rstrip(" \t")
            if closing and closing[0] == fence[0] and set(closing) == {fence[0]} and \
                    len(closing) >= len(fence):
                lines = _trim_blank(lines[1:-1])
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def _trim_blank(lines):
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]
