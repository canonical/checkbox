import io
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import sutton_bmc_boot

INFO = """Device ID : 32
Manufacturer ID : Reserved (0)
Product ID : 514
Firmware Revision : 1.00
"""
POWER = "System Power : on\n"


class TestBMCBoot(unittest.TestCase):
    def new_session(self) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        share = Path(directory.name)
        boot = share / "boot_id"
        _ = boot.write_text("12345678-1234-1234-1234-123456789abc")
        env = patch.dict(os.environ, PLAINBOX_SESSION_SHARE=str(share))
        boot_path = patch.object(sutton_bmc_boot, "BOOT_ID", boot)
        _ = env.start()
        self.addCleanup(env.stop)
        _ = boot_path.start()
        self.addCleanup(boot_path.stop)
        return share

    def run_phase(
        self,
        phase: str,
        info: str = INFO,
        power: str = POWER,
        scenario: str = "ipmi-reboot",
    ) -> None:
        with patch("sys.argv", ["sutton_bmc_boot.py", scenario, phase]), patch(
            "subprocess.check_output", side_effect=[info, power]
        ):
            sutton_bmc_boot.main()

    def test_private_snapshot_does_not_log_the_boot_id(self) -> None:
        share = self.new_session()
        with redirect_stdout(io.StringIO()) as output:
            self.run_phase("before")
        snapshot = share / "ipmi-reboot-before.json"
        self.assertEqual(snapshot.stat().st_mode & 0o077, 0)
        boot_id = (share / "boot_id").read_text()
        self.assertIn(boot_id, snapshot.read_text())
        self.assertNotIn(boot_id, output.getvalue())
        with self.assertRaises(SystemExit) as error:
            self.run_phase("after")
        self.assertNotIn(boot_id, str(error.exception))

    def test_snapshot_collision_during_collection_fails_closed(self) -> None:
        share = self.new_session()
        path = share / "ipmi-reboot-before.json"
        target = share / "boot_id"
        original = target.read_text()

        def collect() -> "dict[str, str]":
            path.symlink_to(target)
            return {"boot ID": original}

        with patch.object(
            sutton_bmc_boot, "read_snapshot", side_effect=collect
        ), self.assertRaises(SystemExit):
            self.run_phase("before")
        self.assertEqual(target.read_text(), original)

    def test_reboot_requires_new_boot_and_matching_firmware(self) -> None:
        share = self.new_session()
        self.run_phase("before")
        with self.assertRaisesRegex(SystemExit, "boot ID"):
            self.run_phase("after")
        _ = (share / "boot_id").write_text(
            "abcdef12-1234-1234-1234-123456789abc"
        )
        with self.assertRaisesRegex(SystemExit, "Firmware Revision"):
            self.run_phase("after", INFO.replace("1.00", "1.01"))
        self.run_phase("after")
        self.assertEqual(len(list(share.glob("*.json"))), 2)

    def test_cold_boot_requires_its_own_complete_baseline(self) -> None:
        share = self.new_session()
        self.run_phase("before")
        with self.assertRaisesRegex(SystemExit, "ipmi-cold-boot-before"):
            self.run_phase("after", scenario="ipmi-cold-boot")
        _ = (share / "ipmi-cold-boot-before.json").write_text("{}")
        with self.assertRaisesRegex(SystemExit, "incomplete"):
            self.run_phase("after", scenario="ipmi-cold-boot")

    def test_reject_incomplete_or_unexpected_output(self) -> None:
        _ = self.new_session()
        with self.assertRaisesRegex(SystemExit, "Product ID"):
            self.run_phase("before", INFO.replace("Product ID : 514", ""))
        with self.assertRaisesRegex(SystemExit, "System Power"):
            self.run_phase("before", power="System Power : off")

    def test_failed_collection_cannot_reuse_old_snapshot(self) -> None:
        share = self.new_session()
        self.run_phase("before")
        with patch(
            "sys.argv", ["sutton_bmc_boot.py", "ipmi-reboot", "before"]
        ), patch(
            "subprocess.check_output",
            side_effect=subprocess.CalledProcessError(1, "bmc-info"),
        ), self.assertRaisesRegex(
            SystemExit, "bmc-info"
        ):
            sutton_bmc_boot.main()
        self.assertFalse(list(share.glob("*.json")))
