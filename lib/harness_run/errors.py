"""The launcher's error type and safe display of untrusted values in messages."""

_MAX_SHOWN = 80
_MAX_PATH_SHOWN = 400


class HarnessError(Exception):
    """Invalid input. The message is one line, fit to print as it is."""


class LaunchRefusal(HarnessError):
    """The launcher refuses to start a CLI run (spec sections 8.1, 9.6, 10.2).

    `category` is the failure category to record: `refused`, or `missing-binary` when the
    CLI is not configured, not found or not executable."""

    def __init__(self, message, category="refused"):
        super().__init__(message)
        self.category = category


class AlreadyExists(HarnessError):
    """The brief's output file or `<name>.cli/` already exists: `start` reports `exists`
    and writes nothing for that brief (spec section 8.1)."""


def _escape(text):
    return "".join(
        c if " " <= c <= "~" else c.encode("unicode_escape").decode("ascii") for c in text
    )


def show(value):
    """Quote an untrusted value for a message: one line, ASCII, truncated."""
    if isinstance(value, str):
        text = value if len(value) <= _MAX_SHOWN else value[:_MAX_SHOWN] + "..."
        return '"' + _escape(text) + '"'
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, dict):
        return "a map"
    if isinstance(value, list):
        return "a list"
    return "a value of an unexpected kind"


def show_path(path):
    """A path for a message: unquoted, but still one line and bounded."""
    text = str(path)
    if len(text) > _MAX_PATH_SHOWN:
        text = "..." + text[-_MAX_PATH_SHOWN:]
    return _escape(text)
