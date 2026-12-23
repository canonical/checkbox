import io
import ipaddress
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bmc_inband as bmc


FIRMWARE = """Firmware Revision : 1.00
Auxiliary Firmware Revision Information : 00000011h
Manufacturer ID : Reserved (0)
Product ID : 514
"""
IPV4 = """Section Lan_Conf_Channel_7
  MAC_Address 00:11:22:33:44:55
  IP_Address_Source Use_DHCP
  IP_Address 192.0.2.10
EndSection
"""
IPV6 = """Section Lan6_Conf_Channel_7
  IPv6_IPv4_Addressing_Enables IPv6_and_IPv4
  ## IPv6_Dynamic_Address_Source_Type_0 DHCPv6
  ## IPv6_Dynamic_Address_0 ::
  ## IPv6_Dynamic_Address_Status_0 Disabled
EndSection
"""
SENSORS = """ID,Name,Type,Reading,Units,Event
1,CPU Fan1,Fan,0.00,RPM,00C4h
2,System Event Log,Event Logging Disabled,N/A,N/A,0010h
"""
CAPACITY = "Number of log entries : 1\nFree space remaining : 16 bytes\n"
EVENTS = "ID,Date,Time,Name,Type,Event\n1,Jan-01-2012,00:00:33,N/A,Fan,OK\n"


class TestBMCInband(unittest.TestCase):
    def test_collect_once_and_display_without_hardware(self) -> None:
        replies = [FIRMWARE, IPV4, IPV6, SENSORS, CAPACITY, EVENTS]
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "snapshot.json")
            with patch.object(
                Path, "is_char_device", return_value=True
            ), patch(
                "subprocess.check_output", side_effect=replies
            ) as run, redirect_stdout(
                io.StringIO()
            ) as output:
                bmc.main(["collect", path])
                for action in ("firmware-network", "sensors", "event-log"):
                    bmc.main([action, path])
            commands: "list[list[str]]" = [
                call[0][0] for call in run.call_args_list
            ]
            self.assertEqual(
                [cmd[0] for cmd in commands],
                [
                    "bmc-info",
                    "ipmi-config",
                    "ipmi-config",
                    "ipmi-sensors",
                    "ipmi-sel",
                    "ipmi-sel",
                ],
            )
            self.assertNotIn("--verbose", commands[1])
            self.assertIn("--verbose", commands[2])
            self.assertIn("--comma-separated-output", commands[3])
            self.assertIn("--output-event-bitmask", commands[3])
            text = output.getvalue()
            self.assertIn("1.00", text)
            self.assertIn("00000011h", text)
            self.assertNotIn("1.00.17", text)
            self.assertIn("192.0.2.10", text)
            self.assertIn("DHCP", text)
            self.assertIn("::", text)
            self.assertIn("0 Rpm", text)
            self.assertIn("0x0010", text)
            self.assertIn("Unnamed(50.00%)\nFree Space (50.00%)", text)

    def test_failure_invalidates_previous_snapshot(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            _ = path.write_text("stale")
            with patch.object(
                Path, "is_char_device", return_value=True
            ), patch(
                "subprocess.check_output",
                side_effect=[
                    FIRMWARE,
                    IPV4,
                    IPV6,
                    subprocess.CalledProcessError(1, "ipmi-sensors"),
                ],
            ), self.assertRaises(
                SystemExit
            ) as error:
                bmc.main(["collect", str(path)])
            self.assertIn("ipmi-sensors", str(error.exception))
            self.assertFalse(path.exists())

    def test_csv_uses_names_not_positions(self) -> None:
        data = """Name,Extra,Event,ID,Units,Type,Reading
"CPU, rear",other,00C0h,7,C,Temperature,35.00
State,other,nothexh,8,N/A,State,N/A
"""
        self.assertEqual(
            bmc.sensor_rows(data),
            [("CPU, rear", "35 \u00b0C"), ("State", "N/A")],
        )
        for data in ("ID,Name\n1,Fan", SENSORS + "3,Incomplete\n", ""):
            with self.assertRaises(ValueError):
                _ = bmc.sensor_rows(data)

    def test_event_log_distinguishes_empty_and_incomplete(self) -> None:
        header = EVENTS.splitlines()[0]
        with self.assertRaisesRegex(ValueError, "record count"):
            _ = bmc.event_usage(CAPACITY, header)
        self.assertEqual(
            bmc.event_usage(CAPACITY.replace(": 1\n", ": 0\n"), header),
            "Free Space (100.00%)",
        )
        with self.assertRaisesRegex(ValueError, "free space"):
            _ = bmc.event_usage(
                CAPACITY.replace("16 bytes", "65535 bytes"), EVENTS
            )

    def test_address_family_and_unassigned_addresses(self) -> None:
        self.assertEqual(
            bmc.address("192.0.2.1", 4), ipaddress.ip_address("192.0.2.1")
        )
        for value in (None, "invalid", "::", "0.0.0.0", "2001:db8::1"):
            self.assertIsNone(bmc.address(value, 4))
        with self.assertRaises(ValueError):
            _ = bmc.lan_report(IPV4.replace("192.0.2.10", "0.0.0.0"), IPV6)

    def test_ipv6_keeps_unique_addresses_in_source_order(self) -> None:
        ipv6 = """Section Lan6_Conf_Channel_7
IPv6_Static_Address_0 2001:db8::2
IPv6_Static_Address_1 2001:0db8::2
IPv6_Static_Address_2 2001:db8::1
EndSection
"""
        config = bmc.lan_channels(ipv6)["7"].ipv6
        self.assertEqual(
            bmc.ipv6_fields(config).addresses,
            (
                ipaddress.IPv6Address("2001:db8::2"),
                ipaddress.IPv6Address("2001:db8::1"),
            ),
        )
        self.assertIn("2001:db8::2, 2001:db8::1", bmc.lan_report(IPV4, ipv6))

    def test_dhcp_without_lease_has_no_assigned_address(self) -> None:
        config = bmc.lan_channels(IPV6)["7"].ipv6
        self.assertEqual(bmc.ipv6_fields(config).addresses, ())
        self.assertIn("::", bmc.lan_report(IPV4, IPV6))

    def test_channels_use_real_ids_and_ignore_disabled_addresses(self) -> None:
        ipv6 = IPV6.replace("::", "2001:db8::7").replace("Disabled", "Active")
        ipv6 += """Section Lan6_Conf_Channel_3
IPv6_Static_Address_Enable_0 No
IPv6_Static_Address_0 2001:db8::3
EndSection
"""
        text = bmc.lan_report(IPV4, ipv6)
        self.assertIn("LAN interface 7", text)
        self.assertIn("2001:db8::7", text)
        self.assertNotIn("2001:db8::3", text)

    def test_invalid_revision_is_not_a_successful_snapshot(self) -> None:
        with patch(
            "subprocess.check_output",
            return_value="Firmware Revision: Unknown",
        ):
            with self.assertRaisesRegex(ValueError, "Unknown"):
                _ = bmc.read_firmware()

    def test_incomplete_snapshot_is_rejected(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            _ = path.write_text('{"sensors": "stale"}')
            with self.assertRaisesRegex(SystemExit, "Invalid BMC snapshot"):
                bmc.main(["sensors", str(path)])
