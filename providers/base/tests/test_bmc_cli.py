import hashlib
import io
import json
import os
import stat
import subprocess
import tempfile
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import bmc_cli
from bmc_cli import (
    QueryError,
    Redfish,
    certificate_file,
    collect,
    command,
    curl_config,
    dashboard_main,
    freeipmi_session,
    inventory_main,
    ipv6_mode,
    main as bmc_main,
    parse_lan,
    parse_sensor_details,
    parse_sensors,
    peer_certificate,
    redfish_path,
    render_dashboard,
    sel_summary,
    sensor_main,
    validate_tls_name,
    verified_pem,
)


class BmcCommandTests(TestCase):
    def test_command_uses_python_36_compatible_capture_arguments(self):
        with patch(
            "bmc_cli.subprocess.run",
            return_value=SimpleNamespace(
                returncode=0, stdout="ok\n", stderr=""
            ),
        ) as run:
            self.assertEqual(command(["bmc-info"], secret="secret\n"), "ok\n")
        self.assertEqual(run.call_args[1]["input"], "secret\n")
        self.assertEqual(run.call_args[1]["stdout"], subprocess.PIPE)
        self.assertEqual(run.call_args[1]["stderr"], subprocess.PIPE)
        self.assertTrue(run.call_args[1]["check"])
        self.assertTrue(run.call_args[1]["universal_newlines"])
        self.assertNotIn("capture_output", run.call_args[1])
        self.assertNotIn("text", run.call_args[1])

    def test_freeipmi_credentials_stay_in_unlinked_memory_file(self):
        with freeipmi_session("192.0.2.1", "operator", "secret") as session:
            path = os.readlink(f"/proc/self/fd/{session.fd}")
            self.assertTrue(path.startswith("/dev/shm/"), path)
            self.assertIn("(deleted)", path)
            self.assertEqual(stat.S_IMODE(os.fstat(session.fd).st_mode), 0o600)
            os.lseek(session.fd, 0, os.SEEK_SET)
            self.assertEqual(
                os.read(session.fd, 100),
                b"username operator\npassword secret\n",
            )
            fd = session.fd
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_command_reports_rejected_credentials_and_tls_errors(self):
        for argv, status, message, reason in (
            (["bmc-info"], 1, "password invalid", "credentials rejected"),
            (["curl"], 60, "certificate error", "TLS certificate"),
            (["curl"], 22, "HTTP error", "HTTP request rejected"),
        ):
            with self.subTest(argv=argv, status=status):
                with patch(
                    "bmc_cli.subprocess.run",
                    side_effect=subprocess.CalledProcessError(
                        status, argv, output="", stderr=message
                    ),
                ):
                    with self.assertRaisesRegex(QueryError, reason) as error:
                        command(argv)
                self.assertIn(message, str(error.exception))
        with patch(
            "bmc_cli.subprocess.run",
            side_effect=subprocess.TimeoutExpired("bmc-info", 1),
        ):
            with self.assertRaisesRegex(QueryError, "timed out"):
                command(["bmc-info"])
        with patch(
            "bmc_cli.subprocess.run",
            side_effect=FileNotFoundError("missing"),
        ):
            with self.assertRaisesRegex(QueryError, "not installed"):
                command(["bmc-info"])
        with patch(
            "bmc_cli.subprocess.run",
            side_effect=subprocess.CalledProcessError(
                1, ["bmc-info"], output="", stderr="insufficient privilege"
            ),
        ):
            with self.assertRaisesRegex(QueryError, "insufficient privilege"):
                command(["bmc-info"])
        with patch(
            "bmc_cli.subprocess.run",
            side_effect=OSError(13, "permission denied"),
        ):
            with self.assertRaisesRegex(QueryError, "permission denied"):
                command(["bmc-info"])

    def test_freeipmi_uses_config_fd_without_exposing_credentials_in_argv(
        self,
    ):
        with freeipmi_session("2001:db8::1", "operator", "secret") as session:
            with patch("bmc_cli.command", return_value="OK") as request:
                self.assertEqual(session.network_section("Lan_Conf"), "OK")
            argv = request.call_args[0][0]
            self.assertIn("--hostname=[2001:db8::1]", argv)
            self.assertIn(f"--config-file=/proc/self/fd/{session.fd}", argv)
            self.assertNotIn("secret", " ".join(argv))
            self.assertEqual(request.call_args[1]["fds"], (session.fd,))
        with self.assertRaisesRegex(QueryError, "unsupported FreeIPMI"):
            with freeipmi_session("192.0.2.1", "bad#user", "secret"):
                pass

    def test_freeipmi_event_read_checks_snapshot_consistency(self):
        state = (
            "Number of Log Entries: 0\n"
            "Free Space Remaining: 128 bytes\n"
            "Recent Addition Timestamp: 2020\n"
            "Recent Erase Timestamp: 2019\n"
        )
        with freeipmi_session("192.0.2.1", "operator", "secret") as session:
            with patch(
                "bmc_cli.command",
                side_effect=[state, "No SEL entries\n", state],
            ) as request:
                events = session.events()
            self.assertEqual(events["record_count"], 0)
            self.assertEqual(request.call_count, 3)
            self.assertEqual(request.call_args_list[1][1]["timeout"], 180)
            self.assertIn(
                "--comma-separated-output", request.call_args_list[1][0][0]
            )

    def test_freeipmi_sensor_read_requests_csv(self):
        output = "ID,Name,State,Reading,Units,Event\n1,CPU,Nominal,42,C,N/A\n"
        with freeipmi_session("192.0.2.1", "operator", "secret") as session:
            with patch("bmc_cli.command", return_value=output) as request:
                self.assertEqual(session.sensors()[0]["name"], "CPU")
        self.assertIn("--comma-separated-output", request.call_args[0][0])


