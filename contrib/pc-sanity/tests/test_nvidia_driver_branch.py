import doctest
import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))

import nvidia_driver_branch  # noqa: E402


def load_tests(loader, tests, ignore):
    tests.addTests(doctest.DocTestSuite(nvidia_driver_branch))
    return tests


DPKG_QUERY = "un nvidia-driver-620\nii nvidia-driver-620-open\n"


@patch("builtins.print")
@patch("nvidia_driver_branch.subprocess.check_output")
@patch("nvidia_driver_branch.subprocess.run")
class MainTests(unittest.TestCase):
    def test_supported(self, mock_run, mock_check_output, mock_print):
        mock_run.return_value.stdout = DPKG_QUERY
        mock_check_output.return_value = (
            "Package: nvidia-driver-620-open\nSupport: LTSB\n"
        )
        nvidia_driver_branch.main()
        mock_check_output.assert_called_once_with(
            ["dpkg", "-s", "nvidia-driver-620-open"], universal_newlines=True
        )

    def test_unsupported(self, mock_run, mock_check_output, mock_print):
        mock_run.return_value.stdout = DPKG_QUERY
        mock_check_output.return_value = "Support: NFB\n"
        with self.assertRaises(SystemExit):
            nvidia_driver_branch.main()
        mock_print.assert_any_call(
            "ERROR: nvidia-driver-620-open has Support 'NFB', "
            "expected one of LTSB, PB"
        )

    def test_no_support_field(self, mock_run, mock_check_output, mock_print):
        mock_run.return_value.stdout = "ii nvidia-driver-620\n"
        mock_check_output.return_value = "Package: nvidia-driver-620\n"
        with self.assertRaises(SystemExit):
            nvidia_driver_branch.main()
        mock_print.assert_any_call(
            "ERROR: nvidia-driver-620 has no Support field"
        )

    def test_not_installed(self, mock_run, mock_check_output, mock_print):
        mock_run.side_effect = [
            Mock(stdout=""),
            Mock(stdout="ii nvidia-utils-580\n"),
        ]
        with self.assertRaises(SystemExit) as cm:
            nvidia_driver_branch.main()
        self.assertIn("no nvidia-driver-* package", str(cm.exception))
        mock_print.assert_any_call("nvidia-utils-580")
        mock_check_output.assert_not_called()
