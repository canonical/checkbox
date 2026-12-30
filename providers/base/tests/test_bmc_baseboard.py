import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import bmc_baseboard

INFO = """Firmware Revision : 1.00
Manufacturer ID : Reserved (0)
Product ID : 514
Auxiliary Firmware Revision Information : 00000011h
Device Available : yes (normal operation)
Channel Number : 3
Protocol Type : IPMB-1.0
Medium Type : 802.3 LAN
Channel Number : 5
Medium Type : System Interface
"""
LAN = """Section Lan_Conf
    MAC_Address 00:11:22:33:44:55
    IP_Address 192.0.2.10
    Default_Gateway_MAC_Address 00:11:22:33:44:66
EndSection
"""
GUID = "12345678-1234-1234-1234-123456789abc"
USB = f"""Management Controller Host Interface
    Host Interface Type: Network
    Device Type: USB
    Protocol ID: 04 (Redfish over IP)
        Service UUID: {GUID.upper()}
        IPv4 Address: 169.254.1.20
        Redfish Service IP Discovery Type: Static
        IPv4 Redfish Service Address: 169.254.1.19
        Redfish Service Hostname: controller
Service UUID: unrelated diagnostic
"""


class TestBMCBaseboard(unittest.TestCase):
    def test_manager_and_lan_channels_in_ui_order(self) -> None:
        info = INFO + "Channel Number : 9\nMedium Type : 802.3 LAN\n"
        second = LAN.replace("Lan_Conf", "Lan_Conf_Channel_9").replace(
            "192.0.2.10", "192.0.2.11"
        )
        with patch(
            "subprocess.check_output", side_effect=[info, LAN, second]
        ) as run, redirect_stdout(io.StringIO()) as output:
            bmc_baseboard.main()
        self.assertIn("--lan-channel-number=3", run.call_args_list[1][0][0])
        self.assertIn("--lan-channel-number=9", run.call_args_list[2][0][0])
        lines = output.getvalue().splitlines()
        self.assertEqual(lines[0], "Baseboard Info")
        self.assertEqual(
            [line.strip().split(":")[0] for line in lines[1:7]],
            [
                "Name",
                "Description",
                "FirmwareVersion",
                "Model",
                "State",
                "PowerState",
            ],
        )
        self.assertEqual(lines[3].split()[-1], "1.00")
        self.assertIn("00000011h", output.getvalue())
        index = lines.index("Network Interfaces Info")
        self.assertEqual(
            lines[index + 1].split(),
            "Name MACAddress InterfaceEnabled IPv4Addresses HostName "
            "FullDuplex PermanentMACAddress WWPN State".split(),
        )
        self.assertEqual(
            lines[index + 2].split(),
            ["LAN3", "00:11:22:33:44:55", "N/A", "192.0.2.10"] + ["N/A"] * 5,
        )
        self.assertEqual(lines[index + 3].split()[0], "LAN9")
        self.assertIn("192.0.2.11", lines[index + 3])

    def test_usb_service_is_not_attributed_to_a_lan_channel(self) -> None:
        info = f"Device GUID : {GUID}\n" + INFO.replace("514", "123")
        lan = LAN.replace("192.0.2.10", "0.0.0.0")
        with patch(
            "subprocess.check_output", side_effect=[info, lan, USB]
        ) as run, redirect_stdout(io.StringIO()) as output:
            bmc_baseboard.main()
        self.assertEqual(
            run.call_args_list[2][0][0], ["dmidecode", "--type", "42"]
        )
        rows = output.getvalue().split("Network Interfaces Info\n")[1]
        self.assertNotIn("169.254.1.20", rows)
        self.assertNotIn("0.0.0.0", rows)
        self.assertEqual(
            rows.splitlines()[1].split()[:4],
            ["LAN3", "00:11:22:33:44:55", "N/A", "N/A"],
        )
        self.assertEqual(
            rows.splitlines()[2].split()[:5],
            ["USB", "N/A", "N/A", "169.254.1.19", "controller"],
        )

    def test_usb_service_requires_matching_static_usb_record(self) -> None:
        dmi = (
            USB.replace(GUID.upper(), "unrelated")
            + USB.replace("USB", "PCI")
            + USB.replace("Static", "DHCP")
            + USB.replace(
                "IPv4 Address:",
                "Protocol ID: 04 (Redfish over IP)\n" "        IPv4 Address:",
            )
        )
        with patch(
            "subprocess.check_output",
            side_effect=[f"Device GUID : {GUID}\n" + INFO, LAN, dmi],
        ), redirect_stdout(io.StringIO()) as output:
            bmc_baseboard.main()
        self.assertNotIn("169.254.1.19", output.getvalue())

    def test_incomplete_section_cannot_supply_another_sections_mac(
        self,
    ) -> None:
        lan = (
            "Section Lan_Conf\n    MAC_Address 00:11:22:33:44:55\n"
            "Section Lan_Conf_Channel_3\n    IP_Address 192.0.2.10\n"
            "EndSection\n"
        )
        with patch(
            "subprocess.check_output", side_effect=[INFO, lan]
        ), self.assertRaises(SystemExit):
            bmc_baseboard.main()

    def test_incomplete_or_invalid_output_fails(self) -> None:
        for info, lan in (
            (INFO.replace("1.00", ""), LAN),
            (INFO.replace("1.00", "Unknown"), LAN),
            ("Firmware Revision : 1.00\n", ""),
            (INFO, LAN.replace("EndSection", "")),
            (INFO, LAN.replace("192.0.2.10", "invalid")),
            (INFO, LAN.replace("192.0.2.10", "::1")),
            (INFO, LAN.replace("Lan_Conf", "Lan_Conf_Channel_5")),
        ):
            with self.subTest(info=info, lan=lan):
                with patch(
                    "subprocess.check_output", side_effect=[info, lan]
                ), self.assertRaises(SystemExit) as failure:
                    bmc_baseboard.main()
                self.assertTrue(str(failure.exception))

    def test_failed_channel_query_cannot_report_partial_success(self) -> None:
        info = INFO + "Channel Number : 9\nMedium Type : 802.3 LAN\n"
        error = subprocess.CalledProcessError(1, ["ipmi-config"], output=LAN)
        with patch(
            "subprocess.check_output", side_effect=[info, LAN, error]
        ), self.assertRaises(SystemExit) as failure:
            bmc_baseboard.main()
        self.assertIn("ipmi-config", str(failure.exception))
