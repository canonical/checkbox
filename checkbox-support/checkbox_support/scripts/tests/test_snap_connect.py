# This file is part of Checkbox.
#
# Copyright 2026 Canonical Ltd.
#
# Checkbox is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 3,
# as published by the Free Software Foundation.
#
# Checkbox is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Checkbox.  If not, see <http://www.gnu.org/licenses/>.

import unittest
from unittest.mock import patch

import requests

from checkbox_support.scripts.snap_connect import main

INTERFACES = {
    "plugs": [
        {
            "snap": "checkbox",
            "plug": "existing",
            "connections": [{"snap": "core", "slot": "slot1"}],
        },
        {"snap": "checkbox", "plug": "unconnected"},
    ]
}


@patch.dict("os.environ", {"SNAP_NAME": "checkbox"})
@patch("checkbox_support.scripts.snap_connect.Snapd")
class TestSnapConnect(unittest.TestCase):
    def test_main_connects_only_new(self, mock_snapd):
        mock_snapd.return_value.interfaces.return_value = INTERFACES
        argv = ["snap_connect", "existing:core:slot1", "new:core:slot2"]
        with patch("sys.argv", argv):
            main()
        mock_snapd.return_value.connect.assert_called_once_with(
            "core", "slot2", "checkbox", "new"
        )

    def test_main_connect_failure_is_logged(self, mock_snapd):
        mock_snapd.return_value.interfaces.return_value = {}
        mock_snapd.return_value.connect.side_effect = requests.HTTPError()
        with patch("sys.argv", ["snap_connect", "new:core:slot2"]):
            with self.assertLogs(level="WARNING"):
                main()

    def test_main_bad_connection(self, mock_snapd):
        with patch("sys.argv", ["snap_connect", "bad:spec"]):
            with self.assertRaises(SystemExit):
                main()
