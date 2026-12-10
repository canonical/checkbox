#!/usr/bin/env python3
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


class TestMain(unittest.TestCase):
    @patch.object(
        digital_io_loopback_test.DigitalIOSysFsController, "run_test"
    )
    def test_default_is_not_inverted(self, mock_run):
        with patch("sys.argv", ["prog", "-o", "349", "-i", "389"]):
            digital_io_loopback_test.main()
        mock_run.assert_called_once_with("349", "389", False)

    @patch.object(
        digital_io_loopback_test.DigitalIOSysFsController, "run_test"
    )
    def test_inverted_true(self, mock_run):
        with patch(
            "sys.argv",
            ["prog", "-o", "349", "-i", "389", "--inverted", "true"],
        ):
            digital_io_loopback_test.main()
        mock_run.assert_called_once_with("349", "389", True)

    @patch.object(
        digital_io_loopback_test.DigitalIOSysFsController, "run_test"
    )
    def test_inverted_false(self, mock_run):
        with patch(
            "sys.argv",
            ["prog", "-o", "349", "-i", "389", "--inverted", "false"],
        ):
            digital_io_loopback_test.main()
        mock_run.assert_called_once_with("349", "389", False)


if __name__ == "__main__":
    unittest.main()
