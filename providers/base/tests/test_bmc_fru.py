import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import bmc_fru

PRODUCT = """FRU Inventory Device: Default FRU Device (ID 00h)
  FRU Board Product Name: Host board
  FRU FRU File ID: board-file
  FRU Product Language: English
  FRU Product Manufacturer Name: Example
  FRU Product Name: BMC Card
  FRU Product Part/Model Number: PN123
  FRU Product Version: 1.2
  FRU Product Serial Number: 000123
  FRU Product Asset Tag: FRU 456
  FRU FRU File ID: 1.0
  FRU Product Custom Info: Lot: 1
  FRU Product Custom Info: Revision B
"""


class TestBMCFru(unittest.TestCase):
    def test_device_marker_in_custom_field_is_not_a_new_device(self) -> None:
        extra = "FRU Inventory Device: card"
        (row,) = bmc_fru.product_rows(PRODUCT.replace("Revision B", extra))
        self.assertEqual(dict(row)["Product Extra"], f"Lot: 1; {extra}")

    def test_product_fields_in_ui_order(self) -> None:
        self.assertEqual(
            bmc_fru.product_rows(PRODUCT),
            [
                [
                    ("Product Information Area Format Version", "N/A"),
                    ("Language", "English"),
                    ("Product Manufacturer", "Example"),
                    ("Product Name", "BMC Card"),
                    ("Product Part Number", "PN123"),
                    ("Product Version", "1.2"),
                    ("Product Serial Number", "000123"),
                    ("Asset Tag", "FRU 456"),
                    ("FRU File ID", "1.0"),
                    ("Product Extra", "Lot: 1; Revision B"),
                ]
            ],
        )

    def test_devices_do_not_share_board_or_product_values(self) -> None:
        output = f"""{PRODUCT}FRU Inventory Device: Second (ID 01h)
  FRU FRU File ID: board-only
  FRU Product Language: English
  FRU Product Name: Second Card
"""
        first, second = map(dict, bmc_fru.product_rows(output))
        self.assertEqual(first["Product Name"], "BMC Card")
        self.assertEqual(second["Product Name"], "Second Card")
        for key in ("FRU File ID", "Product Extra", "Product Serial Number"):
            self.assertEqual(second[key], "N/A")

    def test_board_only_or_command_failure_cannot_pass(self) -> None:
        for result in (
            "  FRU Board Product Name: Host",
            subprocess.CalledProcessError(1, "ipmi-fru", output=PRODUCT),
        ):
            with patch(
                "subprocess.check_output",
                side_effect=[result],
            ) as run, redirect_stdout(io.StringIO()) as output:
                with self.assertRaisesRegex(SystemExit, "FRU"):
                    bmc_fru.main()
            self.assertIn("--verbose", run.call_args[0][0])
            self.assertEqual(output.getvalue(), "")
