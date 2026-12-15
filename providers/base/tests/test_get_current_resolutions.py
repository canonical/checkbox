#!/usr/bin/env python3
#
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

import sys
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

_mock_gi = MagicMock()
sys.modules.setdefault("gi", _mock_gi)
sys.modules.setdefault("gi.repository", _mock_gi.repository)
sys.modules.setdefault("gi.repository.Gio", _mock_gi.repository.Gio)
sys.modules.setdefault("gi.repository.GLib", _mock_gi.repository.GLib)
sys.modules.setdefault("dbus", MagicMock())
sys.modules.setdefault("dbus.mainloop.glib", MagicMock())

from get_current_resolutions import main  # noqa: E402


class MonitorConfigGnome:
    def get_current_resolutions(self):
        return {"eDP-1": "1920x1200", "DP-1": "1280x1024"}


class CurrentResolutionsTests(unittest.TestCase):
    @patch("get_current_resolutions.display_info.get_monitor_config")
    @patch("sys.stdout", new_callable=StringIO)
    def test_prints_sorted_by_connector(self, stdout, mock_get_config):
        mock_get_config.return_value = MonitorConfigGnome()
        main()
        self.assertEqual(
            stdout.getvalue(),
            "Using MonitorConfigGnome\n"
            "DP-1: 1280x1024\n"
            "eDP-1: 1920x1200\n",
        )

    @patch("get_current_resolutions.MonitorConfigX11")
    @patch("get_current_resolutions.display_info.get_monitor_config")
    @patch("sys.stdout", new_callable=StringIO)
    def test_falls_back_to_xrandr(self, stdout, mock_get_config, mock_x11):
        mock_get_config.side_effect = ValueError
        mock_x11.return_value.get_current_resolutions.return_value = {
            "XWAYLAND0": "1920x1080"
        }
        main()
        mock_x11.assert_called_once_with()
        self.assertIn("XWAYLAND0: 1920x1080\n", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
