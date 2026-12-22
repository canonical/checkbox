import io
import subprocess
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bmc_inband_collect as collector
import bmc_inband_display as display


class TestBMCInband(unittest.TestCase):
    def test_local_collection_and_display(self) -> None:
        outputs = [
            "Firmware Revision: 1.00\n",
            "Section Lan_Conf\nMAC_Address 00:11:22:33:44:55\n"
            "IP_Address_Source Use_DHCP\nIP_Address 192.0.2.10\nEndSection\n",
            "Section Lan6_Conf\nIPv6_IPv4_Addressing_Enables IPv6_and_IPv4\n"
            "## IPv6_Dynamic_Address_Source_Type_0 DHCPv6\n"
            "## IPv6_Dynamic_Address_0 ::\nEndSection\n",
            "1 | CPU Fan1 | Fan | 0.00 | RPM | 00C4h\n"
            "2 | System Event Log | Event Logging Disabled | "
            "N/A | N/A | 0010h",
            "Number of log entries : 1\nFree space remaining : 16 bytes",
            "1 | 01/01/2026 | 12:00:00 | N/A | Temperature | OK",
        ]
        with TemporaryDirectory() as directory:
            info = str(Path(directory) / "info.json")
            sensors = str(Path(directory) / "sensors.txt")
            events = str(Path(directory) / "events.txt")
            replies = [subprocess.CompletedProcess([], 0, s) for s in outputs]
            with patch.object(
                Path, "is_char_device", return_value=True
            ), patch(
                "subprocess.run", side_effect=replies
            ) as run, redirect_stdout(
                io.StringIO()
            ) as output:
                self.assertEqual(
                    collector.main(
                        [
                            "--result-file",
                            info,
                            "--sensor-file",
                            sensors,
                            "--event-file",
                            events,
                        ]
                    ),
                    0,
                )
                self.assertEqual(display.main([info]), 0)
                self.assertEqual(
                    collector.main(["--verify-sensors", sensors]), 0
                )
                self.assertEqual(collector.main(["--show-events", events]), 0)
            commands = [call[0][0] for call in run.call_args_list]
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
            text = output.getvalue()
            self.assertIn("192.0.2.10", text)
            self.assertRegex(text, r"V6 Network Mode:\s+DHCP")
            self.assertIn("0 Rpm", text)
            self.assertIn("0x0010", text)
            self.assertIn("Unnamed(50.00%)\nFree Space (50.00%)", text)

    def test_incomplete_event_snapshot_is_not_reported_as_empty(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "events.txt"
            path.write_text(
                "Number of log entries : 1\nFree space remaining : 16 bytes\n"
            )
            with self.assertRaisesRegex(ValueError, "record count"):
                collector.show_events(path)
