import unittest
from unittest.mock import patch

from bmc_dmi import main, processor_rows

CPU = """Handle 0x0004, DMI type 4, 48 bytes
Processor Information
    Socket Designation: CPU0
    Type: Central Processor
    Manufacturer: Example
    ID: 01 00 00 00
    Signature: Type 0, Family 6, Model 170, Stepping 4
    Version: Example CPU
    Max Speed: 5200 MHz
    Current Speed: 2100 MHz
    Status: Populated, Enabled
    Core Count: 16
    Thread Count: 22
"""


class TestBMCProcessor(unittest.TestCase):
    def test_unrecognized_processor_record_cannot_pass(self) -> None:
        with patch("sys.argv", ["bmc_dmi.py", "processor"]), patch(
            "subprocess.check_output",
            return_value=(
                "Handle 0x0004, DMI type 4, 48 bytes\n"
                "Processor Information\n\tUnexpected: value\n"
            ),
        ):
            with self.assertRaisesRegex(SystemExit, "processor"):
                main()

    def test_tabbed_record_ignores_nested_attributes(self) -> None:
        record = CPU.replace("    ", "\t") + "\tFlags:\n\t\tStatus: Unknown\n"
        fields = dict(processor_rows(record, "x86_64")[0])
        self.assertEqual(fields["State"], "Enabled")
        self.assertEqual(fields["Id"], "0x0004")

    def test_processor_fields_in_display_order(self) -> None:
        self.assertEqual(
            processor_rows(CPU, "x86_64"),
            [
                [
                    ("Id", "0x0004"),
                    ("Name", "CPU0"),
                    ("Manufacturer", "Example"),
                    ("MaxSpeedMHz", "5200"),
                    ("Model", "Example CPU"),
                    ("ProcessorArchitecture", "x86_64"),
                    ("ProcessorType", "CPU"),
                    ("Socket", "CPU0"),
                    ("EffectiveFamily", "6"),
                    ("TotalCores", "16"),
                    ("State", "Enabled"),
                ]
            ],
        )

    def test_empty_socket_and_missing_values(self) -> None:
        empty = CPU.replace("Populated, Enabled", "Unpopulated")
        second = """Handle 0x0006, DMI type 4, 48 bytes
Processor Information
    Socket Designation: CPU2
    Status: Populated, Disabled By User
    Max Speed: Unknown
    Thread Count: 8
"""
        rows = processor_rows(CPU + empty + second, "x86_64")
        self.assertEqual(len(rows), 2)
        values = dict(rows[1])
        self.assertEqual(values["Socket"], "CPU2")
        self.assertEqual(values["State"], "Disabled By User")
        for label in ("TotalCores", "MaxSpeedMHz", "EffectiveFamily"):
            self.assertEqual(values[label], "N/A")
        with self.assertRaises(ValueError):
            processor_rows(empty, "x86_64")
