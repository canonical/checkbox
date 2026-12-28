#!/usr/bin/env python3
import doctest
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from plainbox.impl.secure.rfc822 import gen_rfc822_records

import interrupts_button_test

HEADER = "           CPU0       CPU1       CPU2       CPU3\n"


def interrupts(s1_counts: "list[int]", eth_counts: "list[int]") -> str:
    s1 = " ".join(str(c) for c in s1_counts)
    eth = " ".join(str(c) for c in eth_counts)
    return (
        HEADER + " 39: 0 0 0 0  GICv3 152 Level  30be0000.ethernet\n"
        " 41: {} GICv3 154 Level  30be0000.ethernet\n"
        "135: {} gpio-keys 1 Edge  s1\n"
        "136: 0 0 0 0  gpio-keys 2 Edge  s10\n"
        "IPI0: 9 9 9 9  Rescheduling interrupts\n"
        "ERR: 0\n"
    ).format(eth, s1)


def load_tests(loader, tests, ignore):
    tests.addTests(doctest.DocTestSuite(interrupts_button_test))
    return tests


class TestParseInterrupts(unittest.TestCase):
    def test_columns_follow_header(self):
        irqs = interrupts_button_test.parse_interrupts(
            interrupts([0, 1, 2, 3], [0, 0, 0, 0])
        )
        self.assertEqual(
            irqs["135"].counts, {"CPU0": 0, "CPU1": 1, "CPU2": 2, "CPU3": 3}
        )
        self.assertEqual(irqs["135"].description, "gpio-keys 1 Edge s1")
        self.assertEqual(irqs["IPI0"].description, "Rescheduling interrupts")
        self.assertEqual(irqs["ERR"].counts, {"CPU0": 0})

    def test_offline_cpu_has_no_column(self):
        # CPU1 offline: hwirq "5" must not be read as a count
        irqs = interrupts_button_test.parse_interrupts(
            "      CPU0   CPU2\n135: 4 7 gpio-keys 5 Edge s1\n"
        )
        self.assertEqual(irqs["135"].counts, {"CPU0": 4, "CPU2": 7})
        self.assertEqual(irqs["135"].description, "gpio-keys 5 Edge s1")

    def test_empty(self):
        self.assertEqual(interrupts_button_test.parse_interrupts(""), {})


class TestFindIrqs(unittest.TestCase):
    def setUp(self):
        self.irqs = interrupts_button_test.parse_interrupts(
            interrupts([0, 0, 0, 0], [0, 0, 0, 0])
        )

    def test_whole_word_only(self):
        self.assertEqual(
            sorted(interrupts_button_test.find_irqs("s1", self.irqs)),
            ["135"],
        )

    def test_multiple_irqs_for_one_name(self):
        self.assertEqual(
            sorted(
                interrupts_button_test.find_irqs(
                    "30be0000.ethernet", self.irqs
                )
            ),
            ["39", "41"],
        )

    def test_not_found(self):
        self.assertEqual(
            interrupts_button_test.find_irqs("nope", self.irqs), {}
        )


@patch("interrupts_button_test.time.sleep")
@patch("interrupts_button_test.read_interrupts")
class TestDetectInterrupt(unittest.TestCase):
    def run_detect(self, name: str) -> None:
        with redirect_stdout(io.StringIO()):
            interrupts_button_test.detect_interrupt(name, timeout=5)

    def test_count_up_on_cpu_other_than_cpu0(self, mock_read, mock_sleep):
        parse = interrupts_button_test.parse_interrupts
        mock_read.side_effect = [
            parse(interrupts([0, 0, 0, 0], [0, 0, 0, 0])),
            parse(interrupts([0, 0, 0, 0], [0, 0, 0, 0])),
            parse(interrupts([0, 0, 1, 0], [0, 0, 0, 0])),
        ]
        self.run_detect("s1")
        self.assertEqual(mock_read.call_count, 3)

    def test_any_of_multiple_irqs(self, mock_read, mock_sleep):
        parse = interrupts_button_test.parse_interrupts
        mock_read.side_effect = [
            parse(interrupts([0, 0, 0, 0], [40349, 0, 0, 0])),
            parse(interrupts([0, 0, 0, 0], [40351, 0, 0, 0])),
        ]
        self.run_detect("30be0000.ethernet")

    def test_other_irq_does_not_count(self, mock_read, mock_sleep):
        # Only s10 (IRQ 136) and IPIs fire, s1 must still fail
        idle = interrupts([0, 0, 0, 0], [0, 0, 0, 0])
        busy = idle.replace("136: 0", "136: 5").replace("IPI0: 9", "IPI0: 99")
        parse = interrupts_button_test.parse_interrupts
        mock_read.side_effect = [parse(idle)] + [parse(busy)] * 3
        with patch(
            "interrupts_button_test.time.monotonic",
            side_effect=[0, 1, 2, 3, 10],
        ):
            with self.assertRaises(SystemExit) as cm:
                self.run_detect("s1")
        self.assertIn("No interrupt detected", str(cm.exception))

    def test_name_not_found(self, mock_read, mock_sleep):
        mock_read.return_value = interrupts_button_test.parse_interrupts(
            interrupts([0, 0, 0, 0], [0, 0, 0, 0])
        )
        with self.assertRaises(SystemExit) as cm:
            self.run_detect("nope")
        self.assertIn("No IRQ named 'nope'", str(cm.exception))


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
        for value in ("s1  s2", " s1 s2 ", "s1\ts2", "s1\ns2"):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_resources(value),
                    [{"name": "s1"}, {"name": "s2"}],
                )

    def test_extra_pipes_give_no_empty_name(self):
        for value in ("s1 b||s2 b", "|s1 b|s2 b|", " s1 b | s2\nb "):
            with self.subTest(value=value):
                self.assertEqual(
                    parse_resources(value),
                    [{"name": "s1 b"}, {"name": "s2 b"}],
                )

    def test_duplicates_dropped(self):
        self.assertEqual(
            parse_resources("s1 s2 s1"), [{"name": "s1"}, {"name": "s2"}]
        )

    def test_blank_value_fails(self):
        for value in ("", "   ", "|"):
            with self.subTest(value=value):
                with self.assertRaises(SystemExit) as cm:
                    parse_resources(value)
                self.assertIn("INTERRUPTS_BUTTONS", str(cm.exception))


class TestMain(unittest.TestCase):
    def test_dump_resources_value_starting_with_dash(self):
        out = io.StringIO()
        with redirect_stdout(out):
            interrupts_button_test.main(["dump-resources", "--buttons=-s1"])
        self.assertEqual(out.getvalue(), "name: -s1\n\n")

    @patch("interrupts_button_test.detect_interrupt")
    def test_detect(self, mock_detect):
        with redirect_stdout(io.StringIO()):
            interrupts_button_test.main(["detect", "--name", "s1 button"])
        mock_detect.assert_called_once_with("s1 button", 30)

    def test_subcommand_required(self):
        with patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                interrupts_button_test.main([])


if __name__ == "__main__":
    unittest.main()
