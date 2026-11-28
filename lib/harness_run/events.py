"""The CLIs' event streams: activity lines, the final result and failure categories
(spec sections 10.2, 11.1, 12.3; CLI probe findings sections 6 and 8).

Everything here reads untrusted text: the model controls most of what a CLI prints.
Activity is display text only and never affects success. Success and the category are
decided from the exit status and the CLI's own result events, never from activity.
"""
import json
import re
import time
import unicodedata

from .settings import CLAUDE, CODEX

MAX_EVENT_BYTES = 8 * 1024 * 1024   # above the largest valid output (1 MiB) plus JSON
MAX_SUMMARY = 200
MAX_MESSAGE = 300

# Categories (spec section 10.2).
MISSING_BINARY = "missing-binary"
NOT_LOGGED_IN = "not-logged-in"
USAGE_LIMIT = "usage-limit"
BAD_REQUEST = "bad-request"
REFUSED = "refused"
CRASH = "crash"
INVALID_OUTPUT = "invalid-output"
LAUNCH_ERROR = "launch-error"
CATEGORIES = (MISSING_BINARY, NOT_LOGGED_IN, USAGE_LIMIT, BAD_REQUEST, REFUSED, CRASH,
              INVALID_OUTPUT, LAUNCH_ERROR)

_CLAUDE_ERRORS = {
    "authentication_failed": NOT_LOGGED_IN,
    "rate_limit": USAGE_LIMIT,
    "model_not_found": BAD_REQUEST,
    "invalid_request": BAD_REQUEST,
}
_USAGE_TEXT = re.compile(
    r"you['’]ve hit your [^\n]{0,40}limit|usage ?limit|usagelimitexceeded|"
    r"ratelimitexceeded|rate limit reached", re.I)
_CODEX_BAD_REQUEST = re.compile(
    r"invalid_request_error|unsupported_value|model is not supported|"
    r"is not supported when using codex|unsupported value|invalid value", re.I)
_CODEX_AUTH = re.compile(r"\b401\b|unauthorized|not logged in|please log in|login required",
                         re.I)


def clean(text, limit=MAX_SUMMARY):
    """One line: control and format characters become spaces, runs of spaces shrink,
    and the text is truncated."""
    if not isinstance(text, str):
        text = str(text)
    out = []
    for char in text[: limit * 4]:
        if unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"):
            out.append(" ")
        else:
            out.append(char)
    line = re.sub(r"\s+", " ", "".join(out)).strip()
    if len(line) > limit:
        line = line[: limit - 3].rstrip() + "..."
    return line


def now_text(now=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now))


