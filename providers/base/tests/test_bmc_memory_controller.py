import subprocess
import unittest
from unittest.mock import patch

from bmc_dmi import main, memory_rows

DIMM = """Handle 0x0030, DMI type 17, 92 bytes
Memory Device
    Size: 32 GB
    Form Factor: SODIMM
    Locator: DIMM A
    Bank Locator: BANK 0
    Type: DDR5
    Speed: 5600 MT/s
    Manufacturer: Example
    Serial Number: TEST123
    Part Number: ABC123
    Configured Memory Speed: 4800 MT/s
"""


class TestBMCMemoryController(unittest.TestCase):
    def test_unrecognized_record_is_not_a_populated_module(self) -> None:
        record = DIMM.partition("    Size:")[0] + "    Unknown Key: value\n"
        with self.assertRaisesRegex(ValueError, "memory"):
            _ = memory_rows(DIMM + record)

    def test_failed_read_cannot_display_partial_output(self) -> None:
        with patch("sys.argv", ["bmc_dmi.py", "memory"]), patch(
            "subprocess.check_output",
            side_effect=subprocess.CalledProcessError(
                1, "dmidecode", output=DIMM
            ),
        ):
            with self.assertRaisesRegex(SystemExit, "dmidecode"):
                main()

    def test_tabbed_record_ignores_nested_attributes(self) -> None:
        record = DIMM.replace("    ", "\t") + "\tDetails:\n\t\tSize: 1 MB\n"
        fields = dict(memory_rows(record)[0])
        self.assertEqual(fields["Capacity MiB"], "32768")
        self.assertEqual(fields["Id"], "0x0030")

    def test_inventory_order_and_distinct_speeds(self) -> None:
        self.assertEqual(
            memory_rows(DIMM),
            [
                [
                    ("Id", "0x0030"),
                    ("Name", "DIMM A"),
                    ("Capacity MiB", "32768"),
                    ("Manufacture", "Example"),
                    ("Serial Number", "TEST123"),
                    ("Part number", "ABC123"),
                    ("State", "N/A"),
                    ("OperatingSpeed", "4800 MT/s"),
                    ("Memory Type", "DDR5"),
                    ("Description", "SODIMM"),
                    ("AllowedSpeed", "5600 MT/s"),
                    ("Device Locator", "DIMM A"),
                ]
            ],
        )

    def test_multiple_modules_and_empty_slots(self) -> None:
        empty = DIMM.replace("32 GB", "No Module Installed")
        other = """Handle 0x0032, DMI type 17, 40 bytes
Memory Device
    Size: 4096 MB
    Locator: DIMM B
    Serial Number: Unknown
    Configured Clock Speed: 1333 MHz
"""
        rows = memory_rows(DIMM + empty + other)
        self.assertEqual(len(rows), 2)
        second = dict(rows[1])
        self.assertEqual(second["Device Locator"], "DIMM B")
        self.assertEqual(second["Capacity MiB"], "4096")
        self.assertEqual(second["OperatingSpeed"], "1333 MHz")
        self.assertEqual(second["AllowedSpeed"], "N/A")
        self.assertEqual(second["Serial Number"], "N/A")
        with self.assertRaises(ValueError):
            memory_rows(empty)
