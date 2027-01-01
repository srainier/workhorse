import glob
import os
import time
import unittest

import support

from harness_run import frontmatter
from harness_run.files import MAX_FILE_BYTES, Source
from harness_run.frontmatter import FrontmatterError, parse, parse_document

NO_FRONTMATTER = {"prompt.md", "projects-AGENTS.md", "vendor.md"}


def read(*parts):
    with open(os.path.join(support.REPO, *parts), "rb") as handle:
        return handle.read()


class SubsetTest(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(parse(text), expected)

    def test_scalars(self):
        self.check(
            "a: text with spaces\nb: 12\nc: -3\nd: null\ne: ~\nf:\ng: true\nh: False\n"
            "i: 2026-11-25T14:35\nj: opus[1m]\nk: builtin:reviewer\nl: e2db53b\n"
            "m: <git commit of the repo>\nr: a#b\no: 0\np: 001-example\nq: 2026-11-25\n",
            {"a": "text with spaces", "b": 12, "c": -3, "d": None, "e": None, "f": None,
             "g": True, "h": False, "i": "2026-11-25T14:35", "j": "opus[1m]",
             "k": "builtin:reviewer", "l": "e2db53b", "m": "<git commit of the repo>",
             "r": "a#b", "o": 0, "p": "001-example", "q": "2026-11-25"},
        )

    def test_quoted(self):
        self.check(
            'a: "x: y, # z"\nb: \'it\'\'s # here\'\nc: "q\\"\\\\\\n\\t\\u00e9\\x41"\n'
            'd: ""\ne: "null"\nf: "1.5"  # comment\n"g h": 1\n',
            {"a": "x: y, # z", "b": "it's # here", "c": 'q"\\\n\t\u00e9A', "d": "",
             "e": "null", "f": "1.5", "g h": 1},
        )

    def test_comments(self):
        self.check(
            "# top\na: 1   # trailing\n  # indented comment\nb:   # before a block\n"
            "# at column 0\n    c: [x]  # flow\n      # deeper\n    d: 2\ne: x #y\n",
            {"a": 1, "b": {"c": ["x"], "d": 2}, "e": "x"},
        )

    def test_nested_maps_and_lists(self):
        text = (
            "tasks:\n"
            "  - id: 001-a\n"
            "    depends_on: []\n"
            "    reviewers:\n"
            "      - name: review\n"
            "        claude: {model: opus, effort: high}\n"
            "      - name: security\n"
            "    model: opus\n"
            "  - id: 002-b\n"
            "list:\n"
            "- a\n"
            "-\n"
            "  b: 1\n"
            "- - c\n"
            "  - d\n"
            "-\n"
            "after: 1\n"
        )
        self.check(text, {
            "tasks": [
                {"id": "001-a", "depends_on": [], "model": "opus", "reviewers": [
                    {"name": "review", "claude": {"model": "opus", "effort": "high"}},
                    {"name": "security"}]},
                {"id": "002-b"},
            ],
            "list": ["a", {"b": 1}, ["c", "d"], None],
            "after": 1,
        })

    def test_flow(self):
        self.check(
            'a: []\nb: {}\nc: [x, "y, z", 3, null, [d, {e: f}]]\nd: {k: v, "q":1, l: [],}\n'
            "e: [a, b,]\n",
            {"a": [], "b": {}, "c": ["x", "y, z", 3, None, ["d", {"e": "f"}]],
             "d": {"k": "v", "q": 1, "l": []}, "e": ["a", "b"]},
        )

    def test_block_strings(self):
        self.check("a: >-\n  one\n  two\n\n  three\n    more\n  four\nb: 1\n",
                   {"a": "one two\nthree\n  more\nfour", "b": 1})
        self.check("a: |\n  one\n    two # not a comment\n\n  --- x\nb: 1\n",
                   {"a": "one\n  two # not a comment\n\n--- x\n", "b": 1})
        self.check("a: |-\n  x\n\n\nb: 1\n", {"a": "x", "b": 1})
        self.check("a: |+\n  x\n\n\nb: 1\n", {"a": "x\n\n\n", "b": 1})
        self.check("a: |+\n  x\n", {"a": "x\n"})
        self.check("a: >  # why\n\n  x\n", {"a": "\nx\n"})
        self.check("a: >\n  x\n\n    y\n\n  z\n", {"a": "x\n\n  y\n\nz\n"})
        self.check("a: |\nb: >-\nc: 1\n", {"a": "", "b": "", "c": 1})
        self.check("a:\n  - |\n    x\n  - k: >-\n      y\n    l: 2\n",
                   {"a": ["x\n", {"k": "y", "l": 2}]})
        self.check("a: |\n  x\n # trailing comment\nb: 1\n", {"a": "x\n", "b": 1})

    def test_crlf_and_empty(self):
        self.assertEqual(parse_document(b"---\r\na: |\r\n  x\r\n---\r\n"), {"a": "x\n"})
        self.assertEqual(parse_document(b"---\n---\nbody"), {})
        self.assertEqual(parse_document(b"--- \na: 1\n---\t\n"), {"a": 1})

    def test_colons_and_question_marks_inside_flow_values(self):
        # Valid YAML 1.2 (some older parsers refuse them); they can only mean the string.
        self.check("a: [ws:api/x, b?]\n", {"a": ["ws:api/x", "b?"]})

    def test_body_is_not_parsed(self):
        self.assertEqual(parse_document(b"---\na: 1\n---\n\xff\x00 &x: !!bad\n---\n"), {"a": 1})


class RejectTest(unittest.TestCase):
    CASES = {
        "anchor": "a: &x 1",
        "anchored map": "a: &x\n  b: 1",
        "alias": "a: *x",
        "alias in flow": "a: [*x]",
        "alias in list": "a:\n  - *x",
        "tag": "a: !!python/object:os.system x",
        "local tag": "a: !x 1",
        "tag in flow": "a: {b: !!int 1}",
        "tagged key": "!!str a: 1",
        "anchored key": "&a b: 1",
        "merge key": "<<: {a: 1}",
        "merge key in flow": "a: {<<: x}",
        "complex key": "? a\n: b",
        "directive": "%YAML 1.1\na: 1",
        "document end": "a: 1\n...\nb: 2",
        "duplicate": "a: 1\na: 2",
        "duplicate quoted": 'a: 1\n"a": 2',
        "duplicate nested": "a:\n  b: 1\n  b: 2",
        "duplicate in item": "a:\n  - b: 1\n    b: 2",
        "duplicate flow": "a: {b: 1, b: 2}",
        "tab indent": "a:\n\tb: 1",
        "tab after spaces": "a:\n  \tb: 1",
        "tab separator": "a:\t1",
        "tab on a blank line": "a: 1\n\t\nb: 2",
        "tab before a comment": "a: 1\n \t# c",
        "tab in block indent": "a: |\n\tx",
        "tab leading block line": "a: |\n  \tx",
        "nul": "a: x\x00y",
        "escape char": "a: \x1b[31m",
        "lone cr": "a: 1\rb: 2",
        "unicode line break": "a: x\u2028b: 2",
        "next line char": "a: x\x85b: 2",
        "bom inside": "a: \ufeffx",
        "colon in plain": "a: b: c",
        "trailing colon": "a: b:",
        "plain starting at": "a: @x",
        "plain starting backtick": "a: `x`",
        "plain starting percent": "a: %x",
        "plain starting bracket": "a: ]x",
        "plain starting comma": "a: ,x",
        "plain dash space": "a: - b",
        "plain question space": "a: ? b",
        "no colon": "just text",
        "no space after colon": "a:1",
        "multi-line plain": "a: one\n  two",
        "multi-line quoted": 'a: "one\n  two"',
        "unclosed quote": 'a: "x',
        "unclosed single": "a: 'x",
        "text after quote": 'a: "x" y',
        "comment glued to quote": 'a: "x"#y',
        "bad escape": 'a: "\\q"',
        "bad hex escape": 'a: "\\x4"',
        "signed hex escape": 'a: "\\x+1"',
        "surrogate escape": 'a: "\\ud800"',
        "huge code point": 'a: "\\U00110000"',
        "multi-line flow": "a: [x,\n  y]",
        "unclosed flow": "a: [x",
        "unclosed flow comment": "a: [x #]",
        "text after flow": "a: [x] y",
        "empty flow item": "a: [,]",
        "double comma": "a: [x,,y]",
        "mismatched": "a: [x}",
        "pair in flow list": "a: [b: c]",
        "flow value starting ?": "a: [?b]",
        "flow value ? before quote": 'a: [?"b"]',
        "flow value starting colon": "a: {b: :c}",
        "flow key starting ?": "a: {?b: c}",
        "flow key without value": "a: {b}",
        "flow key empty value": "a: {b: }",
        "flow no space": "a: {b:c}",
        "bracket in flow plain": "a: {model: opus[1m]}",
        "null key": "null: 1",
        "int key": "1: x",
        "bool key": "true: x",
        "int flow key": "a: {1: x}",
        "float": "a: 1.5",
        "exponent": "a: 1e5",
        "leading zero": "a: 007",
        "hex": "a: 0x10",
        "underscore": "a: 1_000",
        "infinity": "a: .inf",
        "nan": "a: .nan",
        "sexagesimal": "a: 1:30",
        "yes": "a: yes",
        "off": "a: off",
        "single letter y": "a: y",
        "single letter n key": "n: 1",
        "huge int": "a: " + "9" * 40,
        "indent indicator": "a: |2\n    x",
        "bad block header": "a: |x\n  y",
        "text on block header": "a: > text",
        "short block line": "a: |\n    x\n  y",
        "deep leading blank": "a: |\n      \n  x",
        "indented first key": "  a: 1",
        "top level list": "- a",
        "top level flow": "{a: 1}",
        "top level scalar": "hello",
        "bad dedent": "a:\n    b: 1\n  c: 2",
        "over indent": "a: 1\n  b: 2",
        "list then key at list indent": "a:\n  - x\n  b: 1",
        "dash at key indent": "a: 1\n- b",
        "value then child": "a: x\n  - y",
    }

    def test_each_case_is_refused(self):
        for name, text in self.CASES.items():
            with self.subTest(name):
                with self.assertRaises(FrontmatterError) as caught:
                    parse(text + "\n")
                message = str(caught.exception)
                self.assertTrue(message.startswith("line "), message)
                self.assertNotIn("\n", message)
                self.assertTrue(message.isascii(), message)

    def test_line_numbers_count_from_the_file(self):
        with self.assertRaisesRegex(FrontmatterError, "^line 3: duplicate key"):
            parse_document(b"---\na: 1\na: 2\n---\n")

    def test_not_frontmatter(self):
        for data in (b"", b"text", b"\xef\xbb\xbf---\na: 1\n---\n", b"----\n---\n",
                     b"---a\n---\n", b"---\na: 1\n", b"---\n", b"\n---\na: 1\n---\n",
                     b"---\na: \xff\n---\n"):
            with self.subTest(data):
                with self.assertRaises(FrontmatterError):
                    parse_document(data)


class HostileSizeTest(unittest.TestCase):
    def assertQuickError(self, text, needle):
        start = time.monotonic()
        with self.assertRaisesRegex(FrontmatterError, needle):
            parse(text)
        self.assertLess(time.monotonic() - start, 5)

    def test_deep_nesting(self):
        n = 5000
        self.assertQuickError("a: " + "[" * n + "]" * n, "deeper than")
        self.assertQuickError("a: " + "{b: " * n + "}" * n, "deeper than")
        self.assertQuickError("a:\n  " + "- " * n + "x", "deeper than")
        self.assertQuickError(
            "".join(" " * i + "k:\n" for i in range(500)), "deeper than")
        self.assertQuickError(
            "".join(" " * i + "-\n" for i in range(1, 500)).replace(" -", "k:\n -", 1),
            "deeper than")
        self.assertQuickError(
            "".join(" " * (2 * i) + "- k:\n" for i in range(500)).replace("- k", "k", 1),
            "deeper than|indent")

    def test_depth_limit_is_exact(self):
        # The document map is level 1.
        ok = frontmatter.MAX_DEPTH - 1
        parse("a: " + "[" * ok + "]" * ok)
        with self.assertRaises(FrontmatterError):
            parse("a: " + "[" * (ok + 1) + "]" * (ok + 1))

    def test_oversized_frontmatter(self):
        big = b"---\n" + b"# x\n" * (frontmatter.MAX_FRONTMATTER_BYTES // 4 + 1) + b"---\n"
        with self.assertRaisesRegex(FrontmatterError, "larger than"):
            parse_document(big)
        with self.assertRaisesRegex(FrontmatterError, "larger than"):
            parse("a: " + "x" * frontmatter.MAX_FRONTMATTER_BYTES)

    def test_large_inputs_parse_in_reasonable_time(self):
        size = frontmatter.MAX_FRONTMATTER_BYTES - 64
        cases = [
            "a: " + "x" * size,
            "a: [" + "x," * (size // 2) + "]",
            "a: {" + ",".join("k%d: 1" % i for i in range(size // 12)) + "}",
            "".join("k%d: 1\n" % i for i in range(size // 12)),
            "a:\n" + "  - x\n" * (size // 6),
            "a: |\n" + "  x\n" * (size // 4),
            "a: >\n" + "\n" * (size - 20) + "  x\n",
            'a: "' + "\\\\" * (size // 2) + '"',
            "a: " + ": " * 10 + "x" * 10 if False else "a: " + ":" * size + "x",
            "a: " + "1:" * (size // 2) + "x",
            "a: " + "1" * size + "x",
            "a: " + " #" * (size // 2),
            "# c\n" * (size // 4) + "a: 1",
        ]
        for index, text in enumerate(cases):
            with self.subTest(index):
                start = time.monotonic()
                try:
                    parse(text)
                except FrontmatterError:
                    pass
                self.assertLess(time.monotonic() - start, 5)


class HostileFileTest(support.RootCase):
    def refused(self, path, needle, root=None):
        parts = os.path.relpath(path, self.root).split(os.sep)
        source = (Source("f", root=self.root, parts=parts) if root
                  else Source("f", path=path))
        with self.assertRaisesRegex(support.HarnessError, needle):
            source.read_frontmatter()

    def test_huge_file(self):
        path = self.write(os.path.join(self.root, "x.md"),
                          "---\na: 1\n---\n" + "x" * MAX_FILE_BYTES)
        self.refused(path, "larger than")
        self.refused(path, "larger than", root=True)

    def test_fifo_and_directory_do_not_block(self):
        fifo = os.path.join(self.root, "fifo.md")
        os.mkfifo(fifo)
        self.refused(fifo, "not a regular file")
        self.refused(fifo, "not a regular file", root=True)
        self.refused(self.root + "/projects", "not a regular file|cannot read")

    def test_device_through_a_link(self):
        link = os.path.join(self.root, "zero.md")
        os.symlink("/dev/zero", link)
        self.refused(link, "not a regular file")
        self.refused(link, "symlink", root=True)

    def test_symlink_loop(self):
        link = os.path.join(self.root, "loop.md")
        os.symlink(link, link)
        self.refused(link, "symlink")


class RepositoryFilesTest(unittest.TestCase):
    def test_every_template_and_type(self):
        paths = glob.glob(os.path.join(support.REPO, "templates", "*.md"))
        paths += glob.glob(os.path.join(support.REPO, "types", "*.md"))
        self.assertGreaterEqual(len(paths), 17)
        for path in paths:
            name = os.path.basename(path)
            with self.subTest(name):
                data = read(path)
                if name in NO_FRONTMATTER:
                    with self.assertRaisesRegex(FrontmatterError, "no frontmatter"):
                        parse_document(data)
                else:
                    self.assertTrue(parse_document(data))

    def test_template_values(self):
        config = parse_document(read("templates", "config.md"))
        self.assertEqual(config, {
            "harness_path": "/Users/shane/air/harness",
            "clis": {"claude": None, "codex": None},
            "allowed_workspace_roots": [],
            "defaults": {"model": "sonnet", "effort": "default", "max_rounds": 3,
                         "max_attempts": 2},
        })
        project = parse_document(read("templates", "project.md"))
        self.assertEqual(project["defaults"], {})
        self.assertEqual(project["workspaces"][0], {
            "name": "api", "path": "/path/to/repo", "kind": "git",
            "notes": "Main branch is main. Run tests with `make test`."})
        task = parse_document(read("templates", "task.md"))
        self.assertEqual(task["workspaces"], ["api"])
        self.assertEqual(task["inputs"], ["ws:api/src/billing/", "tasks/000-plan/output/plan.md"])
        self.assertEqual(task["reviewers"], [{
            "name": "review", "type": "reviewer",
            "focus": "General correctness and quality against the task's goal"}])
        plan = parse_document(read("templates", "plan.md"))
        self.assertEqual([r["name"] for r in plan["tasks"][1]["reviewers"]],
                         ["review", "security"])
        job = parse_document(read("templates", "job.md"))
        self.assertIsNone(job["halt"])
        self.assertEqual(job["tasks"], [
            {"id": "000-plan", "status": "running", "attempt": 1, "round": 1}])
        record = parse_document(read("templates", "record.md"))
        self.assertEqual(record["runs"][1]["reviewer"], "review")
        self.assertEqual(record["attempts"], 1)
        brief = parse_document(read("templates", "brief.md"))
        self.assertEqual((brief["provider"], brief["model"], brief["reviewer"]),
                         ("claude", "sonnet", None))
        work = parse_document(read("templates", "work.md"))
        self.assertEqual(work["workspace_changes"][0]["commits"], ["abc1234"])
        review = parse_document(read("templates", "review.md"))
        self.assertEqual(review["findings"]["critical"], 1)

    def test_builtin_types(self):
        for name in ("planner", "plan-reviewer", "worker", "reviewer", "decider"):
            fields = parse_document(read("types", name + ".md"))
            self.assertEqual(
                (fields["name"], fields["model"], fields["effort"]),
                (name, "sonnet", "default"))


if __name__ == "__main__":
    unittest.main()
