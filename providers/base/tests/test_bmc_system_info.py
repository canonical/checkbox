import io
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bmc_system_info as system


class TestBMCSystemInfo(unittest.TestCase):
    def test_identity_and_chassis_state(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            _ = (root / "product_name").write_text("Model: 1\n")
            _ = (root / "product_serial").write_text("000123")
            _ = (root / "board_serial").write_text("not a system identifier")
            _ = (root / "sys_vendor").write_text("Example")
            _ = (root / "bios_version").write_text("1.23")
            _ = (root / "chassis_asset_tag").write_text("No Asset Tag")
            with patch(
                "subprocess.check_output",
                return_value="System Power: on\nChassis Identify State: off\n",
            ) as query, redirect_stdout(io.StringIO()) as output:
                system.main(root)
            query.assert_called_once()
            self.assertIn("--get-chassis-status", query.call_args[0][0])
            self.assertEqual(
                [
                    line.partition(":")[2].strip()
                    for line in output.getvalue().splitlines()
                ],
                [
                    "Model: 1",
                    "N/A",
                    "Model: 1",
                    "Off",
                    "Example",
                    "On",
                    "000123",
                    "N/A",
                    "N/A",
                    "N/A",
                    "1.23",
                    "N/A",
                    "N/A",
                ],
            )

    def test_unreadable_sysfs_is_not_a_missing_attribute(self) -> None:
        with patch.object(
            Path, "read_text", side_effect=PermissionError("denied")
        ):
            with self.assertRaisesRegex(SystemExit, "denied"):
                system.main()

    def test_missing_identity_or_failed_chassis_query_cannot_pass(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch(
                "subprocess.check_output", return_value="System Power: on"
            ):
                with self.assertRaisesRegex(SystemExit, "SMBIOS"):
                    system.main(root)
            _ = (root / "product_name").write_text("Workstation")
            for result in (
                "unexpected",
                subprocess.CalledProcessError(1, "ipmi-chassis"),
            ):
                with patch("subprocess.check_output", side_effect=[result]):
                    with self.assertRaisesRegex(SystemExit, "ipmi-chassis"):
                        system.main(root)