class BmcFingerprintTests(TestCase):
    def test_dashboard_formats_fingerprint_without_new_bytes_hex_arguments(
        self,
    ):
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("192.0.2.1\n")))
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(io.StringIO()))
            peer = stack.enter_context(
                patch("bmc_cli.peer_certificate", return_value=b"certificate")
            )
            self.assertEqual(dashboard_main(["--show-fingerprint"]), 0)
        expected = ":".join(
            "{:02X}".format(byte)
            for byte in hashlib.sha256(b"certificate").digest()
        )
        self.assertIn("sha256 Fingerprint=" + expected, output.getvalue())
        peer.assert_called_once_with("192.0.2.1", None)


class BmcProtocolTests(TestCase):
    def test_dashboard_formats_populated_and_missing_sections(self):
        result = {
            "firmware": {"version": "1.2", "build_time": None},
            "network": {
                "mac_address": "00:11:22:33:44:55",
                "ipv4_mode": "DHCP",
                "ipv4_address": "192.0.2.1",
                "ipv6_mode": "Static",
                "ipv6_address": ["2001:db8::1", "fe80::1"],
            },
            "sensors": [
                {
                    "state": "Nominal",
                    "name": "CPU Temperature",
                    "reading": "45",
                    "unit": "C",
                }
            ],
            "event_log": {
                "dashboard_share_percent": {"CPU Temperature": 25.0},
                "free_space_percent": 75.0,
            },
        }
        rendered = render_dashboard(result)
        for value in (
            "Firmware version:",
            "V4 Network Mode:",
            "2001:db8::1, fe80::1",
            "CPU Temperature",
            "45 C",
            "CPU Temperature (25.00%)",
            "Free Space (75.00%)",
        ):
            with self.subTest(value=value):
                self.assertIn(value, rendered)
        result["sensors"] = None
        result["event_log"] = None
        self.assertIn(
            "Sensor Monitoring\n  Information Not Available",
            render_dashboard(result),
        )
        self.assertIn(
            "Event Log\n  Information Not Available",
            render_dashboard(result),
        )

    def test_ipmi_lan_selects_target_channel_and_ipv6_addresses(self):
        output = (
            "Section Lan_Conf\n"
            "IP_Address 192.0.2.1\n"
            "IP_Address_Source Use_DHCP\n"
            "MAC_Address 00:11:22:33:44:55\n"
            "EndSection\n"
            "Section Lan6_Conf\n"
            "IPv6_Static_Address_1 2001:db8::1\n"
            "IPv6_Dynamic_Address_2 ::\n"
            "EndSection\n"
            "Section Lan_Conf_Channel_2\n"
            "IP_Address 192.0.2.2\n"
            "EndSection\n"
        )
        network = parse_lan(output, "192.0.2.1")
        self.assertEqual(network["ipv4_mode"], "DHCP")
        self.assertEqual(network["ipv6_address"], ["2001:db8::1"])
        self.assertEqual(
            parse_lan(output, "2001:db8::1")["ipv4_address"], "192.0.2.1"
        )
        with self.assertRaisesRegex(QueryError, "unique IPMI LAN channel"):
            parse_lan(output, "192.0.2.3")
        ambiguous = output.replace(
            "IP_Address 192.0.2.2", "IP_Address 192.0.2.1"
        )
        with self.assertRaisesRegex(QueryError, "unique IPMI LAN channel"):
            parse_lan(ambiguous, "192.0.2.1")

    def test_sensors_require_complete_table_and_preserve_event_readings(self):
        output = (
            "ID,Name,State,Reading,Units,Event\n"
            '1,"Chassis, Intrusion",Nominal,N/A,N/A,0x0001\n'
        )
        sensors = parse_sensors(output)
        self.assertEqual(sensors[0]["reading"], "0x0001")
        self.assertEqual(sensors[0]["name"], "Chassis, Intrusion")
        with self.assertRaisesRegex(QueryError, "Missing FreeIPMI column"):
            parse_sensors("ID,Name\n1,Chassis Intrusion\n")
        with self.assertRaisesRegex(QueryError, "Incomplete"):
            parse_sensors(output + "2,missing fields\n")
        with self.assertRaisesRegex(QueryError, "Incomplete"):
            parse_sensors(
                output + '1,"Duplicate, Intrusion",Nominal,N/A,N/A,0x0001\n'
            )
        with self.assertRaisesRegex(QueryError, "No complete sensor list"):
            parse_sensors("ID,Name,State,Reading,Units,Event\n")

    def test_sensor_detail_thresholds_are_named(self):
        output = (
            "ID,Name,Type,State,Reading,Units,Event,"
            "Lower NR,Lower C,Lower NC,Upper NC,Upper C,Upper NR\n"
            "1,CPU,Temperature,Nominal,50,C,N/A,"
            "10,20,30,70,80,90\n"
        )
        sensor = parse_sensor_details(output)[0]
        self.assertEqual(sensor["thresholds"]["upper_critical"], "80")
        self.assertEqual(sensor["thresholds"]["lower_non_critical"], "30")
        self.assertNotIn("upper_critical", sensor)

    def test_sel_snapshot_rejects_changes_and_missing_entries(self):
        state = (
            "Number of Log Entries: 2\n"
            "Free Space Remaining: 32 bytes\n"
            "Recent Addition Timestamp: 2020\n"
            "Recent Erase Timestamp: 2019\n"
        )
        summary = sel_summary(
            state, 'ID,Name\n1,"CPU, A"\n2,"CPU, A"\n', state
        )
        self.assertEqual(summary["event_share_percent"], {"CPU, A": 100.0})
        self.assertEqual(summary["free_space_percent"], 50.0)
        with self.assertRaisesRegex(QueryError, "changed"):
            sel_summary(
                state,
                "ID,Name\n1,CPU\n2,CPU\n",
                state.replace("Timestamp: 2020", "Timestamp: 2021"),
            )
        with self.assertRaisesRegex(QueryError, "incomplete"):
            sel_summary(state, "ID,Name\n1,CPU\n", state)
        with self.assertRaisesRegex(QueryError, "count unavailable"):
            sel_summary(
                state.replace("Entries: 2", "Entries: unavailable"),
                "ID,Name\n1,CPU\n2,CPU\n",
                state.replace("Entries: 2", "Entries: unavailable"),
            )
        empty = state.replace("Entries: 2", "Entries: 0").replace(
            "32 bytes", "65535 bytes"
        )
        summary = sel_summary(empty, "No SEL entries\n", empty)
        self.assertEqual(summary["record_count"], 0)
        self.assertIsNone(summary["free_space_percent"])

    def test_redfish_paths_reject_cross_origin_and_navigation(self):
        for path in (
            "https://example.com/redfish/v1/",
            "/redfish/v1/Systems/../Managers",
            "/redfish/v1/Systems?next=1",
        ):
            with self.subTest(path=path):
                with self.assertRaises(QueryError):
                    redfish_path(path)
        self.assertEqual(
            redfish_path("/redfish/v1/Systems?$skip=1", allow_query=True),
            "/redfish/v1/Systems?$skip=1",
        )

    def test_redfish_get_passes_credentials_only_via_stdin(self):
        client = Redfish(
            "192.0.2.1", "operator", "secret", None, "bmc.example.test"
        )
        with patch(
            "bmc_cli.command", return_value='{"Name":"BMC"}'
        ) as request:
            result = client.get("/redfish/v1/Managers")
        self.assertEqual(result["Name"], "BMC")
        argv = request.call_args[0][0]
        self.assertIn("--resolve", argv)
        self.assertIn("bmc.example.test:443:192.0.2.1", argv)
        self.assertNotIn("secret", " ".join(argv))
        self.assertEqual(
            request.call_args[1]["secret"], 'user = "operator:secret"\n'
        )
        with patch("bmc_cli.command") as request:
            with self.assertRaises(QueryError):
                client.get("/redfish/v1/../../etc/passwd")
        request.assert_not_called()

    def test_redfish_get_rejects_malformed_and_nonobject_responses(self):
        client = Redfish("192.0.2.1", "operator", "secret", None)
        for data, reason in (
            ("not JSON", "valid JSON"),
            ('["unexpected"]', "Unexpected Redfish response"),
        ):
            with self.subTest(data=data):
                with patch("bmc_cli.command", return_value=data):
                    with self.assertRaisesRegex(QueryError, reason):
                        client.get("/redfish/v1/")
        client = Redfish("192.0.2.1", "operator", "secret", "/tmp/bmc-ca.pem")
        with patch("bmc_cli.command", return_value="{}") as request:
            self.assertEqual(client.get("/redfish/v1/"), {})
        self.assertIn("--cacert", request.call_args[0][0])
        self.assertIn("/tmp/bmc-ca.pem", request.call_args[0][0])

    def test_redfish_network_selects_target_and_reports_ipv6_mode(self):
        client = Redfish("192.0.2.1", "operator", "secret", None)
        interfaces = [
            {
                "InterfaceEnabled": False,
                "IPv4Addresses": [{"Address": "192.0.2.1"}],
            },
            {
                "MACAddress": "00:11:22:33:44:55",
                "IPv4Addresses": [
                    {"Address": "192.0.2.1", "AddressOrigin": "DHCP"},
                ],
                "IPv6Addresses": [
                    {"Address": "fe80::1", "AddressOrigin": "LinkLocal"},
                    {"Address": "2001:db8::1", "AddressOrigin": "Static"},
                ],
            },
        ]
        manager = {
            "EthernetInterfaces": {
                "@odata.id": "/redfish/v1/Managers/1/EthernetInterfaces"
            }
        }
        with patch.object(client, "members", return_value=interfaces):
            network = client.network(manager)
        self.assertEqual(network["ipv4_address"], "192.0.2.1")
        self.assertEqual(network["ipv6_mode"], "Static")
        self.assertEqual(network["ipv6_address"], ["fe80::1", "2001:db8::1"])
        self.assertEqual(
            ipv6_mode([{"Address": "fe80::1", "AddressOrigin": "LinkLocal"}]),
            None,
        )
        with patch.object(client, "members", return_value=interfaces[1:] * 2):
            with self.assertRaisesRegex(QueryError, "unique Redfish"):
                client.network(manager)

    def test_redfish_network_matches_ipv6_target_and_dhcp_mode(self):
        client = Redfish("2001:db8::1", "operator", "secret", None)
        nic = {
            "IPv4Addresses": [
                {"Address": "192.0.2.1", "AddressOrigin": "Static"}
            ],
            "IPv6Addresses": [
                {"Address": "2001:db8::1", "AddressOrigin": "DHCPv6"}
            ],
            "DHCPv6": {"OperatingMode": "Stateful"},
        }
        with patch.object(client, "members", return_value=[nic]):
            network = client.network(
                {"EthernetInterfaces": {"@odata.id": "/redfish/v1/NICs"}}
            )
        self.assertEqual(network["ipv4_address"], "192.0.2.1")
        self.assertEqual(network["ipv6_mode"], "DHCPv6 (Stateful)")
        self.assertEqual(network["ipv6_address"], ["2001:db8::1"])

    def test_redfish_manager_rejects_multiple_controller_candidates(self):
        client = Redfish("192.0.2.1", "operator", "secret", None)
        with patch.object(
            client,
            "get",
            side_effect=[
                {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
                {"Id": "1", "ManagerType": "BMC"},
            ],
        ):
            self.assertEqual(client.manager()["Id"], "1")
        with patch.object(
            client,
            "get",
            side_effect=[
                {
                    "Members": [
                        {"@odata.id": "/redfish/v1/Managers/1"},
                        {"@odata.id": "/redfish/v1/Managers/2"},
                    ]
                },
                {"Id": "1", "ManagerType": "BMC"},
                {"Id": "2", "ManagerType": "BMC"},
            ],
        ):
            with self.assertRaisesRegex(QueryError, "unique"):
                client.manager()
        with patch.object(
            client,
            "get",
            side_effect=[
                {"Members": [{"@odata.id": "/redfish/v1/Managers/1"}]},
                {"Id": "1"},
            ],
        ):
            self.assertEqual(client.manager()["Id"], "1")

    def test_redfish_manager_rejects_paginated_or_empty_collections(self):
        client = Redfish("192.0.2.1", "operator", "secret", None)
        for collection in (
            {"Members": []},
            {
                "Members": [{"@odata.id": "/redfish/v1/Managers/1"}],
                "Members@odata.nextLink": "/redfish/v1/Managers?$skip=1",
            },
        ):
            with self.subTest(collection=collection):
                with patch.object(client, "get", return_value=collection):
                    with self.assertRaisesRegex(QueryError, "collection"):
                        client.manager()

    def test_verified_fingerprint_certificate_is_removed_after_use(self):
        with ExitStack() as cleanup:
            with patch(
                "bmc_cli.verified_pem", return_value="PEM certificate\n"
            ):
                path = certificate_file(
                    cleanup, "192.0.2.1", None, "fingerprint"
                )
            self.assertEqual(Path(path).read_text(), "PEM certificate\n")
        self.assertFalse(Path(path).exists())

    def test_certificate_fetch_uses_no_credentials_and_reports_socket_error(
        self,
    ):
        with ExitStack() as stack:
            socket = stack.enter_context(
                patch("bmc_cli.socket.create_connection")
            )
            ssl_context = stack.enter_context(patch("bmc_cli.ssl.SSLContext"))
            tls = ssl_context.return_value.wrap_socket.return_value
            tls.__enter__.return_value.getpeercert.return_value = b"cert"
            self.assertEqual(
                peer_certificate("192.0.2.1", "bmc.example.test"), b"cert"
            )
        socket.assert_called_once_with(("192.0.2.1", 443), timeout=10)
        ssl_context.return_value.wrap_socket.assert_called_once_with(
            socket.return_value.__enter__.return_value,
            server_hostname="bmc.example.test",
        )
        with patch(
            "bmc_cli.socket.create_connection",
            side_effect=OSError("offline"),
        ) as connection:
            with self.assertRaisesRegex(
                QueryError, "Unable to read BMC TLS certificate"
            ):
                peer_certificate("192.0.2.1", "bmc.example.test")
        connection.assert_called_once_with(("192.0.2.1", 443), timeout=10)
        with ExitStack() as stack:
            stack.enter_context(patch("bmc_cli.socket.create_connection"))
            ssl_context = stack.enter_context(patch("bmc_cli.ssl.SSLContext"))
            tls = ssl_context.return_value.wrap_socket.return_value
            tls.__enter__.return_value.getpeercert.return_value = None
            with self.assertRaisesRegex(QueryError, "no TLS certificate"):
                peer_certificate("192.0.2.1", "bmc.example.test")
        with patch("bmc_cli.peer_certificate") as peer:
            with self.assertRaisesRegex(QueryError, "Expected a SHA-256"):
                verified_pem("192.0.2.1", None, "invalid fingerprint")
        peer.assert_not_called()

    def test_curl_config_rejects_delimiters_and_control_characters(self):
        self.assertEqual(
            curl_config("operator", 'quote"\\'),
            'user = "operator:quote\\"\\\\"\n',
        )
        for user, password in (("bad:user", "secret"), ("ok", "line\nbreak")):
            with self.subTest(user=user, password=password):
                with self.assertRaisesRegex(QueryError, "unsupported"):
                    curl_config(user, password)

    def test_tls_name_rejects_invalid_hostnames_before_network_access(self):
        for name in ("bad/name", "-host.example", "name..example"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(QueryError, "DNS name"):
                    validate_tls_name(name)
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(redirect_stderr(stderr))
            certificate = stack.enter_context(
                patch("bmc_cli.peer_certificate")
            )
            self.assertEqual(dashboard_main(["--tls-name", "bad/name"]), 2)
        certificate.assert_not_called()
        self.assertIn("DNS name", stderr.getvalue())

    def test_fingerprint_mismatch_never_returns_a_trusted_certificate(self):
        digest = hashlib.sha256(b"certificate").hexdigest()
        with patch("bmc_cli.peer_certificate", return_value=b"certificate"):
            with patch(
                "bmc_cli.ssl.DER_cert_to_PEM_cert", return_value="PEM"
            ) as pem:
                self.assertEqual(
                    verified_pem("192.0.2.1", None, digest), "PEM"
                )
                with self.assertRaisesRegex(QueryError, "mismatch"):
                    verified_pem("192.0.2.1", None, "0" * 64)
        pem.assert_called_once_with(b"certificate")

    def test_bad_fingerprint_is_rejected_before_password_prompt(self):
        for handler in (dashboard_main, inventory_main):
            with self.subTest(handler=handler.__name__):
                stderr = io.StringIO()
                with ExitStack() as stack:
                    stack.enter_context(
                        patch("sys.stdin", io.StringIO("192.0.2.1\n"))
                    )
                    stack.enter_context(redirect_stdout(io.StringIO()))
                    stack.enter_context(redirect_stderr(stderr))
                    stack.enter_context(
                        patch("bmc_cli.shutil.which", return_value="curl")
                    )
                    stack.enter_context(
                        patch(
                            "bmc_cli.peer_certificate",
                            return_value=b"certificate",
                        )
                    )
                    self.assertEqual(
                        handler(["--certificate-sha256", "0" * 64]), 2
                    )
                self.assertIn("fingerprint mismatch", stderr.getvalue())
                self.assertNotIn("Username:", stderr.getvalue())


class BmcPasswordInputTests(TestCase):
    def run_with_input(self, command, argv, lines):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO(lines)))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch(
                    "bmc_cli.getpass.getpass",
                    side_effect=AssertionError("getpass requires a terminal"),
                )
            )
            status = command(argv)
        return status, stderr.getvalue()

    def test_dashboard_reads_password_from_pipe(self):
        with ExitStack() as stack:
            collect = stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={"unavailable": False, "diagnostics": {}},
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="dashboard")
            )
            result, stderr = self.run_with_input(
                dashboard_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(collect.call_args[0][2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_command_line_dispatches_dashboard_and_returns_its_status(self):
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(io.StringIO()))
            collect_job = stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={
                        "unavailable": [],
                        "diagnostics": {},
                        "sources": {},
                        "firmware": {"version": "1.2", "build_time": None},
                        "network": {},
                        "sensors": None,
                        "event_log": None,
                    },
                )
            )
            self.assertEqual(bmc_main(["dashboard", "--password-stdin"]), 0)
        self.assertIn("Firmware version:", output.getvalue())
        self.assertIn("1.2", output.getvalue())
        self.assertNotIn("pass", output.getvalue())
        self.assertEqual(collect_job.call_args[0][2], "pass")

    def test_inventory_reads_password_from_pipe(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            client = stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    return_value={
                        "inventory": [],
                        "diagnostics": {},
                        "unavailable": False,
                    },
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_inventory", return_value="inventory")
            )
            result, stderr = self.run_with_input(
                inventory_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(client.call_args[0][2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_inventory_can_emit_structured_json_without_exposing_password(
        self,
    ):
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\nuser\nsecret\n"))
            )
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    return_value={
                        "target": "192.0.2.1",
                        "source": "Redfish",
                        "inventory": {"System": [{"Name": "Server"}]},
                        "diagnostics": {},
                        "unavailable": [],
                    },
                )
            )
            self.assertEqual(inventory_main(["--password-stdin", "--json"]), 0)
        self.assertEqual(
            json.loads(output.getvalue())["inventory"]["System"],
            [{"Name": "Server"}],
        )
        self.assertNotIn("secret", output.getvalue())

    def test_sensor_reads_password_from_pipe(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="ipmi-sensors")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            stack.enter_context(
                patch("bmc_cli.parse_sensor_details", return_value=[])
            )
            result, stderr = self.run_with_input(
                sensor_main,
                ["--password-stdin"],
                "127.0.0.1\noperator\nexample-password\n",
            )
        self.assertEqual(result, 0)
        self.assertEqual(session.call_args[0][2], "example-password")
        self.assertIn(
            "BMC IP:\nUsername:\nPassword (input may be echoed):\n",
            stderr,
        )

    def test_dashboard_still_uses_hidden_prompt_by_default(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("127.0.0.1\noperator\n"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            getpass = stack.enter_context(
                patch(
                    "bmc_cli.getpass.getpass", return_value="example-password"
                )
            )
            stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={"unavailable": False, "diagnostics": {}},
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="dashboard")
            )
            self.assertEqual(dashboard_main([]), 0)
        getpass.assert_called_once_with("Password: ")

    def test_inventory_surfaces_errors_but_ignores_absent_optional_links(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    return_value={
                        "inventory": {},
                        "unavailable": ["System"],
                        "diagnostics": {
                            "Chassis Power": "No Redfish link exposed",
                            "Systems": "HTTP request rejected",
                        },
                    },
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_inventory", return_value="inventory")
            )
            self.assertEqual(inventory_main(["--password-stdin"]), 1)
        self.assertIn("Systems: HTTP request rejected", stderr.getvalue())
        self.assertNotIn("Chassis Power", stderr.getvalue())

    def test_sensor_reports_missing_freeipmi_tool(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value=None)
            )
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(sensor_main([]), 2)
        self.assertIn("ipmi-sensors not on PATH", stderr.getvalue())

    def test_inventory_and_sensor_failures_are_reported_to_tester(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value=None)
            )
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(inventory_main([]), 2)
        self.assertIn("curl not on PATH", stderr.getvalue())

        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    side_effect=QueryError("Redfish is unreachable"),
                )
            )
            status, diagnostic = self.run_with_input(
                inventory_main,
                ["--password-stdin"],
                "192.0.2.1\noperator\npass\n",
            )
        self.assertEqual(status, 2)
        self.assertIn("Redfish is unreachable", diagnostic)

        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="ipmi-sensors")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            ipmi = session.return_value.__enter__.return_value
            ipmi.sensor_output.return_value = "malformed sensor output"
            status, diagnostic = self.run_with_input(
                sensor_main,
                ["--password-stdin"],
                "192.0.2.1\noperator\npass\n",
            )
        self.assertEqual(status, 2)
        self.assertIn("Cannot collect BMC sensors", diagnostic)

    def test_sensor_cli_presents_parsed_readings_without_credential_echo(self):
        readings = (
            "ID,Name,Type,State,Reading,Units,Event,"
            "Lower NR,Lower C,Lower NC,Upper NC,Upper C,Upper NR\n"
            "1,CPU,Temperature,Nominal,50,C,N/A,"
            "10,20,30,70,80,90\n"
        )
        output = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(output))
            stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="ipmi-sensors")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            ipmi = session.return_value.__enter__.return_value
            ipmi.sensor_output.return_value = readings
            self.assertEqual(sensor_main(["--password-stdin"]), 0)
        self.assertIn('"name": "CPU"', output.getvalue())
        self.assertIn('"reading": "50"', output.getvalue())
        self.assertNotIn("pass", output.getvalue())


