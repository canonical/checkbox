import io
import unittest
from contextlib import redirect_stdout

from bmc_dmi import dmi_records, print_fields
from bmc_pcie import table


class TestBMCInventory(unittest.TestCase):
    def test_nested_space_indented_fields_do_not_replace_locator(self) -> None:
        output = (
            "Handle 0x0020, DMI type 17, 40 bytes\n"
            "Memory Device\n    Locator: Slot A\n"
            "    Details:\n        Locator: Wrong\n"
        )
        self.assertEqual(
            list(dmi_records(output, 17))[0][1]["locator"], "Slot A"
        )

    def test_mixed_records_keep_the_matching_handle(self) -> None:
        output = (
            "Handle 0x0010, DMI type 4, 48 bytes\n"
            "Processor Information\n\tManufacturer: Example\n"
            "Handle 0x0020, DMI type 17, 40 bytes\n"
            "Memory Device\n    Locator: Slot A\n"
        )
        self.assertEqual(
            list(dmi_records(output, 17)),
            [("0x0020", {"locator": "Slot A"})],
        )

    def test_field_alignment_and_record_separator(self) -> None:
        with redirect_stdout(io.StringIO()) as output:
            print_fields([[("Id", "1"), ("Name", "A\x00")], [("Id", "2")]])
        self.assertEqual(
            output.getvalue(), "  Id:    1\n  Name:  A\n\n  Id:  2\n"
        )

    def test_table_without_devices_keeps_headings(self) -> None:
        with redirect_stdout(io.StringIO()) as output:
            table(("Name", "State"), [])
        self.assertEqual(output.getvalue(), "Name  State\n")

    def test_table_keeps_each_device_on_one_line(self) -> None:
        with redirect_stdout(io.StringIO()) as output:
            table(("Name", "State"), [("Disk\nA", "Enabled")])
        self.assertEqual(
            output.getvalue().splitlines()[1:], ["Disk A  Enabled"]
        )
