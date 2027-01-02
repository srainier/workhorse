"""Parser for the YAML subset that harness frontmatter uses.

Supported: block maps and block lists (nested, including "- key: value" items), single-line
flow lists and maps, comments, single- and double-quoted strings, null, true/false, decimal
integers, plain strings, and literal (|) and folded (>) block strings with - or + chomping.

Everything else is a FrontmatterError. The rule is that a document this parser accepts means
the same as it would to a YAML parser; where YAML parsers disagree or would produce a type
the harness has no use for (floats, hex, yes/no, ...), the document is rejected. Two
documented differences: dates and times stay strings; and an unquoted value inside [ ] or
{ } with a ":" or "?" after its first character (such as ws:api) is the string, as in
YAML 1.2, although some older parsers refuse it. Text is read as ending in a line break.

The input may be hostile (a sandboxed orchestrator writes these files), so size and nesting
are bounded and parsing is linear in the input for the bounded depth.
"""
import re

from .errors import HarnessError, show

MAX_FRONTMATTER_BYTES = 256 * 1024
MAX_DEPTH = 32
MAX_INT_DIGITS = 18


class FrontmatterError(HarnessError):
    def __init__(self, message, line=None):
        self.reason = message
        self.line = line
        super().__init__(message if line is None else "line %d: %s" % (line, message))


# Characters that are control characters, or that some YAML versions treat as line breaks.
_FORBIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f  \ud800-\udfff﻿￾￿]")
_NULLS = frozenset(["null", "Null", "NULL", "~"])
_BOOLS = {
    "true": True, "True": True, "TRUE": True,
    "false": False, "False": False, "FALSE": False,
}
_AMBIGUOUS_WORDS = frozenset(
    "yes Yes YES no No NO on On ON off Off OFF y Y n N = <<".split()
)
_INT = re.compile(r"[-+]?(?:0|[1-9][0-9]*)")
# Things some YAML version reads as a number although they are not plain decimal integers.
_OTHER_NUMBERS = [
    re.compile(p)
    for p in (
        r"[-+]?[0-9][0-9_]*",                                       # leading zero, underscores
        r"[-+]?0[xXoObB][0-9a-fA-F_]+",                             # hex, octal, binary
        r"[-+]?(?:\.[0-9_]+|[0-9][0-9_]*(?:\.[0-9_]*)?)(?:[eE][-+]?[0-9]+)?",  # floats
        r"[-+]?\.(?:inf|Inf|INF)",
        r"\.(?:nan|NaN|NAN)",
        r"[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+(?:\.[0-9_]*)?",        # base 60 (YAML 1.1)
    )
]
_BLOCK_HEADER = re.compile(r"([|>])([-+]?)(?: +#.*| *)")
_DOUBLE_ESCAPES = {
    "b": "\b", "f": "\f",
    "\\": "\\", '"': '"', "/": "/", "n": "\n", "t": "\t", "r": "\r", "0": "\0",
}
_HEX_ESCAPES = {"x": 2, "u": 4, "U": 8}
_HEXDIGITS = frozenset("0123456789abcdefABCDEF")


def split_document(data):
    """Split a file's bytes into (frontmatter text, number of its first line).

    The file must start with a line "---" and contain a second such line.
    """
    if not (data.startswith(b"---")):
        raise FrontmatterError('no frontmatter: the file does not start with "---"')
    pos = 0
    count = 0
    lines = []
    size = 0
    while pos <= len(data):
        end = data.find(b"\n", pos)
        if end < 0:
            end = len(data)
        line = data[pos:end]
        if line.endswith(b"\r"):
            line = line[:-1]
        pos = end + 1
        count += 1
        if count == 1:
            if line.rstrip(b" \t") != b"---":
                raise FrontmatterError('no frontmatter: the first line is not "---"')
            continue
        if line.rstrip(b" \t") == b"---":
            try:
                return b"".join(part + b"\n" for part in lines).decode("utf-8"), 2
            except UnicodeDecodeError:
                raise FrontmatterError("the frontmatter is not valid UTF-8")
        size += len(line) + 1
        if size > MAX_FRONTMATTER_BYTES:
            raise FrontmatterError(
                "the frontmatter is larger than %d bytes" % MAX_FRONTMATTER_BYTES
            )
        lines.append(line)
    raise FrontmatterError('the frontmatter is not closed by a second "---" line')


def parse_document(data):
    """Parse the frontmatter of a file given as bytes. Returns a dict."""
    text, first_line = split_document(data)
    return parse(text, first_line)


