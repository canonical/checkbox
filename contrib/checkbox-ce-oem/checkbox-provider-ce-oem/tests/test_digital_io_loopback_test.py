#!/usr/bin/env python3
import io
import unittest
from unittest.mock import patch

import digital_io_loopback_test


@patch("digital_io_loopback_test.time.sleep")
@patch.object(digital_io_loopback_test.DigitalIOSysFsController, "set_gpio")
@patch.object(
    digital_io_loopback_test.DigitalIOSysFsController, "configure_gpio"
)
class TestLoopbackInverted(unittest.TestCase):
    def setUp(self):
        self.ctrl = digital_io_loopback_test.DigitalIOSysFsController()

    def _run(self, di_reads, inverted):
        # read_gpio is called twice per state: initial value, then result
        with patch.object(self.ctrl, "read_gpio", side_effect=di_reads):
            return self.ctrl.loopback_test("349", "389", inverted)

    def test_normal_di_follows_do(self, *_):
        self.assertTrue(self._run(["0", "0", "0", "1"], False))

    def test_normal_inverted_di_fails(self, *_):
        self.assertFalse(self._run(["1", "1", "1", "0"], False))

    def test_inverted_option_inverted_di_passes(self, *_):
        self.assertTrue(self._run(["1", "1", "1", "0"], True))

    def test_inverted_option_stuck_di_fails(self, *_):
        self.assertFalse(self._run(["1", "1", "1", "1"], True))


class TestParseMapping(unittest.TestCase):
    def test_plain_and_inverted_entries(self):
        self.assertEqual(
            digital_io_loopback_test.parse_mapping(
                "1:349:1:389 2:350:2:431:inverted"
            ),
            [
                {
                    "DO": "1",
                    "DO_GPIO": "349",
                    "DI": "1",
                    "DI_GPIO": "389",
                    "INVERTED": "false",
                },
                {
                    "DO": "2",
                    "DO_GPIO": "350",
                    "DI": "2",
                    "DI_GPIO": "431",
                    "INVERTED": "true",
                },
            ],
        )

    def test_empty_mapping(self):
        self.assertEqual(digital_io_loopback_test.parse_mapping(""), [])

    def test_unknown_option(self):
        with self.assertRaisesRegex(ValueError, 'Unknown option "invert"'):
            digital_io_loopback_test.parse_mapping("1:349:1:389:invert")

    def test_malformed_entries(self):
        for entry in ("1:349:1", "1:349::389", "1:349:1:389:inverted:x"):
            with self.subTest(entry=entry):
                with self.assertRaisesRegex(ValueError, "Invalid entry"):
                    digital_io_loopback_test.parse_mapping(entry)


class TestMain(unittest.TestCase):
    @patch.dict(
        "os.environ", {"DIGITAL_IO_LOOPBACK_GPIO": "1:349:1:389:inverted"}
    )
    @patch("sys.stdout", new_callable=io.StringIO)
    def test_resource_prints_records(self, stdout):
        with patch("sys.argv", ["prog", "resource"]):
            digital_io_loopback_test.main()
        self.assertEqual(
            stdout.getvalue(),
            "DO: 1\nDO_GPIO: 349\nDI: 1\nDI_GPIO: 389\nINVERTED: true\n\n",
        )

    @patch.dict("os.environ", {"DIGITAL_IO_LOOPBACK_GPIO": "1:349:1:389:x"})
    def test_resource_invalid_mapping_exits(self):
        with patch("sys.argv", ["prog", "resource"]):
            with self.assertRaises(SystemExit) as ctx:
                digital_io_loopback_test.main()
        self.assertIn('Unknown option "x"', str(ctx.exception))

    @patch.object(
        digital_io_loopback_test.DigitalIOSysFsController, "run_test"
    )
    def test_default_is_not_inverted(self, mock_run):
        with patch("sys.argv", ["prog", "test", "-o", "349", "-i", "389"]):
            digital_io_loopback_test.main()
        mock_run.assert_called_once_with("349", "389", False)

    @patch.object(
        digital_io_loopback_test.DigitalIOSysFsController, "run_test"
    )
    def test_inverted_flag(self, mock_run):
        argv = ["prog", "test", "-o", "349", "-i", "389", "--inverted"]
        with patch("sys.argv", argv):
            digital_io_loopback_test.main()
        mock_run.assert_called_once_with("349", "389", True)


if __name__ == "__main__":
    unittest.main()
