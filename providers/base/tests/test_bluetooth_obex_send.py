from io import StringIO
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import call, patch

import bluetooth_obex_send

PEER = "20:0B:74:59:73:5D"
OTHER_PEER = "A0:E7:0B:83:00:49"
IMAGE = "/test data/custom image.jpg"
LOGGER = "bluetooth_obex_send"


class BluetoothObexSendTests(unittest.TestCase):
    def setUp(self):
        self.version = "bluetoothctl: 5.72\n"
        self.scan_output = f"[NEW] Device {PEER} receiver"
        self.scan_outputs = []
        check_output_patch = patch(
            "bluetooth_obex_send.check_output", autospec=True
        )
        self.check_output = check_output_patch.start()
        self.addCleanup(check_output_patch.stop)
        self.check_output.side_effect = self.fake_check_output
        transfer_patch = patch(
            "bluetooth_obex_send.ObexFTPTest", autospec=True
        )
        self.transfer = transfer_patch.start()
        self.addCleanup(transfer_patch.stop)
        self.transfer.return_value.send.return_value = 0

    def fake_check_output(self, command, **kwargs):
        if command == ["bluetoothctl", "--version"]:
            return self.version
        if self.scan_outputs:
            return self.scan_outputs.pop(0)
        return self.scan_output

    def obex_test(self, address):
        with self.assertLogs(LOGGER, level="INFO") as logs:
            result = bluetooth_obex_send.obex_test(IMAGE, address)
        return result, "\n".join(logs.output)

    def test_scan_mode_depends_on_bluez_version(self):
        for version, mode in (
            ("bluetoothctl: 5.53\n", "on"),
            ("bluetoothctl: 5.63\n", "on"),
            ("bluetoothctl: 5.64\n", "bredr"),
            ("bluetoothctl: 5.72\n", "bredr"),
            ("unexpected\n", "on"),
        ):
            with self.subTest(version=version):
                self.version = version
                self.assertEqual(bluetooth_obex_send.get_scan_mode(), mode)

    def test_scan_uses_bounded_bluetoothctl_discovery(self):
        self.version = "bluetoothctl: 5.53\n"
        with self.assertLogs(LOGGER, level="INFO") as logs:
            self.assertEqual(
                bluetooth_obex_send.scan_available_target(), self.scan_output
            )
        self.assertIn("'scan on' (up to 30 seconds)", logs.output[0])
        self.check_output.assert_called_with(
            ["bluetoothctl", "--timeout", "30", "scan", "on"],
            universal_newlines=True,
        )

    def test_failed_scan_does_not_transfer(self):
        self.check_output.side_effect = [
            self.version,
            CalledProcessError(1, "bluetoothctl"),
        ]
        with self.assertRaises(CalledProcessError):
            bluetooth_obex_send.obex_test(IMAGE, PEER)
        self.transfer.assert_not_called()

    def test_normalizes_address_and_uses_existing_transfer_api(self):
        self.scan_output = self.scan_output.lower()
        result, _ = self.obex_test("  " + PEER.lower() + "  ")
        self.assertTrue(result)
        self.transfer.assert_called_once_with(IMAGE, PEER)
        self.transfer.return_value.send.assert_called_once_with()

    def test_undiscovered_peer_is_not_sent_image(self):
        self.scan_output = "Discovery started"
        result, output = self.obex_test(PEER)
        self.assertFalse(result)
        self.transfer.assert_not_called()
        self.assertIn("No available BT devices found in scan.", output)

    def test_only_discovered_configured_targets_are_listed_and_tried(self):
        result, output = self.obex_test(f"{OTHER_PEER},{PEER}")
        self.assertTrue(result)
        self.transfer.assert_called_once_with(IMAGE, PEER)
        self.assertIn("Discovered configured OBEX targets: " + PEER, output)
        self.assertNotIn(OTHER_PEER, output)

    def test_failed_peer_is_tried_after_others_with_rescan_each_time(self):
        both = f"[NEW] Device {PEER}\n[NEW] Device {OTHER_PEER}"
        self.scan_outputs = [both, both, both]
        self.transfer.return_value.send.side_effect = [1, 1, 0]
        result, output = self.obex_test(f"{PEER},{OTHER_PEER}")
        self.assertTrue(result)
        self.assertEqual(
            self.transfer.call_args_list,
            [call(IMAGE, PEER), call(IMAGE, OTHER_PEER), call(IMAGE, PEER)],
        )
        self.assertEqual(
            self.check_output.call_args_list.count(
                call(
                    ["bluetoothctl", "--timeout", "30", "scan", "bredr"],
                    universal_newlines=True,
                )
            ),
            3,
        )
        self.assertIn(
            f"Discovered configured OBEX targets: {PEER}, {OTHER_PEER}",
            output,
        )

    def test_peer_gone_after_rescan_is_not_tried(self):
        both = f"[NEW] Device {PEER}\n[NEW] Device {OTHER_PEER}"
        self.scan_outputs = [both, f"[NEW] Device {OTHER_PEER}"]
        self.transfer.return_value.send.side_effect = [1, 0]
        result, _ = self.obex_test(f"{PEER},{OTHER_PEER}")
        self.assertTrue(result)
        self.assertEqual(
            self.transfer.call_args_list,
            [call(IMAGE, PEER), call(IMAGE, OTHER_PEER)],
        )

    def test_previously_failed_peer_is_retried_when_alone(self):
        self.transfer.return_value.send.side_effect = [1, 0]
        result, _ = self.obex_test(PEER)
        self.assertTrue(result)
        self.assertEqual(self.transfer.call_args_list, [call(IMAGE, PEER)] * 2)

    def test_attempts_per_peer_are_bounded(self):
        self.transfer.return_value.send.return_value = 1
        result, _ = self.obex_test(PEER)
        self.assertFalse(result)
        self.assertEqual(
            self.transfer.call_count, bluetooth_obex_send.MAX_ATTEMPTS
        )

    def test_transfer_oserror_tries_next_peer(self):
        self.scan_output += "\n[NEW] Device " + OTHER_PEER
        transfer = self.transfer.return_value
        self.transfer.side_effect = [OSError("image unavailable"), transfer]
        result, output = self.obex_test(f"{PEER},{OTHER_PEER}")
        self.assertTrue(result)
        self.assertIn("image unavailable", output)
        transfer.send.assert_called_once_with()

    def test_unsuccessful_transfer_is_not_reported_as_success(self):
        for send_result in (1, None):
            with self.subTest(result=send_result):
                self.transfer.return_value.send.return_value = send_result
                result, output = self.obex_test(PEER)
                self.assertFalse(result)
                self.assertIn(
                    "No available BT devices succeeded in OBEX transfer.",
                    output,
                )


class BluetoothObexArgumentsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.image = self.directory / "custom image.jpg"
        self.image.write_bytes(b"test image")

    def parse(self, *arguments):
        with patch("sys.argv", ["bluetooth_obex_send.py", *arguments]):
            return bluetooth_obex_send.register_arguments()

    def assert_invalid(self, arguments, message):
        with patch("sys.stderr", new_callable=StringIO) as stderr:
            with self.assertRaises(SystemExit) as raised:
                self.parse(*arguments)
        self.assertEqual(raised.exception.code, 2)
        self.assertIn(message, stderr.getvalue())

    def test_accepts_comma_separated_targets_and_readable_image(self):
        targets = "  {},{}  ".format(PEER.lower(), OTHER_PEER)
        args = self.parse(targets, str(self.image))
        self.assertEqual(args.btdevaddr, targets)
        self.assertEqual(args.image, str(self.image))

    def test_required_arguments(self):
        self.assert_invalid([], "btdevaddr")
        self.assert_invalid([PEER], "image")

    def test_rejects_empty_address(self):
        self.assert_invalid(
            ["   ", str(self.image)], "btdevaddr must not be empty"
        )

    def test_rejects_malformed_target_lists(self):
        for address in (
            "AA:BB:CC:DD:EE",
            "AA:BB:CC:DD:EE:FF:00",
            "AA:BB:CC:DD:EE:GG",
            "AA-BB-CC-DD-EE-FF",
            "A:BB:CC:DD:EE:FF",
            PEER + ",",
            "," + PEER,
            PEER + ",," + PEER,
            PEER + ",invalid",
        ):
            with self.subTest(address=address):
                self.assert_invalid(
                    [address, str(self.image)], "AA:BB:CC:DD:EE:FF"
                )

    def test_rejects_missing_image_and_directory(self):
        for image in (self.directory / "missing.jpg", self.directory):
            with self.subTest(image=image):
                self.assert_invalid(
                    [PEER, str(image)],
                    "image must be an existing regular file",
                )

    def test_rejects_unreadable_image(self):
        with patch(
            "builtins.open", side_effect=PermissionError("Permission denied")
        ):
            self.assert_invalid(
                [PEER, str(self.image)],
                "image cannot be read: Permission denied",
            )

    def test_invalid_image_stops_main_before_bluetooth_activity(self):
        with patch("bluetooth_obex_send.check_output") as scan, patch(
            "bluetooth_obex_send.ObexFTPTest"
        ) as transfer, patch(
            "sys.argv",
            ["bluetooth_obex_send.py", PEER, str(self.directory / "missing")],
        ), patch(
            "sys.stderr", new_callable=StringIO
        ):
            with self.assertRaises(SystemExit) as raised:
                bluetooth_obex_send.main()
        self.assertEqual(raised.exception.code, 2)
        scan.assert_not_called()
        transfer.assert_not_called()

    def test_main_maps_transfer_outcome_to_exit_status(self):
        with patch(
            "sys.argv", ["bluetooth_obex_send.py", PEER, str(self.image)]
        ), patch("bluetooth_obex_send.logging.basicConfig"), patch(
            "bluetooth_obex_send.obex_test"
        ) as transfer:
            for success, exit_status in ((True, 0), (False, 1)):
                with self.subTest(success=success):
                    transfer.return_value = success
                    self.assertEqual(bluetooth_obex_send.main(), exit_status)
            transfer.assert_called_with(str(self.image), PEER)