class Stream:
    """What the supervisor learns from one run's stdout, line by line."""

    def __init__(self, provider):
        self.provider = provider
        self.activity = None          # (time, summary)
        self.events = 0
        self.ignored = 0              # malformed, unknown-shaped or too large lines
        self.last_type = None         # type of the last well-formed event
        self.result = None            # Claude: the last `result` event
        self.result_after = 0         # events seen after that result
        self.terminal = None          # Codex: "completed" or "failed"
        self.terminal_after = 0
        self.failure_text = []        # Codex turn.failed / error messages (bounded)
        self.claude_errors = []       # Claude assistant `error` values
        self.auth_errors = 0
        self.last_message = None      # Codex: the last agent_message text
        self.oversized_result = False

    # -- input ----------------------------------------------------------------------------

    def oversized(self, head):
        """A line longer than MAX_EVENT_BYTES: logged, never parsed. If it looks like a
        final result, the run cannot succeed (its result was not read)."""
        self.ignored += 1
        if b'"type":"result"' in head or b'"type": "result"' in head or \
                b"turn.completed" in head:
            self.oversized_result = True

    def feed(self, line, now=None):
        """One line (bytes, without its newline). Never raises."""
        try:
            event = json.loads(line.decode("utf-8"))
        except Exception:  # not JSON, not UTF-8, or nested too deeply (RecursionError)
            self.ignored += 1
            return
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            self.ignored += 1
            return
        self.events += 1
        try:
            if self.provider == CLAUDE:
                summary = self._claude(event)
            else:
                summary = self._codex(event)
        except Exception:  # an unexpected shape: logged, ignored
            self.ignored += 1
            summary = None
        self.last_type = event["type"]
        if summary:
            self.activity = (now_text(now), clean(summary))

    def _claude(self, event):
        kind = event["type"]
        if self.result is not None:
            self.result_after += 1
        if kind == "result":
            self.result = event
            self.result_after = 0
            if event.get("is_error") is False:
                return "finished"
            return "finished with an error: %s" % _text(event.get("result"))
        if kind == "system" and event.get("subtype") == "init":
            return "started (model %s)" % _text(event.get("model"))
        if kind == "assistant":
            if isinstance(event.get("error"), str):
                self.claude_errors.append(event["error"])
            message = event.get("message") or {}
            summary = None
            for item in message.get("content") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "tool_use":
                    summary = "%s: %s" % (_text(item.get("name")), _tool_input(item.get("input")))
                elif item.get("type") == "text" and _text(item.get("text")):
                    summary = "says: %s" % _text(item.get("text"))
            return summary
        return None

    def _codex(self, event):
        kind = event["type"]
        if self.terminal is not None:
            self.terminal_after += 1
        if kind == "turn.completed":
            self.terminal, self.terminal_after = "completed", 0
            return "turn completed"
        if kind == "turn.failed":
            self.terminal, self.terminal_after = "failed", 0
            message = _text((event.get("error") or {}).get("message"))
            self._codex_failure(message)
            return "turn failed: %s" % message
        if kind == "error":
            message = _text(event.get("message"))
            self._codex_failure(message)
            return "error: %s" % message
        if kind == "thread.started":
            return "started"
        if kind in ("item.started", "item.completed", "item.updated"):
            item = event.get("item") or {}
            itype = item.get("type")
            if itype == "command_execution":
                return "runs: %s" % _text(item.get("command"))
            if itype == "agent_message":
                if kind == "item.completed":
                    self.last_message = item.get("text") if isinstance(item.get("text"), str) else None
                return "says: %s" % _text(item.get("text"))
            if itype == "file_change":
                paths = [_text(c.get("path")) for c in item.get("changes") or [] if isinstance(c, dict)]
                return "changes files: %s" % ", ".join(paths)
            if itype == "mcp_tool_call":
                return "tool %s.%s" % (_text(item.get("server")), _text(item.get("tool")))
            if itype == "error":
                return "note: %s" % _text(item.get("message"))  # a warning, not a failure
            if itype == "reasoning":
                return "thinking"
            if isinstance(itype, str):
                return itype
        return None

    def _codex_failure(self, message):
        if _CODEX_AUTH.search(message):
            self.auth_errors += 1
        if len(self.failure_text) < 50:
            self.failure_text.append(message)

    # -- the outcome ----------------------------------------------------------------------

    def succeeded(self):
        """Whether the stream ends in the CLI's success result with no error."""
        if self.oversized_result:
            return False
        if self.provider == CLAUDE:
            return (self.result is not None and self.result.get("is_error") is False
                    and self.result_after == 0)
        return self.terminal == "completed" and self.terminal_after == 0

    def response(self):
        """Claude's final response (`result.result`), or None."""
        if self.provider == CLAUDE and self.result is not None:
            text = self.result.get("result")
            return text if isinstance(text, str) else None
        if self.provider == CODEX:
            return self.last_message
        return None

    def classify(self, exit_code, signal_number, stderr_tail):
        """(category, message) for a run whose process or stream did not succeed."""
        tail = stderr_tail.decode("utf-8", "replace") if stderr_tail else ""
        if self.provider == CLAUDE:
            return self._classify_claude(exit_code, signal_number, tail)
        return self._classify_codex(exit_code, signal_number, tail)

    def _classify_claude(self, exit_code, signal_number, tail):
        result = self.result or {}
        text = _text(result.get("result"))
        for code in reversed(self.claude_errors):
            if code in _CLAUDE_ERRORS:
                return _CLAUDE_ERRORS[code], clean(text or code, MAX_MESSAGE)
        status = result.get("api_error_status")
        if status == 429 or _USAGE_TEXT.search(text):
            return USAGE_LIMIT, clean(text, MAX_MESSAGE)
        if status in (400, 404) and result.get("is_error") is True:
            return BAD_REQUEST, clean(text, MAX_MESSAGE)
        return CRASH, self._crash_message(exit_code, signal_number, text, tail)

    def _classify_codex(self, exit_code, signal_number, tail):
        texts = self.failure_text + [tail[-4000:]]
        joined = "\n".join(texts)
        last = self.failure_text[-1] if self.failure_text else ""
        if _USAGE_TEXT.search(joined):
            return USAGE_LIMIT, clean(_first_match(texts, _USAGE_TEXT) or last, MAX_MESSAGE)
        if self.auth_errors >= 2 and self.terminal != "completed":
            return NOT_LOGGED_IN, clean(last, MAX_MESSAGE)
        if self.terminal == "failed" and _CODEX_BAD_REQUEST.search(last):
            return BAD_REQUEST, clean(last, MAX_MESSAGE)
        return CRASH, self._crash_message(exit_code, signal_number, last, tail)

    def _crash_message(self, exit_code, signal_number, text, tail):
        if signal_number:
            how = "the CLI was killed by signal %d" % signal_number
        else:
            how = "the CLI exited %s" % exit_code
        if self.oversized_result:
            detail = "its final result event was too large to read"
        elif not self.succeeded() and exit_code == 0:
            detail = "the stream did not end in the CLI's success result"
        elif text:
            detail = text
        else:
            lines = [l for l in tail.splitlines() if l.strip()]
            detail = lines[-1] if lines else "no error message"
        return clean("%s: %s" % (how, detail), MAX_MESSAGE)


def _first_match(texts, pattern):
    for text in texts:
        match = pattern.search(text)
        if match:
            for line in text.splitlines():
                if pattern.search(line):
                    return line
    return None


def _text(value):
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return json.dumps(value)
    return ""


def _tool_input(value):
    if not isinstance(value, dict):
        return ""
    for key in ("description", "command", "file_path", "path", "pattern", "url", "prompt"):
        if isinstance(value.get(key), str) and value[key].strip():
            return value[key]
    return ""