class BmcSavedCredentialsTests(TestCase):
    def setUp(self):
        self.fingerprint = hashlib.sha256(b"certificate").hexdigest()
        runtime = tempfile.TemporaryDirectory()
        self.addCleanup(runtime.cleanup)
        os.chmod(runtime.name, 0o700)
        environment = patch.dict(
            os.environ,
            {
                "XDG_RUNTIME_DIR": runtime.name,
                "PLAINBOX_SESSION_SHARE": (
                    "/var/tmp/checkbox-ng/sessions/"
                    "test.session/session-share"
                ),
            },
        )
        environment.start()
        self.addCleanup(environment.stop)

    def save(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "sys.stdin",
                    io.StringIO("192.0.2.1\noperator\npass\n"),
                )
            )
            peer = stack.enter_context(
                patch("bmc_cli.peer_certificate", return_value=b"certificate")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            output = stack.enter_context(redirect_stderr(io.StringIO()))
            result = bmc_main(
                [
                    "credentials",
                    "--password-stdin",
                    "--tls-name",
                    "megarac.com",
                ]
            )
            peer.assert_called_once_with("192.0.2.1", "megarac.com")
            self.assertIn("fingerprint:", output.getvalue())
            self.assertNotIn(
                "Enter the independently verified", output.getvalue()
            )
            return result

    def test_setup_passes_on_input_and_commands_reuse_without_prompting(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(
            bmc_cli.load_credentials(),
            ("192.0.2.1", "operator", "pass", self.fingerprint),
        )
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            collect = stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={"unavailable": False, "diagnostics": {}},
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="dashboard")
            )
            certificate = stack.enter_context(
                patch("bmc_cli.certificate_file", return_value="/trusted.pem")
            )
            self.assertEqual(
                dashboard_main(
                    ["--saved-credentials", "--tls-name", "megarac.com"]
                ),
                0,
            )
            certificate.assert_called_once()
            self.assertEqual(
                certificate.call_args[0][1:],
                ("192.0.2.1", "megarac.com", self.fingerprint),
            )
            self.assertEqual(
                collect.call_args[0][:3], ("192.0.2.1", "operator", "pass")
            )
            self.assertEqual(collect.call_args[0][3], "/trusted.pem")
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="ipmi-sensors")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            stack.enter_context(
                patch("bmc_cli.parse_sensor_details", return_value=[])
            )
            self.assertEqual(sensor_main(["--saved-credentials"]), 0)
            session.assert_called_once_with("192.0.2.1", "operator", "pass")

    def test_inventory_removes_credentials_even_when_collection_fails(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            stack.enter_context(
                patch("bmc_cli.certificate_file", return_value="/trusted.pem")
            )
            stack.enter_context(patch("bmc_cli.Redfish"))
            collect = stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    side_effect=QueryError("failed"),
                )
            )
            self.assertEqual(inventory_main(["--saved-credentials"]), 2)
            collect.assert_called_once()
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(QueryError, "credentials"):
            bmc_cli.load_credentials()

    def test_inventory_removes_credentials_after_success(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            certificate = stack.enter_context(
                patch("bmc_cli.certificate_file", return_value="/trusted.pem")
            )
            client = stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.collect_inventory",
                    return_value={
                        "inventory": {},
                        "unavailable": [],
                        "diagnostics": {},
                    },
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_inventory", return_value="inventory")
            )
            self.assertEqual(
                inventory_main(
                    ["--saved-credentials", "--tls-name", "megarac.com"]
                ),
                0,
            )
        certificate.assert_called_once()
        self.assertEqual(
            certificate.call_args[0][1:],
            ("192.0.2.1", "megarac.com", self.fingerprint),
        )
        self.assertEqual(
            client.call_args[0][:3], ("192.0.2.1", "operator", "pass")
        )
        self.assertEqual(client.call_args[0][3], "/trusted.pem")
        self.assertFalse(path.exists())

    def test_inventory_rejects_changed_certificate_without_sending_password(
        self,
    ):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            error = stack.enter_context(redirect_stderr(io.StringIO()))
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="curl")
            )
            stack.enter_context(
                patch(
                    "bmc_cli.peer_certificate",
                    return_value=b"different certificate",
                )
            )
            client = stack.enter_context(patch("bmc_cli.Redfish"))
            self.assertEqual(
                inventory_main(
                    ["--saved-credentials", "--tls-name", "megarac.com"]
                ),
                2,
            )
        self.assertIn("fingerprint mismatch", error.getvalue())
        client.assert_not_called()
        self.assertFalse(path.exists())

    def test_setup_pins_presented_certificate_without_extra_input(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "sys.stdin",
                    io.StringIO("192.0.2.1\noperator\npass\n"),
                )
            )
            stack.enter_context(
                patch("bmc_cli.peer_certificate", return_value=b"certificate")
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            error = stack.enter_context(redirect_stderr(io.StringIO()))
            self.assertEqual(bmc_main(["credentials", "--password-stdin"]), 0)
        self.assertIn("fingerprint:", error.getvalue())
        self.assertEqual(bmc_cli.load_credentials()[3], self.fingerprint)

    def test_setup_requires_certificate_before_saving_credentials(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(
                patch(
                    "bmc_cli.peer_certificate",
                    side_effect=QueryError("TLS unavailable"),
                )
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            self.assertEqual(bmc_main(["credentials", "--password-stdin"]), 2)
        self.assertFalse(bmc_cli.credential_cache_path().exists())

    def test_invalid_input_invalidates_previous_credentials(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("invalid\n")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(io.StringIO()))
            self.assertEqual(bmc_main(["credentials", "--password-stdin"]), 2)
        self.assertFalse(path.exists())

    def test_saved_credentials_are_bound_to_one_checkbox_session(self):
        self.assertEqual(self.save(), 0)
        with patch.dict(
            os.environ,
            {"PLAINBOX_SESSION_SHARE": "/var/tmp/checkbox-ng/another.session"},
        ):
            with self.assertRaisesRegex(QueryError, "unavailable"):
                bmc_cli.load_credentials()
        self.assertEqual(
            bmc_cli.load_credentials(),
            ("192.0.2.1", "operator", "pass", self.fingerprint),
        )

    def test_malformed_and_symlinked_cache_cannot_be_read(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        path.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(QueryError, "Cannot read"):
            bmc_cli.load_credentials()
        path.unlink()
        path.symlink_to("/dev/null")
        with self.assertRaisesRegex(QueryError, "Cannot read"):
            bmc_cli.load_credentials()

    def test_missing_or_unprotected_runtime_directory_fails_closed(self):
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            with self.assertRaisesRegex(QueryError, "runtime"):
                bmc_cli.credential_cache_path()
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/tmp"}):
            with self.assertRaisesRegex(QueryError, "Private"):
                bmc_cli.credential_cache_path()

    def test_expired_or_unprotected_cache_fails_closed(self):
        with patch("bmc_cli.time.time", return_value=100):
            self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        with patch("bmc_cli.time.time", return_value=100 + 60 * 60 * 3):
            with self.assertRaisesRegex(QueryError, "expired"):
                bmc_cli.load_credentials()
        self.assertFalse(path.exists())
        self.assertEqual(self.save(), 0)
        path.chmod(0o644)
        with self.assertRaisesRegex(QueryError, "permissions"):
            bmc_cli.load_credentials()

    def test_setup_rejects_credentials_too_large_for_cache(self):
        with self.assertRaisesRegex(QueryError, "too large"):
            bmc_cli.save_credentials(
                "192.0.2.1", "operator", "x" * 5000, self.fingerprint
            )
        self.assertFalse(bmc_cli.credential_cache_path().exists())

    def test_missing_fingerprint_is_not_accepted_from_saved_credentials(self):
        self.assertEqual(self.save(), 0)
        path = bmc_cli.credential_cache_path()
        data = json.loads(path.read_text())
        del data["fingerprint"]
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(QueryError, "invalid"):
            bmc_cli.load_credentials()


class BmcDashboardFallbackTests(TestCase):
    def test_ipmi_and_redfish_fill_complementary_dashboard_fields(self):
        lan = (
            "Section Lan_Conf\n"
            "IP_Address 192.0.2.1\n"
            "IP_Address_Source Use_DHCP\n"
            "MAC_Address 00:11:22:33:44:55\n"
            "EndSection\n"
        )
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="bmc-info")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            redfish = stack.enter_context(patch("bmc_cli.Redfish"))
            ipmi = session.return_value.__enter__.return_value
            ipmi.read.return_value = "Firmware Revision: 1.00"
            ipmi.network_section.side_effect = [lan, ""]
            ipmi.sensors.return_value = [{"name": "CPU"}]
            ipmi.events.return_value = {"free_space_percent": 50.0}
            redfish.return_value.manager.return_value = {
                "FirmwareVersion": "1.00.17",
                "BuildTime": "2026-01-01",
            }
            redfish.return_value.network.return_value = {
                "ipv6_mode": "SLAAC",
                "ipv6_address": ["2001:db8::1"],
            }
            result = collect("192.0.2.1", "operator", "secret")
        self.assertEqual(result["unavailable"], [])
        self.assertEqual(result["diagnostics"], {})
        self.assertEqual(result["firmware"]["version"], "1.00.17")
        self.assertEqual(
            result["sources"]["network.ipv4_address"], "ipmi-config"
        )
        self.assertEqual(
            result["sources"]["network.ipv6_address"],
            "Redfish EthernetInterface",
        )
        self.assertEqual(result["sensors"], [{"name": "CPU"}])

    def test_ipmi_only_reports_missing_tool_without_contacting_redfish(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value=None)
            )
            redfish = stack.enter_context(patch("bmc_cli.Redfish"))
            result = collect("192.0.2.1", "operator", "secret", ipmi_only=True)
        redfish.assert_not_called()
        self.assertIn("FreeIPMI", result["diagnostics"])
        self.assertIn("sensors", result["unavailable"])
        self.assertIn("event_log", result["unavailable"])

    def test_ipmi_rejected_credentials_do_not_prevent_redfish_fallback(self):
        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="bmc-info")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            redfish = stack.enter_context(patch("bmc_cli.Redfish"))
            ipmi = session.return_value.__enter__.return_value
            ipmi.read.side_effect = QueryError(
                "bmc-info: credentials rejected"
            )
            redfish.return_value.manager.return_value = {
                "FirmwareVersion": "1.00.17"
            }
            redfish.return_value.network.return_value = {
                "mac_address": "00:11:22:33:44:55",
                "ipv4_mode": "Static",
                "ipv4_address": "192.0.2.1",
                "ipv6_mode": "SLAAC",
                "ipv6_address": ["2001:db8::1"],
            }
            result = collect("192.0.2.1", "operator", "secret")
        ipmi.network_section.assert_not_called()
        ipmi.sensors.assert_not_called()
        self.assertEqual(
            result["diagnostics"]["bmc-info"],
            "bmc-info: credentials rejected",
        )
        self.assertEqual(result["firmware"]["version"], "1.00.17")
        self.assertIn("sensors", result["unavailable"])

    def collect_with_failed_ipmi_lan(self, network):
        def network_section(section):
            if section == "Lan_Conf":
                raise QueryError("ipmi-config: exit status 1")
            return ""

        with ExitStack() as stack:
            stack.enter_context(
                patch("bmc_cli.shutil.which", return_value="bmc-info")
            )
            session = stack.enter_context(patch("bmc_cli.freeipmi_session"))
            redfish = stack.enter_context(patch("bmc_cli.Redfish"))
            stack.enter_context(
                patch(
                    "bmc_cli.parse_lan",
                    side_effect=AssertionError("No IPv4 LAN data to parse"),
                )
            )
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
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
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
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="Dashboard")
            )
            status = dashboard_main(["--password-stdin"])
        self.assertEqual(status, 0)
        self.assertNotIn("Network:", stderr.getvalue())
        self.assertNotIn("ipmi-config", stderr.getvalue())
        self.assertNotIn("exit status 1", stderr.getvalue())

    def test_unrecovered_ipmi_failure_keeps_diagnostic(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={
                        "unavailable": ["network.ipv4_address"],
                        "sources": {},
                        "diagnostics": {
                            "ipmi-config IPv4": "ipmi-config: exit status 1"
                        },
                    },
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="Dashboard")
            )
            status = dashboard_main(["--password-stdin"])
        self.assertEqual(status, 1)
        self.assertIn(
            "ipmi-config IPv4: ipmi-config: exit status 1",
            stderr.getvalue(),
        )

    def test_dashboard_reports_invalid_ip_without_running_queries(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch("sys.stdin", io.StringIO("invalid\n")))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            collect_job = stack.enter_context(patch("bmc_cli.collect"))
            self.assertEqual(dashboard_main(["--password-stdin"]), 2)
        collect_job.assert_not_called()
        self.assertIn("Cannot collect BMC data", stderr.getvalue())

    def test_dashboard_reports_nonblocking_diagnostics_as_warning(self):
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(
                patch("sys.stdin", io.StringIO("192.0.2.1\noperator\npass\n"))
            )
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(stderr))
            stack.enter_context(
                patch(
                    "bmc_cli.collect",
                    return_value={
                        "unavailable": [],
                        "sources": {},
                        "diagnostics": {
                            "ipmi-sensors": "not supported by this BMC"
                        },
                    },
                )
            )
            stack.enter_context(
                patch("bmc_cli.render_dashboard", return_value="dashboard")
            )
            self.assertEqual(dashboard_main(["--password-stdin"]), 0)
        self.assertIn(
            "Warning: ipmi-sensors: not supported by this BMC",
            stderr.getvalue(),
        )
