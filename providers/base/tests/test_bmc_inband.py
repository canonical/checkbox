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
SENSORS = """ID,Name,Type,Reading,Units,Event
1,CPU Fan1,Fan,0.00,RPM,00C4h
2,System Event Log,Event Logging Disabled,N/A,N/A,0010h
"""
CAPACITY = "Number of log entries : 1\nFree space remaining : 16 bytes\n"
EVENTS = "ID,Date,Time,Name,Type,Event\n1,Jan-01-2012,00:00:33,N/A,Fan,OK\n"


class TestBMCInband(unittest.TestCase):
    def test_collect_once_and_display_without_hardware(self) -> None:
        replies = [FIRMWARE, IPV4, SENSORS, CAPACITY, EVENTS]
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
                self.assertEqual(Path(path).stat().st_mode & 0o077, 0)
                self.assertNotIn("192.0.2.10", output.getvalue())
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
                    "ipmi-sensors",
                    "ipmi-sel",
                    "ipmi-sel",
                ],
            )
            self.assertIn("--section=Lan_Conf", commands[1])
            self.assertIn("--comma-separated-output", commands[2])
            self.assertIn("--output-event-bitmask", commands[2])
            text = output.getvalue()
            self.assertIn("1.00", text)
            self.assertIn("00000011h", text)
            self.assertNotIn("1.00.17", text)
            self.assertIn("192.0.2.10", text)
            self.assertIn("DHCP", text)
            self.assertNotIn("IPv6 Address", text)
            self.assertNotIn("V6 Network Mode", text)
            self.assertIn("0 Rpm", text)
            self.assertIn("0x0010", text)
            self.assertIn("Unnamed(50.00%)\nFree Space (50.00%)", text)

    def test_report_rejects_a_link_in_the_session_share(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "other.json"
            _ = target.write_text(
                '{"firmware-network":"private","sensors":"a","event-log":"b"}'
            )
            link = root / "snapshot.json"
            link.symlink_to(target)
            with self.assertRaises(SystemExit):
                bmc.main(["firmware-network", str(link)])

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
                    subprocess.CalledProcessError(1, "ipmi-sensors"),
                ],
            ), self.assertRaises(
                SystemExit
            ) as error:
                bmc.main(["collect", str(path)])
            self.assertIn("ipmi-sensors", str(error.exception))
            self.assertFalse(path.exists())

    def test_cancelled_collection_does_not_reuse_snapshot(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            _ = path.write_text("stale")
            with patch.object(
                Path, "is_char_device", return_value=True
            ), patch(
                "subprocess.check_output", side_effect=KeyboardInterrupt
            ), self.assertRaises(
                SystemExit
            ) as error:
                bmc.main(["collect", str(path)])
            self.assertEqual(error.exception.code, 130)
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

    def test_sensor_readings_without_units_or_event_masks(self) -> None:
        data = """ID,Name,Type,Reading,Units,Event
1,Counter,Other,42,N/A,N/A
2,CPU,Temperature,35.50,C,0000h
3,Absent,Fan,N/A,RPM,0000h
4,Switch,Other,N/A,N/A,N/A
"""
        self.assertEqual(
            bmc.sensor_rows(data),
            [
                ("Counter", "42"),
                ("CPU", "35.50 \u00b0C"),
                ("Absent", "N/A"),
                ("Switch", "N/A"),
            ],
        )

    def test_sensor_records_need_an_id_and_name(self) -> None:
        for data in (
            SENSORS.replace("1,CPU Fan1", "bad,CPU Fan1"),
            SENSORS.replace("CPU Fan1", ""),
            SENSORS.splitlines()[0],
        ):
            with self.assertRaises(ValueError):
                _ = bmc.sensor_rows(data)

    def test_event_log_usage_requires_known_capacity(self) -> None:
        self.assertEqual(
            bmc.event_usage(CAPACITY, EVENTS.replace("N/A", "Fan")),
            "Fan(50.00%)\nFree Space (50.00%)",
        )
        empty = CAPACITY.replace(": 1\n", ": 0\n")
        self.assertEqual(bmc.event_usage(empty, ""), "Free Space (100.00%)")
        for capacity in (
            empty.replace("16 bytes", "0 bytes"),
            empty.replace("16 bytes", "unknown"),
        ):
            with self.assertRaises(ValueError):
                _ = bmc.event_usage(capacity, "")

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

    def test_ipv4_address_validation(self) -> None:
        self.assertEqual(
            bmc.ipv4_address("192.0.2.1"), ipaddress.IPv4Address("192.0.2.1")
        )
        for value in (None, "invalid", "::", "0.0.0.0", "2001:db8::1"):
            self.assertIsNone(bmc.ipv4_address(value))
        with self.assertRaises(ValueError):
            _ = bmc.lan_report(IPV4.replace("192.0.2.10", "0.0.0.0"))

    def test_mac_format_and_normalization(self) -> None:
        original = "00:11:22:33:44:55"
        for mac in (
            "00:00:00:00:00:00",
            "01:11:22:33:44:55",
            "aa-bb-cc-dd-ee-ff",
        ):
            text = bmc.lan_report(IPV4.replace(original, mac))
            self.assertIn(mac.upper().replace("-", ":"), text)
        for mac in ("00:11:22", "00:11:22:33:44:GG"):
            with self.assertRaisesRegex(ValueError, "No usable BMC LAN"):
                _ = bmc.lan_report(IPV4.replace(original, mac))

    def test_channels_use_real_ids_and_ignore_other_sections(self) -> None:
        config = f"""{IPV4}Section Lan_Conf_Channel_3
MAC_Address 00:11:22:33:44:66
IP_Address_Source Static
IP_Address 192.0.2.30
EndSection
Section Other_Channel_3
IP_Address 192.0.2.99
EndSection
"""
        first, second = bmc.lan_report(config).split("LAN interface 3")
        self.assertIn("LAN interface 7", first)
        self.assertIn("192.0.2.10", first)
        self.assertIn("192.0.2.30", second)
        self.assertIn("Static", second)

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
