from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import bluetooth_detect_output


class BluetoothDetectOutputTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.env_patch = patch.dict(
            os.environ, {"PLAINBOX_SESSION_SHARE": self.directory.name}
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        check_output_patch = patch(
            "bluetooth_detect_output.check_output", autospec=True
        )
        self.check_output = check_output_patch.start()
        self.addCleanup(check_output_patch.stop)
        self.check_output.side_effect = [
            "Bluetooth\n\tHard blocked: no\n\tSoft blocked: no\n",
            "Bluetooth\n\tHard blocked: no\n\tSoft blocked: no\n",
            "Controller 00:11:22:33:44:55 host [default]\n",
        ]
        check_call_patch = patch(
            "bluetooth_detect_output.check_call", autospec=True
        )
        self.check_call = check_call_patch.start()
        self.addCleanup(check_call_patch.stop)
        sleep_patch = patch(
            "bluetooth_detect_output.time.sleep", autospec=True
        )
        self.sleep = sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def run_main(self):
        with patch("sys.stdout", new_callable=StringIO) as stdout, patch(
            "sys.stderr", new_callable=StringIO
        ) as stderr:
            result = bluetooth_detect_output.main()
        return result, stdout.getvalue(), stderr.getvalue()

    def test_lists_adapters_and_writes_addresses_to_session_share(self):
        result, output, _ = self.run_main()
        self.assertEqual(result, 0)
        self.assertEqual(output, "00:11:22:33:44:55\n")
        address_file = Path(self.directory.name) / "bluetooth_address"
        self.assertEqual(address_file.read_text(), "00:11:22:33:44:55\n")
        self.assertEqual(
            self.check_output.call_args_list,
            [
                call(
                    ["rfkill", "list", "bluetooth"],
                    universal_newlines=True,
                ),
                call(
                    ["rfkill", "list", "bluetooth"],
                    universal_newlines=True,
                ),
                call(["bluetoothctl", "list"], universal_newlines=True),
            ],
        )

    def test_falls_back_to_hcitool_when_bluetoothctl_is_unavailable(self):
        self.check_output.side_effect = [
            "Hard blocked: no\n",
            "Soft blocked: no\n",
            FileNotFoundError("bluetoothctl"),
            "Devices:\n\thci0\tAA:BB:CC:DD:EE:FF\n",
        ]
        result, output, error = self.run_main()
        self.assertEqual(result, 0)
        self.assertIn("trying hcitool", error)
        self.assertEqual(output, "AA:BB:CC:DD:EE:FF\n")
        self.check_output.assert_called_with(
            ["hcitool", "dev"], universal_newlines=True
        )

    def test_falls_back_to_hcitool_when_bluetoothctl_finds_no_controllers(
        self,
    ):
        self.check_output.side_effect = [
            "Hard blocked: no\n",
            "Soft blocked: no\n",
            "",
            "Devices:\n\thci0\tAA:BB:CC:DD:EE:FF\n",
        ]
        result, output, _ = self.run_main()
        self.assertEqual(result, 0)
        self.assertIn("trying hcitool", output)
        self.assertEqual(output.splitlines()[-1], "AA:BB:CC:DD:EE:FF")

    def test_unblocks_soft_blocked_adapter_before_listing(self):
        self.check_output.side_effect = [
            "Hard blocked: no\n",
            "Soft blocked: yes\n",
            "Controller 00:11:22:33:44:55 host [default]\n",
        ]
        result, output, _ = self.run_main()
        self.assertEqual(result, 0)
        self.assertIn("soft blocked", output)
        self.check_call.assert_called_once_with(
            ["rfkill", "unblock", "bluetooth"]
        )
        self.sleep.assert_called_once_with(3)

    def test_no_adapters_writes_empty_file_and_fails(self):
        self.check_output.side_effect = [
            "Hard blocked: no\n",
            "Soft blocked: no\n",
            "",
            "Devices:\n",
        ]
        result, output, _ = self.run_main()
        self.assertEqual(result, 1)
        self.assertIn("BT hardware not available", output)
        address_file = Path(self.directory.name) / "bluetooth_address"
        self.assertEqual(address_file.read_text(), "")

    def test_missing_bluetooth_tools_fails_with_diagnostics(self):
        self.check_output.side_effect = [
            "Hard blocked: no\n",
            "Soft blocked: no\n",
            FileNotFoundError("bluetoothctl"),
            FileNotFoundError("hcitool"),
        ]
        result, output, error = self.run_main()
        self.assertEqual(result, 1)
        self.assertIn("BT hardware not available", output)
        self.assertIn("bluetoothctl controller check failed", error)
        self.assertIn("hcitool controller check failed", error)

    def test_missing_session_share_fails_before_running_commands(self):
        with patch.dict(os.environ, {}, clear=True), patch(
            "sys.stderr", new_callable=StringIO
        ) as stderr:
            result = bluetooth_detect_output.main()
        self.assertEqual(result, 1)
        self.assertIn("PLAINBOX_SESSION_SHARE is required", stderr.getvalue())
        self.check_output.assert_not_called()


if __name__ == "__main__":
    unittest.main()
