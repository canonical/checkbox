import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bmc_storage


class BMCStorageTests(unittest.TestCase):
    def test_legacy_rotation_flag_and_unavailable_attributes(self) -> None:
        disk = bmc_storage.parse_block_device(
            {
                "kname": "sda",
                "type": "disk",
                "tran": "sata",
                "serial": None,
                "vendor": "  ",
                "model": "Example Disk ",
                "rota": "True",
                "state": "offline",
                "extra": 1,
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "block/sda/device").mkdir(parents=True)
            with redirect_stdout(io.StringIO()) as output:
                bmc_storage.display(root, [disk])
        self.assertIn(
            "sda NA NA NA SATA Example Disk NA NA HDD offline",
            " ".join(output.getvalue().split()),
        )

    def test_lsblk_rejects_malformed_inventory(self) -> None:
        disk = {
            "type": "disk",
            "kname": "sda",
            "rota": True,
            "tran": "sata",
            "model": None,
            "serial": None,
            "vendor": None,
            "state": "running",
        }
        for output in (
            "{",
            "[]",
            "{}",
            '{"blockdevices": {}}',
            '{"blockdevices": [null]}',
            '{"blockdevices": [{"type":"disk","kname":"sda"}]}',
            *(
                json.dumps({"blockdevices": [dict(disk, **fields)]})
                for fields in (
                    {"kname": "../sda"},
                    {"type": None},
                    {"serial": []},
                    {"rota": 1.0},
                )
            ),
        ):
            with self.subTest(output=output), patch(
                "subprocess.check_output", return_value=output
            ), self.assertRaisesRegex(SystemExit, "lsblk"):
                bmc_storage.main()

    def test_lsblk_command_failure_is_fatal(self) -> None:
        for error in (
            subprocess.TimeoutExpired("lsblk", 30),
            subprocess.CalledProcessError(1, "lsblk"),
        ):
            with self.subTest(error=error), patch(
                "subprocess.check_output", side_effect=error
            ) as query, self.assertRaisesRegex(SystemExit, "lsblk"):
                bmc_storage.main()
            self.assertGreater(query.call_args[1]["timeout"], 0)

    def test_no_comparable_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch(
            "bmc_storage.SYSFS", Path(directory)
        ), patch(
            "subprocess.check_output", return_value='{"blockdevices":[]}'
        ), self.assertRaisesRegex(
            SystemExit, "No storage"
        ):
            bmc_storage.main()

    def test_nvme_query_failures_are_not_missing_attributes(self) -> None:
        for result in (
            "[]",
            "{}",
            '{"ver":true}',
            '{"ver":-1}',
            '{"ver":4294967296}',
            '{"ver":2.1}',
            subprocess.TimeoutExpired("nvme", 10),
            subprocess.CalledProcessError(1, "nvme"),
        ):
            with self.subTest(result=result), patch(
                "os.access", return_value=True
            ), patch(
                "subprocess.check_output", side_effect=[result]
            ), self.assertRaisesRegex(
                SystemExit, "nvme2"
            ):
                bmc_storage.nvme_version("nvme2")

    def test_inaccessible_controller_reports_missing_permission(self) -> None:
        with patch("os.access", return_value=False), patch(
            "subprocess.check_output", return_value='{"ver": 131328}'
        ) as query:
            with redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(bmc_storage.nvme_version("nvme0"), "NA")
            query.assert_not_called()
            self.assertIn("/dev/nvme0", errors.getvalue())

    def test_unreported_version_is_not_displayed_as_zero(self) -> None:
        with patch("os.access", return_value=True), patch(
            "subprocess.check_output", return_value='{"ver":0}'
        ):
            self.assertEqual(bmc_storage.nvme_version("nvme0"), "NA")

    def test_namespaces_share_controller_not_firmware_as_revision(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ctrl = root / "class/nvme/nvme2"
            ctrl.mkdir(parents=True)
            (ctrl / "serial").write_text("SN01\n")
            (ctrl / "model").write_text("Example SSD  ")
            (ctrl / "firmware_rev").write_text("FW03")
            (ctrl / "state").write_text("live")
            disks: "list[dict[str, object]]" = []
            for index in (1, 2):
                name = "nvme2n{}".format(index)
                path = root / "block" / name
                path.mkdir(parents=True)
                (path / "device").symlink_to(ctrl)
                (path / "nsid").write_text(str(index + 5))
                disks.append(
                    {
                        "kname": name,
                        "type": "disk",
                        "rota": False,
                        "tran": "nvme",
                        "vendor": None,
                        "model": None,
                        "serial": None,
                        "state": None,
                    }
                )
            with patch("bmc_storage.SYSFS", root), patch(
                "os.access", return_value=True
            ), patch(
                "subprocess.check_output",
                side_effect=[
                    json.dumps({"blockdevices": disks}),
                    '{"ver":131328}',
                ],
            ) as query, redirect_stdout(
                io.StringIO()
            ) as output:
                bmc_storage.main()
            self.assertEqual(query.call_count, 2)
            self.assertIn("/dev/nvme2", query.call_args[0][0])
            self.assertGreater(query.call_args[1]["timeout"], 0)
            text = " ".join(output.getvalue().split())
            self.assertIn(
                "NVMe_Device2_NSID6 SN01 N/A NA NVMe Example SSD "
                "NVMe Spec v2.1 NA SSD Enabled",
                text,
            )
            self.assertIn("NVMe_Device2_NSID7", text)
            self.assertEqual(
                text.count("2 SN01 Example SSD FW03 NA Enabled"), 1
            )

    def test_usb_cdrom_uses_usb_descriptors_not_scsi_revision(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            usb = root / "devices/1-4"
            path = root / "block/sr0"
            path.mkdir(parents=True)
            (usb / "scsi").mkdir(parents=True)
            (path / "device").symlink_to(usb / "scsi")
            (usb / "idVendor").write_text("1234")
            (usb / "serial").write_text("USB01")
            (usb / "manufacturer").write_text("Example")
            (usb / "product").write_text("Virtual Cdrom Device\nextra line")
            (usb / "version").write_text(" 2.00\n")
            disk = bmc_storage.parse_block_device(
                {
                    "kname": "sr0",
                    "type": "rom",
                    "state": "running",
                    "rota": "1",
                    "tran": "scsi",
                    "serial": None,
                    "model": "SCSI device",
                    "vendor": None,
                }
            )
            with redirect_stdout(io.StringIO()) as output:
                bmc_storage.display(root, [disk])
            text = " ".join(output.getvalue().split())
            self.assertIn(
                "Name SerialNumber Manufacturer Location Protocol Model "
                "Revision EncryptionStatus MediaType State",
                text,
            )
            self.assertIn(
                "sr0 USB01 Example NA USB Virtual Cdrom Device USB2.00 "
                "NA Optical Enabled",
                text,
            )
            self.assertIn(
                "Storage Controller Info MemberId SerialNumber Model "
                "FirmwareVersion SpeedGbps State",
                text,
            )