def parse(text, first_line=1):
    """Parse frontmatter text (without the "---" lines). Returns a dict."""
    if len(text) > MAX_FRONTMATTER_BYTES:
        raise FrontmatterError("the frontmatter is larger than %d bytes" % MAX_FRONTMATTER_BYTES)
    return _Parser(text, first_line).document()


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def _is_dash(content):
    return content == "-" or content.startswith("- ") or content.startswith("-\t")


def _after_value(text, line):
    """Only blanks or a comment (separated by a blank) may follow a quoted or flow value."""
    rest = text.lstrip(" ")
    if not rest:
        return
    if rest.startswith("#") and len(rest) < len(text):
        return
    raise FrontmatterError("unexpected text after a value", line)


class _Parser:
    def __init__(self, text, first_line):
        text = text.replace("\r\n", "\n")
        self.lines = text.split("\n")
        if text.endswith("\n"):
            self.lines.pop()  # the end of the last line, not one more line
        self.first_line = first_line
        bad = _FORBIDDEN.search(text)
        if bad:
            raise FrontmatterError(
                "forbidden character U+%04X" % ord(bad.group()),
                first_line + text.count("\n", 0, bad.start()),
            )
        self.i = 0

    # -- lines -------------------------------------------------------------------------

    def _number(self, index=None):
        return self.first_line + (self.i if index is None else index)

    def _fail(self, message, index=None):
        raise FrontmatterError(message, self._number(index))

    def _peek(self):
        """Skip blank and comment lines. Return (indent, content) or None at the end."""
        while self.i < len(self.lines):
            line = self.lines[self.i]
            stripped = line.lstrip(" ")
            if stripped.startswith("\t"):
                self._fail("a tab is used for indentation or on a blank line")
            if not stripped or stripped.startswith("#"):
                self.i += 1
                continue
            indent = _indent_of(line)
            content = line[indent:]
            if "\t" in content:
                self._fail("tab characters are not supported here")
            if indent == 0 and (content[:3] in ("---", "...")) and content[3:4] in ("", " "):
                self._fail("document markers (a second YAML document) are not supported")
            return indent, content.rstrip(" ")
        return None

    # -- block structure ---------------------------------------------------------------

    def document(self):
        head = self._peek()
        if head is None:
            return {}
        if head[0] != 0:
            self._fail("the first key must not be indented")
        if _is_dash(head[1]) or head[1][0] in "[{":
            self._fail("the frontmatter must be a block map of keys")
        result = self._mapping(0, 1)
        if self._peek() is not None:
            self._fail("unexpected indentation or content")
        return result

    def _check_depth(self, depth):
        if depth > MAX_DEPTH:
            self._fail("nesting is deeper than %d levels" % MAX_DEPTH)

    def _node(self, indent, depth):
        if _is_dash(self._peek()[1]):
            return self._sequence(indent, depth)
        return self._mapping(indent, depth)

    def _mapping(self, indent, depth):
        self._check_depth(depth)
        result = {}
        while True:
            head = self._peek()
            if head is None or head[0] < indent:
                return result
            if head[0] > indent:
                self._fail(
                    "unexpected indentation (multi-line plain and quoted strings are not "
                    "supported)"
                )
            if _is_dash(head[1]):
                return result  # the caller decides whether a dash is legal here
            split = self._split_key(head[1])
            if split is None:
                self._fail('expected "key: value"')
            key, rest = split
            if key in result:
                self._fail("duplicate key %s" % show(key))
            if not rest or rest.startswith("#"):
                self.i += 1
                child = self._peek()
                if child is not None and child[0] > indent:
                    result[key] = self._node(child[0], depth + 1)
                elif child is not None and child[0] == indent and _is_dash(child[1]):
                    result[key] = self._sequence(indent, depth + 1)
                else:
                    result[key] = None
            elif rest[0] in "|>":
                result[key] = self._block_scalar(indent, rest)
            else:
                result[key] = self._inline(rest, depth + 1)
                self.i += 1

    def _sequence(self, indent, depth):
        self._check_depth(depth)
        result = []
        while True:
            head = self._peek()
            if head is None or head[0] < indent:
                return result
            if head[0] > indent:
                self._fail("unexpected indentation")
            content = head[1]
            if not _is_dash(content):
                return result
            rest = content[1:].lstrip(" ")
            column = indent + len(content) - len(rest)
            if not rest or rest.startswith("#"):
                self.i += 1
                child = self._peek()
                if child is not None and child[0] > indent:
                    result.append(self._node(child[0], depth + 1))
                else:
                    result.append(None)
            elif rest[0] in "|>":
                result.append(self._block_scalar(indent, rest))
            elif _is_dash(rest):
                self._check_depth(depth + 1)
                self.lines[self.i] = " " * column + rest
                result.append(self._sequence(column, depth + 1))
            elif self._split_key(rest) is not None:
                self.lines[self.i] = " " * column + rest
                result.append(self._mapping(column, depth + 1))
            else:
                result.append(self._inline(rest, depth + 1))
                self.i += 1

    def _split_key(self, content):
        """Split "key: rest". Return None if the line is not a map entry."""
        first = content[0]
        if first in "\"'":
            key, end = self._quoted(content, 0)
            after = content[end:].lstrip(" ")
            if after == ":" or after.startswith(": "):
                return key, after[1:].strip(" ")
            return None
        if first in "[{":
            return None
        pos = content.find(":")
        while pos >= 0 and pos + 1 < len(content) and content[pos + 1] != " ":
            pos = content.find(":", pos + 1)
        if pos < 0:
            return None
        key = content[:pos].rstrip(" ")
        if " #" in key or first == "#":
            return None
        if first == "?" and (len(content) == 1 or content[1] == " "):
            self._fail('complex keys ("? ") are not supported')
        if key == "<<":
            self._fail('merge keys ("<<") are not supported')
        value = self._plain(key)
        if not isinstance(value, str):
            self._fail("a key must be a string, not %s (quote it)" % show(value))
        return value, content[pos + 1:].strip(" ")

    # -- scalars -----------------------------------------------------------------------

    def _plain(self, text):
        """Check and type an unquoted scalar that has no comment and no outer blanks."""
        if not text:
            self._fail("empty key or value")
        first = text[0]
        if first == "&" or first == "*":
            self._fail("anchors and aliases are not supported")
        if first == "!":
            self._fail("tags are not supported")
        if first in "|>%@`,]}[{#\"'":
            self._fail("a plain value may not start with %s (quote it)" % show(first))
        if first in "-?:" and (len(text) == 1 or text[1] == " "):
            self._fail("a plain value may not start with %s (quote it)" % show(text[:2]))
        if ": " in text or text.endswith(":"):
            self._fail('a plain value may not contain ": " or end with ":" (quote it)')
        if text in _NULLS:
            return None
        if text in _BOOLS:
            return _BOOLS[text]
        if text in _AMBIGUOUS_WORDS:
            self._fail("%s is ambiguous in YAML (quote it)" % show(text))
        if first in "-+.0123456789":
            if _INT.fullmatch(text):
                if len(text.lstrip("-+")) > MAX_INT_DIGITS:
                    self._fail("integer is too long (quote it)")
                return int(text)
            for pattern in _OTHER_NUMBERS:
                if pattern.fullmatch(text):
                    self._fail("only plain decimal integers are supported: quote %s" % show(text))
        return text

    def _inline(self, text, depth):
        """A value that starts and ends on the current line."""
        first = text[0]
        if first in "\"'":
            value, end = self._quoted(text, 0)
            _after_value(text[end:], self._number())
            return value
        if first in "[{":
            value, end = self._flow(text, 0, depth)
            _after_value(text[end:], self._number())
            return value
        comment = text.find(" #")
        if comment >= 0:
            text = text[:comment]
        return self._plain(text.rstrip(" "))

    def _quoted(self, text, start):
        """Parse a quoted string at text[start]. Return (value, index after it)."""
        quote = text[start]
        out = []
        i = start + 1
        length = len(text)
        while i < length:
            c = text[i]
            if c == quote:
                if quote == "'" and i + 1 < length and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), i + 1
            if c == "\\" and quote == '"':
                if i + 1 >= length:
                    break
                code = text[i + 1]
                if code in _DOUBLE_ESCAPES:
                    out.append(_DOUBLE_ESCAPES[code])
                    i += 2
                    continue
                if code in _HEX_ESCAPES:
                    width = _HEX_ESCAPES[code]
                    digits = text[i + 2:i + 2 + width]
                    if len(digits) != width or not _HEXDIGITS.issuperset(digits):
                        self._fail("bad escape in a quoted string")
                    point = int(digits, 16)
                    if point > 0x10FFFF or 0xD800 <= point <= 0xDFFF:
                        self._fail("bad escape in a quoted string")
                    out.append(chr(point))
                    i += 2 + width
                    continue
                self._fail("unsupported escape in a quoted string")
            out.append(c)
            i += 1
        self._fail("a quoted string is not closed on its line")

    # -- flow collections --------------------------------------------------------------

    def _flow(self, text, start, depth):
        self._check_depth(depth)
        opener = text[start]
        closer = "]" if opener == "[" else "}"
        result = [] if opener == "[" else {}
        i = self._skip_spaces(text, start + 1)
        while True:
            if i >= len(text) or text[i] == "#" and text[i - 1] == " ":
                self._fail("a [ ] or { } collection is not closed on its line")
            if text[i] == closer:
                return result, i + 1
            if opener == "[":
                value, i = self._flow_value(text, i, depth)
                result.append(value)
            else:
                key, i, quoted = self._flow_key(text, i)
                if key in result:
                    self._fail("duplicate key %s" % show(key))
                i = self._skip_spaces(text, i)
                follows = text[i + 1:i + 2]
                if text[i:i + 1] != ":" or not (quoted or follows == " "):
                    self._fail('expected ": " after a key in { }')
                i = self._skip_spaces(text, i + 1)
                if i >= len(text) or text[i] in ",}":
                    self._fail("a key in { } has no value")
                result[key], i = self._flow_value(text, i, depth)
            i = self._skip_spaces(text, i)
            if text[i:i + 1] == ",":
                i = self._skip_spaces(text, i + 1)
            elif text[i:i + 1] != closer:
                self._fail('expected "," or "%s"' % closer)

    @staticmethod
    def _skip_spaces(text, i):
        while i < len(text) and text[i] == " ":
            i += 1
        return i

    def _check_flow_start(self, c):
        # Inside [ ] and { }, YAML parsers disagree about these ("?a" can be a map key).
        if c in "?:":
            self._fail('a value in [ ] or { } may not start with "%s" (quote it)' % c)

    def _flow_value(self, text, i, depth):
        c = text[i]
        self._check_flow_start(c)
        if c in "\"'":
            return self._quoted(text, i)
        if c in "[{":
            return self._flow(text, i, depth + 1)
        end = i
        while end < len(text) and text[end] not in ",[]{}":
            if text[end] == "#" and text[end - 1] == " ":
                break
            end += 1
        if end < len(text) and text[end] in "[{":
            # Brackets inside an unquoted value in a flow collection are not YAML.
            self._fail('quote a value that contains "[" or "{"')
        return self._plain(text[i:end].rstrip(" ")), end

    def _flow_key(self, text, i):
        self._check_flow_start(text[i])
        if text[i] in "\"'":
            key, end = self._quoted(text, i)
            return key, end, True
        end = i
        while end < len(text) and text[end] not in ",[]{}":
            if text[end] == ":" and text[end + 1:end + 2] in ("", " ", ",", "}"):
                break
            end += 1
        raw = text[i:end].rstrip(" ")
        if " #" in raw:
            self._fail("a [ ] or { } collection is not closed on its line")
        key = self._plain(raw)
        if not isinstance(key, str):
            self._fail("a key must be a string, not %s (quote it)" % show(key))
        return key, end, False

    # -- block scalars -----------------------------------------------------------------

    def _block_scalar(self, parent_indent, header):
        match = _BLOCK_HEADER.fullmatch(header)
        if not match:
            self._fail(
                "unsupported block string header %s (use | or >, optionally with - or +)"
                % show(header)
            )
        style, chomp = match.group(1), match.group(2)
        self.i += 1
        indent = None
        longest_leading_blank = 0
        body = []
        while self.i < len(self.lines):
            line = self.lines[self.i]
            spaces = _indent_of(line)
            if spaces == len(line):  # empty, or spaces only
                if indent is None:
                    longest_leading_blank = max(longest_leading_blank, spaces)
                    body.append("")
                else:
                    body.append(line[indent:])
                self.i += 1
                continue
            if indent is None:
                if line[spaces] == "\t":
                    self._fail("a tab is used for indentation")
                if spaces <= parent_indent:
                    break
                indent = spaces
                if longest_leading_blank > indent:
                    self._fail("a leading blank line of a block string is indented too far")
            elif spaces < indent:
                if line[spaces] == "\t":
                    self._fail("a tab is used for indentation")
                if spaces > parent_indent and line[spaces] != "#":
                    self._fail("a block string line is indented less than its first line")
                break
            body.append(line[indent:])
            self.i += 1
        # A file's frontmatter always ends with a line break before the closing "---".
        trailing = 0
        while body and body[-1] == "":
            body.pop()
            trailing += 1
        if not body:
            return "\n" * trailing if chomp == "+" else ""
        value = "\n".join(body) if style == "|" else _fold(body)
        if chomp == "-":
            return value
        if chomp == "+":
            return value + "\n" * (trailing + 1)
        return value + "\n"


def _fold(lines):
    """Fold the lines of a ">" block string. The last line is not empty."""
    out = []
    empties = 0
    previous_indented = None  # None until the first non-empty line
    for line in lines:
        if line == "":
            empties += 1
            continue
        indented = line[0] in " \t"
        if previous_indented is None:
            out.append("\n" * empties)
        elif previous_indented or indented:
            out.append("\n" * (empties + 1))
        else:
            out.append("\n" * empties if empties else " ")
        out.append(line)
        previous_indented = indented
        empties = 0
    return "".join(out)
