import io
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase
from unittest.mock import patch

from bmc_cli import (
    QueryError,
    collect,
    dashboard_main,
    inventory_main,
    sensor_main,
)


class BmcPasswordInputTests(TestCase):
    def run_with_input(self, command, argv, lines):
        stderr = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO(lines)),
            redirect_stdout(io.StringIO()),
            redirect_stderr(stderr),
            patch(
                "bmc_cli.getpass.getpass",
                side_effect=AssertionError("getpass requires a terminal"),
            ),
        ):
            status = command(argv)
        return status, stderr.getvalue()

    def test_dashboard_reads_password_from_pipe(self):
        with (
            patch(
                "bmc_cli.collect",
                return_value={"unavailable": False, "diagnostics": {}},
            ) as collect,
            patch("bmc_cli.render_dashboard", return_value="dashboard"),
        ):
            result, stderr = self.run_with_input(
                dashboard_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(collect.call_args.args[2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_inventory_reads_password_from_pipe(self):
        with (
            patch("bmc_cli.shutil.which", return_value="curl"),
            patch("bmc_cli.Redfish") as client,
            patch(
                "bmc_cli.collect_inventory",
                return_value={
                    "inventory": [],
                    "diagnostics": {},
                    "unavailable": False,
                },
            ),
            patch("bmc_cli.render_inventory", return_value="inventory"),
        ):
            result, stderr = self.run_with_input(
                inventory_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(client.call_args.args[2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_sensor_reads_password_from_pipe(self):
        with (
            patch("bmc_cli.shutil.which", return_value="ipmi-sensors"),
            patch("bmc_cli.freeipmi_session") as session,
            patch("bmc_cli.parse_sensor_details", return_value=[]),
        ):
            result, stderr = self.run_with_input(
                sensor_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(session.call_args.args[2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_dashboard_still_uses_hidden_prompt_by_default(self):
        with (
            patch("sys.stdin", io.StringIO("127.0.0.1\noperator\n")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
            patch(
                "bmc_cli.getpass.getpass", return_value="example-password"
            ) as getpass,
            patch(
                "bmc_cli.collect",
                return_value={"unavailable": False, "diagnostics": {}},
            ),
            patch("bmc_cli.render_dashboard", return_value="dashboard"),
        ):
            self.assertEqual(dashboard_main([]), 0)
        getpass.assert_called_once_with("Password: ")


class BmcDashboardFallbackTests(TestCase):
    def collect_with_failed_ipmi_lan(self, network):
        def network_section(section):
            if section == "Lan_Conf":
                raise QueryError("ipmi-config: exit status 1")
            return ""

        with (
            patch("bmc_cli.shutil.which", return_value="bmc-info"),
            patch("bmc_cli.freeipmi_session") as session,
            patch("bmc_cli.Redfish") as redfish,
            patch(
                "bmc_cli.parse_lan",
                side_effect=AssertionError("No IPv4 LAN data to parse"),
            ),
        ):
            ipmi = session.return_value.__enter__.return_value
            ipmi.read.return_value = "Firmware Revision: 1.00"
            ipmi.network_section.side_effect = network_section
            ipmi.sensors.return_value = [{"name": "CPU temp"}]
            ipmi.events.return_value = {"free_space_percent": 0.0}
            redfish.return_value.manager.return_value = {
                "FirmwareVersion": "1.00.17",
            }
            redfish.return_value.network.return_value = network
            return collect("192.0.2.1", "operator", "example-password")

    def test_ipmi_failure_recovered_by_redfish_without_build_time(self):
        result = self.collect_with_failed_ipmi_lan(
            {
                "mac_address": "00:00:00:00:00:00",
                "ipv4_mode": "DHCP",
                "ipv4_address": "192.0.2.1",
                "ipv6_mode": "SLAAC",
                "ipv6_address": ["fe80::1"],
            }
        )
        self.assertEqual(result["unavailable"], [])
        self.assertEqual(result["firmware"]["build_time"], None)
        self.assertEqual(
            result["diagnostics"],
            {"ipmi-config IPv4": "ipmi-config: exit status 1"},
        )

    def test_required_network_data_still_fails_without_fallback(self):
        result = self.collect_with_failed_ipmi_lan({})
        self.assertIn("network.ipv4_address", result["unavailable"])
        self.assertNotIn("firmware.build_time", result["unavailable"])

    def test_recovered_ipmi_failure_is_not_displayed(self):
        stderr = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(stderr),
            patch(
                "bmc_cli.collect",
                return_value={
                    "unavailable": [],
                    "sources": {
                        "network.ipv4_address": "Redfish EthernetInterface"
                    },
                    "diagnostics": {
                        "ipmi-config IPv4": "ipmi-config: exit status 1"
                    },
                },
            ),
            patch("bmc_cli.render_dashboard", return_value="Dashboard"),
        ):
            status = dashboard_main(["--password-stdin"])
        self.assertEqual(status, 0)
        self.assertNotIn("Network:", stderr.getvalue())
        self.assertNotIn("ipmi-config", stderr.getvalue())
        self.assertNotIn("exit status 1", stderr.getvalue())

    def test_unrecovered_ipmi_failure_keeps_diagnostic(self):
        stderr = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n")),
            redirect_stdout(io.StringIO()),
            redirect_stderr(stderr),
            patch(
                "bmc_cli.collect",
                return_value={
                    "unavailable": ["network.ipv4_address"],
                    "sources": {},
                    "diagnostics": {
                        "ipmi-config IPv4": "ipmi-config: exit status 1"
                    },
                },
            ),
            patch("bmc_cli.render_dashboard", return_value="Dashboard"),
        ):
            status = dashboard_main(["--password-stdin"])
        self.assertEqual(status, 1)
        self.assertIn(
            "ipmi-config IPv4: ipmi-config: exit status 1",
            stderr.getvalue(),
        )
