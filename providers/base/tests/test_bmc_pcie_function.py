import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import bmc_pcie


@patch("sys.argv", ["bmc_pcie.py", "function"])
class TestBMCPCIeFunction(unittest.TestCase):
    def test_pci_uevent_supplies_ids_including_zero_subsystem(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0000:81:00.0"
            path.mkdir()
            (path / "uevent").write_text(
                "PCI_SUBSYS_ID=17AA:0000\n"
                "MODALIAS=pci:v00001A03d00001150sv000017AAsd00000000"
                "bc06sc04i00\n"
            )
            (path / "class").write_text("0x060400")
            (path / "revision").write_text("0x06")
            (path / "enable").write_text("1")
            row = bmc_pcie.read_function(path)
            self.assertEqual(row.Vendor_Id, "0x1A03")
            self.assertEqual(row.Device_Id, "0x1150")
            self.assertEqual(row.Sub_System_Vendor_Id, "0x17AA")
            self.assertEqual(row.Sub_System_Id, "0x0000")

    def test_functions_keep_their_own_ids_classes_and_states(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for function, code, device, enabled in (
                (0, "0x0c0330", "0x7f6e", "1"),
                (5, "0x000000", "0x7f2f", "0"),
            ):
                path = root / "0000:80:14.{}".format(function)
                path.mkdir()
                for key, value in (
                    ("class", code),
                    ("device", device),
                    ("vendor", "0x8086"),
                    ("revision", "0x0a"),
                    ("subsystem_device", "0x00f0"),
                    ("subsystem_vendor", "0x17aa"),
                    ("enable", enabled),
                ):
                    (path / key).write_text(value + "\n")
            with redirect_stdout(io.StringIO()) as output:
                bmc_pcie.main(root)
            self.assertEqual(
                [" ".join(s.split()) for s in output.getvalue().splitlines()],
                [
                    "Id Name Device Linked Device Class Class Code Device Id "
                    "Vendor Id Function Id Revision Id Sub System Id "
                    "Sub System Vendor Id State",
                    "NA NA 00_80_14 SerialBusController 0x0C0330 0x7F6E "
                    "0x8086 0 0x0A 0x00F0 0x17AA Enabled",
                    "NA NA 00_80_14 UnclassifiedDevice 0x000000 0x7F2F "
                    "0x8086 5 0x0A 0x00F0 0x17AA Disabled",
                ],
            )

    def test_incomplete_function_reports_address(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "0000:80:1c.0").mkdir()
            with self.assertRaisesRegex(SystemExit, "0000:80:1c.0"):
                bmc_pcie.main(root)
