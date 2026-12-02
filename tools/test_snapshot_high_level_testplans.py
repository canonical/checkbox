import json
import unittest
from unittest.mock import patch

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
