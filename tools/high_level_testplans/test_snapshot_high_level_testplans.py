import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

import snapshot_high_level_testplans as shlt


class Normalize(unittest.TestCase):
    def test_array_order_is_ignored(self):
        a = [{"id": "a", "environ": ["X", "Y"]}, {"id": "b"}]
        b = [{"id": "b"}, {"environ": ["Y", "X"], "id": "a"}]
        self.assertEqual(shlt.normalize(a), shlt.normalize(b))

    def test_content_change_is_kept(self):
        a = [{"id": "a", "command": "true"}]
        b = [{"id": "a", "command": "false"}]
        self.assertNotEqual(shlt.normalize(a), shlt.normalize(b))


class Main(unittest.TestCase):
    @patch("snapshot_high_level_testplans.subprocess.run")
    def test_writes_normalized_snapshot(self, mock_run):
        plan = "com.canonical.certification::sru"
        mock_run.side_effect = [
            Mock(stdout=json.dumps([{"unit": "test plan", "name": plan}])),
            Mock(stdout=json.dumps([{"id": "b"}, {"id": "a"}])),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            output = os.path.join(tmp, "snapshot.json")
            with redirect_stdout(io.StringIO()):
                shlt.main([output])
            with open(output) as fp:
                snapshot = json.load(fp)
        self.assertEqual(snapshot, {plan: [{"id": "a"}, {"id": "b"}]})

    @patch("snapshot_high_level_testplans.subprocess.run")
    def test_expand_failure_reports_stderr(self, mock_run):
        mock_run.side_effect = subprocess.CalledProcessError(
            1, "checkbox-cli", stderr="FileExistsError: boom"
        )
        with self.assertRaisesRegex(
            RuntimeError, r"(?s)plan-x.*FileExistsError"
        ):
            shlt.expand_testplan("plan-x")


class ListTestplans(unittest.TestCase):
    @patch("snapshot_high_level_testplans.subprocess.run")
    def test_only_watched_plans(self, mock_run):
        names = [
            "com.canonical.certification::sru",
            "com.canonical.certification::sru-rt",
            "com.canonical.certification::client-cert-iot-x",
            "com.canonical.certification::stress-pm",
            "other.namespace::client-cert-desktop",
        ]
        mock_run.return_value.stdout = json.dumps(
            [{"unit": "test plan", "name": name} for name in names]
        )
        self.assertEqual(
            shlt.list_high_level_testplans(),
            [
                "com.canonical.certification::client-cert-iot-x",
                "com.canonical.certification::sru",
            ],
        )
