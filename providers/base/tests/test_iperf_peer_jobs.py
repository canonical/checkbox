# Copyright 2026 Canonical Ltd.
# SPDX-License-Identifier: GPL-3.0-only
"""Check peer-job inputs and helper invocation without sending traffic."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml

SOURCE = (
    Path(__file__).resolve().parents[1] / "units/ethernet/peer-traffic.yaml"
)
ENV = {
    "TEST_INTERFACE_IPERF": "testvlan",
    "TEST_TARGET_IPERF": "192.0.2.20",
    "IPERF_RUNTIME": "10",
    "IPERF_TCP_FAIL_THRESHOLD": "80",
}


class PeerTrafficJobTests(unittest.TestCase):
    jobs: "list[dict[str, object]]" = []

    def setUp(self) -> None:
        self.jobs = list(yaml.safe_load_all(SOURCE.read_text()))

    def invoke(
        self,
        job: "dict[str, object]",
        env: "dict[str, str]",
        helper_exit: int = 0,
    ) -> "subprocess.CompletedProcess[str]":
        # Shell functions stand in for the tools: only "testvlan" exists,
        # and network.py prints its arguments instead of sending traffic.
        stub = (
            'ip() { test "$4" = testvlan; }\n'
            "network.py() { printf '%%s\\n' \"$@\"; return %s; }\n"
            % helper_exit
        )
        return subprocess.run(
            ["bash", "-c", stub + str(job["command"])],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=5,
            env=dict(os.environ, **env),
        )

    def test_job_ids(self) -> None:
        self.assertEqual(
            [job["id"] for job in self.jobs],
            [
                "ethernet/iperf3-peer-tcp-forward",
                "ethernet/iperf3-peer-tcp-reverse",
            ],
        )

    def test_each_job_passes_explicit_inputs_and_preserves_other_interfaces(
        self,
    ) -> None:
        for job in self.jobs:
            with self.subTest(job=job["id"]):
                result = self.invoke(job, ENV)
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = [
                    "test",
                    "-i",
                    "testvlan",
                    "-t",
                    "iperf",
                    "-3",
                    "--target",
                    "192.0.2.20",
                    "--runtime",
                    "10",
                    "--fail-threshold",
                    "80",
                    "--num-threads",
                    "1",
                    "--dont-toggle-ifaces",
                ]
                if str(job["id"]).endswith("reverse"):
                    expected.append("--reverse")
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_missing_input_prevents_helper_execution(self) -> None:
        for job in self.jobs:
            for name in ENV:
                with self.subTest(job=job["id"], missing=name):
                    result = self.invoke(job, dict(ENV, **{name: ""}))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")

    def test_invalid_input_prevents_helper_execution(
        self,
    ) -> None:
        for job in self.jobs:
            for name, values in (
                ("TEST_INTERFACE_IPERF", ("nosuchif",)),
                (
                    "TEST_TARGET_IPERF",
                    ("bad", "192.0.2", "192.0.2.256", "2001:db8::1"),
                ),
                ("IPERF_RUNTIME", ("0", "-1", "bad")),
                ("IPERF_TCP_FAIL_THRESHOLD", ("-1", "101", "bad")),
            ):
                for value in values:
                    with self.subTest(job=job["id"], name=name, value=value):
                        result = self.invoke(job, dict(ENV, **{name: value}))
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(result.stdout, "")

    def test_helper_failure_is_the_job_failure(self) -> None:
        for job in self.jobs:
            with self.subTest(job=job["id"]):
                self.assertEqual(self.invoke(job, ENV, 30).returncode, 30)

    @unittest.skipUnless(shutil.which("shellcheck"), "ShellCheck unavailable")
    def test_inline_commands_pass_shellcheck(self) -> None:
        for job in self.jobs:
            with self.subTest(job=job["id"]):
                result = subprocess.run(
                    ["shellcheck", "--shell=bash", "-"],
                    input=str(job["command"]),
                    stdout=subprocess.PIPE,
                    universal_newlines=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stdout)
