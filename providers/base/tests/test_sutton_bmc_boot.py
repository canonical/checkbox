import json
import os
import subprocess
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from sutton_bmc_boot import SnapshotError, capture, main

INFO = """Device ID: 32
Manufacturer ID: 1234
Product ID: 5678
Firmware Revision: 1.00
"""


class SuttonBmcColdBootTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.share = Path(self.tmp.name)
        self.boot_id = self.share / "boot-id"
        self.boot_id.write_text("before\n", encoding="ascii")

    def run_capture(self, phase, info=INFO):
        with ExitStack() as stack:
            stack.enter_context(patch("sutton_bmc_boot.DEVICE", "/dev/null"))
            query = stack.enter_context(
                patch(
                    "sutton_bmc_boot.subprocess.run",
                    return_value=SimpleNamespace(stdout=info),
                )
            )
            capture(phase, self.share, self.boot_id)
        query.assert_called_once_with(
            [
                "bmc-info",
                "--driver-type=OPENIPMI",
                "--driver-device=/dev/null",
            ],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )

    def test_compare_after_new_boot_with_stable_identity(self):
        before_output = StringIO()
        with redirect_stdout(before_output):
            self.run_capture("before")
        self.boot_id.write_text("after\n", encoding="ascii")
        after_output = StringIO()
        with redirect_stdout(after_output):
            self.run_capture("after", INFO + "System uptime: 1 hour\n")
        before = json.loads(
            (self.share / "ipmi-cold-boot-before.json").read_text()
        )
        after = json.loads(
            (self.share / "ipmi-cold-boot-after.json").read_text()
        )
        self.assertEqual(before["boot_id"], "before")
        self.assertEqual(after["boot_id"], "after")
        self.assertEqual(before["identity"], after["identity"])
        self.assertIn("Firmware Revision: 1.00", before["bmc_info"])
        self.assertIn("System uptime: 1 hour", after["bmc_info"])
        self.assertIn("Host boot ID: before", before_output.getvalue())
        self.assertIn("Device ID: 32", before_output.getvalue())
        self.assertIn("Manufacturer ID: 1234", before_output.getvalue())
        self.assertIn("Product ID: 5678", before_output.getvalue())
        self.assertIn("Firmware Revision: 1.00", before_output.getvalue())
        self.assertIn("ipmi-cold-boot-before.json", before_output.getvalue())
        self.assertIn("Host boot ID: before -> after", after_output.getvalue())
        self.assertIn("Device ID: 32 -> 32", after_output.getvalue())
        self.assertIn(
            "Firmware Revision: 1.00 -> 1.00", after_output.getvalue()
        )
        self.assertNotIn("System uptime", after_output.getvalue())

    def test_missing_baseline_rejected(self):
        with self.assertRaises(SnapshotError):
            self.run_capture("after")

    def test_corrupt_or_incomplete_preboot_snapshot_is_rejected(self):
        baseline = self.share / "ipmi-cold-boot-before.json"
        for data in ("not JSON", '{"boot_id": "before"}'):
            with self.subTest(data=data):
                baseline.write_text(data, encoding="utf-8")
                with self.assertRaisesRegex(SnapshotError, "Invalid"):
                    self.run_capture("after")

    def test_preboot_requires_character_device_and_host_boot_id(self):
        with patch("sutton_bmc_boot.DEVICE", str(self.share)):
            with self.assertRaisesRegex(
                SnapshotError, "not a character device"
            ):
                capture("before", self.share, self.boot_id)
        self.boot_id.write_text("\n", encoding="ascii")
        with patch("sutton_bmc_boot.DEVICE", "/dev/null"):
            with self.assertRaisesRegex(SnapshotError, "No host boot ID"):
                capture("before", self.share, self.boot_id)
        self.assertFalse((self.share / "ipmi-cold-boot-before.json").exists())

    def test_same_boot_rejected(self):
        self.run_capture("before")
        with self.assertRaisesRegex(SnapshotError, "Boot ID did not change"):
            self.run_capture("after")

    def test_changed_bmc_identity_rejected(self):
        self.run_capture("before")
        self.boot_id.write_text("after\n", encoding="ascii")
        output = StringIO()
        with redirect_stdout(output):
            with self.assertRaisesRegex(SnapshotError, "identity changed"):
                self.run_capture(
                    "after", INFO.replace("Product ID: 5678", "Product ID: 9")
                )
        self.assertIn("Product ID: 5678 -> 9", output.getvalue())

    def test_missing_identity_rejected_without_stale_baseline(self):
        self.run_capture("before")
        with self.assertRaises(SnapshotError):
            self.run_capture("before", "Device ID: 32\n")
        self.assertFalse((self.share / "ipmi-cold-boot-before.json").exists())

    def test_second_comparison_requires_new_baseline(self):
        self.run_capture("before")
        self.boot_id.write_text("after\n", encoding="ascii")
        self.run_capture("after")
        with self.assertRaisesRegex(SnapshotError, "already compared"):
            self.run_capture("after")

    def test_warm_reboot_records_chassis_status_both_times(self):
        output = StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(patch("sutton_bmc_boot.DEVICE", "/dev/null"))
            query = stack.enter_context(
                patch(
                    "sutton_bmc_boot.subprocess.run",
                    side_effect=[
                        SimpleNamespace(stdout=INFO),
                        SimpleNamespace(stdout="System Power: on\n"),
                        SimpleNamespace(stdout=INFO),
                        SimpleNamespace(stdout="System Power: on\n"),
                    ],
                )
            )
            capture("before", self.share, self.boot_id, case="ipmi-reboot")
            self.boot_id.write_text("after\n", encoding="ascii")
            capture("after", self.share, self.boot_id, case="ipmi-reboot")
        before = json.loads(
            (self.share / "ipmi-reboot-before.json").read_text()
        )
        after = json.loads((self.share / "ipmi-reboot-after.json").read_text())
        self.assertEqual(before["chassis_status"], "System Power: on\n")
        self.assertEqual(after["chassis_status"], "System Power: on\n")
        self.assertEqual(before["system_power"], "on")
        self.assertEqual(before["identity"], after["identity"])
        self.assertEqual(query.call_count, 4)
        self.assertEqual(query.call_args_list[1][0][0][0], "ipmi-chassis")
        self.assertIn("Chassis power: on", output.getvalue())
        self.assertIn("Chassis power: on -> on", output.getvalue())
        self.assertIn("ipmi-reboot-before.json", output.getvalue())
        self.assertIn("ipmi-reboot-after.json", output.getvalue())

    def test_warm_reboot_cannot_reuse_cold_boot_baseline(self):
        self.run_capture("before")
        self.boot_id.write_text("after\n", encoding="ascii")
        with self.assertRaises(SnapshotError):
            capture("after", self.share, self.boot_id, case="ipmi-reboot")

    def test_warm_reboot_rejects_unexpected_chassis_power(self):
        with ExitStack() as stack:
            stack.enter_context(patch("sutton_bmc_boot.DEVICE", "/dev/null"))
            stack.enter_context(
                patch(
                    "sutton_bmc_boot.subprocess.run",
                    side_effect=[
                        SimpleNamespace(stdout=INFO),
                        SimpleNamespace(stdout="System Power: off\n"),
                    ],
                )
            )
            with self.assertRaisesRegex(SnapshotError, "system power on"):
                capture("before", self.share, self.boot_id, case="ipmi-reboot")
        self.assertFalse((self.share / "ipmi-reboot-before.json").exists())

    def test_warm_reboot_requires_chassis_status_output(self):
        with ExitStack() as stack:
            stack.enter_context(patch("sutton_bmc_boot.DEVICE", "/dev/null"))
            stack.enter_context(
                patch(
                    "sutton_bmc_boot.subprocess.run",
                    side_effect=[
                        SimpleNamespace(stdout=INFO),
                        SimpleNamespace(stdout="\n"),
                    ],
                )
            )
            with self.assertRaisesRegex(SnapshotError, "no chassis status"):
                capture("before", self.share, self.boot_id, case="ipmi-reboot")
        self.assertFalse((self.share / "ipmi-reboot-before.json").exists())

    def test_cli_uses_named_cases(self):
        for case in ("ipmi-cold-boot", "ipmi-reboot"):
            with ExitStack() as stack:
                stack.enter_context(self.subTest(case=case))
                stack.enter_context(
                    patch.object(
                        sys, "argv", ["sutton_bmc_boot.py", case, "after"]
                    )
                )
                stack.enter_context(
                    patch.dict(
                        "os.environ",
                        {"PLAINBOX_SESSION_SHARE": str(self.share)},
                    )
                )
                capture_job = stack.enter_context(
                    patch("sutton_bmc_boot.capture")
                )
                self.assertEqual(main(), 0)
                capture_job.assert_called_once_with(
                    "after", self.share, case=case
                )

    def test_cli_reports_missing_session_and_capture_errors(self):
        stderr = StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch.object(
                    sys, "argv", ["sutton_bmc_boot.py", "029", "before"]
                )
            )
            self.assertEqual(main(), 2)
        self.assertIn("ipmi-cold-boot|ipmi-reboot", stderr.getvalue())

        stderr = StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch.object(
                    sys,
                    "argv",
                    ["sutton_bmc_boot.py", "ipmi-cold-boot", "before"],
                )
            )
            stack.enter_context(
                patch.dict(os.environ, {"PLAINBOX_SESSION_SHARE": ""})
            )
            self.assertEqual(main(), 2)
        self.assertIn("PLAINBOX_SESSION_SHARE is not set", stderr.getvalue())

        stderr = StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch.object(
                    sys,
                    "argv",
                    ["sutton_bmc_boot.py", "ipmi-cold-boot", "after"],
                )
            )
            stack.enter_context(
                patch.dict(
                    os.environ, {"PLAINBOX_SESSION_SHARE": str(self.share)}
                )
            )
            self.assertEqual(main(), 1)
        self.assertIn("pre-boot snapshot", stderr.getvalue())
