#!/usr/bin/env python3
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from plainbox.impl.secure.rfc822 import gen_rfc822_records

import interrupts_button_test


def parse_resources(value: str) -> "list[dict[str, str]]":
    out = io.StringIO()
    with redirect_stdout(out):
        interrupts_button_test.dump_resources(value)
    out.seek(0)
    return [dict(record.data) for record in gen_rfc822_records(out)]


class TestDumpResources(unittest.TestCase):
    def test_space_separated(self):
        self.assertEqual(
            parse_resources("s1 s2"), [{"name": "s1"}, {"name": "s2"}]
        )

    def test_pipe_separated_names_with_spaces(self):
        self.assertEqual(
            parse_resources("s1 button|s2 button"),
            [{"name": "s1 button"}, {"name": "s2 button"}],
        )

    def test_extra_spaces_give_no_empty_name(self):
        for value in ("s1  s2", " s1 s2 ", "s1\ts2"):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_resources(value),
                    [{"name": "s1"}, {"name": "s2"}],
                )

    def test_extra_pipes_give_no_empty_name(self):
        for value in ("s1 b||s2 b", "|s1 b|s2 b|", " s1 b | s2 b "):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_resources(value),
                    [{"name": "s1 b"}, {"name": "s2 b"}],
                )

    def test_newline_does_not_break_rfc822(self):
        self.assertEqual(
            parse_resources("s1 b\n|s2\nb"),
            [{"name": "s1 b"}, {"name": "s2 b"}],
        )
        self.assertEqual(
            parse_resources("s1\ns2"), [{"name": "s1"}, {"name": "s2"}]
        )

    def test_duplicates_dropped(self):
        self.assertEqual(
            parse_resources("s1 s2 s1"), [{"name": "s1"}, {"name": "s2"}]
        )

    def test_blank_value_gives_no_record(self):
        for value in ("", "   ", "|"):
            with self.subTest(value=value):
                self.assertEqual(parse_resources(value), [])


class TestMainDumpResources(unittest.TestCase):
    def run_main(self, argv: "list[str]") -> str:
        out = io.StringIO()
        with patch("sys.argv", ["interrupts_button_test.py"] + argv):
            with redirect_stdout(out):
                with self.assertRaises(SystemExit) as cm:
                    interrupts_button_test.main()
        self.assertEqual(cm.exception.code, 0)
        return out.getvalue()

    def test_empty_value_exits_zero_without_output(self):
        self.assertEqual(self.run_main(["--dump-resources="]), "")

    def test_value_starting_with_dash(self):
        self.assertEqual(
            self.run_main(["--dump-resources=-s1"]), "name: -s1\n\n"
        )


if __name__ == "__main__":
    unittest.main()
